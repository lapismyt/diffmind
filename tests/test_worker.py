import asyncio
import secrets
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from types import SimpleNamespace
from typing import Any

import pytest
from aiogram.exceptions import TelegramForbiddenError
from diffmind_core.db import Change, EmailMessage, Snapshot, TrackedPage, User
from diffmind_worker import scheduler as scheduler_module
from diffmind_worker import tasks
from diffmind_worker.db import async_session_maker
from diffmind_worker.settings import settings as worker_settings
from sqlalchemy import func, select, update


async def create_page(
    *,
    ignore_patterns: list[str] | None = None,
    wait_for_selector: str | None = None,
    wait_after_load_ms: int = 0,
    scroll_page: bool = False,
) -> tuple[int, int]:
    async with async_session_maker() as session, session.begin():
        user = User(
            email=f"worker-{secrets.token_hex(4)}@example.com", password_hash="unused"
        )
        session.add(user)
        await session.flush()
        page = TrackedPage(
            user_id=user.id,
            url="https://example.com/product",
            selector="#content",
            ignore_patterns=ignore_patterns or [],
            wait_for_selector=wait_for_selector,
            wait_after_load_ms=wait_after_load_ms,
            scroll_page=scroll_page,
            interval_seconds=3600,
            next_check_at=datetime.now(UTC),
        )
        session.add(page)
        await session.flush()
        return page.id, user.id


async def count_rows(model, page_id: int) -> int:
    async with async_session_maker() as session:
        result = await session.execute(
            select(func.count()).select_from(model).where(model.page_id == page_id)
        )
        return int(result.scalar_one())


async def get_page(page_id: int) -> TrackedPage:
    async with async_session_maker() as session:
        result = await session.execute(
            select(TrackedPage).where(TrackedPage.id == page_id)
        )
        return result.scalar_one()


async def get_changes(page_id: int) -> list[Change]:
    async with async_session_maker() as session:
        result = await session.execute(
            select(Change).where(Change.page_id == page_id).order_by(Change.id)
        )
        return list(result.scalars().all())


async def run_check(page_id: int) -> None:
    await tasks.check_page.original_func(page_id)


@pytest.mark.asyncio
async def test_scheduler_claims_due_page_with_short_lease(monkeypatch):
    page_id, _ = await create_page()
    published: list[int] = []

    async def fake_kiq(*, page_id: int) -> None:
        published.append(page_id)

    monkeypatch.setattr(scheduler_module, "check_page", SimpleNamespace(kiq=fake_kiq))
    before = datetime.now(UTC)
    dispatched = await scheduler_module.dispatch_due_pages()
    assert dispatched == 1
    assert published == [page_id]
    page = await get_page(page_id)
    lease = page.next_check_at - before
    expected = worker_settings.page_lock_ttl_seconds
    assert timedelta(seconds=expected - 5) <= lease <= timedelta(seconds=expected + 5)
    assert lease < timedelta(seconds=page.interval_seconds)


@pytest.mark.asyncio
async def test_scheduler_publish_failure_keeps_due_page_retryable(monkeypatch):
    page_id, _ = await create_page()

    async def broken_kiq(*, page_id: int) -> None:
        raise RuntimeError("broker unavailable")

    monkeypatch.setattr(scheduler_module, "check_page", SimpleNamespace(kiq=broken_kiq))
    before = datetime.now(UTC)
    with pytest.raises(RuntimeError, match="broker unavailable"):
        await scheduler_module.dispatch_due_pages()
    page = await get_page(page_id)
    assert page.next_check_at - before <= timedelta(
        seconds=worker_settings.page_lock_ttl_seconds + 5
    )


