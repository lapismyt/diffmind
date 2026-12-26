from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from diffmind_api.main import app
from diffmind_api.settings import settings as api_settings
from diffmind_core.db import Change, Snapshot, TrackedPage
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


async def create_tag(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    name: str,
    color: str = "blue",
) -> dict[str, Any]:
    response = await client.post(
        "/tags", headers=headers, json={"name": name, "color": color}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def create_page(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    url: str,
    tag_ids: list[int] | None = None,
) -> httpx.Response:
    payload: dict[str, Any] = {"url": url}
    if tag_ids is not None:
        payload["tag_ids"] = tag_ids
    return await client.post("/pages", headers=headers, json=payload)


@pytest.mark.asyncio
async def test_tag_crud_ownership_and_cascade(client):
    owner = await register_and_login(client, "tag-owner@example.com")
    other = await register_and_login(client, "tag-other@example.com")

    created = await client.post(
        "/tags", headers=owner, json={"name": " News ", "color": "green"}
    )
    assert created.status_code == 201, created.text
    tag = created.json()
    assert tag["name"] == "News"
    assert tag["color"] == "green"
    assert tag["page_count"] == 0

    duplicate = await client.post(
        "/tags", headers=owner, json={"name": "news", "color": "blue"}
    )
    assert duplicate.status_code == 409

    bad_color = await client.post(
        "/tags", headers=owner, json={"name": "Bad", "color": "rainbow"}
    )
    assert bad_color.status_code == 422

    assert (await client.get("/tags", headers=other)).json() == []
    assert (
        await client.patch(f"/tags/{tag['id']}", headers=other, json={"name": "Stolen"})
    ).status_code == 404
    assert (await client.delete(f"/tags/{tag['id']}", headers=other)).status_code == 404

    updated = await client.patch(
        f"/tags/{tag['id']}",
        headers=owner,
        json={"name": " Updates ", "color": "purple"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Updates"
    assert updated.json()["color"] == "purple"

    page_response = await create_page(
        client, owner, "https://example.com/tagged", [tag["id"]]
    )
    assert page_response.status_code == 201, page_response.text
    page = page_response.json()
    assert page["tags"] == [{"id": tag["id"], "name": "Updates", "color": "purple"}]

    listing = (await client.get("/tags", headers=owner)).json()
    assert len(listing) == 1
    assert listing[0]["page_count"] == 1

    foreign_page = await create_page(
        client, other, "https://example.com/foreign", [tag["id"]]
    )
    assert foreign_page.status_code == 404
    assert (await client.get("/pages", headers=other)).json() == []

    deleted = await client.delete(f"/tags/{tag['id']}", headers=owner)
    assert deleted.status_code == 204
    after = await client.get(f"/pages/{page['id']}", headers=owner)
    assert after.json()["tags"] == []
    assert (await client.get("/tags", headers=owner)).json() == []

    # Repeated delete is a 404 rather than a silent success.
    assert (await client.delete(f"/tags/{tag['id']}", headers=owner)).status_code == 404


@pytest.mark.asyncio
async def test_tag_limits(client):
    headers = await register_and_login(client, "tag-limits@example.com")
    tags = [await create_tag(client, headers, f"Tag {i}") for i in range(20)]

    overflow = await client.post("/tags", headers=headers, json={"name": "Tag 20"})
    assert overflow.status_code == 409
    assert "Tag limit reached" in overflow.json()["detail"]

    too_many = await create_page(
        client,
        headers,
        "https://example.com/too-many-tags",
        [tag["id"] for tag in tags[:11]],
    )
    assert too_many.status_code == 422
    assert "At most 10 tags" in too_many.json()["detail"]

    allowed = await create_page(
        client,
        headers,
        "https://example.com/ten-tags",
        [tag["id"] for tag in tags[:10]],
    )
    assert allowed.status_code == 201, allowed.text
    page = allowed.json()
    assert len(page["tags"]) == 10

    # Tag ids are de-duplicated before the per-page limit is applied.
    repeated = await client.patch(
        f"/pages/{page['id']}",
        headers=headers,
        json={"tag_ids": [tags[0]["id"]] * 12},
    )
    assert repeated.status_code == 200, repeated.text
    assert [tag["id"] for tag in repeated.json()["tags"]] == [tags[0]["id"]]


@pytest.mark.asyncio
async def test_page_filters_search_sort_and_tag_updates(client):
    headers = await register_and_login(client, "tag-filters@example.com")
    other = await register_and_login(client, "tag-filters-other@example.com")
    alpha = await create_tag(client, headers, "Alpha")
    beta = await create_tag(client, headers, "Beta")
    foreign = await create_tag(client, other, "Foreign")

    p1 = (
        await create_page(client, headers, "https://example.com/alpha", [alpha["id"]])
    ).json()
    p2 = (
        await create_page(client, headers, "https://example.com/beta", [beta["id"]])
    ).json()
    p3 = (await create_page(client, headers, "https://example.com/gamma", [])).json()
    paused = await client.patch(
        f"/pages/{p3['id']}", headers=headers, json={"is_active": False}
    )
    assert paused.status_code == 200, paused.text

    base = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    async with async_session_maker() as session:
        pages = {
            page.id: page
            for page in (
                await session.execute(
                    select(TrackedPage).where(
                        TrackedPage.id.in_([p1["id"], p2["id"], p3["id"]])
                    )
                )
            )
            .scalars()
            .all()
        }
        pages[p1["id"]].title = "Special Price"
        pages[p1["id"]].created_at = base
        pages[p1["id"]].last_checked_at = base - timedelta(hours=2)
        pages[p2["id"]].created_at = base + timedelta(minutes=1)
        pages[p2["id"]].last_checked_at = base - timedelta(hours=1)
        pages[p3["id"]].created_at = base + timedelta(minutes=2)
        pages[p3["id"]].last_status = "error"
        pages[p3["id"]].last_checked_at = None

        snapshots = {}
        for key, page_id in (("p1", p1["id"]), ("p2", p2["id"])):
            snapshots[key] = []
            for index in range(2):
                snapshot = Snapshot(
                    page_id=page_id,
                    content=f"{key}-{index}",
                    content_hash=f"{key}-{index}-hash",
                )
                session.add(snapshot)
                snapshots[key].append(snapshot)
        await session.flush()
        session.add(
            Change(
                page_id=p1["id"],
                old_snapshot_id=snapshots["p1"][0].id,
                new_snapshot_id=snapshots["p1"][1].id,
                diff="-old\n+new",
                created_at=base + timedelta(days=2),
            )
        )
        session.add(
            Change(
                page_id=p2["id"],
                old_snapshot_id=snapshots["p2"][0].id,
                new_snapshot_id=snapshots["p2"][1].id,
                diff="-old\n+new",
                created_at=base + timedelta(days=1),
            )
        )
        await session.commit()

    async def ids(**params) -> list[int]:
        response = await client.get("/pages", headers=headers, params=params)
        assert response.status_code == 200, response.text
        return [page["id"] for page in response.json()]

    assert await ids(q="ALPHA") == [p1["id"]]
    assert await ids(q="special price") == [p1["id"]]
    assert await ids(q="%") == []
    assert await ids(q="_") == []

    assert await ids(tag_id=alpha["id"]) == [p1["id"]]
    assert await ids(tag_id=[alpha["id"], beta["id"]], sort="created", order="asc") == [
        p1["id"],
        p2["id"],
    ]
    assert await ids(tag_id=foreign["id"]) == []

    assert await ids(status="active", sort="created", order="asc") == [
        p1["id"],
        p2["id"],
    ]
    assert await ids(status="paused") == [p3["id"]]
    assert await ids(status="error") == [p3["id"]]

    assert await ids(sort="created", order="asc") == [
        p1["id"],
        p2["id"],
        p3["id"],
    ]
    assert await ids(sort="created", order="desc") == [
        p3["id"],
        p2["id"],
        p1["id"],
    ]
    assert await ids(sort="last_checked", order="desc") == [
        p2["id"],
        p1["id"],
        p3["id"],
    ]
    assert await ids(sort="last_change", order="desc") == [
        p1["id"],
        p2["id"],
        p3["id"],
    ]

    # Replacing tags does not require touching comparison settings.
    replaced = await client.patch(
        f"/pages/{p1['id']}", headers=headers, json={"tag_ids": [beta["id"]]}
    )
    assert replaced.status_code == 200, replaced.text
    assert [tag["id"] for tag in replaced.json()["tags"]] == [beta["id"]]
    assert await ids(tag_id=alpha["id"]) == []

    foreign_update = await client.patch(
        f"/pages/{p1['id']}", headers=headers, json={"tag_ids": [foreign["id"]]}
    )
    assert foreign_update.status_code == 404
    after_foreign = await client.get(f"/pages/{p1['id']}", headers=headers)
    assert [tag["id"] for tag in after_foreign.json()["tags"]] == [beta["id"]]
