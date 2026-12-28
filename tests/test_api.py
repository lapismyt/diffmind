from datetime import UTC, datetime

import httpx
import pytest
from diffmind_api.main import app
from diffmind_api.settings import settings as api_settings
from diffmind_core.db import EmailMessage, User
from diffmind_worker.db import async_session_maker
from sqlalchemy import select, update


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


@pytest.mark.asyncio
async def test_register_rejects_invalid_email_with_readable_error(client):
    response = await client.post(
        "/auth/register", json={"email": "not-an-email", "password": "password123"}
    )
    assert response.status_code == 422
    body = response.json()
    assert isinstance(body["detail"], str)
    assert body["detail"] == "Enter a valid email address"


@pytest.mark.asyncio
async def test_page_ignore_patterns_validation_and_paused_check(client):
    headers = await register(client, "owner@example.com")
    other_headers = await register(client, "other@example.com")

    invalid = await client.post(
        "/pages",
        headers=headers,
        json={"url": "https://example.com/news", "ignore_patterns": ["["]},
    )
    assert invalid.status_code == 422

    too_long_wait = await client.post(
        "/pages",
        headers=headers,
        json={
            "url": "https://example.com/news",
            "wait_after_load_ms": 20000,
        },
    )
    assert too_long_wait.status_code == 422

    created = await client.post(
        "/pages",
        headers=headers,
        json={
            "url": "https://example.com/news",
            "selector": " #main ",
            "wait_for_selector": " .ready ",
            "wait_after_load_ms": 1500,
            "scroll_page": True,
            "ignore_patterns": [
                " ^Updated: ",
                "",
                "\\d{4}-\\d{2}-\\d{2}",
                " ^Updated: ",
            ],
            "interval_seconds": 300,
        },
    )
    assert created.status_code == 201, created.text
    page = created.json()
    page_id = page["id"]
    assert page["selector"] == "#main"
    assert page["wait_for_selector"] == ".ready"
    assert page["wait_after_load_ms"] == 1500
    assert page["scroll_page"] is True
    assert page["ignore_patterns"] == ["^Updated:", "\\d{4}-\\d{2}-\\d{2}"]
    assert page["is_active"] is True

    # Another user cannot read or modify the page.
    assert (
        await client.get(f"/pages/{page_id}", headers=other_headers)
    ).status_code == 404
    assert (
        await client.post(f"/pages/{page_id}/check", headers=other_headers)
    ).status_code == 404

    updated = await client.patch(
        f"/pages/{page_id}",
        headers=headers,
        json={"selector": ".content", "ignore_patterns": ["^Ad:"]},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["selector"] == ".content"
    assert updated.json()["ignore_patterns"] == ["^Ad:"]

    render_update = await client.patch(
        f"/pages/{page_id}",
        headers=headers,
        json={
            "wait_for_selector": None,
            "wait_after_load_ms": 0,
            "scroll_page": False,
        },
    )
    assert render_update.status_code == 200, render_update.text
    assert render_update.json()["wait_for_selector"] is None
    assert render_update.json()["wait_after_load_ms"] == 0
    assert render_update.json()["scroll_page"] is False
    bad_render = await client.patch(
        f"/pages/{page_id}",
        headers=headers,
        json={"wait_after_load_ms": 15001},
    )
    assert bad_render.status_code == 422

    bad_update = await client.patch(
        f"/pages/{page_id}", headers=headers, json={"ignore_patterns": ["("]}
    )
    assert bad_update.status_code == 422

    checked = await client.post(f"/pages/{page_id}/check", headers=headers)
    assert checked.status_code == 202
    assert checked.json() == {"queued": True}
    page_after_check = (await client.get(f"/pages/{page_id}", headers=headers)).json()
    next_check = datetime.fromisoformat(page_after_check["next_check_at"])
    if next_check.tzinfo is None:
        next_check = next_check.replace(tzinfo=UTC)
    assert abs((next_check - datetime.now(UTC)).total_seconds()) < 10

    paused = await client.patch(
        f"/pages/{page_id}", headers=headers, json={"is_active": False}
    )
    assert paused.status_code == 200
    paused_check = await client.post(f"/pages/{page_id}/check", headers=headers)
    assert paused_check.status_code == 409
    still_paused = (await client.get(f"/pages/{page_id}", headers=headers)).json()
    assert still_paused["is_active"] is False

    resumed = await client.patch(
        f"/pages/{page_id}", headers=headers, json={"is_active": True}
    )
    assert resumed.status_code == 200
    assert resumed.json()["is_active"] is True


@pytest.mark.asyncio
async def test_ai_endpoint_degrades_when_llm_not_configured(client, monkeypatch):
    headers = await register(client, "noai@example.com")
    created = await client.post(
        "/pages", headers=headers, json={"url": "https://example.com/noai"}
    )
    page_id = created.json()["id"]

    from diffmind_api.settings import settings as api_settings

    monkeypatch.setattr(api_settings, "llm_base_url", None)
    response = await client.post(
        f"/pages/{page_id}/ask", headers=headers, json={"question": "What changed?"}
    )
    assert response.status_code == 503
    assert "not configured" in response.json()["detail"]


def enable_email_verification(monkeypatch) -> None:
    monkeypatch.setattr(api_settings, "email_verification_enabled", True)
    monkeypatch.setattr(api_settings, "smtp_host", "smtp.test")
    monkeypatch.setattr(api_settings, "smtp_from_email", "noreply@diffmind.test")
    monkeypatch.setattr(api_settings, "email_verification_token_ttl_minutes", 60)
    monkeypatch.setattr(api_settings, "email_verification_resend_cooldown_seconds", 60)


async def get_pending_email(email: str) -> EmailMessage | None:
    async with async_session_maker() as session:
        result = await session.execute(
            select(EmailMessage)
            .join(User, User.id == EmailMessage.user_id)
            .where(User.email == email, EmailMessage.cancelled_at.is_(None))
            .order_by(EmailMessage.id.desc())
        )
        return result.scalars().first()


@pytest.mark.asyncio
async def test_registration_is_immediate_when_verification_disabled(client):
    response = await client.post(
        "/auth/register", json={"email": "plain@example.com", "password": "password123"}
    )
    assert response.status_code == 201, response.text
    assert response.json()["email_verified"] is True

    login = await client.post(
        "/auth/login", json={"email": "plain@example.com", "password": "password123"}
    )
    assert login.status_code == 200, login.text
    assert await get_pending_email("plain@example.com") is None


@pytest.mark.asyncio
async def test_timezone_is_stored_and_unauthenticated_email_requests_cannot_change_it(
    client, monkeypatch
):
    enable_email_verification(monkeypatch)
    response = await client.post(
        "/auth/register",
        headers={"X-Timezone": "Europe/Moscow"},
        json={"email": "timezone@example.com", "password": "password123"},
    )
    assert response.status_code == 201, response.text

    message = await get_pending_email("timezone@example.com")
    assert message is not None
    assert message.payload["timezone"] == "Europe/Moscow"

    async with async_session_maker() as session:
        user = (
            await session.execute(
                select(User).where(User.email == "timezone@example.com")
            )
        ).scalar_one()
        assert user.timezone == "Europe/Moscow"

    # An unauthenticated email request must not overwrite the stored timezone.
    resend = await client.post(
        "/auth/verify-email/resend",
        headers={"X-Timezone": "America/New_York"},
        json={"email": "timezone@example.com"},
    )
    assert resend.status_code == 202

    async with async_session_maker() as session:
        user = (
            await session.execute(
                select(User).where(User.email == "timezone@example.com")
            )
        ).scalar_one()
        assert user.timezone == "Europe/Moscow"

    # An authenticated login may still update it.
    login_response = await client.post(
        "/auth/login",
        headers={"X-Timezone": "America/New_York"},
        json={"email": "timezone@example.com", "password": "password123"},
    )
    assert login_response.status_code == 403
    async with async_session_maker() as session:
        user = (
            await session.execute(
                select(User).where(User.email == "timezone@example.com")
            )
        ).scalar_one()
        assert user.timezone == "Europe/Moscow"


@pytest.mark.asyncio
async def test_invalid_timezone_is_ignored(client):
    response = await client.post(
        "/auth/register",
        headers={"X-Timezone": "Not/AZone"},
        json={"email": "bad-timezone@example.com", "password": "password123"},
    )
    assert response.status_code == 201, response.text

    async with async_session_maker() as session:
        user = (
            await session.execute(
                select(User).where(User.email == "bad-timezone@example.com")
            )
        ).scalar_one()
        assert user.timezone is None


@pytest.mark.asyncio
async def test_email_verification_flow_blocks_login_until_confirmed(
    client, monkeypatch
):
    enable_email_verification(monkeypatch)
    response = await client.post(
        "/auth/register",
        json={"email": "verify@example.com", "password": "password123"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["email_verified"] is False

    blocked = await client.post(
        "/auth/login", json={"email": "verify@example.com", "password": "password123"}
    )
    assert blocked.status_code == 403
    assert "not verified" in blocked.json()["detail"].lower()

    message = await get_pending_email("verify@example.com")
    assert message is not None
    assert message.recipient == "verify@example.com"
    assert message.sent_at is None
    token = message.payload["token"]

    verified = await client.post("/auth/verify-email", json={"token": token})
    assert verified.status_code == 200, verified.text
    assert verified.json() == {"verified": True}

    login = await client.post(
        "/auth/login", json={"email": "verify@example.com", "password": "password123"}
    )
    assert login.status_code == 200, login.text

    reused = await client.post("/auth/verify-email", json={"token": token})
    assert reused.status_code == 400

    async with async_session_maker() as session:
        user = (
            await session.execute(
                select(User).where(User.email == "verify@example.com")
            )
        ).scalar_one()
        assert user.email_verified_at is not None
        assert user.email_verification_token_hash is None
        pending = await session.get(EmailMessage, message.id)
        assert pending is not None
        assert pending.cancelled_at is not None
        assert pending.payload == {}


@pytest.mark.asyncio
async def test_expired_verification_token_is_rejected(client, monkeypatch):
    enable_email_verification(monkeypatch)
    await client.post(
        "/auth/register",
        json={"email": "expired@example.com", "password": "password123"},
    )
    message = await get_pending_email("expired@example.com")
    assert message is not None

    from datetime import UTC, datetime, timedelta

    async with async_session_maker() as session, session.begin():
        await session.execute(
            update(User)
            .where(User.email == "expired@example.com")
            .values(
                email_verification_expires_at=datetime.now(UTC) - timedelta(minutes=1)
            )
        )

    response = await client.post(
        "/auth/verify-email", json={"token": message.payload["token"]}
    )
    assert response.status_code == 400
    assert "invalid or expired" in response.json()["detail"].lower()


@pytest.mark.asyncio
async def test_resend_rotates_token_after_cooldown_and_hides_unknown_email(
    client, monkeypatch
):
    enable_email_verification(monkeypatch)
    await client.post(
        "/auth/register",
        json={"email": "resend@example.com", "password": "password123"},
    )
    first = await get_pending_email("resend@example.com")
    assert first is not None
    first_token = first.payload["token"]

    # Inside the cooldown the token must not change.
    accepted = await client.post(
        "/auth/verify-email/resend", json={"email": "resend@example.com"}
    )
    assert accepted.status_code == 202
    assert accepted.json() == {"accepted": True}
    async with async_session_maker() as session:
        unchanged = await session.get(EmailMessage, first.id)
        assert unchanged is not None
        assert unchanged.payload["token"] == first_token

    from datetime import UTC, datetime, timedelta

    async with async_session_maker() as session, session.begin():
        await session.execute(
            update(User)
            .where(User.email == "resend@example.com")
            .values(email_verification_sent_at=datetime.now(UTC) - timedelta(minutes=5))
        )

    accepted = await client.post(
        "/auth/verify-email/resend", json={"email": "resend@example.com"}
    )
    assert accepted.status_code == 202
    async with async_session_maker() as session:
        rotated = await session.get(EmailMessage, first.id)
        assert rotated is not None
        assert rotated.payload["token"] != first_token
        assert rotated.attempts == 0

    unknown = await client.post(
        "/auth/verify-email/resend", json={"email": "nobody@example.com"}
    )
    assert unknown.status_code == 202
    assert unknown.json() == {"accepted": True}


@pytest.mark.asyncio
async def test_features_reflect_server_configuration(client, monkeypatch):
    monkeypatch.setattr(api_settings, "telegram_bot_token", None)
    monkeypatch.setattr(api_settings, "telegram_bot_username", "diffmind_bot")
    monkeypatch.setattr(api_settings, "llm_base_url", None)
    monkeypatch.setattr(api_settings, "llm_api_key", None)
    monkeypatch.setattr(api_settings, "llm_model", None)
    monkeypatch.setattr(api_settings, "embedding_base_url", None)
    monkeypatch.setattr(api_settings, "embedding_api_key", None)
    monkeypatch.setattr(api_settings, "embedding_model", None)
    monkeypatch.setattr(api_settings, "password_reset_enabled", False)

    disabled = await client.get("/features")
    assert disabled.status_code == 200
    assert disabled.json() == {
        "telegram_enabled": False,
        "ai_enabled": False,
        "password_reset_enabled": False,
        "semantic_search_enabled": False,
    }

    monkeypatch.setattr(api_settings, "telegram_bot_token", "123456:bot-token")
    monkeypatch.setattr(api_settings, "telegram_bot_username", "")
    blank_username = await client.get("/features")
    assert blank_username.json()["telegram_enabled"] is False

    monkeypatch.setattr(api_settings, "telegram_bot_token", "123456:bot-token")
    monkeypatch.setattr(api_settings, "telegram_bot_username", "diffmind_bot")
    monkeypatch.setattr(api_settings, "llm_base_url", "https://llm.test/v1")
    monkeypatch.setattr(api_settings, "llm_api_key", "test-key")
    monkeypatch.setattr(api_settings, "llm_model", "test-model")
    monkeypatch.setattr(api_settings, "embedding_base_url", "https://embed.test/v1")
    monkeypatch.setattr(api_settings, "embedding_api_key", "test-key")
    monkeypatch.setattr(api_settings, "embedding_model", "test-embedding")
    monkeypatch.setattr(api_settings, "password_reset_enabled", True)

    enabled = await client.get("/features")
    assert enabled.status_code == 200
    assert enabled.json() == {
        "telegram_enabled": True,
        "ai_enabled": True,
        "password_reset_enabled": True,
        "semantic_search_enabled": True,
    }

    # AI is only considered available when all three LLM settings are present.
    monkeypatch.setattr(api_settings, "llm_api_key", "")
    missing_key = await client.get("/features")
    assert missing_key.json()["ai_enabled"] is False
