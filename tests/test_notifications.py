import asyncio
import json
from datetime import UTC, datetime, time, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from diffmind_api.main import app
from diffmind_api.settings import settings as api_settings
from diffmind_api.totp import decrypt_secret, encrypt_secret
from diffmind_core.db import Change, NotificationDigest, Snapshot, TrackedPage, User
from diffmind_worker import scheduler as scheduler_module
from diffmind_worker import tasks
from diffmind_worker.db import async_session_maker
from diffmind_worker.notification_policy import (
    digest_due_period,
    quiet_hours_defer_until,
)
from diffmind_worker.settings import settings as worker_settings
from sqlalchemy import func, select


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setattr(api_settings, "email_verification_enabled", False)
    monkeypatch.setattr(api_settings, "rate_limit_register_per_ip_per_hour", 100)
    monkeypatch.setattr(api_settings, "rate_limit_login_per_ip_per_minute", 100)
    monkeypatch.setattr(api_settings, "rate_limit_login_per_email_per_minute", 100)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", trust_env=False
    ) as http_client:
        yield http_client


async def register_and_login(
    client: httpx.AsyncClient, email: str, password: str = "password123"
) -> dict[str, str]:
    created = await client.post(
        "/auth/register", json={"email": email, "password": password}
    )
    assert created.status_code == 201, created.text
    login = await client.post(
        "/auth/login", json={"email": email, "password": password}
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest.mark.asyncio
async def test_notification_settings_defaults_and_partial_update(client):
    headers = await register_and_login(client, "notifications@example.com")
    defaults = await client.get("/users/me/notifications", headers=headers)
    assert defaults.status_code == 200, defaults.text
    assert defaults.json() == {
        "mode": "instant",
        "digest_hour": 9,
        "digest_weekday": 0,
        "quiet_hours_start": None,
        "quiet_hours_end": None,
        "timezone": "UTC",
        "email_notifications_enabled": False,
        "webhook_url": None,
        "webhook_secret": None,
    }

    updated = await client.patch(
        "/users/me/notifications",
        headers=headers,
        json={
            "mode": "weekly_digest",
            "digest_hour": 18,
            "digest_weekday": 4,
            "quiet_hours_start": "22:30",
            "quiet_hours_end": "08:00",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json() == {
        "mode": "weekly_digest",
        "digest_hour": 18,
        "digest_weekday": 4,
        "quiet_hours_start": "22:30",
        "quiet_hours_end": "08:00",
        "timezone": "UTC",
        "email_notifications_enabled": False,
        "webhook_url": None,
        "webhook_secret": None,
    }

    partial = await client.patch(
        "/users/me/notifications",
        headers=headers,
        json={"mode": "daily_digest"},
    )
    assert partial.status_code == 200, partial.text
    assert partial.json()["mode"] == "daily_digest"
    assert partial.json()["digest_hour"] == 18
    assert partial.json()["quiet_hours_start"] == "22:30"

    cleared = await client.patch(
        "/users/me/notifications",
        headers=headers,
        json={"quiet_hours_start": None, "quiet_hours_end": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["quiet_hours_start"] is None
    assert cleared.json()["quiet_hours_end"] is None

    await client.patch("/users/me", headers=headers, json={"timezone": "Europe/Moscow"})
    with_timezone = await client.get("/users/me/notifications", headers=headers)
    assert with_timezone.json()["timezone"] == "Europe/Moscow"


@pytest.mark.asyncio
async def test_notification_settings_validation(client):
    headers = await register_and_login(client, "notifications-invalid@example.com")

    cases = [
        {"mode": "sometimes"},
        {"digest_hour": 24},
        {"digest_hour": -1},
        {"digest_weekday": 7},
        {"quiet_hours_start": "22:00"},
        {"quiet_hours_end": "08:00"},
        {"quiet_hours_start": "08:00", "quiet_hours_end": "08:00"},
        {"mode": None},
    ]
    for payload in cases:
        response = await client.patch(
            "/users/me/notifications", headers=headers, json=payload
        )
        assert response.status_code == 422, (payload, response.text)


def test_quiet_hours_window_crosses_midnight():
    zone = "Europe/Berlin"
    inside_evening = datetime(2026, 6, 1, 21, 30, tzinfo=UTC)
    defer_until = quiet_hours_defer_until(
        now=inside_evening,
        timezone=zone,
        start=time(22, 0),
        end=time(8, 0),
    )
    assert defer_until == datetime(2026, 6, 2, 6, 0, tzinfo=UTC)

    inside_morning = datetime(2026, 6, 2, 4, 30, tzinfo=UTC)
    defer_until = quiet_hours_defer_until(
        now=inside_morning,
        timezone=zone,
        start=time(22, 0),
        end=time(8, 0),
    )
    assert defer_until == datetime(2026, 6, 2, 6, 0, tzinfo=UTC)

    outside = datetime(2026, 6, 2, 9, 0, tzinfo=UTC)
    assert (
        quiet_hours_defer_until(
            now=outside,
            timezone=zone,
            start=time(22, 0),
            end=time(8, 0),
        )
        is None
    )


def test_quiet_hours_window_within_same_day_and_invalid_timezone():
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    defer_until = quiet_hours_defer_until(
        now=now,
        timezone="Not/AZone",
        start=time(11, 0),
        end=time(14, 0),
    )
    assert defer_until == datetime(2026, 6, 1, 14, 0, tzinfo=UTC)
    assert (
        quiet_hours_defer_until(
            now=now,
            timezone="UTC",
            start=time(12, 0),
            end=time(12, 0),
        )
        is None
    )


async def seed_change(
    *,
    email: str,
    tg_id: int | None,
    notification_mode: str = "instant",
    digest_hour: int = 9,
    digest_weekday: int = 0,
    quiet_hours_start: time | None = None,
    quiet_hours_end: time | None = None,
    next_attempt_at: datetime | None = None,
    email_notifications_enabled: bool = False,
    webhook_url: str | None = None,
    webhook_secret: str | None = None,
    email_verified: bool = False,
    alert_condition: dict[str, Any] | None = None,
    diff: str = "-old\n+new",
    summary: str | None = "Summary",
) -> tuple[int, int]:
    async with async_session_maker() as session, session.begin():
        user = User(
            email=email,
            password_hash="unused",
            tg_id=tg_id,
            timezone="UTC",
            notification_mode=notification_mode,
            digest_hour=digest_hour,
            digest_weekday=digest_weekday,
            quiet_hours_start=quiet_hours_start,
            quiet_hours_end=quiet_hours_end,
            email_notifications_enabled=email_notifications_enabled,
            webhook_url=webhook_url,
            webhook_secret=(encrypt_secret(webhook_secret) if webhook_secret else None),
            email_verified_at=datetime.now(UTC) if email_verified else None,
        )
        session.add(user)
        await session.flush()
        page = TrackedPage(
            user_id=user.id,
            url="https://example.com/notifications",
            interval_seconds=3600,
            next_check_at=datetime.now(UTC),
            alert_condition=alert_condition,
        )
        session.add(page)
        await session.flush()
        old = Snapshot(
            page_id=page.id,
            content="old",
            content_hash="old-hash",
        )
        new = Snapshot(
            page_id=page.id,
            content="new",
            content_hash="new-hash",
        )
        session.add_all([old, new])
        await session.flush()
        change = Change(
            page_id=page.id,
            old_snapshot_id=old.id,
            new_snapshot_id=new.id,
            diff=diff,
            summary=summary,
            notification_next_attempt_at=next_attempt_at,
        )
        session.add(change)
        await session.flush()
        return change.id, user.id


@pytest.mark.asyncio
async def test_quiet_hours_defer_notification_without_burning_attempts(monkeypatch):
    now = datetime.now(UTC)
    change_id, _ = await seed_change(
        email="quiet@example.com",
        tg_id=777,
        quiet_hours_start=(now - timedelta(hours=1)).time(),
        quiet_hours_end=(now + timedelta(hours=1)).time(),
        next_attempt_at=now - timedelta(seconds=1),
    )
    monkeypatch.setattr(worker_settings, "telegram_bot_token", "123456:fake-token")

    calls: list[dict[str, Any]] = []

    class RecordingBot:
        def __init__(self, token: str) -> None:
            self.session = self

        async def close(self) -> None:
            return None

        async def send_message(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setattr(tasks, "Bot", RecordingBot)
    await tasks.send_notification.original_func(change_id)

    async with async_session_maker() as session:
        change = await session.get(Change, change_id)
        assert change is not None
        assert calls == []
        assert change.notified_at is None
        assert change.notification_attempts == 0
        assert change.notification_next_attempt_at is not None
        assert change.notification_next_attempt_at > now


@pytest.mark.asyncio
async def test_scheduler_skips_instant_dispatch_for_digest_users(monkeypatch):
    change_id, _ = await seed_change(
        email="digest@example.com",
        tg_id=888,
        notification_mode="daily_digest",
        next_attempt_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    queued: list[int] = []

    class FakeNotificationTask:
        async def kiq(self, **kwargs) -> None:
            queued.append(kwargs["change_id"])

    monkeypatch.setattr(scheduler_module, "send_notification", FakeNotificationTask())
    assert await scheduler_module.dispatch_pending_notifications() == 0
    assert queued == []

    async with async_session_maker() as session:
        change = await session.get(Change, change_id)
        assert change is not None
        assert change.notification_next_attempt_at is not None


def test_digest_due_period_daily_and_weekly():
    monday = datetime(2024, 1, 1, 8, 30, tzinfo=UTC)
    assert (
        digest_due_period(
            now=monday,
            timezone="UTC",
            mode="daily_digest",
            digest_hour=9,
            digest_weekday=0,
        )
        is None
    )
    due = digest_due_period(
        now=datetime(2024, 1, 1, 9, 5, tzinfo=UTC),
        timezone="UTC",
        mode="daily_digest",
        digest_hour=9,
        digest_weekday=0,
    )
    assert due == (
        monday.date(),
        datetime(2024, 1, 1, 9, 0, tzinfo=UTC),
    )
    assert (
        digest_due_period(
            now=datetime(2024, 1, 2, 10, 0, tzinfo=UTC),
            timezone="UTC",
            mode="weekly_digest",
            digest_hour=9,
            digest_weekday=0,
        )
        is None
    )
    weekly = digest_due_period(
        now=datetime(2024, 1, 1, 10, 0, tzinfo=UTC),
        timezone="UTC",
        mode="weekly_digest",
        digest_hour=9,
        digest_weekday=0,
    )
    assert weekly == (
        monday.date(),
        datetime(2024, 1, 1, 9, 0, tzinfo=UTC),
    )
    assert (
        digest_due_period(
            now=monday,
            timezone="UTC",
            mode="instant",
            digest_hour=0,
            digest_weekday=0,
        )
        is None
    )


@pytest.mark.asyncio
async def test_scheduler_creates_and_queues_one_digest(monkeypatch):
    change_id, _ = await seed_change(
        email="digest-schedule@example.com",
        tg_id=888,
        notification_mode="daily_digest",
        digest_hour=0,
    )
    queued: list[int] = []

    class FakeDigestTask:
        async def kiq(self, **kwargs) -> None:
            queued.append(kwargs["digest_id"])

    monkeypatch.setattr(scheduler_module, "send_digest", FakeDigestTask())
    assert await scheduler_module.dispatch_pending_digests() == 1
    assert len(queued) == 1
    assert await scheduler_module.dispatch_pending_digests() == 0
    assert len(queued) == 1

    async with async_session_maker() as session:
        digests = list((await session.execute(select(NotificationDigest))).scalars())
        assert len(digests) == 1
        digest = digests[0]
        assert digest.status == "pending"
        assert digest.kind == "daily"
        assert digest.change_ids == [change_id]
        assert digest.next_attempt_at is not None
        assert digest.next_attempt_at > datetime.now(UTC)


@pytest.mark.asyncio
async def test_scheduler_creates_empty_digest_without_queueing(monkeypatch):
    _, user_id = await seed_change(
        email="digest-empty@example.com",
        tg_id=889,
        notification_mode="daily_digest",
        digest_hour=0,
    )
    async with async_session_maker() as session, session.begin():
        await session.execute(
            Change.__table__.update()  # ty: ignore[missing-attribute]
            .where(Change.page_id > 0)
            .values(notified_at=datetime.now(UTC))
        )
    queued: list[int] = []

    class FakeDigestTask:
        async def kiq(self, **kwargs) -> None:
            queued.append(kwargs["digest_id"])

    monkeypatch.setattr(scheduler_module, "send_digest", FakeDigestTask())
    assert await scheduler_module.dispatch_pending_digests() == 0
    assert await scheduler_module.dispatch_pending_digests() == 0
    assert queued == []

    async with async_session_maker() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(NotificationDigest)
            .where(NotificationDigest.user_id == user_id)
        )
        assert count == 1
        digest = await session.scalar(
            select(NotificationDigest).where(NotificationDigest.user_id == user_id)
        )
        assert digest is not None
        assert digest.status == "empty"
        assert digest.change_ids == []


@pytest.mark.asyncio
async def test_scheduler_respects_weekly_weekday_and_quiet_hours(monkeypatch):
    _, user_id = await seed_change(
        email="digest-weekly@example.com",
        tg_id=890,
        notification_mode="weekly_digest",
        digest_hour=0,
        digest_weekday=0,
    )
    now = datetime(2024, 1, 2, 12, 0, tzinfo=UTC)  # Tuesday
    await scheduler_module._create_due_digest(user_id, now)
    async with async_session_maker() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(NotificationDigest)
                .where(NotificationDigest.user_id == user_id)
            )
            == 0
        )

    monday_now = datetime(2024, 1, 1, 12, 0, tzinfo=UTC)
    quiet_start = (monday_now - timedelta(hours=1)).time()
    quiet_end = (monday_now + timedelta(hours=1)).time()
    async with async_session_maker() as session, session.begin():
        user = await session.get(User, user_id)
        assert user is not None
        user.quiet_hours_start = quiet_start
        user.quiet_hours_end = quiet_end
    await scheduler_module._create_due_digest(user_id, monday_now)
    async with async_session_maker() as session:
        digest = await session.scalar(
            select(NotificationDigest).where(NotificationDigest.user_id == user_id)
        )
        assert digest is not None
        assert digest.status == "pending"
        assert digest.next_attempt_at is not None
        assert digest.next_attempt_at > monday_now


@pytest.mark.asyncio
async def test_send_digest_marks_changes_notified_and_retries_failures(
    monkeypatch,
):
    change_id, user_id = await seed_change(
        email="digest-send@example.com",
        tg_id=891,
        notification_mode="daily_digest",
        digest_hour=0,
    )
    async with async_session_maker() as session, session.begin():
        digest = NotificationDigest(
            user_id=user_id,
            kind="daily",
            period_date=datetime.now(UTC).date(),
            scheduled_for=datetime.now(UTC),
            change_ids=[change_id],
            status="pending",
            next_attempt_at=datetime.now(UTC),
        )
        session.add(digest)
        await session.flush()
        digest_id = digest.id

    monkeypatch.setattr(worker_settings, "telegram_bot_token", "123456:fake-token")

    class FakeSession:
        async def close(self) -> None:
            return None

    class FailingBot:
        def __init__(self, token: str) -> None:
            self.session = FakeSession()

        async def send_message(self, **kwargs):
            raise RuntimeError("telegram unavailable")

    monkeypatch.setattr(tasks, "Bot", FailingBot)
    await tasks.send_digest.original_func(digest_id)

    async with async_session_maker() as session:
        failed = await session.get(NotificationDigest, digest_id)
        assert failed is not None
        assert failed.status == "pending"
        assert failed.attempts == 1
        assert "telegram unavailable" in (failed.last_error or "")
        assert failed.next_attempt_at is not None
        assert failed.next_attempt_at > datetime.now(UTC)
        change = await session.get(Change, change_id)
        assert change is not None
        assert change.notified_at is None

    sent: list[dict[str, Any]] = []

    class WorkingBot:
        def __init__(self, token: str) -> None:
            self.session = FakeSession()

        async def send_message(self, **kwargs):
            sent.append(kwargs)

    monkeypatch.setattr(tasks, "Bot", WorkingBot)
    await tasks.send_digest.original_func(digest_id)

    async with async_session_maker() as session:
        delivered = await session.get(NotificationDigest, digest_id)
        assert delivered is not None
        assert delivered.status == "sent"
        assert delivered.sent_at is not None
        assert delivered.next_attempt_at is None
        assert delivered.attempts == 1
        change = await session.get(Change, change_id)
        assert change is not None
        assert change.notified_at is not None
        assert change.notification_next_attempt_at is None
    assert len(sent) == 1
    assert sent[0]["chat_id"] == 891
    assert sent[0]["parse_mode"] == "HTML"
    assert "Daily digest" in sent[0]["text"]


@pytest.mark.asyncio
async def test_send_digest_unlinks_on_forbidden(monkeypatch):
    change_id, user_id = await seed_change(
        email="digest-forbidden@example.com",
        tg_id=892,
        notification_mode="daily_digest",
        digest_hour=0,
    )
    async with async_session_maker() as session, session.begin():
        digest = NotificationDigest(
            user_id=user_id,
            kind="daily",
            period_date=datetime.now(UTC).date(),
            scheduled_for=datetime.now(UTC),
            change_ids=[change_id],
            status="pending",
            next_attempt_at=datetime.now(UTC),
        )
        session.add(digest)
        await session.flush()
        digest_id = digest.id

    monkeypatch.setattr(worker_settings, "telegram_bot_token", "123456:fake-token")

    class FakeSession:
        async def close(self) -> None:
            return None

    class ForbiddenBot:
        def __init__(self, token: str) -> None:
            self.session = FakeSession()

        async def send_message(self, **kwargs):
            raise tasks.TelegramForbiddenError(
                None,  # ty: ignore[invalid-argument-type]
                "Forbidden: bot was blocked by the user",
            )

    monkeypatch.setattr(tasks, "Bot", ForbiddenBot)
    await tasks.send_digest.original_func(digest_id)

    async with async_session_maker() as session:
        user = await session.get(User, user_id)
        assert user is not None
        assert user.tg_id is None
        failed = await session.get(NotificationDigest, digest_id)
        assert failed is not None
        assert failed.status == "failed"
        assert failed.next_attempt_at is None
        assert "forbidden" in (failed.last_error or "").lower()


def test_digest_messages_split_long_digests_without_cutting_html():
    base = datetime(2024, 1, 1, 9, 0, tzinfo=UTC)
    rows = []
    for page_id in range(1, 61):
        page = SimpleNamespace(
            id=page_id,
            title=f"Page {page_id} " + "x" * 80,
            display_name=None,
            url=f"https://example.com/{page_id}",
        )
        for index in range(6):
            change = SimpleNamespace(
                id=page_id * 10 + index,
                created_at=base + timedelta(minutes=index),
                summary="Summary " + "y" * 180,
                diff="diff",
            )
            rows.append((change, page))
    messages = tasks._digest_messages(
        kind="daily",
        period_date=base.date(),
        rows=rows,  # ty: ignore[invalid-argument-type]
        timezone="UTC",
    )
    assert len(messages) > 1
    assert all(len(message) <= tasks.MAX_DIGEST_MESSAGE for message in messages)
    assert all(message.count("<b>") == message.count("</b>") for message in messages)
    assert "and 1 more changes" in messages[0]


async def _add_change(page_id: int, *, suffix: str = "mute") -> int:
    async with async_session_maker() as session, session.begin():
        old = Snapshot(
            page_id=page_id,
            content="old",
            content_hash=f"old-{suffix}",
        )
        new = Snapshot(
            page_id=page_id,
            content="new",
            content_hash=f"new-{suffix}",
        )
        session.add_all([old, new])
        await session.flush()
        change = Change(
            page_id=page_id,
            old_snapshot_id=old.id,
            new_snapshot_id=new.id,
            diff="-old\n+new",
            summary="Summary",
        )
        session.add(change)
        await session.flush()
        return change.id


@pytest.mark.asyncio
async def test_page_notify_toggle_suppresses_pending_changes(client):
    headers = await register_and_login(client, "page-mute@example.com")
    created = await client.post(
        "/pages",
        headers=headers,
        json={"url": "https://example.com/mute"},
    )
    assert created.status_code == 201, created.text
    page = created.json()
    assert page["notify_enabled"] is True
    page_id = page["id"]

    change_id = await _add_change(page_id)
    muted = await client.patch(
        f"/pages/{page_id}", headers=headers, json={"notify_enabled": False}
    )
    assert muted.status_code == 200, muted.text
    assert muted.json()["notify_enabled"] is False

    async with async_session_maker() as session:
        change = await session.get(Change, change_id)
        assert change is not None
        assert change.notified_at is not None
        assert change.notification_next_attempt_at is None
        assert "disabled" in (change.notification_error or "").lower()

    muted_change_id = await _add_change(page_id, suffix="while-muted")
    unmuted = await client.patch(
        f"/pages/{page_id}", headers=headers, json={"notify_enabled": True}
    )
    assert unmuted.status_code == 200, unmuted.text
    assert unmuted.json()["notify_enabled"] is True

    async with async_session_maker() as session:
        muted_change = await session.get(Change, muted_change_id)
        assert muted_change is not None
        assert muted_change.notified_at is not None
        assert muted_change.notification_next_attempt_at is None

    fresh_change_id = await _add_change(page_id, suffix="after-unmute")
    async with async_session_maker() as session:
        fresh_change = await session.get(Change, fresh_change_id)
        assert fresh_change is not None
        assert fresh_change.notified_at is None


@pytest.mark.asyncio
async def test_page_create_can_start_muted(client):
    headers = await register_and_login(client, "page-create-muted@example.com")
    created = await client.post(
        "/pages",
        headers=headers,
        json={"url": "https://example.com/start-muted", "notify_enabled": False},
    )
    assert created.status_code == 201, created.text
    assert created.json()["notify_enabled"] is False


@pytest.mark.asyncio
async def test_internal_bot_settings_and_page_mute_endpoints(client):
    headers = await register_and_login(client, "bot-mute@example.com")
    me = await client.get("/users/me", headers=headers)
    user_id = me.json()["id"]
    async with async_session_maker() as session, session.begin():
        user = await session.get(User, user_id)
        assert user is not None
        user.tg_id = 424242
    page = (
        await client.post(
            "/pages",
            headers=headers,
            json={"url": "https://example.com/bot-mute"},
        )
    ).json()
    change_id = await _add_change(page["id"], suffix="bot")

    other_headers = await register_and_login(client, "bot-other@example.com")
    other_page = (
        await client.post(
            "/pages",
            headers=other_headers,
            json={"url": "https://example.com/other-page"},
        )
    ).json()

    internal = {"X-Internal-Token": api_settings.internal_token}
    await client.patch(
        "/users/me/notifications",
        headers=headers,
        json={"webhook_url": "https://example.com/internal-hook"},
    )
    settings_response = await client.get(
        "/internal/telegram/424242/settings", headers=internal
    )
    assert settings_response.status_code == 200, settings_response.text
    assert settings_response.json()["mode"] == "instant"
    assert settings_response.json()["webhook_url"] == (
        "https://example.com/internal-hook"
    )
    assert settings_response.json()["webhook_secret"] is None

    wrong_owner = await client.patch(
        f"/internal/telegram/424242/pages/{other_page['id']}/notifications",
        headers=internal,
        json={"notify_enabled": False},
    )
    assert wrong_owner.status_code == 404

    muted = await client.patch(
        f"/internal/telegram/424242/pages/{page['id']}/notifications",
        headers=internal,
        json={"notify_enabled": False},
    )
    assert muted.status_code == 200, muted.text
    assert muted.json()["notify_enabled"] is False
    async with async_session_maker() as session:
        change = await session.get(Change, change_id)
        assert change is not None
        assert change.notified_at is not None

    unmuted = await client.patch(
        f"/internal/telegram/424242/pages/{page['id']}/notifications",
        headers=internal,
        json={"notify_enabled": True},
    )
    assert unmuted.status_code == 200, unmuted.text
    assert unmuted.json()["notify_enabled"] is True


@pytest.mark.asyncio
async def test_scheduler_skips_muted_pages_for_instant_and_digest(monkeypatch):
    change_id, user_id = await seed_change(
        email="muted-schedule@example.com",
        tg_id=893,
        notification_mode="instant",
        next_attempt_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    async with async_session_maker() as session, session.begin():
        page = await session.scalar(select(TrackedPage))
        assert page is not None
        page.notify_enabled = False
        page_id = page.id
    queued: list[int] = []

    class FakeNotificationTask:
        async def kiq(self, **kwargs) -> None:
            queued.append(kwargs["change_id"])

    monkeypatch.setattr(scheduler_module, "send_notification", FakeNotificationTask())
    assert await scheduler_module.dispatch_pending_notifications() == 0
    assert queued == []

    async with async_session_maker() as session, session.begin():
        user = await session.get(User, user_id)
        assert user is not None
        user.notification_mode = "daily_digest"
        user.digest_hour = 0
    await scheduler_module._create_due_digest(user_id, datetime.now(UTC))
    async with async_session_maker() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(NotificationDigest)
            .where(NotificationDigest.user_id == user_id)
        )
        assert count == 1
        digest = await session.scalar(
            select(NotificationDigest).where(NotificationDigest.user_id == user_id)
        )
        assert digest is not None
        assert digest.status == "empty"
        assert digest.change_ids == []

    async with async_session_maker() as session:
        change = await session.get(Change, change_id)
        assert change is not None
        assert change.notified_at is None
        page_check = await session.get(TrackedPage, page_id)
        assert page_check is not None


@pytest.mark.asyncio
async def test_send_digest_ignores_changes_muted_after_creation(monkeypatch):
    change_id, user_id = await seed_change(
        email="digest-muted@example.com",
        tg_id=894,
        notification_mode="daily_digest",
        digest_hour=0,
    )
    async with async_session_maker() as session, session.begin():
        page = await session.scalar(select(TrackedPage))
        assert page is not None
        page.notify_enabled = False
        digest = NotificationDigest(
            user_id=user_id,
            kind="daily",
            period_date=datetime.now(UTC).date(),
            scheduled_for=datetime.now(UTC),
            change_ids=[change_id],
            status="pending",
            next_attempt_at=datetime.now(UTC),
        )
        session.add(digest)
        await session.flush()
        digest_id = digest.id

    monkeypatch.setattr(worker_settings, "telegram_bot_token", "123456:fake-token")

    class WorkingBot:
        def __init__(self, token: str) -> None:
            self.session = self

        async def close(self) -> None:
            return None

        async def send_message(self, **kwargs):
            raise AssertionError("muted digest should not send")

    monkeypatch.setattr(tasks, "Bot", WorkingBot)
    await tasks.send_digest.original_func(digest_id)

    async with async_session_maker() as session:
        digest = await session.get(NotificationDigest, digest_id)
        assert digest is not None
        assert digest.status == "empty"
        assert digest.change_ids == [change_id]


@pytest.mark.asyncio
async def test_notification_settings_email_and_webhook_channels(client):
    headers = await register_and_login(client, "channels@example.com")
    me = await client.get("/users/me", headers=headers)
    user_id = me.json()["id"]
    async with async_session_maker() as session, session.begin():
        user = await session.get(User, user_id)
        assert user is not None
        user.email_verified_at = None
        user.email_notifications_enabled = False

    unverified = await client.patch(
        "/users/me/notifications",
        headers=headers,
        json={"email_notifications_enabled": True},
    )
    assert unverified.status_code == 409

    invalid_webhook = await client.patch(
        "/users/me/notifications",
        headers=headers,
        json={"webhook_url": "ftp://example.com/hook"},
    )
    assert invalid_webhook.status_code == 422
    private_credentials = await client.patch(
        "/users/me/notifications",
        headers=headers,
        json={"webhook_url": "https://user:pass@example.com/hook"},
    )
    assert private_credentials.status_code == 422

    async with async_session_maker() as session, session.begin():
        user = await session.get(User, user_id)
        assert user is not None
        user.email_verified_at = datetime.now(UTC)

    enabled = await client.patch(
        "/users/me/notifications",
        headers=headers,
        json={
            "email_notifications_enabled": True,
            "webhook_url": "https://example.com/hooks/diffmind",
        },
    )
    assert enabled.status_code == 200, enabled.text
    body = enabled.json()
    assert body["email_notifications_enabled"] is True
    assert body["webhook_url"] == "https://example.com/hooks/diffmind"
    assert body["webhook_secret"]
    secret = body["webhook_secret"]

    async with async_session_maker() as session:
        stored_user = await session.get(User, user_id)
        assert stored_user is not None
        assert stored_user.webhook_secret
        assert stored_user.webhook_secret != secret
        assert decrypt_secret(stored_user.webhook_secret) == secret

    fetched = await client.get("/users/me/notifications", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["webhook_secret"] is None
    assert fetched.json()["webhook_url"] == "https://example.com/hooks/diffmind"

    kept = await client.patch(
        "/users/me/notifications",
        headers=headers,
        json={"webhook_url": "https://example.com/hooks/other"},
    )
    assert kept.status_code == 200
    assert kept.json()["webhook_secret"] is None

    cleared = await client.patch(
        "/users/me/notifications",
        headers=headers,
        json={"webhook_url": None, "email_notifications_enabled": False},
    )
    assert cleared.status_code == 200
    assert cleared.json()["webhook_url"] is None
    assert cleared.json()["webhook_secret"] is None
    assert cleared.json()["email_notifications_enabled"] is False
    async with async_session_maker() as session:
        cleared_user = await session.get(User, user_id)
        assert cleared_user is not None
        assert cleared_user.webhook_secret is None


@pytest.mark.asyncio
async def test_alert_condition_api_validation_and_worker_filtering(client, monkeypatch):
    headers = await register_and_login(client, "alerts@example.com")
    created = await client.post(
        "/pages",
        headers=headers,
        json={
            "url": "https://example.com/alert",
            "alert_condition": {"mode": "contains", "value": "price"},
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["alert_condition"] == {
        "mode": "contains",
        "value": "price",
    }
    page_id = created.json()["id"]

    invalid = await client.patch(
        f"/pages/{page_id}",
        headers=headers,
        json={"alert_condition": {"mode": "regex", "value": "("}},
    )
    assert invalid.status_code == 422
    updated = await client.patch(
        f"/pages/{page_id}",
        headers=headers,
        json={"alert_condition": {"mode": "regex", "value": "price:\\s+\\d+"}},
    )
    assert updated.status_code == 200, updated.text
    cleared = await client.patch(
        f"/pages/{page_id}", headers=headers, json={"alert_condition": None}
    )
    assert cleared.status_code == 200
    assert cleared.json()["alert_condition"] is None

    change_id, _ = await seed_change(
        email="alert-filter@example.com",
        tg_id=777,
        alert_condition={"mode": "contains", "value": "urgent"},
        diff="-old\n+new",
        summary="Nothing important here",
    )
    monkeypatch.setattr(worker_settings, "telegram_bot_token", "123456:fake-token")

    class FailingBot:
        def __init__(self, token: str) -> None:
            self.session = self

        async def close(self) -> None:
            return None

        async def send_message(self, **kwargs):
            raise AssertionError("notification should be filtered")

    monkeypatch.setattr(tasks, "Bot", FailingBot)
    await tasks.send_notification.original_func(change_id)
    async with async_session_maker() as session:
        change = await session.get(Change, change_id)
        assert change is not None
        assert change.notified_at is not None
        assert change.notification_error is None

    matching_id, _ = await seed_change(
        email="alert-match@example.com",
        tg_id=778,
        alert_condition={"mode": "regex", "value": "price:\\s+\\d+"},
        diff="+price: 123",
        summary=None,
    )
    sent: list[dict[str, Any]] = []

    class WorkingBot:
        def __init__(self, token: str) -> None:
            self.session = self

        async def close(self) -> None:
            return None

        async def send_message(self, **kwargs):
            sent.append(kwargs)

    monkeypatch.setattr(tasks, "Bot", WorkingBot)
    await tasks.send_notification.original_func(matching_id)
    assert len(sent) == 1
    async with async_session_maker() as session:
        matched = await session.get(Change, matching_id)
        assert matched is not None
        assert matched.notified_at is not None


@pytest.mark.asyncio
async def test_email_notification_channel(fake_smtp):
    change_id, _ = await seed_change(
        email="email-channel@example.com",
        tg_id=None,
        email_notifications_enabled=True,
        email_verified=True,
        diff="+Price: 42",
        summary="Price increased",
    )
    await tasks.send_notification.original_func(change_id)
    assert len(fake_smtp["messages"]) == 1
    raw = fake_smtp["messages"][0].decode(errors="replace")
    assert "email-channel@example.com" in raw
    assert "Page changed" in raw
    async with async_session_maker() as session:
        change = await session.get(Change, change_id)
        assert change is not None
        assert change.notified_at is not None
        assert change.notification_error is None


@pytest.mark.asyncio
async def test_webhook_notification_channel_signing_and_ssrf(monkeypatch):
    received: list[bytes] = []

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        request = await reader.readuntil(b"\r\n\r\n")
        headers = request.decode(errors="replace")
        content_length = 0
        for line in headers.split("\r\n"):
            if line.lower().startswith("content-length:"):
                content_length = int(line.split(":", 1)[1].strip())
        body = await reader.readexactly(content_length)
        received.append(body)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    url = f"http://127.0.0.1:{port}/hook"
    try:
        change_id, _ = await seed_change(
            email="webhook@example.com",
            tg_id=None,
            webhook_url=url,
            webhook_secret="hook-secret",
        )
        # Default blocks private targets.
        await tasks.send_notification.original_func(change_id)
        async with async_session_maker() as session:
            blocked = await session.get(Change, change_id)
            assert blocked is not None
            assert blocked.notified_at is None
            assert "non-public" in (blocked.notification_error or "")
        assert received == []

        monkeypatch.setattr(worker_settings, "webhook_allow_private_networks", True)
        await tasks.send_notification.original_func(change_id)
        assert len(received) == 1
        payload = json.loads(received[0])
        assert payload["event"] == "change.detected"
        assert payload["page_id"] > 0
        assert "Price" in payload["diff"] or "Summary" in payload["summary"]
        async with async_session_maker() as session:
            delivered = await session.get(Change, change_id)
            assert delivered is not None
            assert delivered.notified_at is not None
    finally:
        server.close()
        await server.wait_closed()


def test_webhook_signature_is_hmac_sha256():
    from diffmind_worker.webhook import sign_webhook

    body = b'{"event":"change.detected"}'
    assert sign_webhook(body, "") == ""
    signature = sign_webhook(body, "secret")
    assert signature.startswith("sha256=")
    assert len(signature) == len("sha256=") + 64


@pytest.mark.asyncio
async def test_partial_channel_failure_is_retried(monkeypatch):
    sent: list[dict[str, Any]] = []

    class WorkingBot:
        def __init__(self, token: str) -> None:
            self.session = self

        async def close(self) -> None:
            return None

        async def send_message(self, **kwargs):
            sent.append(kwargs)

    monkeypatch.setattr(tasks, "Bot", WorkingBot)
    monkeypatch.setattr(worker_settings, "telegram_bot_token", "123456:fake-token")
    change_id, _ = await seed_change(
        email="partial@example.com",
        tg_id=123456,
        webhook_url="http://127.0.0.1:9/hook",
        webhook_secret="hook-secret",
    )
    await tasks.send_notification.original_func(change_id)
    assert len(sent) == 1
    async with async_session_maker() as session:
        change = await session.get(Change, change_id)
        assert change is not None
        assert change.notified_at is None
        assert change.notification_attempts == 1
        assert "Webhook" in (change.notification_error or "")
        assert change.notification_next_attempt_at is not None


def test_change_email_subject_strips_header_breaks():
    message = tasks._change_email(
        recipient="user@example.com",
        title="Title\r\nBcc: evil@example.com",
        page_url="https://example.com/pages/1",
        page_id=1,
        summary=None,
        diff="+new",
    )
    assert "\r" not in message["Subject"]
    assert "\n" not in message["Subject"]
    assert "Bcc: evil@example.com" in message["Subject"]
