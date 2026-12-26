import hashlib
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from diffmind_api.main import app
from diffmind_api.settings import settings as api_settings
from diffmind_core.db import Change, ChangeEmbedding, Snapshot
from diffmind_worker import scheduler as scheduler_module
from diffmind_worker import tasks
from diffmind_worker.db import async_session_maker
from sqlalchemy import select


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as http_client:
        yield http_client


async def register(client: httpx.AsyncClient, email: str) -> dict[str, str]:
    response = await client.post(
        "/auth/register", json={"email": email, "password": "password123"}
    )
    assert response.status_code == 201, response.text
    login = await client.post(
        "/auth/login", json={"email": email, "password": "password123"}
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


async def create_page(
    client: httpx.AsyncClient, headers: dict[str, str], url: str
) -> int:
    response = await client.post("/pages", headers=headers, json={"url": url})
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def insert_change(
    page_id: int,
    diff: str,
    created_at: datetime | None = None,
) -> int:
    async with async_session_maker() as session, session.begin():
        snapshot = Snapshot(
            page_id=page_id,
            content=diff,
            content_hash=hashlib.sha256(diff.encode()).hexdigest(),
            fetched_at=created_at or datetime.now(UTC),
        )
        session.add(snapshot)
        await session.flush()
        change = Change(
            page_id=page_id,
            old_snapshot_id=snapshot.id,
            new_snapshot_id=snapshot.id,
            diff=diff,
            created_at=created_at or datetime.now(UTC),
        )
        session.add(change)
        await session.flush()
        return change.id


async def get_change(change_id: int) -> Change:
    async with async_session_maker() as session:
        result = await session.execute(select(Change).where(Change.id == change_id))
        return result.scalar_one()


@pytest.mark.asyncio
async def test_embed_change_success_retry_and_reset(fake_services):
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )
    async with client:
        headers = await register(client, "embedding@example.com")
        page_id = await create_page(client, headers, "https://example.com/embedding")
    change_id = await insert_change(page_id, "Price: 42")

    await tasks.embed_change.original_func(change_id)
    async with async_session_maker() as session:
        embedding = await session.get(ChangeEmbedding, change_id)
    assert embedding is not None
    assert embedding.model == "fake-embedding"
    assert list(embedding.embedding)[:3] == [1.0, 0.0, 0.0]
    change = await get_change(change_id)
    assert change.embedding_attempts == 0
    assert change.embedding_error is None
    calls_after_success = len(fake_services["embedding_calls"])

    # Identical content is not embedded twice.
    await tasks.embed_change.original_func(change_id)
    assert len(fake_services["embedding_calls"]) == calls_after_success

    fake_services["embedding_fail"] = True
    failing_id = await insert_change(page_id, "Title: new heading")
    await tasks.embed_change.original_func(failing_id)
    failing = await get_change(failing_id)
    assert failing.embedding_attempts == 1
    assert failing.embedding_error is not None
    assert failing.embedding_next_attempt_at is not None
    async with async_session_maker() as session:
        assert await session.get(ChangeEmbedding, failing_id) is None

    await tasks.embed_change.original_func(failing_id)
    await tasks.embed_change.original_func(failing_id)
    failing = await get_change(failing_id)
    assert failing.embedding_attempts == 3
    assert failing.embedding_next_attempt_at is None
    async with async_session_maker() as session:
        assert await session.get(ChangeEmbedding, failing_id) is None

    # A later manual retry still succeeds and clears the error state.
    fake_services["embedding_fail"] = False
    async with async_session_maker() as session, session.begin():
        retried = await session.get(Change, failing_id)
        assert retried is not None
        retried.embedding_attempts = 0
        retried.embedding_next_attempt_at = datetime.now(UTC) - timedelta(minutes=1)
    await tasks.embed_change.original_func(failing_id)
    async with async_session_maker() as session:
        assert await session.get(ChangeEmbedding, failing_id) is not None
    failing = await get_change(failing_id)
    assert failing.embedding_attempts == 0
    assert failing.embedding_error is None
    assert failing.embedding_next_attempt_at is None