@pytest.mark.asyncio
async def test_check_pipeline_ignore_patterns_summary_and_no_duplicate_changes(
    fake_services,
):
    page_id, _ = await create_page(ignore_patterns=["^Updated:"])

    await run_check(page_id)
    first_call = fake_services["calls"][-1]
    assert first_call["selector"] == "#content"
    assert first_call["ignore_patterns"] == ["^Updated:"]
    assert first_call["previous_content"] is None
    assert first_call["wait_for_selector"] is None
    assert first_call["wait_after_load_ms"] == 0
    assert first_call["scroll_page"] is False
    assert await count_rows(Snapshot, page_id) == 1
    assert await count_rows(Change, page_id) == 0

    # Same content on the next check must not create another snapshot or a change.
    await run_check(page_id)
    assert fake_services["calls"][-1]["previous_content"] == "Price: 100"
    assert await count_rows(Snapshot, page_id) == 1
    assert await count_rows(Change, page_id) == 0
    assert len(fake_services["llm_calls"]) == 0

    fake_services["content"] = "Price: 120\nUpdated: 10:05"
    await run_check(page_id)
    assert await count_rows(Snapshot, page_id) == 2
    assert await count_rows(Change, page_id) == 1
    changes = await get_changes(page_id)
    change = changes[0]
    assert "Price: 120" in change.diff
    assert "Updated:" not in change.diff
    assert change.summary == "Fake summary."
    assert change.notified_at is None
    assert change.notification_attempts == 0
    assert len(fake_services["llm_calls"]) == 1
    async with async_session_maker() as session:
        snapshot = (
            await session.execute(
                select(Snapshot)
                .where(Snapshot.page_id == page_id)
                .order_by(Snapshot.id.desc())
                .limit(1)
            )
        ).scalar_one()
        assert snapshot.content == "Price: 120"
        page = await session.get(TrackedPage, page_id)
        assert page is not None
        assert page.title == "Fake title"
        assert page.last_status == "ok"
        assert page.consecutive_failures == 0

    # Re-checking the already recorded change is idempotent.
    await run_check(page_id)
    assert await count_rows(Snapshot, page_id) == 2
    assert await count_rows(Change, page_id) == 1


@pytest.mark.asyncio
async def test_summary_failure_does_not_lose_change(fake_services):
    page_id, _ = await create_page()
    await run_check(page_id)
    fake_services["content"] = "Price: 150\nUpdated: 11:00"
    fake_services["llm_fail"] = True

    await run_check(page_id)

    assert await count_rows(Change, page_id) == 1
    changes = await get_changes(page_id)
    assert changes[0].summary is None
    assert changes[0].diff


@pytest.mark.asyncio
async def test_redis_lock_skips_concurrent_duplicate_check(fake_services):
    page_id, _ = await create_page()
    await run_check(page_id)
    fake_services["content"] = "Price: 130\nUpdated: 10:10"
    fake_services["delay"] = 0.3
    fake_services["calls"].clear()

    await asyncio.gather(run_check(page_id), run_check(page_id))

    assert len(fake_services["calls"]) == 1
    assert await count_rows(Snapshot, page_id) == 2
    assert await count_rows(Change, page_id) == 1


@pytest.mark.asyncio
async def test_stale_result_guard_prevents_duplicate_writes_without_lock(fake_services):
    page_id, _ = await create_page()
    await run_check(page_id)
    fake_services["content"] = "Price: 140\nUpdated: 10:20"
    fake_services["delay"] = 0.3

    # Call the undecorated pipeline twice to simulate workers that both passed the
    # Redis lock (for example while Redis was unavailable).
    await asyncio.gather(tasks._run_check(page_id), tasks._run_check(page_id))

    assert await count_rows(Snapshot, page_id) == 2
    assert await count_rows(Change, page_id) == 1
    assert len(fake_services["llm_calls"]) == 1


