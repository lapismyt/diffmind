from datetime import UTC, datetime, timedelta

import httpx
import pytest
from diffmind_api.main import app
from diffmind_api.settings import settings as api_settings
from diffmind_core.db import (
    Change,
    EmailMessage,
    NotificationDigest,
    Snapshot,
    TrackedPage,
    User,
)
from diffmind_worker import scheduler as scheduler_module
from diffmind_worker.db import async_engine, async_session_maker
from sqlalchemy import text

INTERNAL_HEADERS = {"X-Internal-Token": api_settings.internal_token}


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as http_client:
        yield http_client


async def seed_failed_items() -> tuple[int, int, int, int]:
    async with async_session_maker() as session, session.begin():
        user = User(
            email="admin-outbox@example.com",
            password_hash="unused",
            notification_mode="instant",
        )
        session.add(user)
        await session.flush()
        page = TrackedPage(
            user_id=user.id,
            url="https://example.com/admin",
            interval_seconds=3600,
        )
        session.add(page)
        await session.flush()
        snapshot = Snapshot(page_id=page.id, content="old", content_hash="old-hash")
        session.add(snapshot)
        await session.flush()
        change = Change(
            page_id=page.id,
            old_snapshot_id=snapshot.id,
            new_snapshot_id=snapshot.id,
            diff="-old\n+new",
            notified_at=datetime.now(UTC),
            notification_attempts=5,
            notification_error="Telegram send failed",
        )
        session.add(change)
        now = datetime.now(UTC)
        failed_digest = NotificationDigest(
            user_id=user.id,
            kind="daily",
            period_date=(now - timedelta(days=1)).date(),
            scheduled_for=now - timedelta(days=1),
            change_ids=[],
            status="failed",
            attempts=5,
            last_error="digest failed",
        )
        sent_digest = NotificationDigest(
            user_id=user.id,
            kind="daily",
            period_date=now.date(),
            scheduled_for=now,
            change_ids=[],
            status="sent",
            sent_at=now,
        )
        failed_email = EmailMessage(
            user_id=user.id,
            kind="email_verification",
            recipient="admin-outbox@example.com",
            payload={},
            attempts=5,
            failed_at=now,
            last_error="smtp down",
        )
        session.add_all([failed_digest, sent_digest, failed_email])
        await session.flush()
        return change.id, failed_digest.id, sent_digest.id, failed_email.id


@pytest.mark.asyncio
async def test_outbox_admin_requires_internal_token(client):
    for method, path in [
        ("get", "/internal/admin/outbox"),
        ("post", "/internal/admin/changes/1/retry"),
        ("post", "/internal/admin/digests/1/retry"),
        ("post", "/internal/admin/emails/1/retry"),
    ]:
        missing = await getattr(client, method)(path)
        assert missing.status_code == 403, path
        wrong = await getattr(client, method)(
            path, headers={"X-Internal-Token": "wrong"}
        )
        assert wrong.status_code == 403, path


@pytest.mark.asyncio
async def test_outbox_overview_and_retries(client):
    (
        change_id,
        failed_digest_id,
        sent_digest_id,
        failed_email_id,
    ) = await seed_failed_items()

    overview = await client.get("/internal/admin/outbox", headers=INTERNAL_HEADERS)
    assert overview.status_code == 200, overview.text
    body = overview.json()
    assert body["failed_notifications"] == 1
    assert body["failed_digests"] == 1
    assert body["failed_emails"] == 1
    assert [item["id"] for item in body["recent_failed_changes"]] == [change_id]
    assert body["recent_failed_changes"][0]["page_id"] is not None
    assert body["recent_failed_digests"][0]["error"] == "digest failed"

    retried_change = await client.post(
        f"/internal/admin/changes/{change_id}/retry", headers=INTERNAL_HEADERS
    )
    assert retried_change.status_code == 200, retried_change.text
    async with async_session_maker() as session:
        change = await session.get(Change, change_id)
        assert change is not None
        assert change.notified_at is None
        assert change.notification_attempts == 0
        assert change.notification_error is None
        assert change.notification_next_attempt_at is not None

    retried_digest = await client.post(
        f"/internal/admin/digests/{failed_digest_id}/retry",
        headers=INTERNAL_HEADERS,
    )
    assert retried_digest.status_code == 200, retried_digest.text
    async with async_session_maker() as session:
        digest = await session.get(NotificationDigest, failed_digest_id)
        assert digest is not None
        assert digest.status == "pending"
        assert digest.attempts == 0
        assert digest.last_error is None

    sent_retry = await client.post(
        f"/internal/admin/digests/{sent_digest_id}/retry", headers=INTERNAL_HEADERS
    )
    assert sent_retry.status_code == 409

    cleared_email = await client.post(
        f"/internal/admin/emails/{failed_email_id}/retry", headers=INTERNAL_HEADERS
    )
    assert cleared_email.status_code == 409
    assert "payload was cleared" in cleared_email.json()["detail"]

    missing = await client.post(
        "/internal/admin/changes/999999/retry", headers=INTERNAL_HEADERS
    )
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_scheduler_advisory_lock_allows_single_active_scheduler():
    async with async_engine.connect() as first, async_engine.connect() as second:
        assert await scheduler_module.try_acquire_scheduler_lock(first) is True
        try:
            assert await scheduler_module.try_acquire_scheduler_lock(second) is False
            await scheduler_module.release_scheduler_lock(first)
            assert await scheduler_module.try_acquire_scheduler_lock(second) is True
            await scheduler_module.release_scheduler_lock(second)
        finally:
            # Ensure the lock is released even if an assertion fails.
            result = await first.execute(
                text("SELECT pg_advisory_unlock(:key)"),
                {"key": scheduler_module.SCHEDULER_ADVISORY_LOCK_KEY},
            )
            result.scalar_one()