@pytest.mark.asyncio
async def test_summary_refresh_reembeds_change(fake_services, monkeypatch):
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )
    async with client:
        headers = await register(client, "summary-embedding@example.com")
        page_id = await create_page(
            client, headers, "https://example.com/summary-embedding"
        )
        change_id = await insert_change(page_id, "Price: 42")
        await tasks.embed_change.original_func(change_id)
        async with async_session_maker() as session:
            old_embedding = await session.get(ChangeEmbedding, change_id)
            assert old_embedding is not None
            old_hash = old_embedding.content_hash

        summarized = await client.post(
            f"/changes/{change_id}/summarize", headers=headers
        )
        assert summarized.status_code == 200, summarized.text
        change = await get_change(change_id)
        assert change.summary == "Fake summary."
        assert change.embedding_next_attempt_at is not None

        class FakeEmbeddingTask:
            def __init__(self) -> None:
                self.ids: list[int] = []

            async def kiq(self, *, change_id: int) -> None:
                self.ids.append(change_id)

        fake_task = FakeEmbeddingTask()
        monkeypatch.setattr(scheduler_module, "embed_change", fake_task)
        assert await scheduler_module.dispatch_pending_embeddings() == 1
        assert fake_task.ids == [change_id]

        calls_before = len(fake_services["embedding_calls"])
        await tasks.embed_change.original_func(change_id)
        assert len(fake_services["embedding_calls"]) == calls_before + 1
        async with async_session_maker() as session:
            new_embedding = await session.get(ChangeEmbedding, change_id)
            assert new_embedding is not None
            assert new_embedding.content_hash != old_hash
        refreshed = await get_change(change_id)
        assert refreshed.embedding_next_attempt_at is None


@pytest.mark.asyncio
async def test_scheduler_claims_pending_embeddings(fake_services, monkeypatch):
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )
    async with client:
        headers = await register(client, "scheduler-embedding@example.com")
        page_id = await create_page(client, headers, "https://example.com/scheduler")
    await insert_change(page_id, "Price: 1")
    await insert_change(page_id, "Price: 2")

    class FakeEmbeddingTask:
        def __init__(self) -> None:
            self.ids: list[int] = []

        async def kiq(self, *, change_id: int) -> None:
            self.ids.append(change_id)

    fake_task = FakeEmbeddingTask()
    monkeypatch.setattr(scheduler_module, "embed_change", fake_task)
    assert await scheduler_module.dispatch_pending_embeddings() == 2
    assert len(fake_task.ids) == 2
    assert await scheduler_module.dispatch_pending_embeddings() == 0


@pytest.mark.asyncio
async def test_semantic_retrieval_and_fallbacks(fake_services, monkeypatch):
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )
    headers = await register(client, "semantic@example.com")
    page_id = await create_page(client, headers, "https://example.com/semantic")
    now = datetime.now(UTC)
    await insert_change(page_id, "Price: 42 dollars", now - timedelta(minutes=30))
    for index in range(15):
        await insert_change(
            page_id,
            f"Title: unrelated heading {index}",
            now - timedelta(minutes=20 - index),
        )

    for change in await _all_changes(page_id):
        await tasks.embed_change.original_func(change.id)

    features = await client.get("/features")
    assert features.json()["semantic_search_enabled"] is True

    first = await client.post(
        f"/pages/{page_id}/ask",
        headers=headers,
        json={"question": "What was the price?"},
    )
    assert first.status_code == 200, first.text
    prompt = fake_services["llm_calls"][-1]["messages"][1]["content"]
    assert "Price: 42 dollars" in prompt
    assert "unrelated heading 14" in prompt

    monkeypatch.setattr(api_settings, "embedding_model", None)
    assert (await client.get("/features")).json()["semantic_search_enabled"] is False
    fallback = await client.post(
        f"/pages/{page_id}/ask",
        headers=headers,
        json={"question": "What was the price?"},
    )
    assert fallback.status_code == 200
    fallback_prompt = fake_services["llm_calls"][-1]["messages"][1]["content"]
    assert "Price: 42 dollars" not in fallback_prompt
    assert "unrelated heading 14" in fallback_prompt

    monkeypatch.setattr(api_settings, "embedding_model", "fake-embedding")
    monkeypatch.setattr(api_settings, "embedding_base_url", "http://127.0.0.1:1/v1")
    failed = await client.post(
        f"/pages/{page_id}/ask",
        headers=headers,
        json={"question": "What was the price?"},
    )
    assert failed.status_code == 200
    failed_prompt = fake_services["llm_calls"][-1]["messages"][1]["content"]
    assert "Price: 42 dollars" not in failed_prompt


async def _all_changes(page_id: int) -> list[Change]:
    async with async_session_maker() as session:
        result = await session.execute(
            select(Change).where(Change.page_id == page_id).order_by(Change.id)
        )
        return list(result.scalars().all())
