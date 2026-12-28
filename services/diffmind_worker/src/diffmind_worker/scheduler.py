import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta

from diffmind_core.db import (
    Change,
    ChangeEmbedding,
    EmailMessage,
    NotificationDigest,
    TrackedPage,
    User,
)
from diffmind_core.logging import configure_logging
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from diffmind_worker import metrics
from diffmind_worker.broker import broker
from diffmind_worker.db import async_engine, async_session_maker
from diffmind_worker.lock import close_redis as close_worker_redis
from diffmind_worker.notification_policy import (
    digest_due_period,
    quiet_hours_defer_until,
)
from diffmind_worker.retention import run_retention
from diffmind_worker.settings import settings
from diffmind_worker.tasks import (
    check_page,
    embed_change,
    embedding_configured,
    send_digest,
    send_email,
    send_notification,
)

logger = logging.getLogger(__name__)

SCHEDULER_ADVISORY_LOCK_KEY = 727_001_001


async def try_acquire_scheduler_lock(connection: AsyncConnection) -> bool:
    """Acquire the session-level advisory lock that allows one active scheduler."""
    result = await connection.execute(
        text("SELECT pg_try_advisory_lock(:key)"),
        {"key": SCHEDULER_ADVISORY_LOCK_KEY},
    )
    return bool(result.scalar_one())


async def release_scheduler_lock(connection: AsyncConnection) -> None:
    await connection.execute(
        text("SELECT pg_advisory_unlock(:key)"),
        {"key": SCHEDULER_ADVISORY_LOCK_KEY},
    )


async def dispatch_due_pages() -> int:
    now = datetime.now(UTC)
    page_ids: list[int] = []
    # Short claim lease: the worker replaces it with now + interval after a
    # successful check, while a failed publish or crashed scheduler retries soon.
    claim_until = now + timedelta(seconds=settings.page_lock_ttl_seconds)
    async with async_session_maker() as session, session.begin():
        result = await session.execute(
            select(TrackedPage)
            .where(
                TrackedPage.is_active.is_(True),
                TrackedPage.next_check_at <= now,
            )
            .order_by(TrackedPage.next_check_at)
            .limit(settings.scheduler_batch_size)
            .with_for_update(skip_locked=True)
        )
        for page in result.scalars().all():
            page.next_check_at = claim_until
            page_ids.append(page.id)

    for page_id in page_ids:
        await check_page.kiq(page_id=page_id)
    if page_ids:
        metrics.SCHEDULER_DISPATCHED.labels(queue="checks").inc(len(page_ids))
    return len(page_ids)


async def dispatch_pending_notifications() -> int:
    now = datetime.now(UTC)
    change_ids: list[int] = []
    claim_until = now + timedelta(seconds=settings.notification_retry_base_seconds)
    async with async_session_maker() as session, session.begin():
        result = await session.execute(
            select(Change)
            .join(TrackedPage, TrackedPage.id == Change.page_id)
            .join(User, User.id == TrackedPage.user_id)
            .where(
                Change.notified_at.is_(None),
                Change.notification_attempts < settings.notification_max_attempts,
                User.notification_mode == "instant",
                TrackedPage.notify_enabled.is_(True),
                or_(
                    Change.notification_next_attempt_at.is_(None),
                    Change.notification_next_attempt_at <= now,
                ),
            )
            .order_by(Change.created_at)
            .limit(settings.scheduler_batch_size)
            .with_for_update(skip_locked=True, of=Change)
        )
        for change in result.scalars().all():
            change.notification_next_attempt_at = claim_until
            change_ids.append(change.id)

    for change_id in change_ids:
        await send_notification.kiq(change_id=change_id)
    if change_ids:
        metrics.SCHEDULER_DISPATCHED.labels(queue="notifications").inc(len(change_ids))
    return len(change_ids)