@pytest.mark.asyncio
async def test_scraper_failures_use_exponential_backoff_and_reset_on_success(
    fake_services,
):
    page_id, _ = await create_page()
    fake_services["fail_status"] = 503

    before = datetime.now(UTC)
    await run_check(page_id)
    first = await get_page(page_id)
    assert first.consecutive_failures == 1
    assert first.last_status == "error"
    assert "503" in (first.last_error or "")
    assert await count_rows(Snapshot, page_id) == 0
    first_delay = first.next_check_at - before
    assert timedelta(seconds=55) <= first_delay <= timedelta(seconds=70)

    await run_check(page_id)
    second = await get_page(page_id)
    assert second.consecutive_failures == 2
    second_delay = second.next_check_at - before
    assert timedelta(seconds=115) <= second_delay <= timedelta(seconds=140)

    fake_services["fail_status"] = None
    await run_check(page_id)
    recovered = await get_page(page_id)
    assert recovered.consecutive_failures == 0
    assert recovered.last_status == "ok"
    assert recovered.last_error is None
    assert await count_rows(Snapshot, page_id) == 1


@pytest.mark.asyncio
async def test_notification_retries_and_success(fake_services, monkeypatch):
    page_id, user_id = await create_page()
    await run_check(page_id)
    fake_services["content"] = "Price: 160\nUpdated: 10:30"
    await run_check(page_id)
    change = (await get_changes(page_id))[0]

    async with async_session_maker() as session, session.begin():
        user = await session.get(User, user_id)
        assert user is not None
        user.tg_id = 777

    monkeypatch.setattr(worker_settings, "telegram_bot_token", "123456:fake-token")

    class FakeSession:
        async def close(self) -> None:
            return None

    class FailingBot:
        def __init__(self, token: str) -> None:
            self.session = FakeSession()

        async def send_message(self, **kwargs):
            raise RuntimeError("telegram network unavailable")

    monkeypatch.setattr(tasks, "Bot", FailingBot)
    await tasks.send_notification.original_func(change.id)

    async with async_session_maker() as session:
        failed = await session.get(Change, change.id)
        assert failed is not None
        assert failed.notified_at is None
        assert failed.notification_attempts == 1
        assert "telegram network unavailable" in (failed.notification_error or "")
        assert failed.notification_next_attempt_at is not None
        delay = failed.notification_next_attempt_at - datetime.now(UTC)
        assert timedelta(seconds=50) <= delay <= timedelta(seconds=70)

    sent: list[dict[str, Any]] = []

    class WorkingBot:
        def __init__(self, token: str) -> None:
            self.session = FakeSession()

        async def send_message(self, **kwargs):
            sent.append(kwargs)

    monkeypatch.setattr(tasks, "Bot", WorkingBot)
    await tasks.send_notification.original_func(change.id)

    async with async_session_maker() as session:
        delivered = await session.get(Change, change.id)
        assert delivered is not None
        assert delivered.notified_at is not None
        assert delivered.notification_error is None
        assert delivered.notification_next_attempt_at is None
        assert delivered.notification_attempts == 1
    assert len(sent) == 1
    assert sent[0]["chat_id"] == 777
    assert "Price" in sent[0]["text"] or "Fake summary" in sent[0]["text"]


@pytest.mark.asyncio
async def test_telegram_forbidden_unlinks_user_and_stops_retries(
    fake_services, monkeypatch
):
    page_id, user_id = await create_page()
    await run_check(page_id)
    fake_services["content"] = "Price: 170\nUpdated: 10:40"
    await run_check(page_id)
    change = (await get_changes(page_id))[0]

    async with async_session_maker() as session, session.begin():
        user = await session.get(User, user_id)
        assert user is not None
        user.tg_id = 888
    monkeypatch.setattr(worker_settings, "telegram_bot_token", "123456:fake-token")

    class FakeSession:
        async def close(self) -> None:
            return None

    class ForbiddenBot:
        def __init__(self, token: str) -> None:
            self.session = FakeSession()

        async def send_message(self, **kwargs):
            raise TelegramForbiddenError(
                None,  # ty: ignore[invalid-argument-type]
                "Forbidden: bot was blocked by the user",
            )

    monkeypatch.setattr(tasks, "Bot", ForbiddenBot)
    await tasks.send_notification.original_func(change.id)

    async with async_session_maker() as session:
        user = await session.get(User, user_id)
        assert user is not None
        assert user.tg_id is None
        failed = await session.get(Change, change.id)
        assert failed is not None
        assert failed.notified_at is not None
        assert failed.notification_next_attempt_at is None
        assert "forbidden" in (failed.notification_error or "").lower()


