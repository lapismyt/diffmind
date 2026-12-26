from datetime import UTC, datetime
from typing import Any

from diffmind_core.db import EmailMessage
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

EMAIL_VERIFICATION_KIND = "email_verification"
PASSWORD_RESET_KIND = "password_reset"


def _pending_message_query(user_id: int, kind: str):
    return (
        select(EmailMessage)
        .where(
            EmailMessage.user_id == user_id,
            EmailMessage.kind == kind,
            EmailMessage.sent_at.is_(None),
            EmailMessage.failed_at.is_(None),
            EmailMessage.cancelled_at.is_(None),
        )
        .with_for_update()
    )


async def queue_email(
    session: AsyncSession,
    *,
    user_id: int,
    recipient: str,
    kind: str,
    payload: dict[str, Any],
    now: datetime | None = None,
) -> None:
    """Upsert a pending outbox email for a user and kind."""
    now = now or datetime.now(UTC)
    result = await session.execute(_pending_message_query(user_id, kind))
    message = result.scalar_one_or_none()
    if message is None:
        session.add(
            EmailMessage(
                user_id=user_id,
                kind=kind,
                recipient=recipient,
                payload=payload,
                attempts=0,
                next_attempt_at=now,
            )
        )
    else:
        message.recipient = recipient
        message.payload = payload
        message.attempts = 0
        message.next_attempt_at = now
        message.last_error = None


async def cancel_pending_emails(
    session: AsyncSession,
    user_id: int,
    kind: str,
    now: datetime | None = None,
) -> None:
    now = now or datetime.now(UTC)
    await session.execute(
        update(EmailMessage)
        .where(
            EmailMessage.user_id == user_id,
            EmailMessage.kind == kind,
            EmailMessage.sent_at.is_(None),
            EmailMessage.failed_at.is_(None),
            EmailMessage.cancelled_at.is_(None),
        )
        .values(cancelled_at=now, payload={})
    )
