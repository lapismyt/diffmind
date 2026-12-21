import hashlib
import hmac
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pyotp
from cryptography.fernet import Fernet, InvalidToken
from diffmind_core.db import RecoveryCode, User
from redis.exceptions import RedisError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from diffmind_api.redis_client import redis
from diffmind_api.settings import settings

logger = logging.getLogger(__name__)

JWT_ALGORITHM = "HS256"
TOTP_PERIOD_SECONDS = 30
TOTP_VALID_WINDOW = 1
RECOVERY_CODE_COUNT = 10
RECOVERY_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
RECOVERY_CODE_LENGTH = 10
CHALLENGE_KEY_PREFIX = "diffmind:2fa:challenge:"


class TotpConfigurationError(Exception):
    pass


def _fernet() -> Fernet:
    try:
        return Fernet(settings.totp_encryption_key.encode())
    except (ValueError, TypeError) as exc:
        raise TotpConfigurationError(
            "TOTP_ENCRYPTION_KEY is not a valid Fernet key"
        ) from exc


def encrypt_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode()


def decrypt_secret(encrypted: str) -> str:
    try:
        return _fernet().decrypt(encrypted.encode()).decode()
    except InvalidToken as exc:
        raise TotpConfigurationError(
            "Stored TOTP secret cannot be decrypted with the current key"
        ) from exc


def generate_secret() -> str:
    return pyotp.random_base32()


def build_otpauth_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="DiffMind")


def verify_totp_code(
    secret: str,
    code: str,
    *,
    now: datetime,
    last_used_step: int | None = None,
) -> int | None:
    """Return the matched time step, or None when invalid or replayed."""
    cleaned = code.strip().replace(" ", "")
    if len(cleaned) != 6 or not cleaned.isdigit():
        return None
    current_step = int(now.timestamp()) // TOTP_PERIOD_SECONDS
    hotp = pyotp.HOTP(secret)
    for step in range(
        current_step - TOTP_VALID_WINDOW, current_step + TOTP_VALID_WINDOW + 1
    ):
        if step < 0:
            continue
        expected = hotp.at(step)
        if not hmac.compare_digest(expected, cleaned):
            continue
        if last_used_step is not None and step <= last_used_step:
            return None
        return step
    return None


def normalize_recovery_code(code: str) -> str:
    return "".join(
        character for character in code.strip().upper() if character not in ("-", " ")
    )


def hash_recovery_code(code: str) -> str:
    return hashlib.sha256(normalize_recovery_code(code).encode()).hexdigest()


def _new_recovery_code() -> str:
    raw = "".join(
        secrets.choice(RECOVERY_CODE_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH)
    )
    return f"{raw[:5]}-{raw[5:]}"


async def replace_recovery_codes(db_session: AsyncSession, user_id: int) -> list[str]:
    await db_session.execute(
        delete(RecoveryCode).where(RecoveryCode.user_id == user_id)
    )
    codes = [_new_recovery_code() for _ in range(RECOVERY_CODE_COUNT)]
    seen: set[str] = set()
    unique_codes: list[str] = []
    for code in codes:
        normalized = normalize_recovery_code(code)
        if normalized in seen:
            continue
        seen.add(normalized)
        unique_codes.append(code)
    db_session.add_all(
        RecoveryCode(user_id=user_id, code_hash=hash_recovery_code(code))
        for code in unique_codes
    )
    return unique_codes


async def verify_and_consume_code(
    db_session: AsyncSession,
    user: User,
    code: str,
    *,
    now: datetime,
) -> bool:
    """Verify a TOTP or recovery code and mark it as used."""
    if user.totp_secret_encrypted is None:
        return False
    cleaned = code.strip().replace(" ", "")
    if len(cleaned) == 6 and cleaned.isdigit():
        secret = decrypt_secret(user.totp_secret_encrypted)
        step = verify_totp_code(
            secret,
            cleaned,
            now=now,
            last_used_step=user.totp_last_used_step,
        )
        if step is None:
            return False
        user.totp_last_used_step = step
        return True

    result = await db_session.execute(
        select(RecoveryCode)
        .where(
            RecoveryCode.user_id == user.id,
            RecoveryCode.code_hash == hash_recovery_code(cleaned),
            RecoveryCode.used_at.is_(None),
        )
        .with_for_update()
    )
    recovery = result.scalar_one_or_none()
    if recovery is None:
        return False
    recovery.used_at = now
    return True


def _challenge_key(jti: str) -> str:
    return f"{CHALLENGE_KEY_PREFIX}{jti}"


async def create_challenge_token(user_id: int, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    jti = uuid.uuid4().hex
    ttl = settings.two_factor_challenge_ttl_seconds
    await redis.set(_challenge_key(jti), str(user_id), ex=ttl)
    payload = {
        "sub": str(user_id),
        "type": "2fa",
        "jti": jti,
        "iat": now,
        "exp": now + timedelta(seconds=ttl),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=JWT_ALGORITHM)


def decode_challenge_token(token: str) -> tuple[int, str] | None:
    """Validate signature/type and return (user_id, jti) without consuming."""
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[JWT_ALGORITHM])
        if payload.get("type") != "2fa":
            return None
        user_id = int(payload["sub"])
        jti = str(payload["jti"])
    except jwt.PyJWTError, KeyError, TypeError, ValueError:
        return None
    return user_id, jti


async def consume_challenge_token(token: str) -> int | None:
    decoded = decode_challenge_token(token)
    if decoded is None:
        return None
    user_id, jti = decoded
    try:
        stored = await redis.getdel(_challenge_key(jti))
    except RedisError:
        logger.exception("Redis is unavailable, rejecting 2FA challenge")
        return None
    if stored != str(user_id):
        return None
    return user_id
