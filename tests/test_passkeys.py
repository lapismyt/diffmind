import base64
import hashlib
import json

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from diffmind_api.main import app
from diffmind_core.db import AuditEvent, WebAuthnCredential
from diffmind_worker.db import async_session_maker
from sqlalchemy import select


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def cbor_uint(value: int) -> bytes:
    if value < 24:
        return bytes([value])
    if value < 256:
        return bytes([24, value])
    if value < 65536:
        return bytes([25]) + value.to_bytes(2, "big")
    return bytes([26]) + value.to_bytes(4, "big")


def cbor_bytes(data: bytes) -> bytes:
    return (
        bytes([0x40]) + cbor_uint(len(data))
        if len(data) < 24
        else b"\x58" + bytes([len(data)]) + data
    )


def cbor_text(text: str) -> bytes:
    raw = text.encode()
    if len(raw) < 24:
        return bytes([0x60 + len(raw)]) + raw
    return b"\x78" + bytes([len(raw)]) + raw


def cbor_map(entries: list[tuple[bytes, bytes]]) -> bytes:
    assert len(entries) < 24
    return bytes([0xA0 + len(entries)]) + b"".join(k + v for k, v in entries)


def cbor_int(value: int) -> bytes:
    if value >= 0:
        return cbor_uint(value)
    encoded = -1 - value
    if encoded < 24:
        return bytes([0x20 | encoded])
    return bytes([0x39]) + encoded.to_bytes(2, "big")


def make_client_data(ceremony: str, challenge: str, origin: str) -> str:
    return b64u(
        json.dumps(
            {"type": ceremony, "challenge": challenge, "origin": origin}
        ).encode()
    )


def cose_ec2_key(public_key: ec.EllipticCurvePublicKey) -> bytes:
    numbers = public_key.public_numbers()
    x = numbers.x.to_bytes(32, "big")
    y = numbers.y.to_bytes(32, "big")
    return cbor_map(
        [
            (cbor_int(1), cbor_int(2)),
            (cbor_int(3), cbor_int(-7)),
            (cbor_int(-1), cbor_int(1)),
            (cbor_int(-2), cbor_bytes(x)),
            (cbor_int(-3), cbor_bytes(y)),
        ]
    )


def make_attestation(
    rp_id: str, credential_id: bytes, public_key: ec.EllipticCurvePublicKey
) -> str:
    rp_hash = hashlib.sha256(rp_id.encode()).digest()
    flags = bytes([0x45])
    sign_count = (0).to_bytes(4, "big")
    aaguid = bytes(16)
    cred_len = len(credential_id).to_bytes(2, "big")
    auth_data = (
        rp_hash
        + flags
        + sign_count
        + aaguid
        + cred_len
        + credential_id
        + cose_ec2_key(public_key)
    )
    attestation = cbor_map(
        [
            (cbor_text("fmt"), cbor_text("none")),
            (cbor_text("attStmt"), cbor_map([])),
            (cbor_text("authData"), cbor_bytes(auth_data)),
        ]
    )
    return b64u(attestation)


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as http_client:
        yield http_client


