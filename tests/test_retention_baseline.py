import secrets
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from diffmind_api.main import app
from diffmind_api.settings import settings as api_settings
from diffmind_core.db import Change, Snapshot, TrackedPage, User
from diffmind_worker import retention, tasks
from diffmind_worker.db import async_session_maker
from diffmind_worker.metrics import start_metrics_server
from diffmind_worker.settings import settings as worker_settings
from sqlalchemy import func, select


async def create_page() -> tuple[int, int]:
    async with async_session_maker() as session, session.begin():
        user = User(
            email=f"retention-{secrets.token_hex(4)}@example.com",
            password_hash="unused",
        )
        session.add(user)
        await session.flush()
        page = TrackedPage(
            user_id=user.id,
            url="https://example.com/article",
            interval_seconds=3600,
            next_check_at=datetime.now(UTC),
        )
        session.add(page)
        await session.flush()
        return page.id, user.id


async def add_snapshot(page_id: int, fetched_at: datetime, content: str) -> int:
    async with async_session_maker() as session, session.begin():
        snapshot = Snapshot(
            page_id=page_id,
            content=content,
            content_hash=secrets.token_hex(32),
            fetched_at=fetched_at,
        )
        session.add(snapshot)
        await session.flush()
        return snapshot.id


async def add_change(
    page_id: int, old_id: int, new_id: int, created_at: datetime
) -> int:
    async with async_session_maker() as session, session.begin():
        change = Change(
            page_id=page_id,
            old_snapshot_id=old_id,
            new_snapshot_id=new_id,
            diff="--- old\n+++ new\n",
            created_at=created_at,
            notification_next_attempt_at=created_at,
        )
        session.add(change)
        await session.flush()
        return change.id


async def ids(model) -> set[int]:
    async with async_session_maker() as session:
        result = await session.execute(select(model.id))
        return set(result.scalars().all())


async def count_changes(page_id: int) -> int:
    async with async_session_maker() as session:
        result = await session.execute(
            select(func.count()).select_from(Change).where(Change.page_id == page_id)
        )
        return int(result.scalar_one())


@pytest.mark.asyncio
async def test_retention_prunes_old_changes_and_orphan_snapshots(monkeypatch):
    now = datetime.now(UTC)
    page_id, _ = await create_page()
    s0 = await add_snapshot(page_id, now - timedelta(days=40), "v0")
    s1 = await add_snapshot(page_id, now - timedelta(days=30), "v1")
    s2 = await add_snapshot(page_id, now - timedelta(days=20), "v2")
    s3 = await add_snapshot(page_id, now - timedelta(days=10), "v3")
    # Newest snapshot is the baseline and must be kept even without changes.
    s4 = await add_snapshot(page_id, now, "v4")
    old_change = await add_change(page_id, s0, s1, now - timedelta(days=400))
    kept_change_1 = await add_change(page_id, s1, s2, now - timedelta(days=100))
    kept_change_2 = await add_change(page_id, s2, s3, now - timedelta(days=10))

    monkeypatch.setattr(worker_settings, "retention_enabled", True)
    monkeypatch.setattr(worker_settings, "retention_days", 180)
    monkeypatch.setattr(worker_settings, "retention_max_changes_per_page", 500)

    deleted_changes, deleted_snapshots = await retention.run_retention(now)

    assert deleted_changes == 1
    assert deleted_snapshots == 1
    assert await ids(Change) == {kept_change_1, kept_change_2}
    assert old_change not in await ids(Change)
    # s0 was only referenced by the deleted change, while the latest snapshot
    # s4 is preserved as the baseline.
    assert await ids(Snapshot) == {s1, s2, s3, s4}


@pytest.mark.asyncio
async def test_retention_caps_changes_per_page(monkeypatch):
    now = datetime.now(UTC)
    page_id, _ = await create_page()
    s0 = await add_snapshot(page_id, now - timedelta(days=4), "v0")
    s1 = await add_snapshot(page_id, now - timedelta(days=3), "v1")
    s2 = await add_snapshot(page_id, now - timedelta(days=2), "v2")
    s3 = await add_snapshot(page_id, now - timedelta(days=1), "v3")
    await add_change(page_id, s0, s1, now - timedelta(days=3))
    await add_change(page_id, s1, s2, now - timedelta(days=2))
    newest = await add_change(page_id, s2, s3, now - timedelta(days=1))

    monkeypatch.setattr(worker_settings, "retention_enabled", True)
    monkeypatch.setattr(worker_settings, "retention_days", 10000)
    monkeypatch.setattr(worker_settings, "retention_max_changes_per_page", 1)

    deleted_changes, _ = await retention.run_retention(now)

    assert deleted_changes == 2
    assert await count_changes(page_id) == 1
    assert await ids(Change) == {newest}
    assert await ids(Snapshot) == {s2, s3}


