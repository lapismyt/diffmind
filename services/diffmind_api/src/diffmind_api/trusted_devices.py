import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from diffmind_core.db import TrustedDevice
from fastapi import Request, Response
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from diffmind_api.settings import settings

TRUSTED_DEVICE_COOKIE_NAME = "diffmind_trusted_device"
MAX_TRUSTED_DEVICES_PER_USER = 10


def hash_trusted_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _request_metadata(request: Request | None) -> tuple[str | None, str | None]:
    if request is None:
        return None, None
    user_agent = request.headers.get("user-agent")
    ip_address = request.client.host if request.client else None
    return (user_agent[:512] if user_agent else None, ip_address)


def set_trusted_device_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=TRUSTED_DEVICE_COOKIE_NAME,
        value=token,
        max_age=settings.two_factor_trusted_device_days * 24 * 60 * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_trusted_device_cookie(response: Response) -> None:
    response.delete_cookie(
        key=TRUSTED_DEVICE_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )


async def create_trusted_device(
    db_session: AsyncSession,
    user_id: int,
    request: Request | None = None,
    now: datetime | None = None,
) -> str:
    """Create a trusted-device token for this user and return the raw token."""
    now = now or datetime.now(UTC)
    await db_session.execute(
        delete(TrustedDevice).where(
            TrustedDevice.user_id == user_id,
            TrustedDevice.expires_at <= now,
        )
    )
    existing_result = await db_session.execute(
        select(TrustedDevice.id)
        .where(TrustedDevice.user_id == user_id)
        .order_by(TrustedDevice.created_at.desc(), TrustedDevice.id.desc())
    )
    existing_ids = list(existing_result.scalars().all())
    overflow = len(existing_ids) - (MAX_TRUSTED_DEVICES_PER_USER - 1)
    if overflow > 0:
        await db_session.execute(
            delete(TrustedDevice).where(TrustedDevice.id.in_(existing_ids[-overflow:]))
        )
    token = secrets.token_urlsafe(48)
    user_agent, ip_address = _request_metadata(request)
    db_session.add(
        TrustedDevice(
            user_id=user_id,
            token_hash=hash_trusted_token(token),
            user_agent=user_agent,
            ip_address=ip_address,
            expires_at=now + timedelta(days=settings.two_factor_trusted_device_days),
            last_used_at=now,
        )
    )
    return token


async def verify_trusted_device(
    db_session: AsyncSession,
    user_id: int,
    token: str | None,
    now: datetime | None = None,
) -> bool:
    if not token:
        return False
    now = now or datetime.now(UTC)
    result = await db_session.execute(
        select(TrustedDevice)
        .where(
            TrustedDevice.user_id == user_id,
            TrustedDevice.token_hash == hash_trusted_token(token),
            TrustedDevice.expires_at > now,
        )
        .with_for_update()
    )
    device = result.scalar_one_or_none()
    if device is None:
        return False
    device.last_used_at = now
    return True


async def list_trusted_devices(
    db_session: AsyncSession, user_id: int, now: datetime | None = None
) -> list[TrustedDevice]:
    now = now or datetime.now(UTC)
    result = await db_session.execute(
        select(TrustedDevice)
        .where(
            TrustedDevice.user_id == user_id,
            TrustedDevice.expires_at > now,
        )
        .order_by(TrustedDevice.created_at.desc(), TrustedDevice.id.desc())
    )
    return list(result.scalars().all())


async def revoke_all_trusted_devices(db_session: AsyncSession, user_id: int) -> None:
    await db_session.execute(
        delete(TrustedDevice).where(TrustedDevice.user_id == user_id)
    )
