from datetime import UTC, datetime, timedelta

import httpx
import pytest
from diffmind_api.main import app
from diffmind_api.settings import settings as api_settings
from diffmind_core.db import EmailMessage, RefreshSession, User
from diffmind_worker.db import async_session_maker
from sqlalchemy import select, update


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as http_client:
        yield http_client


async def login(client: httpx.AsyncClient, email: str, password: str = "password123"):
    response = await client.post(
        "/auth/login", json={"email": email, "password": password}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body


async def register_and_login(client: httpx.AsyncClient, email: str):
    created = await client.post(
        "/auth/register", json={"email": email, "password": "password123"}
    )
    assert created.status_code == 201, created.text
    return await login(client, email)


@pytest.mark.asyncio
async def test_login_refresh_rotation_reuse_detection_and_logout(client, monkeypatch):
    monkeypatch.setattr(api_settings, "refresh_reuse_grace_seconds", 0)
    headers, body = await register_and_login(client, "session@example.com")
    assert body["expires_in"] == api_settings.access_token_ttl_minutes * 60
    assert client.cookies.get("diffmind_refresh")
    me = await client.get("/users/me", headers=headers)
    assert me.status_code == 200

    old_refresh = client.cookies.get("diffmind_refresh")
    refreshed = await client.post("/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    new_refresh = client.cookies.get("diffmind_refresh")
    assert new_refresh
    assert new_refresh != old_refresh
    new_headers = {"Authorization": f"Bearer {refreshed.json()['access_token']}"}
    assert (await client.get("/users/me", headers=new_headers)).status_code == 200

    # A separate device/session family survives a replay of the first family.
    other_headers, _ = await login(client, "session@example.com")

    # Replaying a rotated token revokes the whole token family.
    replay = await client.post(
        "/auth/refresh", cookies={"diffmind_refresh": old_refresh}
    )
    assert replay.status_code == 401
    assert (await client.get("/users/me", headers=new_headers)).status_code == 401
    assert (await client.get("/users/me", headers=other_headers)).status_code == 200

    # A fresh login can be terminated with logout.
    logout_headers, _ = await login(client, "session@example.com")
    logged_out = await client.post("/auth/logout", headers=logout_headers)
    assert logged_out.status_code == 204
    assert (await client.get("/users/me", headers=logout_headers)).status_code == 401


@pytest.mark.asyncio
async def test_concurrent_refresh_replay_within_grace_keeps_family_alive(client):
    await register_and_login(client, "grace@example.com")
    old_refresh = client.cookies.get("diffmind_refresh")
    assert old_refresh

    refreshed = await client.post("/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    new_headers = {"Authorization": f"Bearer {refreshed.json()['access_token']}"}

    replay = await client.post(
        "/auth/refresh", cookies={"diffmind_refresh": old_refresh}
    )
    assert replay.status_code == 401
    assert (await client.get("/users/me", headers=new_headers)).status_code == 200


@pytest.mark.asyncio
async def test_password_reset_flow_revokes_sessions_and_is_single_use(
    client, monkeypatch
):
    monkeypatch.setattr(api_settings, "password_reset_enabled", True)
    monkeypatch.setattr(api_settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(api_settings, "smtp_from_email", "noreply@diffmind.test")
    monkeypatch.setattr(api_settings, "password_reset_cooldown_seconds", 60)
    monkeypatch.setattr(api_settings, "password_reset_ttl_minutes", 60)
    headers, _ = await register_and_login(client, "reset@example.com")

    unknown = await client.post(
        "/auth/password/forgot", json={"email": "unknown@example.com"}
    )
    assert unknown.status_code == 202
    assert unknown.json() == {"accepted": True}

    forgot = await client.post(
        "/auth/password/forgot", json={"email": "reset@example.com"}
    )
    assert forgot.status_code == 202

    async with async_session_maker() as session:
        result = await session.execute(
            select(EmailMessage)
            .join(User, User.id == EmailMessage.user_id)
            .where(
                User.email == "reset@example.com",
                EmailMessage.kind == "password_reset",
                EmailMessage.cancelled_at.is_(None),
            )
            .order_by(EmailMessage.id.desc())
        )
        message = result.scalars().first()
    assert message is not None
    token = message.payload["token"]

    # Cooldown keeps the same token.
    await client.post("/auth/password/forgot", json={"email": "reset@example.com"})
    async with async_session_maker() as session:
        unchanged = await session.get(EmailMessage, message.id)
        assert unchanged is not None
        assert unchanged.payload["token"] == token

    reset = await client.post(
        "/auth/password/reset",
        json={"token": token, "new_password": "newpassword123"},
    )
    assert reset.status_code == 200, reset.text
    assert reset.json() == {"reset": True}

    assert (await client.get("/users/me", headers=headers)).status_code == 401
    assert (
        await client.post(
            "/auth/login",
            json={"email": "reset@example.com", "password": "password123"},
        )
    ).status_code == 401
    await login(client, "reset@example.com", "newpassword123")

    reused = await client.post(
        "/auth/password/reset",
        json={"token": token, "new_password": "anotherpassword123"},
    )
    assert reused.status_code == 400

    async with async_session_maker() as session:
        pending = await session.get(EmailMessage, message.id)
        assert pending is not None
        assert pending.cancelled_at is not None
        assert pending.payload == {}


@pytest.mark.asyncio
async def test_expired_password_reset_token_rejected(client, monkeypatch):
    monkeypatch.setattr(api_settings, "password_reset_enabled", True)
    monkeypatch.setattr(api_settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(api_settings, "smtp_from_email", "noreply@diffmind.test")
    await register_and_login(client, "expiredreset@example.com")
    await client.post(
        "/auth/password/forgot", json={"email": "expiredreset@example.com"}
    )
    async with async_session_maker() as session:
        result = await session.execute(
            select(EmailMessage)
            .join(User, User.id == EmailMessage.user_id)
            .where(User.email == "expiredreset@example.com")
        )
        message = result.scalars().first()
    assert message is not None

    async with async_session_maker() as session, session.begin():
        await session.execute(
            update(User)
            .where(User.email == "expiredreset@example.com")
            .values(password_reset_expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
    response = await client.post(
        "/auth/password/reset",
        json={"token": message.payload["token"], "new_password": "newpassword123"},
    )
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_change_password_requires_current_and_revokes_sessions(client):
    headers, _ = await register_and_login(client, "change@example.com")
    wrong = await client.post(
        "/auth/password/change",
        headers=headers,
        json={
            "current_password": "wrong-password",
            "new_password": "newpassword123",
        },
    )
    assert wrong.status_code == 400
    changed = await client.post(
        "/auth/password/change",
        headers=headers,
        json={
            "current_password": "password123",
            "new_password": "newpassword123",
        },
    )
    assert changed.status_code == 204
    assert (await client.get("/users/me", headers=headers)).status_code == 401

    async with async_session_maker() as session:
        sessions = (
            (
                await session.execute(
                    select(RefreshSession)
                    .join(User, User.id == RefreshSession.user_id)
                    .where(User.email == "change@example.com")
                )
            )
            .scalars()
            .all()
        )
        assert sessions
        assert all(item.revoked_at is not None for item in sessions)

    await login(client, "change@example.com", "newpassword123")