@pytest.mark.asyncio
async def test_retention_can_be_disabled(monkeypatch):
    now = datetime.now(UTC)
    page_id, _ = await create_page()
    s0 = await add_snapshot(page_id, now - timedelta(days=400), "v0")
    s1 = await add_snapshot(page_id, now, "v1")
    await add_change(page_id, s0, s1, now - timedelta(days=400))

    monkeypatch.setattr(worker_settings, "retention_enabled", False)
    assert await retention.run_retention(now) == (0, 0)
    assert await count_changes(page_id) == 1


@pytest.mark.asyncio
async def test_baseline_reset_skips_change_after_settings_update(fake_services):
    page_id, _ = await create_page()

    async def run_check() -> None:
        await tasks.check_page.original_func(page_id)

    await run_check()
    assert await count_changes(page_id) == 0

    # Simulate the API flagging the page after selector/ignore change.
    async with async_session_maker() as session, session.begin():
        page = await session.get(TrackedPage, page_id)
        assert page is not None
        page.baseline_reset_pending = True

    fake_services["content"] = "Completely different content"
    await run_check()
    assert await count_changes(page_id) == 0
    async with async_session_maker() as session:
        page = await session.get(TrackedPage, page_id)
        assert page is not None
        assert page.baseline_reset_pending is False
        count = await session.scalar(
            select(func.count())
            .select_from(Snapshot)
            .where(Snapshot.page_id == page_id)
        )
        assert count == 2

    # Once the new baseline is stored, subsequent changes are diffed normally.
    fake_services["content"] = "Completely different content v2"
    await run_check()
    assert await count_changes(page_id) == 1


@pytest.mark.asyncio
async def test_api_marks_baseline_reset_only_when_comparison_changes(monkeypatch):
    monkeypatch.setattr(api_settings, "email_verification_enabled", False)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", trust_env=False
    ) as client:
        email = f"baseline-{secrets.token_hex(4)}@example.com"
        created = await client.post(
            "/auth/register", json={"email": email, "password": "password123"}
        )
        assert created.status_code == 201, created.text
        login = await client.post(
            "/auth/login", json={"email": email, "password": "password123"}
        )
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        page = await client.post(
            "/pages",
            headers=headers,
            json={"url": "https://example.com/a", "selector": "#a"},
        )
        assert page.status_code == 201, page.text
        page_id = page.json()["id"]
        assert page.json()["baseline_reset_pending"] is False

        same = await client.patch(
            f"/pages/{page_id}", headers=headers, json={"selector": " #a "}
        )
        assert same.status_code == 200
        assert same.json()["baseline_reset_pending"] is False

        changed = await client.patch(
            f"/pages/{page_id}", headers=headers, json={"selector": "#b"}
        )
        assert changed.status_code == 200
        assert changed.json()["baseline_reset_pending"] is True

        patterns = await client.patch(
            f"/pages/{page_id}",
            headers=headers,
            json={"ignore_patterns": ["^Updated:"]},
        )
        assert patterns.status_code == 200
        assert patterns.json()["baseline_reset_pending"] is True


@pytest.mark.asyncio
async def test_worker_metrics_require_bearer_token():
    server = start_metrics_server(0, "secret-token")
    port = server.server_address[1]
    try:
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", trust_env=False
        ) as client:
            unauthorized = await client.get("/metrics")
            assert unauthorized.status_code == 401
            authorized = await client.get(
                "/metrics", headers={"Authorization": "Bearer secret-token"}
            )
            assert authorized.status_code == 200
            assert "diffmind_due_pages" in authorized.text
            missing = await client.get(
                "/nope", headers={"Authorization": "Bearer secret-token"}
            )
            assert missing.status_code == 404
    finally:
        server.shutdown()
        server.server_close()
