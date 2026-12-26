from typing import Any

import httpx
import pytest
from diffmind_api.main import app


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
    client: httpx.AsyncClient,
    headers: dict[str, str],
    url: str,
    **extra: Any,
) -> dict[str, Any]:
    response = await client.post("/pages", headers=headers, json={"url": url, **extra})
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_folders_crud_ownership_and_unfile_on_delete(client):
    headers = await register(client, "folders@example.com")
    other_headers = await register(client, "folders-other@example.com")

    created = await client.post("/folders", headers=headers, json={"name": " News "})
    assert created.status_code == 201, created.text
    folder = created.json()
    assert folder["name"] == "News"
    assert folder["page_count"] == 0

    duplicate = await client.post("/folders", headers=headers, json={"name": "news"})
    assert duplicate.status_code == 409

    hidden = await client.get("/folders", headers=other_headers)
    assert hidden.status_code == 200
    assert hidden.json() == []
    assert (
        await client.patch(
            f"/folders/{folder['id']}", headers=other_headers, json={"name": "X"}
        )
    ).status_code == 404
    assert (
        await client.delete(f"/folders/{folder['id']}", headers=other_headers)
    ).status_code == 404

    renamed = await client.patch(
        f"/folders/{folder['id']}", headers=headers, json={"name": "Updates"}
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Updates"

    page = await create_page(
        client, headers, "https://example.com/folder", folder_id=folder["id"]
    )
    assert page["folder"] == {"id": folder["id"], "name": "Updates"}
    folders = (await client.get("/folders", headers=headers)).json()
    assert folders[0]["page_count"] == 1

    deleted = await client.delete(f"/folders/{folder['id']}", headers=headers)
    assert deleted.status_code == 204
    after = (await client.get(f"/pages/{page['id']}", headers=headers)).json()
    assert after["folder"] is None


@pytest.mark.asyncio
async def test_page_display_name_folder_filters_and_search(client):
    headers = await register(client, "naming@example.com")
    other_headers = await register(client, "naming-other@example.com")

    folder = (
        await client.post("/folders", headers=headers, json={"name": "Docs"})
    ).json()
    foreign_folder = (
        await client.post("/folders", headers=other_headers, json={"name": "Other"})
    ).json()

    rejected = await client.post(
        "/pages",
        headers=headers,
        json={
            "url": "https://example.com/foreign-folder",
            "folder_id": foreign_folder["id"],
        },
    )
    assert rejected.status_code == 404

    first = await create_page(
        client,
        headers,
        "https://example.com/pricing",
        display_name="  Pricing watch  ",
        folder_id=folder["id"],
    )
    assert first["display_name"] == "Pricing watch"
    assert first["title"] is None
    assert first["folder"]["name"] == "Docs"

    second = await create_page(client, headers, "https://example.com/blog")
    assert second["display_name"] is None

    # Search matches the custom display name.
    matching = (
        await client.get("/pages", headers=headers, params={"q": "Pricing watch"})
    ).json()
    assert [page["id"] for page in matching] == [first["id"]]

    in_folder = (
        await client.get("/pages", headers=headers, params={"folder_id": folder["id"]})
    ).json()
    assert [page["id"] for page in in_folder] == [first["id"]]

    unfiled = (
        await client.get("/pages", headers=headers, params={"unfiled": "true"})
    ).json()
    assert [page["id"] for page in unfiled] == [second["id"]]

    both = await client.get(
        "/pages",
        headers=headers,
        params={"folder_id": folder["id"], "unfiled": "true"},
    )
    assert both.status_code == 422

    renamed = await client.patch(
        f"/pages/{first['id']}",
        headers=headers,
        json={"display_name": "New pricing name"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["display_name"] == "New pricing name"

    cleared = await client.patch(
        f"/pages/{first['id']}", headers=headers, json={"display_name": ""}
    )
    assert cleared.status_code == 200
    assert cleared.json()["display_name"] is None

    unfiled_page = await client.patch(
        f"/pages/{first['id']}", headers=headers, json={"folder_id": None}
    )
    assert unfiled_page.status_code == 200
    assert unfiled_page.json()["folder"] is None

    bad_folder = await client.patch(
        f"/pages/{first['id']}",
        headers=headers,
        json={"folder_id": foreign_folder["id"]},
    )
    assert bad_folder.status_code == 404


@pytest.mark.asyncio
async def test_bulk_page_actions(client):
    headers = await register(client, "bulk@example.com")
    other_headers = await register(client, "bulk-other@example.com")

    folder = (
        await client.post("/folders", headers=headers, json={"name": "Bulk"})
    ).json()
    tag_a = (
        await client.post(
            "/tags", headers=headers, json={"name": "Alpha", "color": "blue"}
        )
    ).json()
    tag_b = (
        await client.post(
            "/tags", headers=headers, json={"name": "Beta", "color": "green"}
        )
    ).json()

    first = await create_page(client, headers, "https://example.com/bulk-1")
    second = await create_page(client, headers, "https://example.com/bulk-2")
    foreign = await create_page(client, other_headers, "https://example.com/bulk-3")
    ids = [first["id"], second["id"]]

    unknown = await client.post(
        "/pages/bulk",
        headers=headers,
        json={"page_ids": [first["id"], foreign["id"]], "action": "pause"},
    )
    assert unknown.status_code == 404
    unchanged = (await client.get(f"/pages/{first['id']}", headers=headers)).json()
    assert unchanged["is_active"] is True

    paused = await client.post(
        "/pages/bulk", headers=headers, json={"page_ids": ids, "action": "pause"}
    )
    assert paused.status_code == 200
    assert paused.json() == {"updated": 2, "deleted": 0}
    pages = [
        (await client.get(f"/pages/{page_id}", headers=headers)).json()
        for page_id in ids
    ]
    assert all(not page["is_active"] for page in pages)

    resumed = await client.post(
        "/pages/bulk", headers=headers, json={"page_ids": ids, "action": "resume"}
    )
    assert resumed.json()["updated"] == 2
    pages = [
        (await client.get(f"/pages/{page_id}", headers=headers)).json()
        for page_id in ids
    ]
    assert all(page["is_active"] for page in pages)

    muted = await client.post(
        "/pages/bulk", headers=headers, json={"page_ids": ids, "action": "mute"}
    )
    assert muted.json()["updated"] == 2
    pages = [
        (await client.get(f"/pages/{page_id}", headers=headers)).json()
        for page_id in ids
    ]
    assert all(not page["notify_enabled"] for page in pages)
    await client.post(
        "/pages/bulk", headers=headers, json={"page_ids": ids, "action": "unmute"}
    )

    moved = await client.post(
        "/pages/bulk",
        headers=headers,
        json={
            "page_ids": ids,
            "action": "move_folder",
            "folder_id": folder["id"],
        },
    )
    assert moved.status_code == 200
    pages = [
        (await client.get(f"/pages/{page_id}", headers=headers)).json()
        for page_id in ids
    ]
    assert all(page["folder"]["id"] == folder["id"] for page in pages)
    unfiled = await client.post(
        "/pages/bulk",
        headers=headers,
        json={"page_ids": ids, "action": "move_folder", "folder_id": None},
    )
    assert unfiled.status_code == 200
    pages = [
        (await client.get(f"/pages/{page_id}", headers=headers)).json()
        for page_id in ids
    ]
    assert all(page["folder"] is None for page in pages)

    no_tags = await client.post(
        "/pages/bulk", headers=headers, json={"page_ids": ids, "action": "add_tags"}
    )
    assert no_tags.status_code == 422

    added = await client.post(
        "/pages/bulk",
        headers=headers,
        json={
            "page_ids": ids,
            "action": "add_tags",
            "tag_ids": [tag_a["id"], tag_b["id"]],
        },
    )
    assert added.status_code == 200
    pages = [
        (await client.get(f"/pages/{page_id}", headers=headers)).json()
        for page_id in ids
    ]
    assert all(
        {tag["id"] for tag in page["tags"]} == {tag_a["id"], tag_b["id"]}
        for page in pages
    )

    removed = await client.post(
        "/pages/bulk",
        headers=headers,
        json={
            "page_ids": ids,
            "action": "remove_tags",
            "tag_ids": [tag_a["id"]],
        },
    )
    assert removed.status_code == 200
    pages = [
        (await client.get(f"/pages/{page_id}", headers=headers)).json()
        for page_id in ids
    ]
    assert all({tag["id"] for tag in page["tags"]} == {tag_b["id"]} for page in pages)

    deleted = await client.post(
        "/pages/bulk", headers=headers, json={"page_ids": ids, "action": "delete"}
    )
    assert deleted.status_code == 200
    assert deleted.json() == {"updated": 0, "deleted": 2}
    assert (
        await client.get(f"/pages/{first['id']}", headers=headers)
    ).status_code == 404


@pytest.mark.asyncio
async def test_bulk_add_tags_enforces_per_page_limit(client):
    headers = await register(client, "bulk-tags@example.com")
    tags = []
    for index in range(11):
        response = await client.post(
            "/tags",
            headers=headers,
            json={"name": f"Tag{index}", "color": "blue"},
        )
        assert response.status_code == 201, response.text
        tags.append(response.json())

    page = await create_page(
        client,
        headers,
        "https://example.com/tag-limit",
        tag_ids=[tag["id"] for tag in tags[:10]],
    )
    rejected = await client.post(
        "/pages/bulk",
        headers=headers,
        json={
            "page_ids": [page["id"]],
            "action": "add_tags",
            "tag_ids": [tags[10]["id"]],
        },
    )
    assert rejected.status_code == 422
    unchanged = (await client.get(f"/pages/{page['id']}", headers=headers)).json()
    assert len(unchanged["tags"]) == 10
