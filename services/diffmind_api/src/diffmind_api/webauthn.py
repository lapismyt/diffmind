import base64
import hashlib
import json
import os
import struct
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from redis.exceptions import RedisError

from diffmind_api.redis_client import redis
from diffmind_api.settings import settings

CHALLENGE_KEY_PREFIX = "diffmind:webauthn"
MAX_CBOR_DEPTH = 16
MAX_CBOR_ITEMS = 1024


class WebAuthnError(Exception):
    """Raised when a WebAuthn payload cannot be verified."""


class WebAuthnUnavailableError(WebAuthnError):
    """Raised when the challenge store is unavailable."""


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64url_decode(value: str) -> bytes:
    if not isinstance(value, str) or not value or len(value) > 131072:
        raise WebAuthnError("Invalid base64url value")
    padding_needed = (-len(value)) % 4
    try:
        return base64.urlsafe_b64decode(value + "=" * padding_needed)
    except (ValueError, TypeError) as exc:
        raise WebAuthnError("Invalid base64url value") from exc


def rp_details() -> tuple[str, str, str]:
    """Return (rp_id, rp_name, expected_origin)."""
    frontend = settings.frontend_url
    parsed = urlsplit(frontend)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise WebAuthnError("FRONTEND_URL is not a valid URL")
    origin = f"{parsed.scheme}://{parsed.netloc}"
    rp_id = settings.webauthn_rp_id or parsed.hostname
    return rp_id, settings.webauthn_rp_name, origin


def _challenge_key(kind: str, challenge: str) -> str:
    return f"{CHALLENGE_KEY_PREFIX}:{kind}:{challenge}"


async def store_challenge(kind: str, challenge: str, user_id: int) -> None:
    try:
        await redis.set(
            _challenge_key(kind, challenge),
            str(user_id),
            ex=settings.webauthn_challenge_ttl_seconds,
        )
    except RedisError as exc:
        raise WebAuthnUnavailableError(
            "Passkey verification is temporarily unavailable"
        ) from exc


async def consume_challenge(kind: str, challenge: str) -> int | None:
    try:
        stored = await redis.getdel(_challenge_key(kind, challenge))
    except RedisError as exc:
        raise WebAuthnUnavailableError(
            "Passkey verification is temporarily unavailable"
        ) from exc
    if stored is None:
        return None
    try:
        return int(stored)
    except ValueError:
        return None


def new_challenge() -> str:
    return b64url_encode(os.urandom(32))


class _CborReader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.offset = 0
        self.items = 0
        self.depth = 0

    def _take(self, count: int) -> bytes:
        end = self.offset + count
        if end > len(self.data):
            raise WebAuthnError("Truncated CBOR data")
        chunk = self.data[self.offset : end]
        self.offset = end
        return chunk

    def _length(self, additional: int) -> int:
        if additional < 24:
            return additional
        if additional == 24:
            return self._take(1)[0]
        if additional == 25:
            return int.from_bytes(self._take(2), "big")
        if additional == 26:
            return int.from_bytes(self._take(4), "big")
        if additional == 27:
            return int.from_bytes(self._take(8), "big")
        raise WebAuthnError("Indefinite or reserved CBOR length")

    def _item(self) -> Any:
        if self.depth > MAX_CBOR_DEPTH:
            raise WebAuthnError("CBOR payload is nested too deeply")
        if self.items >= MAX_CBOR_ITEMS:
            raise WebAuthnError("CBOR payload has too many items")
        initial = self._take(1)[0]
        major = initial >> 5
        additional = initial & 0x1F
        if major == 0:
            return self._length(additional)
        if major == 1:
            return -1 - self._length(additional)
        if major == 2:
            return self._take(self._length(additional))
        if major == 3:
            return self._take(self._length(additional)).decode("utf-8")
        if major == 4:
            length = self._length(additional)
            if length > MAX_CBOR_ITEMS:
                raise WebAuthnError("CBOR array is too large")
            self.items += length
            self.depth += 1
            try:
                return [self._item() for _ in range(length)]
            finally:
                self.depth -= 1
        if major == 5:
            length = self._length(additional)
            if length > MAX_CBOR_ITEMS:
                raise WebAuthnError("CBOR map is too large")
            self.items += length
            result: dict[Any, Any] = {}
            self.depth += 1
            try:
                for _ in range(length):
                    key = self._item()
                    if not isinstance(key, (int, str)):
                        raise WebAuthnError("Unsupported CBOR map key")
                    result[key] = self._item()
            finally:
                self.depth -= 1
            return result
        if major == 6:
            self._length(additional)
            return self._item()
        if major == 7:
            if additional == 20:
                return False
            if additional == 21:
                return True
            if additional in (22, 23):
                return None
            if additional == 26:
                return struct.unpack(">f", self._take(4))[0]
            if additional == 27:
                return struct.unpack(">d", self._take(8))[0]
        raise WebAuthnError("Unsupported CBOR value")


