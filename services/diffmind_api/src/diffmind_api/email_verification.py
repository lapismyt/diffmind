import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from diffmind_core.db import User
from sqlalchemy.ext.asyncio import AsyncSession

from diffmind_api.email_outbox import (
    EMAIL_VERIFICATION_KIND,
    cancel_pending_emails,
    queue_email,
)
from diffmind_api.settings import settings


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def hash_verification_token(token: str) -> str:
    return hash_token(token)


async def queue_verification_email(
    session: AsyncSession, user: User, now: datetime | None = None
) -> None:
    now = now or datetime.now(UTC)
    token = secrets.token_urlsafe(32)
    expires_at = now + timedelta(minutes=settings.email_verification_token_ttl_minutes)
    user.email_verification_token_hash = hash_token(token)
    user.email_verification_expires_at = expires_at
    user.email_verification_sent_at = now
    payload = {"token": token, "expires_at": expires_at.isoformat()}
    if user.timezone:
        payload["timezone"] = user.timezone
    await queue_email(
        session,
        user_id=user.id,
        recipient=user.email,
        kind=EMAIL_VERIFICATION_KIND,
        payload=payload,
        now=now,
    )


async def cancel_pending_verification_emails(
    session: AsyncSession, user_id: int, now: datetime | None = None
) -> None:
    await cancel_pending_emails(session, user_id, EMAIL_VERIFICATION_KIND, now)
