import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx
import pytest
from diffmind_api.main import app
from diffmind_api.settings import settings as api_settings
from diffmind_core.db import Change, Snapshot
from diffmind_worker.db import async_session_maker
from sqlalchemy import select


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setattr(api_settings, "email_verification_enabled", False)
    monkeypatch.setattr(api_settings, "password_reset_enabled", False)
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


async def create_page(
    client: httpx.AsyncClient, headers: dict[str, str], url: str
) -> int:
    response = await client.post("/pages", headers=headers, json={"url": url})
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


async def seed_changes(page_id: int, created_times: list[datetime]) -> list[Change]:
    async with async_session_maker() as session:
        for index, created_at in enumerate(created_times):
            old = Snapshot(
                page_id=page_id,
                content=f"old-{index}",
                content_hash=f"old-hash-{index}",
            )
            new = Snapshot(
                page_id=page_id,
                content=f"new-{index}",
                content_hash=f"new-hash-{index}",
            )
            session.add_all([old, new])
            await session.flush()
            session.add(
                Change(
                    page_id=page_id,
                    old_snapshot_id=old.id,
                    new_snapshot_id=new.id,
                    diff=f"-old {index}\n+new {index}",
                    created_at=created_at,
                )
            )
        await session.commit()
    async with async_session_maker() as session:
        result = await session.execute(
            select(Change)
            .where(Change.page_id == page_id)
            .order_by(Change.created_at.desc(), Change.id.desc())
        )
        return list(result.scalars().all())