@pytest.mark.asyncio
async def test_scheduler_claims_pending_notifications_for_outbox_retry(
    fake_services, monkeypatch
):
    page_id, _ = await create_page()
    await run_check(page_id)
    fake_services["content"] = "Price: 180\nUpdated: 10:50"
    await run_check(page_id)
    change = (await get_changes(page_id))[0]

    async with async_session_maker() as session, session.begin():
        await session.execute(
            update(Change)
            .where(Change.id == change.id)
            .values(
                notification_next_attempt_at=datetime.now(UTC) - timedelta(seconds=1)
            )
        )

    queued: list[int] = []

    class FakeNotificationTask:
        async def kiq(self, **kwargs) -> None:
            queued.append(kwargs["change_id"])

    monkeypatch.setattr(scheduler_module, "send_notification", FakeNotificationTask())

    assert await scheduler_module.dispatch_pending_notifications() == 1
    assert queued == [change.id]
    assert await scheduler_module.dispatch_pending_notifications() == 0

    async with async_session_maker() as session:
        claimed = await session.get(Change, change.id)
        assert claimed is not None
        assert claimed.notification_next_attempt_at is not None
        assert claimed.notification_next_attempt_at > datetime.now(UTC)


async def create_email(
    *,
    email: str = "verify@example.com",
    token: str = "verification-token-123456",
    timezone: str | None = None,
) -> tuple[int, int]:
    async with async_session_maker() as session, session.begin():
        user = User(email=email, password_hash="unused", timezone=timezone)
        session.add(user)
        await session.flush()
        payload: dict[str, str] = {
            "token": token,
            "expires_at": "2026-12-18T00:00:00+00:00",
        }
        if timezone:
            payload["timezone"] = timezone
        message = EmailMessage(
            user_id=user.id,
            kind="email_verification",
            recipient=email,
            payload=payload,
            attempts=0,
            next_attempt_at=datetime.now(UTC),
        )
        session.add(message)
        await session.flush()
        return message.id, user.id


@pytest.mark.asyncio
async def test_send_email_delivers_verification_link(fake_smtp):
    email_id, _ = await create_email()

    await tasks.send_email.original_func(email_id)

    assert len(fake_smtp["messages"]) == 1
    raw = fake_smtp["messages"][0]
    parsed = BytesParser(policy=policy.default).parsebytes(raw)
    assert parsed["To"] == "verify@example.com"
    assert parsed["Subject"] == "Verify your DiffMind email"
    body = raw.decode(errors="replace")
    assert "/verify-email?token=verification-token-123456" in body
    assert "18 December 2026, 00:00 UTC" in body
    assert "noreply@diffmind.test" in body

    async with async_session_maker() as session:
        message = await session.get(EmailMessage, email_id)
        assert message is not None
        assert message.sent_at is not None
        assert message.failed_at is None
        assert message.payload == {}
        assert message.last_error is None


@pytest.mark.asyncio
async def test_send_email_uses_recipient_timezone(fake_smtp):
    email_id, _ = await create_email(
        email="timezone@example.com", timezone="Europe/Moscow"
    )

    await tasks.send_email.original_func(email_id)

    assert len(fake_smtp["messages"]) == 1
    raw = fake_smtp["messages"][0].decode(errors="replace")
    assert "18 December 2026, 03:00 (Europe/Moscow)" in raw
    assert "+00:00" not in raw


def test_format_expires_at_falls_back_to_utc_for_unknown_timezone():
    formatted = tasks._format_expires_at(
        "2026-12-19T21:53:02.737614+00:00", "Not/AZone"
    )
    assert formatted == "19 December 2026, 21:53 UTC"