def decode_cbor(data: bytes) -> Any:
    reader = _CborReader(data)
    value = reader._item()  # noqa: SLF001 - local reader implementation
    if reader.offset != len(data):
        raise WebAuthnError("Trailing bytes in CBOR payload")
    return value


def _parse_client_data(
    encoded: str, expected_type: str, expected_origin: str
) -> tuple[dict[str, Any], str]:
    try:
        raw = b64url_decode(encoded)
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, WebAuthnError) as exc:
        raise WebAuthnError("Invalid client data") from exc
    if not isinstance(data, dict):
        raise WebAuthnError("Invalid client data")
    if data.get("type") != expected_type:
        raise WebAuthnError("Unexpected WebAuthn ceremony type")
    if data.get("challenge") not in (None, "") and not isinstance(
        data.get("challenge"), str
    ):
        raise WebAuthnError("Invalid WebAuthn challenge")
    origin = data.get("origin")
    if not isinstance(origin, str) or origin != expected_origin:
        raise WebAuthnError("Unexpected WebAuthn origin")
    if data.get("crossOrigin"):
        raise WebAuthnError("Cross-origin WebAuthn is not allowed")
    challenge = data.get("challenge")
    if not isinstance(challenge, str) or not challenge:
        raise WebAuthnError("Missing WebAuthn challenge")
    return data, challenge


@dataclass
class ParsedAuthenticatorData:
    rp_id_hash: bytes
    flags: int
    sign_count: int
    credential_id: str | None = None
    public_key_pem: str | None = None
    algorithm: str | None = None
    aaguid: str | None = None


def _parse_cose_key(key_data: bytes) -> tuple[str, str]:
    key = decode_cbor(key_data)
    if not isinstance(key, dict):
        raise WebAuthnError("Unsupported credential public key")
    kty = key.get(1)
    alg = key.get(3)
    if kty == 2 and alg == -7:
        crv = key.get(-1)
        x = key.get(-2)
        y = key.get(-3)
        if crv != 1 or not isinstance(x, bytes) or not isinstance(y, bytes):
            raise WebAuthnError("Unsupported EC credential key")
        try:
            public_key = ec.EllipticCurvePublicNumbers(
                int.from_bytes(x, "big"),
                int.from_bytes(y, "big"),
                ec.SECP256R1(),
            ).public_key()
        except ValueError as exc:
            raise WebAuthnError("Invalid EC credential key") from exc
        pem = public_key.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("ascii")
        return pem, "ES256"
    if kty == 3 and alg == -257:
        n = key.get(-1)
        e = key.get(-2)
        if not isinstance(n, bytes) or not isinstance(e, bytes):
            raise WebAuthnError("Unsupported RSA credential key")
        try:
            public_key = rsa.RSAPublicNumbers(
                int.from_bytes(e, "big"), int.from_bytes(n, "big")
            ).public_key()
        except ValueError as exc:
            raise WebAuthnError("Invalid RSA credential key") from exc
        if public_key.key_size < 2048:
            raise WebAuthnError("RSA credential key is too small")
        pem = public_key.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("ascii")
        return pem, "RS256"
    raise WebAuthnError("Unsupported credential public key algorithm")