@pytest.mark.asyncio
async def test_change_history_paginates_without_duplicates_or_gaps(client):
    headers = await register_and_login(client, "changes-page@example.com")
    page_id = await create_page(client, headers, "https://example.com/changes")
    base = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    seeded = await seed_changes(
        page_id, [base + timedelta(minutes=index) for index in range(7)]
    )
    expected_ids = [change.id for change in seeded]

    full = await client.get(f"/pages/{page_id}/changes", headers=headers)
    assert full.status_code == 200, full.text
    body = full.json()
    assert set(body) == {"items", "next_cursor"}
    assert body["next_cursor"] is None
    assert [item["id"] for item in body["items"]] == expected_ids
    assert body["items"][0]["diff_length"] == len("-old 6\n+new 6")

    collected: list[int] = []
    page_sizes: list[int] = []
    cursor: str | None = None
    for _ in range(10):
        params: dict[str, Any] = {"limit": 3}
        if cursor:
            params["before"] = cursor
        response = await client.get(
            f"/pages/{page_id}/changes", headers=headers, params=params
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        page_sizes.append(len(payload["items"]))
        collected.extend(item["id"] for item in payload["items"])
        cursor = cast("str | None", payload["next_cursor"])
        if cursor is None:
            break
    else:
        pytest.fail("pagination did not terminate")

    assert page_sizes == [3, 3, 1]
    assert collected == expected_ids
    assert len(collected) == len(set(collected))


@pytest.mark.asyncio
async def test_change_history_uses_id_as_tie_breaker(client):
    headers = await register_and_login(client, "changes-ties@example.com")
    page_id = await create_page(client, headers, "https://example.com/ties")
    same_time = datetime(2026, 2, 1, 9, 30, tzinfo=UTC)
    seeded = await seed_changes(page_id, [same_time] * 5)
    expected_ids = [change.id for change in seeded]
    assert expected_ids == sorted(expected_ids, reverse=True)

    collected: list[int] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["before"] = cursor
        response = await client.get(
            f"/pages/{page_id}/changes", headers=headers, params=params
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        collected.extend(item["id"] for item in payload["items"])
        cursor = cast("str | None", payload["next_cursor"])
        if cursor is None:
            break

    assert collected == expected_ids
    assert len(collected) == 5


@pytest.mark.asyncio
async def test_change_history_default_limit_is_50(client):
    headers = await register_and_login(client, "changes-default@example.com")
    page_id = await create_page(client, headers, "https://example.com/default")
    base = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
    seeded = await seed_changes(
        page_id, [base + timedelta(seconds=index) for index in range(52)]
    )
    expected_ids = [change.id for change in seeded]

    first = await client.get(f"/pages/{page_id}/changes", headers=headers)
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert len(first_body["items"]) == 50
    assert first_body["next_cursor"]
    second = await client.get(
        f"/pages/{page_id}/changes",
        headers=headers,
        params={"before": first_body["next_cursor"]},
    )
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert len(second_body["items"]) == 2
    assert second_body["next_cursor"] is None
    assert [
        item["id"] for item in first_body["items"] + second_body["items"]
    ] == expected_ids


@pytest.mark.asyncio
async def test_change_history_empty_page(client):
    headers = await register_and_login(client, "changes-empty@example.com")
    page_id = await create_page(client, headers, "https://example.com/empty")
    response = await client.get(f"/pages/{page_id}/changes", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "next_cursor": None}


@pytest.mark.asyncio
async def test_change_history_rejects_bad_cursors_limits_and_foreign_pages(client):
    headers = await register_and_login(client, "changes-errors@example.com")
    other = await register_and_login(client, "changes-errors-other@example.com")
    page_id = await create_page(client, headers, "https://example.com/errors")
    other_page_id = await create_page(
        client, headers, "https://example.com/errors-other"
    )
    base = datetime(2026, 4, 1, 10, 0, tzinfo=UTC)
    await seed_changes(page_id, [base + timedelta(minutes=i) for i in range(4)])
    await seed_changes(other_page_id, [base + timedelta(minutes=i) for i in range(2)])

    for bad_cursor in ["not-a-cursor", "e30", "%%%"]:
        response = await client.get(
            f"/pages/{page_id}/changes",
            headers=headers,
            params={"before": bad_cursor},
        )
        assert response.status_code == 400, bad_cursor
        assert response.json()["detail"] == "Invalid change cursor"

    # Cursor without a timezone is rejected as malformed.
    naive = base64.urlsafe_b64encode(
        json.dumps(
            {
                "page_id": page_id,
                "created_at": "2026-04-01T10:00:00",
                "id": 1,
            }
        ).encode()
    ).decode()
    naive_response = await client.get(
        f"/pages/{page_id}/changes",
        headers=headers,
        params={"before": naive},
    )
    assert naive_response.status_code == 400

    other_cursor = (
        await client.get(
            f"/pages/{other_page_id}/changes",
            headers=headers,
            params={"limit": 1},
        )
    ).json()["next_cursor"]
    assert other_cursor
    mismatch = await client.get(
        f"/pages/{page_id}/changes",
        headers=headers,
        params={"before": other_cursor},
    )
    assert mismatch.status_code == 400
    assert mismatch.json()["detail"] == "Invalid change cursor"

    for bad_limit in (0, 101):
        response = await client.get(
            f"/pages/{page_id}/changes",
            headers=headers,
            params={"limit": bad_limit},
        )
        assert response.status_code == 422

    too_long = await client.get(
        f"/pages/{page_id}/changes",
        headers=headers,
        params={"before": "a" * 513},
    )
    assert too_long.status_code == 422

    assert (
        await client.get(f"/pages/{page_id}/changes", headers=other)
    ).status_code == 404
    assert (
        await client.get("/pages/999999/changes", headers=headers)
    ).status_code == 404


@pytest.mark.asyncio
async def test_global_change_feed_paginates_and_is_scoped_to_user(client):
    headers = await register_and_login(client, "global-feed@example.com")
    other = await register_and_login(client, "global-feed-other@example.com")
    first_page = await create_page(client, headers, "https://example.com/first")
    second_page = await create_page(client, headers, "https://example.com/second")
    other_page = await create_page(client, other, "https://example.com/other")
    base = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    first = await seed_changes(
        first_page, [base + timedelta(minutes=index) for index in range(3)]
    )
    second = await seed_changes(
        second_page, [base + timedelta(minutes=10 + index) for index in range(2)]
    )
    await seed_changes(other_page, [base + timedelta(hours=1)])
    expected = [
        change.id
        for change in sorted(
            [*first, *second],
            key=lambda item: (item.created_at, item.id),
            reverse=True,
        )
    ]

    collected: list[int] = []
    titles: dict[int, tuple[str | None, str | None]] = {}
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 2}
        if cursor:
            params["before"] = cursor
        response = await client.get("/changes", headers=headers, params=params)
        assert response.status_code == 200, response.text
        payload = response.json()
        for item in payload["items"]:
            collected.append(item["id"])
            titles[item["page_id"]] = (item["page_title"], item["page_url"])
        cursor = cast("str | None", payload["next_cursor"])
        if cursor is None:
            break

    assert collected == expected
    assert titles[first_page] == (
        "https://example.com/first",
        "https://example.com/first",
    )
    assert titles[second_page][1] == "https://example.com/second"

    bad = await client.get(
        "/changes", headers=headers, params={"before": "not-a-cursor"}
    )
    assert bad.status_code == 400
    assert bad.json()["detail"] == "Invalid change cursor"


@pytest.mark.asyncio
async def test_global_ask_uses_changes_from_multiple_pages(client, fake_services):
    headers = await register_and_login(client, "global-ask@example.com")
    other = await register_and_login(client, "global-ask-other@example.com")
    first_page = await create_page(client, headers, "https://example.com/price-page")
    second_page = await create_page(client, headers, "https://example.com/stock-page")
    other_page = await create_page(client, other, "https://example.com/secret-page")
    base = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    await seed_changes(first_page, [base])
    await seed_changes(second_page, [base + timedelta(minutes=5)])
    await seed_changes(other_page, [base + timedelta(minutes=10)])

    response = await client.post(
        "/ask",
        headers=headers,
        json={"question": "What changed across my pages?"},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"answer": "Fake answer."}
    assert fake_services["llm_calls"]
    user_message = fake_services["llm_calls"][-1]["messages"][1]["content"]
    assert "https://example.com/price-page" in user_message
    assert "https://example.com/stock-page" in user_message
    assert "https://example.com/secret-page" not in user_message