@pytest.mark.asyncio
async def test_send_email_retries_with_backoff(fake_smtp, monkeypatch):
    email_id, _ = await create_email(email="retry-email@example.com")
    monkeypatch.setattr(worker_settings, "smtp_port", 1)

    await tasks.send_email.original_func(email_id)

    async with async_session_maker() as session:
        message = await session.get(EmailMessage, email_id)
        assert message is not None
        assert message.sent_at is None
        assert message.failed_at is None
        assert message.attempts == 1
        assert message.payload["token"]
        assert message.last_error
        assert message.next_attempt_at is not None
        delay = message.next_attempt_at - datetime.now(UTC)
        assert timedelta(seconds=50) <= delay <= timedelta(seconds=70)
    assert fake_smtp["messages"] == []


@pytest.mark.asyncio
async def test_send_email_stops_after_max_attempts(fake_smtp, monkeypatch):
    email_id, _ = await create_email(email="terminal-email@example.com")
    monkeypatch.setattr(worker_settings, "smtp_port", 1)
    monkeypatch.setattr(worker_settings, "email_max_attempts", 1)

    await tasks.send_email.original_func(email_id)

    async with async_session_maker() as session:
        message = await session.get(EmailMessage, email_id)
        assert message is not None
        assert message.failed_at is not None
        assert message.attempts == 1
        assert message.payload == {}
        assert message.sent_at is None


@pytest.mark.asyncio
async def test_send_email_is_cancelled_after_account_verification(fake_smtp):
    email_id, user_id = await create_email(email="already@example.com")
    async with async_session_maker() as session, session.begin():
        user = await session.get(User, user_id)
        assert user is not None
        user.email_verified_at = datetime.now(UTC)

    await tasks.send_email.original_func(email_id)

    assert fake_smtp["messages"] == []
    async with async_session_maker() as session:
        message = await session.get(EmailMessage, email_id)
        assert message is not None
        assert message.cancelled_at is not None
        assert message.payload == {}


@pytest.mark.asyncio
async def test_scheduler_claims_pending_emails(fake_smtp, monkeypatch):
    email_id, _ = await create_email(email="scheduled@example.com")

    queued: list[int] = []

    class FakeEmailTask:
        async def kiq(self, **kwargs) -> None:
            queued.append(kwargs["email_id"])

    monkeypatch.setattr(scheduler_module, "send_email", FakeEmailTask())

    assert await scheduler_module.dispatch_pending_emails() == 1
    assert queued == [email_id]
    assert await scheduler_module.dispatch_pending_emails() == 0

    async with async_session_maker() as session:
        claimed = await session.get(EmailMessage, email_id)
        assert claimed is not None
        assert claimed.next_attempt_at > datetime.now(UTC)


@pytest.mark.asyncio
async def test_send_password_reset_email_for_verified_user(fake_smtp):
    email_id, user_id = await create_email(
        email="forgot@example.com", token="reset-token-abcdef123456"
    )
    async with async_session_maker() as session, session.begin():
        user = await session.get(User, user_id)
        assert user is not None
        user.email_verified_at = datetime.now(UTC)
        message = await session.get(EmailMessage, email_id)
        assert message is not None
        message.kind = "password_reset"

    await tasks.send_email.original_func(email_id)

    assert len(fake_smtp["messages"]) == 1
    raw = fake_smtp["messages"][0].decode(errors="replace")
    assert "/reset-password?token=reset-token-abcdef123456" in raw
    assert "Reset your DiffMind password" in raw
    async with async_session_maker() as session:
        message = await session.get(EmailMessage, email_id)
        assert message is not None
        assert message.sent_at is not None
        assert message.payload == {}


@pytest.mark.asyncio
async def test_check_pipeline_sends_render_options_to_scraper(fake_services):
    page_id, _ = await create_page(
        wait_for_selector=".ready",
        wait_after_load_ms=2500,
        scroll_page=True,
    )
    await run_check(page_id)
    call = fake_services["calls"][-1]
    assert call["wait_for_selector"] == ".ready"
    assert call["wait_after_load_ms"] == 2500
    assert call["scroll_page"] is True
