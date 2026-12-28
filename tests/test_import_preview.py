import httpx
import pytest
from diffmind_api.main import app
from diffmind_api.settings import settings as api_settings
from diffmind_core.db import TrackedPage
from diffmind_worker.db import async_session_maker


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as http_client:
        yield http_client


async def register(client: httpx.AsyncClient, email: str) -> dict[str, str]:
    created = await client.post(
        "/auth/register", json={"email": email, "password": "password123"}
    )
    assert created.status_code == 201, created.text
    login = await client.post(
        "/auth/login", json={"email": email, "password": "password123"}
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


@pytest.mark.asyncio
async def test_bookmark_import_creates_pages_and_skips_duplicates(client):
    headers = await register(client, "import@example.com")
    existing = await client.post(
        "/pages", headers=headers, json={"url": "https://example.com/existing"}
    )
    assert existing.status_code == 201, existing.text
    folder = await client.post("/folders", headers=headers, json={"name": "Imported"})
    assert folder.status_code == 201, folder.text
    tag = await client.post("/tags", headers=headers, json={"name": "news"})
    assert tag.status_code == 201, tag.text

    bookmarks = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
    <DL><p>
      <DT><A HREF="https://example.com/one?utm=1" ADD_DATE="1">One</A>
      <DT><A HREF="https://example.com/two">Two</A>
      <DT><A HREF="https://example.com/one?utm=1">One duplicate</A>
      <DT><A HREF="javascript:alert(1)">Bad</A>
    </DL></p>"""
    response = await client.post(
        "/pages/import",
        headers=headers,
        json={
            "urls": [
                "https://example.com/existing",
                "not a url",
                "https://example.com/three",
            ],
            "bookmarks_html": bookmarks,
            "folder_id": folder.json()["id"],
            "tag_ids": [tag.json()["id"]],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    created_urls = [page["url"] for page in body["created"]]
    assert created_urls == [
        "https://example.com/three",
        "https://example.com/one?utm=1",
        "https://example.com/two",
    ]
    assert all(page["folder"]["name"] == "Imported" for page in body["created"])
    assert all(page["tags"][0]["name"] == "news" for page in body["created"])
    skipped = {(item["url"], item["reason"]) for item in body["skipped"]}
    assert ("https://example.com/existing", "Already tracked") in skipped
    assert ("not a url", "Invalid URL") in skipped
    assert ("javascript:alert(1)", "Invalid URL") in skipped

    empty = await client.post("/pages/import", headers=headers, json={})
    assert empty.status_code == 200
    assert empty.json() == {"created": [], "skipped": []}
    assert (await client.post("/pages/import", json={})).status_code == 401


@pytest.mark.asyncio
async def test_bookmark_import_respects_page_quota(client, monkeypatch):
    monkeypatch.setattr(api_settings, "max_pages_per_user", 2)
    headers = await register(client, "import-quota@example.com")
    response = await client.post(
        "/pages/import",
        headers=headers,
        json={
            "urls": [
                "https://example.com/a",
                "https://example.com/b",
                "https://example.com/c",
            ]
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["created"]) == 2
    assert body["skipped"] == [
        {"url": "https://example.com/c", "reason": "Page limit reached"}
    ]
    async with async_session_maker() as session:
        pages = (await session.execute(TrackedPage.__table__.select())).all()
    assert len(pages) == 2


@pytest.mark.asyncio
async def test_selector_preview_returns_extracted_content(client, fake_services):
    headers = await register(client, "preview@example.com")
    response = await client.post(
        "/pages/preview",
        headers=headers,
        json={
            "url": "https://example.com/preview",
            "selector": "main",
            "ignore_patterns": ["Updated"],
            "wait_for_selector": "main",
            "wait_after_load_ms": 250,
            "scroll_page": True,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["final_url"] == "https://example.com/preview"
    assert body["title"] == "Fake title"
    assert body["content"] == "Price: 100"
    assert body["content_length"] == len("Price: 100")
    assert body["truncated"] is False
    call = fake_services["calls"][-1]
    assert call["selector"] == "main"
    assert call["ignore_patterns"] == ["Updated"]
    assert call["wait_for_selector"] == "main"
    assert call["wait_after_load_ms"] == 250
    assert call["scroll_page"] is True
    assert call["previous_content"] is None

    fake_services["content"] = "x" * 6000
    large = await client.post(
        "/pages/preview",
        headers=headers,
        json={"url": "https://example.com/large"},
    )
    assert large.status_code == 200
    assert large.json()["truncated"] is True
    assert len(large.json()["content"]) == 5000
    assert large.json()["content_length"] == 6000

    fake_services["fail_status"] = 422
    failed = await client.post(
        "/pages/preview",
        headers=headers,
        json={"url": "https://example.com/fail"},
    )
    assert failed.status_code == 422
    assert failed.json()["detail"] == (
        "Could not preview this page with the selected settings"
    )
    assert "boom" not in failed.json()["detail"]

    fake_services["fail_status"] = 422
    fake_services["fail_code"] = "blocked_url"
    blocked = await client.post(
        "/pages/preview",
        headers=headers,
        json={"url": "https://example.com/blocked"},
    )
    assert blocked.status_code == 422
    assert blocked.json()["detail"] == "The URL is not valid or cannot be loaded"

    fake_services["fail_status"] = 422
    fake_services["fail_code"] = "invalid_ignore_pattern"
    bad_pattern = await client.post(
        "/pages/preview",
        headers=headers,
        json={"url": "https://example.com/pattern", "ignore_patterns": ["("]},
    )
    assert bad_pattern.status_code == 422
    assert bad_pattern.json()["detail"] == (
        "Ignore patterns: One or more ignore patterns are not valid regular expressions"
    )
    fake_services["fail_code"] = None

    invalid = await client.post(
        "/pages/preview",
        headers=headers,
        json={"url": "not-a-url"},
    )
    assert invalid.status_code == 422
    assert (
        await client.post("/pages/preview", json={"url": "https://example.com"})
    ).status_code == 401


@pytest.mark.asyncio
async def test_selector_preview_maps_scraper_unavailable(client, monkeypatch):
    headers = await register(client, "preview-down@example.com")
    monkeypatch.setattr(api_settings, "scraper_url", "http://127.0.0.1:1")
    response = await client.post(
        "/pages/preview",
        headers=headers,
        json={"url": "https://example.com"},
    )
    assert response.status_code == 502
    assert "unavailable" in response.json()["detail"]
