import secrets
from datetime import UTC, datetime
from typing import Annotated

from diffmind_core.db import Change, EmailMessage, NotificationDigest, TrackedPage
from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, select

from diffmind_api.db import DbSessionDep
from diffmind_api.helpers import iso
from diffmind_api.settings import settings

router = APIRouter(prefix="/internal/admin", tags=["internal"])


async def verify_internal_token(
    x_internal_token: Annotated[str | None, Header()] = None,
) -> None:
    if not x_internal_token or not secrets.compare_digest(
        x_internal_token, settings.internal_token
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")


InternalAuthDep = Annotated[None, Depends(verify_internal_token)]


class AdminOutboxItem(BaseModel):
    id: int
    user_id: int | None = None
    page_id: int | None = None
    attempts: int = 0
    error: str | None = None
    created_at: str | None = None
    next_attempt_at: str | None = None


class AdminOutboxOverview(BaseModel):
    pending_notifications: int
    failed_notifications: int
    pending_digests: int
    failed_digests: int
    pending_emails: int
    failed_emails: int
    recent_failed_changes: list[AdminOutboxItem]
    recent_failed_digests: list[AdminOutboxItem]
    recent_failed_emails: list[AdminOutboxItem]


class AdminRetryResponse(BaseModel):
    queued: bool = True


DEFAULT_ADMIN_LIMIT = 50


@router.get(
    "/outbox",
    response_model=AdminOutboxOverview,
    dependencies=[Depends(verify_internal_token)],
)
async def outbox_overview(db_session: DbSessionDep) -> AdminOutboxOverview:
    # Pending means not yet marked notified; retries continue until the worker's
    # attempt cap marks a change finished with a final error.
    pending_notifications = await db_session.scalar(
        select(func.count()).select_from(Change).where(Change.notified_at.is_(None))
    )
    failed_notifications = await db_session.scalar(
        select(func.count())
        .select_from(Change)
        .where(
            Change.notified_at.is_not(None),
            Change.notification_error.is_not(None),
        )
    )
    pending_digests = await db_session.scalar(
        select(func.count())
        .select_from(NotificationDigest)
        .where(NotificationDigest.status == "pending")
    )
    failed_digests = await db_session.scalar(
        select(func.count())
        .select_from(NotificationDigest)
        .where(NotificationDigest.status == "failed")
    )
    pending_emails = await db_session.scalar(
        select(func.count())
        .select_from(EmailMessage)
        .where(
            EmailMessage.sent_at.is_(None),
            EmailMessage.failed_at.is_(None),
            EmailMessage.cancelled_at.is_(None),
        )
    )
    failed_emails = await db_session.scalar(
        select(func.count())
        .select_from(EmailMessage)
        .where(EmailMessage.failed_at.is_not(None))
    )

    change_rows = await db_session.execute(
        select(Change, TrackedPage)
        .join(TrackedPage, TrackedPage.id == Change.page_id)
        .where(
            Change.notified_at.is_not(None),
            Change.notification_error.is_not(None),
        )
        .order_by(Change.created_at.desc(), Change.id.desc())
        .limit(DEFAULT_ADMIN_LIMIT)
    )
    digest_rows = await db_session.execute(
        select(NotificationDigest)
        .where(NotificationDigest.status == "failed")
        .order_by(NotificationDigest.created_at.desc(), NotificationDigest.id.desc())
        .limit(DEFAULT_ADMIN_LIMIT)
    )
    email_rows = await db_session.execute(
        select(EmailMessage)
        .where(EmailMessage.failed_at.is_not(None))
        .order_by(EmailMessage.created_at.desc(), EmailMessage.id.desc())
        .limit(DEFAULT_ADMIN_LIMIT)
    )

    return AdminOutboxOverview(
        pending_notifications=int(pending_notifications or 0),
        failed_notifications=int(failed_notifications or 0),
        pending_digests=int(pending_digests or 0),
        failed_digests=int(failed_digests or 0),
        pending_emails=int(pending_emails or 0),
        failed_emails=int(failed_emails or 0),
        recent_failed_changes=[
            AdminOutboxItem(
                id=change.id,
                user_id=page.user_id,
                page_id=page.id,
                attempts=change.notification_attempts,
                error=change.notification_error,
                created_at=iso(change.created_at),
                next_attempt_at=iso(change.notification_next_attempt_at),
            )
            for change, page in change_rows.all()
        ],
        recent_failed_digests=[
            AdminOutboxItem(
                id=digest.id,
                user_id=digest.user_id,
                attempts=digest.attempts,
                error=digest.last_error,
                created_at=iso(digest.created_at),
                next_attempt_at=iso(digest.next_attempt_at),
            )
            for digest in digest_rows.scalars().all()
        ],
        recent_failed_emails=[
            AdminOutboxItem(
                id=message.id,
                user_id=message.user_id,
                attempts=message.attempts,
                error=message.last_error,
                created_at=iso(message.created_at),
                next_attempt_at=iso(message.next_attempt_at),
            )
            for message in email_rows.scalars().all()
        ],
    )


@router.post(
    "/changes/{change_id}/retry",
    response_model=AdminRetryResponse,
    dependencies=[Depends(verify_internal_token)],
)
async def retry_change_notification(
    change_id: int, db_session: DbSessionDep
) -> AdminRetryResponse:
    change = await db_session.get(Change, change_id, with_for_update=True)
    if change is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Change not found"
        )
    change.notified_at = None
    change.notification_attempts = 0
    change.notification_error = None
    change.notification_next_attempt_at = datetime.now(UTC)
    await db_session.commit()
    return AdminRetryResponse()


@router.post(
    "/digests/{digest_id}/retry",
    response_model=AdminRetryResponse,
    dependencies=[Depends(verify_internal_token)],
)
async def retry_digest(digest_id: int, db_session: DbSessionDep) -> AdminRetryResponse:
    digest = await db_session.get(NotificationDigest, digest_id, with_for_update=True)
    if digest is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Digest not found"
        )
    if digest.status == "sent":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Digest was already sent"
        )
    digest.status = "pending"
    digest.attempts = 0
    digest.last_error = None
    digest.sent_at = None
    digest.next_attempt_at = datetime.now(UTC)
    await db_session.commit()
    return AdminRetryResponse()


@router.post(
    "/emails/{email_id}/retry",
    response_model=AdminRetryResponse,
    dependencies=[Depends(verify_internal_token)],
)
async def retry_email(email_id: int, db_session: DbSessionDep) -> AdminRetryResponse:
    message = await db_session.get(EmailMessage, email_id, with_for_update=True)
    if message is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Email not found"
        )
    if message.sent_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email was already sent"
        )
    if not message.payload:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email payload was cleared; request a new email instead",
        )
    message.failed_at = None
    message.cancelled_at = None
    message.attempts = 0
    message.last_error = None
    message.next_attempt_at = datetime.now(UTC)
    await db_session.commit()
    return AdminRetryResponse()
