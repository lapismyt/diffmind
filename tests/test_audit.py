import httpx
import pytest
from diffmind_api.main import app
from diffmind_core.db import AuditEvent
from diffmind_worker.db import async_session_maker
from sqlalchemy import select


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as http_client:
        yield http_client


@pytest.mark.asyncio
async def test_security_audit_events_are_recorded_and_scoped_to_user(client):
    created = await client.post(
        "/auth/register",
        json={"email": "audit@example.com", "password": "password123"},
    )
    assert created.status_code == 201, created.text
    login = await client.post(
        "/auth/login",
        json={"email": "audit@example.com", "password": "password123"},
    )
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    changed = await client.post(
        "/auth/password/change",
        headers=headers,
        json={
            "current_password": "password123",
            "new_password": "new-password-123",
        },
    )
    assert changed.status_code == 204, changed.text
    relogin = await client.post(
        "/auth/login",
        json={"email": "audit@example.com", "password": "new-password-123"},
    )
    assert relogin.status_code == 200, relogin.text
    headers = {"Authorization": f"Bearer {relogin.json()['access_token']}"}

    events = await client.get("/users/me/audit", headers=headers)
    assert events.status_code == 200, events.text
    names = [item["event"] for item in events.json()]
    assert names[:2] == ["login", "password_changed"]
    assert "account_registered" in names
    assert "login" in names
    assert all(item["id"] > 0 for item in events.json())
    assert "password123" not in str(events.json())
    assert "new-password-123" not in str(events.json())

    first_page = await client.get(
        "/users/me/audit", headers=headers, params={"limit": 1}
    )
    assert first_page.status_code == 200
    assert len(first_page.json()) == 1
    oldest_id = first_page.json()[0]["id"]
    second_page = await client.get(
        "/users/me/audit",
        headers=headers,
        params={"limit": 10, "before_id": oldest_id},
    )
    assert all(item["id"] < oldest_id for item in second_page.json())

    other = await client.post(
        "/auth/register",
        json={"email": "audit-other@example.com", "password": "password123"},
    )
    assert other.status_code == 201
    other_login = await client.post(
        "/auth/login",
        json={"email": "audit-other@example.com", "password": "password123"},
    )
    other_headers = {"Authorization": f"Bearer {other_login.json()['access_token']}"}
    other_events = await client.get("/users/me/audit", headers=other_headers)
    assert [item["event"] for item in other_events.json()] == [
        "login",
        "account_registered",
    ]

    assert (await client.get("/users/me/audit")).status_code == 401
    bad_limit = await client.get(
        "/users/me/audit", headers=headers, params={"limit": 0}
    )
    assert bad_limit.status_code == 422

    async with async_session_maker() as session:
        stored = (await session.execute(select(AuditEvent))).scalars().all()
    assert len(stored) >= 5