def parse_authenticator_data(data: bytes) -> ParsedAuthenticatorData:
    if len(data) < 37:
        raise WebAuthnError("Truncated authenticator data")
    rp_id_hash = data[:32]
    flags = data[32]
    sign_count = int.from_bytes(data[33:37], "big")
    if not flags & 0x01:
        raise WebAuthnError("User presence was not verified")
    if not flags & 0x40:
        return ParsedAuthenticatorData(rp_id_hash, flags, sign_count)
    if len(data) < 55:
        raise WebAuthnError("Truncated attested credential data")
    aaguid = data[37:53].hex()
    credential_id_len = int.from_bytes(data[53:55], "big")
    if (
        credential_id_len == 0
        or credential_id_len > 1023
        or len(data) < 55 + credential_id_len
    ):
        raise WebAuthnError("Invalid credential id")
    credential_id = data[55 : 55 + credential_id_len]
    key_start = 55 + credential_id_len
    public_key_pem, algorithm = _parse_cose_key(data[key_start:])
    return ParsedAuthenticatorData(
        rp_id_hash=rp_id_hash,
        flags=flags,
        sign_count=sign_count,
        credential_id=b64url_encode(credential_id),
        public_key_pem=public_key_pem,
        algorithm=algorithm,
        aaguid=aaguid,
    )


def verify_registration(
    *,
    credential_id: str,
    client_data_json: str,
    attestation_object: str,
    expected_challenge: str,
    expected_origin: str,
    rp_id: str,
) -> ParsedAuthenticatorData:
    client_data, challenge = _parse_client_data(
        client_data_json, "webauthn.create", expected_origin
    )
    if challenge != expected_challenge:
        raise WebAuthnError("WebAuthn challenge mismatch")
    attestation_raw = b64url_decode(attestation_object)
    attestation = decode_cbor(attestation_raw)
    if not isinstance(attestation, dict):
        raise WebAuthnError("Invalid attestation object")
    if attestation.get("fmt") != "none":
        raise WebAuthnError("Only 'none' attestation is supported")
    auth_data_raw = attestation.get("authData")
    if not isinstance(auth_data_raw, bytes):
        raise WebAuthnError("Missing authenticator data")
    parsed = parse_authenticator_data(auth_data_raw)
    if not parsed.flags & 0x04:
        raise WebAuthnError("User verification was not completed")
    if parsed.rp_id_hash != hashlib.sha256(rp_id.encode()).digest():
        raise WebAuthnError("WebAuthn RP ID mismatch")
    if parsed.credential_id is None:
        raise WebAuthnError("Missing attested credential data")
    if parsed.credential_id != credential_id:
        raise WebAuthnError("Credential id mismatch")
    if client_data.get("type") != "webauthn.create":
        raise WebAuthnError("Unexpected ceremony type")
    return parsed


def verify_assertion(
    *,
    public_key_pem: str,
    algorithm: str,
    client_data_json: str,
    authenticator_data: str,
    signature: str,
    expected_challenge: str,
    expected_origin: str,
    rp_id: str,
) -> int:
    _client_data, challenge = _parse_client_data(
        client_data_json, "webauthn.get", expected_origin
    )
    if challenge != expected_challenge:
        raise WebAuthnError("WebAuthn challenge mismatch")
    auth_data_raw = b64url_decode(authenticator_data)
    parsed = parse_authenticator_data(auth_data_raw)
    if not parsed.flags & 0x04:
        raise WebAuthnError("User verification was not completed")
    if parsed.rp_id_hash != hashlib.sha256(rp_id.encode()).digest():
        raise WebAuthnError("WebAuthn RP ID mismatch")
    signed = auth_data_raw + hashlib.sha256(b64url_decode(client_data_json)).digest()
    signature_bytes = b64url_decode(signature)
    public_key = serialization.load_pem_public_key(public_key_pem.encode("ascii"))
    try:
        if algorithm == "ES256" and isinstance(public_key, ec.EllipticCurvePublicKey):
            public_key.verify(signature_bytes, signed, ec.ECDSA(hashes.SHA256()))
        elif algorithm == "RS256" and isinstance(public_key, rsa.RSAPublicKey):
            public_key.verify(
                signature_bytes, signed, padding.PKCS1v15(), hashes.SHA256()
            )
        else:
            raise WebAuthnError("Stored passkey algorithm is unsupported")
    except InvalidSignature as exc:
        raise WebAuthnError("Invalid passkey signature") from exc
    return parsed.sign_count