async def _create_due_digest(user_id: int, now: datetime) -> None:
    created_empty = False
    async with async_session_maker() as session, session.begin():
        result = await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
        user = result.scalar_one_or_none()
        if user is None:
            return
        if (
            user.tg_id is None
            and not user.email_notifications_enabled
            and not user.webhook_url
        ):
            return
        due = digest_due_period(
            now=now,
            timezone=user.timezone,
            mode=user.notification_mode,
            digest_hour=user.digest_hour,
            digest_weekday=user.digest_weekday,
        )
        if due is None:
            return
        period_date, scheduled_for = due
        existing = await session.execute(
            select(NotificationDigest.id).where(
                NotificationDigest.user_id == user.id,
                NotificationDigest.period_date == period_date,
            )
        )
        if existing.scalar_one_or_none() is not None:
            return

        pending_rows = await session.execute(
            select(NotificationDigest.change_ids).where(
                NotificationDigest.user_id == user.id,
                NotificationDigest.status == "pending",
            )
        )
        excluded = {
            int(change_id)
            for change_ids in pending_rows.scalars().all()
            for change_id in (change_ids or [])
        }
        query = (
            select(Change.id)
            .join(TrackedPage, TrackedPage.id == Change.page_id)
            .where(
                TrackedPage.user_id == user.id,
                TrackedPage.notify_enabled.is_(True),
                Change.notified_at.is_(None),
            )
            .order_by(Change.created_at.asc(), Change.id.asc())
        )
        if excluded:
            query = query.where(Change.id.not_in(excluded))
        change_ids = list((await session.execute(query)).scalars().all())
        kind = "daily" if user.notification_mode == "daily_digest" else "weekly"
        if not change_ids:
            session.add(
                NotificationDigest(
                    user_id=user.id,
                    kind=kind,
                    period_date=period_date,
                    scheduled_for=scheduled_for,
                    change_ids=[],
                    status="empty",
                    next_attempt_at=None,
                )
            )
            created_empty = True
        else:
            delivery_at = (
                quiet_hours_defer_until(
                    now=now,
                    timezone=user.timezone,
                    start=user.quiet_hours_start,
                    end=user.quiet_hours_end,
                )
                or now
            )
            session.add(
                NotificationDigest(
                    user_id=user.id,
                    kind=kind,
                    period_date=period_date,
                    scheduled_for=scheduled_for,
                    change_ids=change_ids,
                    status="pending",
                    next_attempt_at=delivery_at,
                )
            )
    if created_empty:
        metrics.DIGESTS.labels(status="empty").inc()


async def dispatch_pending_digests() -> int:
    now = datetime.now(UTC)
    async with async_session_maker() as session:
        result = await session.execute(
            select(User.id)
            .where(
                User.notification_mode.in_(("daily_digest", "weekly_digest")),
                or_(
                    User.tg_id.is_not(None),
                    User.email_notifications_enabled.is_(True),
                    User.webhook_url.is_not(None),
                ),
            )
            .order_by(User.id)
        )
        user_ids = list(result.scalars().all())

    for user_id in user_ids:
        await _create_due_digest(user_id, now)

    digest_ids: list[int] = []
    claim_until = now + timedelta(seconds=settings.notification_retry_base_seconds)
    async with async_session_maker() as session, session.begin():
        result = await session.execute(
            select(NotificationDigest)
            .where(
                NotificationDigest.status == "pending",
                NotificationDigest.attempts < settings.notification_max_attempts,
                or_(
                    NotificationDigest.next_attempt_at.is_(None),
                    NotificationDigest.next_attempt_at <= now,
                ),
            )
            .order_by(NotificationDigest.created_at)
            .limit(settings.scheduler_batch_size)
            .with_for_update(skip_locked=True)
        )
        for digest in result.scalars().all():
            digest.next_attempt_at = claim_until
            digest_ids.append(digest.id)

    for digest_id in digest_ids:
        await send_digest.kiq(digest_id=digest_id)
    if digest_ids:
        metrics.SCHEDULER_DISPATCHED.labels(queue="digests").inc(len(digest_ids))
    return len(digest_ids)


async def dispatch_pending_emails() -> int:
    now = datetime.now(UTC)
    email_ids: list[int] = []
    claim_until = now + timedelta(seconds=settings.email_retry_base_seconds)
    async with async_session_maker() as session, session.begin():
        result = await session.execute(
            select(EmailMessage)
            .where(
                EmailMessage.sent_at.is_(None),
                EmailMessage.failed_at.is_(None),
                EmailMessage.cancelled_at.is_(None),
                EmailMessage.attempts < settings.email_max_attempts,
                EmailMessage.next_attempt_at <= now,
            )
            .order_by(EmailMessage.created_at)
            .limit(settings.scheduler_batch_size)
            .with_for_update(skip_locked=True)
        )
        for message in result.scalars().all():
            message.next_attempt_at = claim_until
            email_ids.append(message.id)

    for email_id in email_ids:
        await send_email.kiq(email_id=email_id)
    if email_ids:
        metrics.SCHEDULER_DISPATCHED.labels(queue="emails").inc(len(email_ids))
    return len(email_ids)


