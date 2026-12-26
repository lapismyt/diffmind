import hashlib

import httpx
import pytest
from diffmind_api import password_security
from diffmind_api.main import app
from diffmind_api.routers import auth as auth_router
from diffmind_api.security import DUMMY_PASSWORD_HASH
from diffmind_api.settings import settings as api_settings
from fastapi import HTTPException


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setattr(api_settings, "email_verification_enabled", False)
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


class _FakeResponse:
    def __init__(self, text: str, status_code: int = 200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "error",
                request=httpx.Request("GET", "https://test"),
                response=httpx.Response(self.status_code),
            )


@pytest.mark.asyncio
async def test_hibp_rejects_breached_password(monkeypatch):
    password = "password123"
    digest = hashlib.sha1(password.encode()).hexdigest().upper()  # noqa: S324
    prefix, suffix = digest[:5], digest[5:]
    seen: list[str] = []

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, headers=None):
            seen.append(url)
            return _FakeResponse(
                f"0000000000000000000000000000000000A:3\n{suffix}:42\n"
            )

    monkeypatch.setattr(api_settings, "password_breach_check_enabled", True)
    monkeypatch.setattr(password_security.httpx, "AsyncClient", FakeClient)

    with pytest.raises(HTTPException) as exc:
        await password_security.ensure_password_not_breached(password)
    assert exc.value.status_code == 400
    assert "data breach" in exc.value.detail
    assert seen == [f"https://api.pwnedpasswords.com/range/{prefix}"]


@pytest.mark.asyncio
async def test_hibp_allows_safe_password_and_fails_open(monkeypatch):
    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, headers=None):
            return _FakeResponse("0000000000000000000000000000000000A:3\n")

    monkeypatch.setattr(api_settings, "password_breach_check_enabled", True)
    monkeypatch.setattr(password_security.httpx, "AsyncClient", FakeClient)
    await password_security.ensure_password_not_breached("unique-safe-password")

    class BrokenClient(FakeClient):
        async def get(self, url, headers=None):
            raise httpx.ConnectError("network down")

    monkeypatch.setattr(password_security.httpx, "AsyncClient", BrokenClient)
    # Fail-open: a third-party outage must not block password changes.
    await password_security.ensure_password_not_breached("unique-safe-password")


