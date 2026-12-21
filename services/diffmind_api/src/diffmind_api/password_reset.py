import secrets
from datetime import UTC, datetime, timedelta

from diffmind_core.db import User
from sqlalchemy.ext.asyncio import AsyncSession

from diffmind_api.email_outbox import PASSWORD_RESET_KIND, queue_email
from diffmind_api.email_verification import hash_token
from diffmind_api.settings import settings


async def queue_password_reset_email(
    session: AsyncSession, user: User, now: datetime | None = None
) -> None:
    now = now or datetime.now(UTC)
    token = secrets.token_urlsafe(32)
    expires_at = now + timedelta(minutes=settings.password_reset_ttl_minutes)
    user.password_reset_token_hash = hash_token(token)
    user.password_reset_expires_at = expires_at
    user.password_reset_sent_at = now
    payload = {"token": token, "expires_at": expires_at.isoformat()}
    if user.timezone:
        payload["timezone"] = user.timezone
    await queue_email(
        session,
        user_id=user.id,
        recipient=user.email,
        kind=PASSWORD_RESET_KIND,
        payload=payload,
        now=now,
    )
