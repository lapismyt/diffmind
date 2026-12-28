from datetime import UTC, datetime, timedelta
from typing import cast

import httpx
import pyotp
import pytest
from diffmind_api.main import app
from diffmind_api.settings import settings as api_settings
from diffmind_api.totp import create_challenge_token
from diffmind_core.db import RecoveryCode, User
from diffmind_worker.db import async_session_maker
from sqlalchemy import select, update


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as http_client:
        yield http_client


async def register_and_login(client: httpx.AsyncClient, email: str):
    created = await client.post(
        "/auth/register", json={"email": email, "password": "password123"}
    )
    assert created.status_code == 201, created.text
    response = await client.post(
        "/auth/login", json={"email": email, "password": "password123"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body


async def password_login(
    client: httpx.AsyncClient, email: str, password: str = "password123"
):
    return await client.post("/auth/login", json={"email": email, "password": password})


def code_at(secret: str, offset: int) -> str:
    step = int(datetime.now(UTC).timestamp()) // 30 + offset
    return pyotp.hotp.HOTP(secret).at(step)


async def set_last_step(email: str, value: int | None) -> None:
    async with async_session_maker() as session:
        await session.execute(
            update(User).where(User.email == email).values(totp_last_used_step=value)
        )
        await session.commit()


async def get_user(email: str) -> User:
    async with async_session_maker() as session:
        result = await session.execute(select(User).where(User.email == email))
        return result.scalar_one()


async def setup_and_enable(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> tuple[str, list[str]]:
    setup = await client.post("/auth/2fa/setup", headers=headers)
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    enabled = await client.post(
        "/auth/2fa/enable",
        headers=headers,
        json={"code": code_at(secret, -1)},
    )
    assert enabled.status_code == 200, enabled.text
    return cast(str, secret), cast(list[str], enabled.json()["recovery_codes"])


@pytest.mark.asyncio
async def test_totp_setup_enable_login_and_disable(client):
    email = "totp@example.com"
    headers, _ = await register_and_login(client, email)
    me = await client.get("/users/me", headers=headers)
    assert me.json()["totp_enabled"] is False

    no_setup = await client.post(
        "/auth/2fa/enable", headers=headers, json={"code": "123456"}
    )
    assert no_setup.status_code == 400

    secret, recovery_codes = await setup_and_enable(client, headers)
    assert len(recovery_codes) == 10
    assert len(set(recovery_codes)) == 10
    assert all("-" in code and len(code) == 11 for code in recovery_codes)

    user = await get_user(email)
    assert user.totp_enabled_at is not None
    assert user.totp_secret_encrypted is not None
    assert secret not in user.totp_secret_encrypted
    async with async_session_maker() as session:
        stored = (
            (
                await session.execute(
                    select(RecoveryCode).where(RecoveryCode.user_id == user.id)
                )
            )
            .scalars()
            .all()
        )
    assert len(stored) == 10
    assert all(
        code.replace("-", "") not in row.code_hash
        for row in stored
        for code in recovery_codes
    )

    me = await client.get("/users/me", headers=headers)
    assert me.json()["totp_enabled"] is True
    duplicate = await client.post("/auth/2fa/setup", headers=headers)
    assert duplicate.status_code == 409
    duplicate_enable = await client.post(
        "/auth/2fa/enable", headers=headers, json={"code": "123456"}
    )
    assert duplicate_enable.status_code == 409

    client.cookies.clear()
    challenge = await password_login(client, email)
    assert challenge.status_code == 202, challenge.text
    challenge_body = challenge.json()
    assert challenge_body["two_factor_required"] is True
    assert "access_token" not in challenge_body
    assert client.cookies.get("diffmind_refresh") is None
    challenge_token = challenge_body["challenge_token"]

    as_access = await client.get(
        "/users/me", headers={"Authorization": f"Bearer {challenge_token}"}
    )
    assert as_access.status_code == 401

    wrong = await client.post(
        "/auth/login/2fa",
        json={"challenge_token": challenge_token, "code": "000000"},
    )
    assert wrong.status_code == 401

    second = await client.post(
        "/auth/login/2fa",
        json={"challenge_token": challenge_token, "code": code_at(secret, 0)},
    )
    assert second.status_code == 200, second.text
    assert client.cookies.get("diffmind_refresh")
    auth_headers = {"Authorization": f"Bearer {second.json()['access_token']}"}
    assert (await client.get("/users/me", headers=auth_headers)).status_code == 200

    reused_challenge = await client.post(
        "/auth/login/2fa",
        json={"challenge_token": challenge_token, "code": code_at(secret, 0)},
    )
    assert reused_challenge.status_code == 401

    recovery_challenge = (await password_login(client, email)).json()["challenge_token"]
    recovery_login = await client.post(
        "/auth/login/2fa",
        json={"challenge_token": recovery_challenge, "code": recovery_codes[0]},
    )
    assert recovery_login.status_code == 200, recovery_login.text

    reused_recovery_challenge = (await password_login(client, email)).json()[
        "challenge_token"
    ]
    reused_recovery = await client.post(
        "/auth/login/2fa",
        json={
            "challenge_token": reused_recovery_challenge,
            "code": recovery_codes[0],
        },
    )
    assert reused_recovery.status_code == 401

    disable_headers = {
        "Authorization": f"Bearer {recovery_login.json()['access_token']}"
    }
    wrong_password = await client.post(
        "/auth/2fa/disable",
        headers=disable_headers,
        json={"password": "wrong-password", "code": recovery_codes[1]},
    )
    assert wrong_password.status_code == 400
    wrong_code = await client.post(
        "/auth/2fa/disable",
        headers=disable_headers,
        json={"password": "password123", "code": "ZZZZZ-ZZZZZ"},
    )
    assert wrong_code.status_code == 400
    disabled = await client.post(
        "/auth/2fa/disable",
        headers=disable_headers,
        json={"password": "password123", "code": recovery_codes[1]},
    )
    assert disabled.status_code == 204, disabled.text

    me = await client.get("/users/me", headers=disable_headers)
    assert me.json()["totp_enabled"] is False
    user = await get_user(email)
    assert user.totp_secret_encrypted is None
    assert user.totp_enabled_at is None
    assert user.totp_last_used_step is None
    async with async_session_maker() as session:
        remaining = (
            (
                await session.execute(
                    select(RecoveryCode).where(RecoveryCode.user_id == user.id)
                )
            )
            .scalars()
            .all()
        )
    assert remaining == []

    direct = await password_login(client, email)
    assert direct.status_code == 200
    assert "access_token" in direct.json()


@pytest.mark.asyncio
async def test_totp_replay_protection_and_invalid_challenges(client):
    email = "replay@example.com"
    headers, _ = await register_and_login(client, email)
    secret, _ = await setup_and_enable(client, headers)

    client.cookies.clear()
    first = await password_login(client, email)
    challenge_token = first.json()["challenge_token"]
    ok = await client.post(
        "/auth/login/2fa",
        json={"challenge_token": challenge_token, "code": code_at(secret, 0)},
    )
    assert ok.status_code == 200, ok.text

    second = await password_login(client, email)
    replay = await client.post(
        "/auth/login/2fa",
        json={
            "challenge_token": second.json()["challenge_token"],
            "code": code_at(secret, 0),
        },
    )
    assert replay.status_code == 401

    invalid_token = await client.post(
        "/auth/login/2fa",
        json={"challenge_token": "not-a-valid-token", "code": "123456"},
    )
    assert invalid_token.status_code == 401

    access_as_challenge = await client.post(
        "/auth/login/2fa",
        json={
            "challenge_token": ok.json()["access_token"],
            "code": code_at(secret, 1),
        },
    )
    assert access_as_challenge.status_code == 401

    expired = await create_challenge_token(
        (await get_user(email)).id,
        now=datetime.now(UTC) - timedelta(minutes=10),
    )
    expired_response = await client.post(
        "/auth/login/2fa",
        json={"challenge_token": expired, "code": code_at(secret, 1)},
    )
    assert expired_response.status_code == 401


@pytest.mark.asyncio
async def test_totp_regenerate_codes_and_password_change_keeps_second_factor(client):
    email = "regen@example.com"
    headers, _ = await register_and_login(client, email)
    secret, recovery_codes = await setup_and_enable(client, headers)

    wrong = await client.post(
        "/auth/2fa/recovery-codes/regenerate",
        headers=headers,
        json={"password": "wrong-password", "code": code_at(secret, 0)},
    )
    assert wrong.status_code == 400

    regenerated = await client.post(
        "/auth/2fa/recovery-codes/regenerate",
        headers=headers,
        json={"password": "password123", "code": code_at(secret, 0)},
    )
    assert regenerated.status_code == 200, regenerated.text
    new_codes = regenerated.json()["recovery_codes"]
    assert len(new_codes) == 10
    assert set(new_codes).isdisjoint(recovery_codes)

    client.cookies.clear()
    old_code_challenge = (await password_login(client, email)).json()["challenge_token"]
    old_code = await client.post(
        "/auth/login/2fa",
        json={"challenge_token": old_code_challenge, "code": recovery_codes[0]},
    )
    assert old_code.status_code == 401
    new_code_challenge = (await password_login(client, email)).json()["challenge_token"]
    new_code = await client.post(
        "/auth/login/2fa",
        json={"challenge_token": new_code_challenge, "code": new_codes[0]},
    )
    assert new_code.status_code == 200, new_code.text

    login_headers = {"Authorization": f"Bearer {new_code.json()['access_token']}"}
    changed = await client.post(
        "/auth/password/change",
        headers=login_headers,
        json={
            "current_password": "password123",
            "new_password": "newpassword123",
        },
    )
    assert changed.status_code == 204, changed.text

    old_password = await password_login(client, email)
    assert old_password.status_code == 401
    new_password = await password_login(client, email, "newpassword123")
    assert new_password.status_code == 202
    assert new_password.json()["two_factor_required"] is True
    assert "access_token" not in new_password.json()


@pytest.mark.asyncio
async def test_totp_login_rate_limit(client, monkeypatch):
    monkeypatch.setattr(api_settings, "rate_limit_2fa_per_user_per_minute", 2)
    monkeypatch.setattr(api_settings, "rate_limit_2fa_per_ip_per_minute", 100)
    email = "ratelimit2fa@example.com"
    headers, _ = await register_and_login(client, email)
    secret, _ = await setup_and_enable(client, headers)
    client.cookies.clear()
    challenge_token = (await password_login(client, email)).json()["challenge_token"]

    for _ in range(2):
        failed = await client.post(
            "/auth/login/2fa",
            json={"challenge_token": challenge_token, "code": "000000"},
        )
        assert failed.status_code == 401
    limited = await client.post(
        "/auth/login/2fa",
        json={"challenge_token": challenge_token, "code": code_at(secret, 0)},
    )
    assert limited.status_code == 429


@pytest.mark.asyncio
async def test_trusted_device_skips_2fa_and_password_change_revokes_it(client):
    email = "trusted-device@example.com"
    headers, _ = await register_and_login(client, email)
    secret, _ = await setup_and_enable(client, headers)

    client.cookies.clear()
    challenge = await password_login(client, email)
    assert challenge.status_code == 202
    challenge_token = challenge.json()["challenge_token"]
    verified = await client.post(
        "/auth/login/2fa",
        json={
            "challenge_token": challenge_token,
            "code": code_at(secret, 0),
            "trust_device": True,
        },
    )
    assert verified.status_code == 200, verified.text
    trusted_cookie = client.cookies.get("diffmind_trusted_device")
    assert trusted_cookie

    from diffmind_core.db import TrustedDevice

    async with async_session_maker() as session:
        devices = (await session.execute(select(TrustedDevice))).scalars().all()
    assert len(devices) == 1
    assert devices[0].token_hash != trusted_cookie
    assert trusted_cookie not in devices[0].token_hash

    # A later login with the trusted cookie skips the 2FA challenge.
    client.cookies.delete("diffmind_refresh")
    second_login = await password_login(client, email)
    assert second_login.status_code == 200, second_login.text
    assert "access_token" in second_login.json()
    access_token = second_login.json()["access_token"]
    new_headers = {"Authorization": f"Bearer {access_token}"}

    listed = await client.get("/auth/2fa/trusted-devices", headers=new_headers)
    assert listed.status_code == 200, listed.text
    assert len(listed.json()) == 1
    assert listed.json()[0]["user_agent"] is not None

    changed = await client.post(
        "/auth/password/change",
        headers=new_headers,
        json={
            "current_password": "password123",
            "new_password": "new-password-123",
        },
    )
    assert changed.status_code == 204, changed.text
    assert client.cookies.get("diffmind_trusted_device") is None
    async with async_session_maker() as session:
        remaining = (await session.execute(select(TrustedDevice))).scalars().all()
    assert remaining == []

    client.cookies.clear()
    challenge_again = await password_login(client, email, "new-password-123")
    assert challenge_again.status_code == 202


@pytest.mark.asyncio
async def test_revoke_trusted_devices_endpoint(client):
    email = "revoke-trusted@example.com"
    headers, _ = await register_and_login(client, email)
    secret, _ = await setup_and_enable(client, headers)
    client.cookies.clear()
    challenge = await password_login(client, email)
    verified = await client.post(
        "/auth/login/2fa",
        json={
            "challenge_token": challenge.json()["challenge_token"],
            "code": code_at(secret, 0),
            "trust_device": True,
        },
    )
    assert verified.status_code == 200, verified.text
    access_headers = {"Authorization": f"Bearer {verified.json()['access_token']}"}
    assert client.cookies.get("diffmind_trusted_device") is not None

    revoked = await client.delete("/auth/2fa/trusted-devices", headers=access_headers)
    assert revoked.status_code == 204
    assert client.cookies.get("diffmind_trusted_device") is None
    listed = await client.get("/auth/2fa/trusted-devices", headers=access_headers)
    assert listed.json() == []

    client.cookies.delete("diffmind_refresh")
    challenge_again = await password_login(client, email)
    assert challenge_again.status_code == 202