@pytest.mark.asyncio
async def test_registration_invokes_breach_check(client, monkeypatch):
    async def reject(password: str) -> None:
        raise HTTPException(status_code=400, detail="breached")

    monkeypatch.setattr(
        "diffmind_api.routers.auth.ensure_password_not_breached", reject
    )
    response = await client.post(
        "/auth/register",
        json={"email": "breach@example.com", "password": "password123"},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "breached"


@pytest.mark.asyncio
async def test_unknown_account_login_verifies_dummy_hash(client, monkeypatch):
    calls: list[str] = []
    original = auth_router.verify_password

    def spy(password: str, password_hash: str) -> bool:
        calls.append(password_hash)
        return original(password, password_hash)

    monkeypatch.setattr(auth_router, "verify_password", spy)
    response = await client.post(
        "/auth/login",
        json={"email": "missing@example.com", "password": "password123"},
    )
    assert response.status_code == 401
    assert calls == [DUMMY_PASSWORD_HASH]


@pytest.mark.asyncio
async def test_password_change_is_rate_limited(client, monkeypatch):
    headers = await register_and_login(client, "changeme@example.com")
    monkeypatch.setattr(
        api_settings, "rate_limit_password_change_per_user_per_minute", 1
    )
    payload = {
        "current_password": "wrong-password",
        "new_password": "newpassword123",
    }
    first = await client.post("/auth/password/change", headers=headers, json=payload)
    second = await client.post("/auth/password/change", headers=headers, json=payload)
    assert first.status_code == 400
    assert second.status_code == 429
    assert int(second.headers["Retry-After"]) > 0


@pytest.mark.asyncio
async def test_sessions_list_and_revoke(client):
    headers = await register_and_login(client, "sessions@example.com")
    # Second login creates another session; the latest one is current.
    second = await client.post(
        "/auth/login",
        json={"email": "sessions@example.com", "password": "password123"},
    )
    assert second.status_code == 200
    headers = {"Authorization": f"Bearer {second.json()['access_token']}"}

    listing = await client.get("/auth/sessions", headers=headers)
    assert listing.status_code == 200, listing.text
    sessions = listing.json()
    assert len(sessions) == 2
    current = [item for item in sessions if item["is_current"]]
    assert len(current) == 1
    other = next(item for item in sessions if not item["is_current"])
    assert "token_hash" not in other

    # Another user cannot revoke someone else's session.
    other_headers = await register_and_login(client, "sessions-other@example.com")
    forbidden = await client.delete(
        f"/auth/sessions/{other['id']}", headers=other_headers
    )
    assert forbidden.status_code == 404

    revoked = await client.delete(f"/auth/sessions/{other['id']}", headers=headers)
    assert revoked.status_code == 204
    remaining = (await client.get("/auth/sessions", headers=headers)).json()
    assert len(remaining) == 1
    assert remaining[0]["is_current"] is True

    # Revoking the current session invalidates its access token.
    current_id = remaining[0]["id"]
    self_revoke = await client.delete(f"/auth/sessions/{current_id}", headers=headers)
    assert self_revoke.status_code == 204
    assert "set-cookie" in self_revoke.headers
    after = await client.get("/auth/sessions", headers=headers)
    assert after.status_code == 401


@pytest.mark.asyncio
async def test_revoke_all_other_sessions_keeps_current(client):
    await register_and_login(client, "others@example.com")
    second = await client.post(
        "/auth/login",
        json={"email": "others@example.com", "password": "password123"},
    )
    headers = {"Authorization": f"Bearer {second.json()['access_token']}"}
    revoke = await client.delete("/auth/sessions", headers=headers)
    assert revoke.status_code == 204
    sessions = (await client.get("/auth/sessions", headers=headers)).json()
    assert len(sessions) == 1
    assert sessions[0]["is_current"] is True


@pytest.mark.asyncio
async def test_update_timezone(client):
    headers = await register_and_login(client, "timezone@example.com")
    updated = await client.patch(
        "/users/me", headers=headers, json={"timezone": "Europe/Moscow"}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["timezone"] == "Europe/Moscow"
    me = await client.get("/users/me", headers=headers)
    assert me.json()["timezone"] == "Europe/Moscow"

    invalid = await client.patch(
        "/users/me", headers=headers, json={"timezone": "Mars/Olympus"}
    )
    assert invalid.status_code == 422
    assert "Unknown time zone" in invalid.json()["detail"]


@pytest.mark.asyncio
async def test_delete_account_requires_password_and_cascades(client):
    headers = await register_and_login(client, "delete-me@example.com")
    await client.post(
        "/pages",
        headers=headers,
        json={"url": "https://example.com/delete-me", "selector": "#content"},
    )

    wrong = await client.request(
        "DELETE",
        "/users/me",
        headers=headers,
        json={"password": "wrong-password"},
    )
    assert wrong.status_code == 400
    assert (await client.get("/pages", headers=headers)).status_code == 200

    deleted = await client.request(
        "DELETE",
        "/users/me",
        headers=headers,
        json={"password": "password123"},
    )
    assert deleted.status_code == 204
    assert "set-cookie" in deleted.headers

    gone = await client.get("/users/me", headers=headers)
    assert gone.status_code == 401
    login = await client.post(
        "/auth/login",
        json={"email": "delete-me@example.com", "password": "password123"},
    )
    assert login.status_code == 401
    refresh = await client.post("/auth/refresh")
    assert refresh.status_code == 401

    # The same email can be registered again with a clean account.
    fresh = await register_and_login(client, "delete-me@example.com")
    pages = await client.get("/pages", headers=fresh)
    assert pages.status_code == 200
    assert pages.json() == []