@pytest.mark.asyncio
async def test_passkey_registration_and_login(client):
    email = "passkey@example.com"
    registered = await client.post(
        "/auth/register", json={"email": email, "password": "password123"}
    )
    assert registered.status_code == 201, registered.text
    login = await client.post(
        "/auth/login", json={"email": email, "password": "password123"}
    )
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    options = await client.post("/auth/passkeys/register/options", headers=headers)
    assert options.status_code == 200, options.text
    option_body = options.json()
    challenge = option_body["challenge"]
    rp_id = option_body["rp"]["id"]
    assert rp_id == "localhost"
    origin = "http://localhost:8080"

    private_key = ec.generate_private_key(ec.SECP256R1())
    credential_id = b"credential-id-1"
    client_data = make_client_data("webauthn.create", challenge, origin)
    register = await client.post(
        "/auth/passkeys/register/verify",
        headers=headers,
        json={
            "name": "Laptop",
            "password": "password123",
            "credential": {
                "id": b64u(credential_id),
                "rawId": b64u(credential_id),
                "type": "public-key",
                "response": {
                    "clientDataJSON": client_data,
                    "attestationObject": make_attestation(
                        rp_id, credential_id, private_key.public_key()
                    ),
                },
            },
        },
    )
    assert register.status_code == 200, register.text
    passkey = register.json()
    assert passkey["name"] == "Laptop"
    passkey_id = passkey["id"]

    listed = await client.get("/auth/passkeys", headers=headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [passkey_id]

    async with async_session_maker() as session:
        events = (
            (
                await session.execute(
                    select(AuditEvent.event).where(
                        AuditEvent.user_id == registered.json()["id"]
                    )
                )
            )
            .scalars()
            .all()
        )
    assert "passkey_registered" in events

    # Registering the same credential again is rejected.
    replay_options = await client.post(
        "/auth/passkeys/register/options", headers=headers
    )
    replay_challenge = replay_options.json()["challenge"]
    duplicate = await client.post(
        "/auth/passkeys/register/verify",
        headers=headers,
        json={
            "name": "Duplicate",
            "password": "password123",
            "credential": {
                "id": b64u(credential_id),
                "rawId": b64u(credential_id),
                "type": "public-key",
                "response": {
                    "clientDataJSON": make_client_data(
                        "webauthn.create", replay_challenge, origin
                    ),
                    "attestationObject": make_attestation(
                        rp_id, credential_id, private_key.public_key()
                    ),
                },
            },
        },
    )
    assert duplicate.status_code == 409

    # Passkey login: wrong origin fails, valid signature succeeds.
    login_options = await client.post(
        "/auth/passkeys/login/options", json={"email": email}
    )
    assert login_options.status_code == 200, login_options.text
    login_body = login_options.json()
    assert login_body["allowCredentials"][0]["id"] == b64u(credential_id)

    bad_client_data = make_client_data(
        "webauthn.get", login_body["challenge"], "https://evil.example"
    )
    auth_data = (
        hashlib.sha256(rp_id.encode()).digest() + bytes([0x05]) + (1).to_bytes(4, "big")
    )
    signature = private_key.sign(
        auth_data
        + hashlib.sha256(base64.urlsafe_b64decode(bad_client_data + "==")).digest(),
        ec.ECDSA(hashes.SHA256()),
    )
    bad_login = await client.post(
        "/auth/passkeys/login/verify",
        json={
            "credential": {
                "id": b64u(credential_id),
                "rawId": b64u(credential_id),
                "type": "public-key",
                "response": {
                    "clientDataJSON": bad_client_data,
                    "authenticatorData": b64u(auth_data),
                    "signature": b64u(signature),
                },
            }
        },
    )
    assert bad_login.status_code == 401

    login_options = await client.post(
        "/auth/passkeys/login/options", json={"email": email}
    )
    challenge = login_options.json()["challenge"]
    good_client_data = make_client_data("webauthn.get", challenge, origin)
    auth_data = (
        hashlib.sha256(rp_id.encode()).digest() + bytes([0x05]) + (2).to_bytes(4, "big")
    )
    client_data_raw = base64.urlsafe_b64decode(good_client_data + "==")
    signature = private_key.sign(
        auth_data + hashlib.sha256(client_data_raw).digest(),
        ec.ECDSA(hashes.SHA256()),
    )
    verified = await client.post(
        "/auth/passkeys/login/verify",
        json={
            "credential": {
                "id": b64u(credential_id),
                "rawId": b64u(credential_id),
                "type": "public-key",
                "response": {
                    "clientDataJSON": good_client_data,
                    "authenticatorData": b64u(auth_data),
                    "signature": b64u(signature),
                },
            }
        },
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["access_token"]
    assert "diffmind_refresh" in verified.cookies

    # Unknown email login options succeed without leaking credentials.
    unknown = await client.post(
        "/auth/passkeys/login/options", json={"email": "nobody@example.com"}
    )
    assert unknown.status_code == 200
    assert unknown.json()["allowCredentials"] == []

    async with async_session_maker() as session:
        stored = await session.get(WebAuthnCredential, passkey_id)
        assert stored is not None
        assert stored.sign_count == 2

    deleted = await client.request(
        "DELETE",
        f"/auth/passkeys/{passkey_id}",
        headers=headers,
        json={"password": "password123"},
    )
    assert deleted.status_code == 204
    assert (await client.get("/auth/passkeys", headers=headers)).json() == []
    assert (
        await client.request(
            "DELETE",
            f"/auth/passkeys/{passkey_id}",
            headers=headers,
            json={"password": "password123"},
        )
    ).status_code == 404
    assert (await client.get("/auth/passkeys")).status_code == 401


@pytest.mark.asyncio
async def test_passkey_security_checks(client):
    email = "passkey-sec@example.com"
    await client.post(
        "/auth/register", json={"email": email, "password": "password123"}
    )
    login = await client.post(
        "/auth/login", json={"email": email, "password": "password123"}
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    options = await client.post("/auth/passkeys/register/options", headers=headers)
    option_body = options.json()
    challenge = option_body["challenge"]
    rp_id = option_body["rp"]["id"]
    origin = "http://localhost:8080"
    private_key = ec.generate_private_key(ec.SECP256R1())
    credential_id = b"credential-sec-1"
    client_data = make_client_data("webauthn.create", challenge, origin)
    attestation = make_attestation(rp_id, credential_id, private_key.public_key())
    payload = {
        "name": "Security key",
        "password": "wrong-password",
        "credential": {
            "id": b64u(credential_id),
            "rawId": b64u(credential_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": client_data,
                "attestationObject": attestation,
            },
        },
    }
    wrong = await client.post(
        "/auth/passkeys/register/verify", headers=headers, json=payload
    )
    assert wrong.status_code == 400

    payload["password"] = "password123"
    registered = await client.post(
        "/auth/passkeys/register/verify", headers=headers, json=payload
    )
    assert registered.status_code == 200, registered.text
    passkey_id = registered.json()["id"]

    # Challenge replay is rejected.
    replay = await client.post(
        "/auth/passkeys/register/verify", headers=headers, json=payload
    )
    assert replay.status_code == 400

    # Deletion requires the current password.
    wrong_delete = await client.request(
        "DELETE",
        f"/auth/passkeys/{passkey_id}",
        headers=headers,
        json={"password": "wrong"},
    )
    assert wrong_delete.status_code == 400


@pytest.mark.asyncio
async def test_passkey_login_rejects_replayed_and_regressed_counter(client):
    email = "passkey-counter@example.com"
    await client.post(
        "/auth/register", json={"email": email, "password": "password123"}
    )
    login = await client.post(
        "/auth/login", json={"email": email, "password": "password123"}
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    options = await client.post("/auth/passkeys/register/options", headers=headers)
    rp_id = options.json()["rp"]["id"]
    origin = "http://localhost:8080"
    private_key = ec.generate_private_key(ec.SECP256R1())
    credential_id = b"credential-counter-1"
    register = await client.post(
        "/auth/passkeys/register/verify",
        headers=headers,
        json={
            "name": "Counter",
            "password": "password123",
            "credential": {
                "id": b64u(credential_id),
                "rawId": b64u(credential_id),
                "type": "public-key",
                "response": {
                    "clientDataJSON": make_client_data(
                        "webauthn.create", options.json()["challenge"], origin
                    ),
                    "attestationObject": make_attestation(
                        rp_id, credential_id, private_key.public_key()
                    ),
                },
            },
        },
    )
    assert register.status_code == 200, register.text

    async def login_with(counter: int):
        login_options = await client.post(
            "/auth/passkeys/login/options", json={"email": email}
        )
        challenge = login_options.json()["challenge"]
        client_data = make_client_data("webauthn.get", challenge, origin)
        auth_data = (
            hashlib.sha256(rp_id.encode()).digest()
            + bytes([0x05])
            + counter.to_bytes(4, "big")
        )
        raw_client_data = base64.urlsafe_b64decode(client_data + "==")
        signature = private_key.sign(
            auth_data + hashlib.sha256(raw_client_data).digest(),
            ec.ECDSA(hashes.SHA256()),
        )
        return await client.post(
            "/auth/passkeys/login/verify",
            json={
                "credential": {
                    "id": b64u(credential_id),
                    "rawId": b64u(credential_id),
                    "type": "public-key",
                    "response": {
                        "clientDataJSON": client_data,
                        "authenticatorData": b64u(auth_data),
                        "signature": b64u(signature),
                    },
                }
            },
        )

    assert (await login_with(5)).status_code == 200
    # Replaying or resetting the stored counter is rejected.
    assert (await login_with(5)).status_code == 401
    assert (await login_with(0)).status_code == 401


@pytest.mark.asyncio
async def test_password_change_revokes_passkeys(client):
    email = "passkey-reset@example.com"
    await client.post(
        "/auth/register", json={"email": email, "password": "password123"}
    )
    login = await client.post(
        "/auth/login", json={"email": email, "password": "password123"}
    )
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    options = await client.post("/auth/passkeys/register/options", headers=headers)
    rp_id = options.json()["rp"]["id"]
    origin = "http://localhost:8080"
    private_key = ec.generate_private_key(ec.SECP256R1())
    credential_id = b"credential-revoke-1"
    registered = await client.post(
        "/auth/passkeys/register/verify",
        headers=headers,
        json={
            "name": "Reset me",
            "password": "password123",
            "credential": {
                "id": b64u(credential_id),
                "rawId": b64u(credential_id),
                "type": "public-key",
                "response": {
                    "clientDataJSON": make_client_data(
                        "webauthn.create", options.json()["challenge"], origin
                    ),
                    "attestationObject": make_attestation(
                        rp_id, credential_id, private_key.public_key()
                    ),
                },
            },
        },
    )
    assert registered.status_code == 200, registered.text
    changed = await client.post(
        "/auth/password/change",
        headers=headers,
        json={"current_password": "password123", "new_password": "password456"},
    )
    assert changed.status_code == 204, changed.text
    login2 = await client.post(
        "/auth/login", json={"email": email, "password": "password456"}
    )
    headers2 = {"Authorization": f"Bearer {login2.json()['access_token']}"}
    listed = await client.get("/auth/passkeys", headers=headers2)
    assert listed.status_code == 200
    assert listed.json() == []


def test_cbor_depth_limit():
    from diffmind_api.webauthn import WebAuthnError, decode_cbor

    payload = b"\x81" * 20 + b"\x00"
    with pytest.raises(WebAuthnError):
        decode_cbor(payload)