async def dispatch_pending_embeddings() -> int:
    if not embedding_configured():
        return 0
    model = settings.embedding_model or ""
    now = datetime.now(UTC)
    change_ids: list[int] = []
    claim_until = now + timedelta(seconds=settings.embedding_retry_base_seconds)
    async with async_session_maker() as session, session.begin():
        result = await session.execute(
            select(Change)
            .outerjoin(ChangeEmbedding, ChangeEmbedding.change_id == Change.id)
            .where(
                or_(
                    ChangeEmbedding.change_id.is_(None),
                    ChangeEmbedding.model != model,
                    and_(
                        Change.embedding_next_attempt_at.is_not(None),
                        Change.embedding_next_attempt_at <= now,
                    ),
                ),
                Change.embedding_attempts < settings.embedding_max_attempts,
                or_(
                    Change.embedding_next_attempt_at.is_(None),
                    Change.embedding_next_attempt_at <= now,
                ),
            )
            .order_by(Change.created_at)
            .limit(settings.embedding_batch_size)
            .with_for_update(skip_locked=True, of=Change)
        )
        for change in result.scalars().all():
            change.embedding_next_attempt_at = claim_until
            change_ids.append(change.id)

    for change_id in change_ids:
        await embed_change.kiq(change_id=change_id)
    if change_ids:
        metrics.SCHEDULER_DISPATCHED.labels(queue="embeddings").inc(len(change_ids))
    return len(change_ids)


async def update_backlog_gauges() -> None:
    now = datetime.now(UTC)
    async with async_session_maker() as session:
        due = await session.execute(
            select(func.count())
            .select_from(TrackedPage)
            .where(
                TrackedPage.is_active.is_(True),
                TrackedPage.next_check_at <= now,
            )
        )
        pending_notifications = await session.execute(
            select(func.count())
            .select_from(Change)
            .where(
                Change.notified_at.is_(None),
                Change.notification_attempts < settings.notification_max_attempts,
            )
        )
        pending_emails = await session.execute(
            select(func.count())
            .select_from(EmailMessage)
            .where(
                EmailMessage.sent_at.is_(None),
                EmailMessage.failed_at.is_(None),
                EmailMessage.cancelled_at.is_(None),
            )
        )
        pending_digests = await session.execute(
            select(func.count())
            .select_from(NotificationDigest)
            .where(NotificationDigest.status == "pending")
        )
        if embedding_configured():
            pending_embeddings = await session.execute(
                select(func.count())
                .select_from(Change)
                .outerjoin(ChangeEmbedding, ChangeEmbedding.change_id == Change.id)
                .where(
                    or_(
                        ChangeEmbedding.change_id.is_(None),
                        ChangeEmbedding.model != (settings.embedding_model or ""),
                        and_(
                            Change.embedding_next_attempt_at.is_not(None),
                            Change.embedding_next_attempt_at <= now,
                        ),
                    ),
                    Change.embedding_attempts < settings.embedding_max_attempts,
                )
            )
            pending_embedding_count = int(pending_embeddings.scalar_one())
        else:
            pending_embedding_count = 0
    metrics.DUE_PAGES.set(int(due.scalar_one()))
    metrics.PENDING_NOTIFICATIONS.set(int(pending_notifications.scalar_one()))
    metrics.PENDING_EMAILS.set(int(pending_emails.scalar_one()))
    metrics.PENDING_DIGESTS.set(int(pending_digests.scalar_one()))
    metrics.PENDING_EMBEDDINGS.set(pending_embedding_count)


async def run_scheduler() -> None:
    lock_connection = await async_engine.connect()
    while not await try_acquire_scheduler_lock(lock_connection):
        logger.info("Another scheduler instance holds the advisory lock; waiting")
        await asyncio.sleep(settings.scheduler_interval_seconds)
    logger.info("Acquired scheduler advisory lock")
    await broker.startup()
    logger.info("Scheduler started, interval=%ss", settings.scheduler_interval_seconds)
    last_retention: float | None = None
    try:
        while True:
            try:
                pages = await dispatch_due_pages()
                notifications = await dispatch_pending_notifications()
                digests = await dispatch_pending_digests()
                emails = await dispatch_pending_emails()
                embeddings = await dispatch_pending_embeddings()
                await update_backlog_gauges()
                now = time.monotonic()
                if (
                    settings.retention_enabled
                    and settings.retention_interval_seconds > 0
                    and (
                        last_retention is None
                        or now - last_retention >= settings.retention_interval_seconds
                    )
                ):
                    last_retention = now
                    await run_retention()
                if pages or notifications or digests or emails or embeddings:
                    logger.info(
                        "Queued %s page checks, %s notifications, %s digests, "
                        "%s emails and %s embeddings",
                        pages,
                        notifications,
                        digests,
                        emails,
                        embeddings,
                    )
            except Exception:
                logger.exception("Scheduler iteration failed")
            await asyncio.sleep(settings.scheduler_interval_seconds)
    finally:
        await broker.shutdown()
        try:
            await release_scheduler_lock(lock_connection)
        finally:
            await lock_connection.close()
        await close_worker_redis()
        await async_engine.dispose()


def main() -> None:
    configure_logging("scheduler", settings.log_level, settings.log_format)
    if settings.metrics_enabled:
        metrics.start_metrics_server(
            settings.scheduler_metrics_port, settings.metrics_token
        )
    asyncio.run(run_scheduler())


if __name__ == "__main__":
    main()
