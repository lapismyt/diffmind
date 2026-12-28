import asyncio
import hashlib
import hmac
import ipaddress
import json
import socket
from typing import Any
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken

from diffmind_worker.settings import settings

MAX_WEBHOOK_BODY_BYTES = 2048


class WebhookError(RuntimeError):
    """Raised when a webhook target is invalid, blocked or delivery fails."""


def _is_blocked_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return (
        not address.is_global
        or address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def _parse_webhook_url(url: str) -> tuple[str, int]:
    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise WebhookError("Invalid webhook URL") from exc
    if parsed.scheme not in ("http", "https"):
        raise WebhookError("Webhook URL must use http or https")
    if parsed.username or parsed.password:
        raise WebhookError("Webhook URL must not include credentials")
    if not parsed.hostname:
        raise WebhookError("Webhook URL must include a host")
    try:
        port = parsed.port
    except ValueError as exc:
        raise WebhookError("Invalid webhook port") from exc
    default_port = 443 if parsed.scheme == "https" else 80
    return parsed.hostname, port or default_port


async def _resolve_webhook_target(
    url: str, *, allow_private: bool = False
) -> tuple[str, int, str]:
    """Resolve and validate once, returning (host, port, pinned address)."""
    host, port = _parse_webhook_url(url)
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(
            host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
        )
    except (OSError, UnicodeError) as exc:
        raise WebhookError(f"Could not resolve webhook host: {exc}") from exc
    if not infos:
        raise WebhookError("Webhook host did not resolve")
    resolved: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for info in infos:
        sockaddr = info[4]
        resolved_host = sockaddr[0]
        if not isinstance(resolved_host, str):
            raise WebhookError("Webhook host resolved to an invalid address")
        try:
            address = ipaddress.ip_address(resolved_host.split("%")[0])
        except ValueError as exc:
            raise WebhookError("Webhook host resolved to an invalid address") from exc
        if not allow_private and _is_blocked_ip(address):
            raise WebhookError("Webhook target resolves to a non-public address")
        resolved.append(address)
    if not resolved:
        raise WebhookError("Webhook host did not resolve")
    return host, port, str(resolved[0])


async def validate_webhook_url(url: str, *, allow_private: bool = False) -> None:
    """Resolve the host and reject non-public destinations (SSRF protection)."""
    await _resolve_webhook_target(url, allow_private=allow_private)


def decrypt_webhook_secret(encrypted: str | None) -> str:
    if not encrypted:
        return ""
    try:
        return (
            Fernet(settings.totp_encryption_key.encode())
            .decrypt(encrypted.encode())
            .decode()
        )
    except (InvalidToken, TypeError, ValueError) as exc:
        raise WebhookError(
            "Stored webhook signing secret cannot be decrypted; "
            "save the webhook URL again"
        ) from exc


def sign_webhook(body: bytes, secret: str) -> str:
    if not secret:
        return ""
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _ensure_success_status(status_code: int) -> None:
    if status_code < 200 or status_code >= 300:
        raise WebhookError(f"Webhook endpoint returned HTTP {status_code}")


async def post_webhook(
    url: str,
    payload: dict[str, Any],
    secret: str,
    *,
    allow_private: bool = False,
    timeout_seconds: float = 10.0,
) -> None:
    host, port, address = await _resolve_webhook_target(
        url, allow_private=allow_private
    )
    parsed = urlsplit(url)
    default_port = 443 if parsed.scheme == "https" else 80
    pinned_host = f"[{address}]" if ":" in address else address
    netloc = pinned_host if port == default_port else f"{pinned_host}:{port}"
    path = parsed.path or "/"
    pinned_url = f"{parsed.scheme}://{netloc}{path}"
    if parsed.query:
        pinned_url = f"{pinned_url}?{parsed.query}"
    host_for_header = f"[{host}]" if ":" in host else host
    host_header = (
        host_for_header if port == default_port else f"{host_for_header}:{port}"
    )
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "DiffMind-Webhook/1.0",
        "Host": host_header,
    }
    signature = sign_webhook(body, secret)
    if signature:
        headers["X-DiffMind-Signature"] = signature
    timeout = httpx.Timeout(timeout_seconds, connect=min(timeout_seconds, 5.0))
    async with httpx.AsyncClient(
        timeout=timeout, trust_env=False, follow_redirects=False
    ) as client:
        try:
            async with client.stream(
                "POST",
                pinned_url,
                content=body,
                headers=headers,
                extensions={"sni_hostname": host},
            ) as response:
                _ensure_success_status(response.status_code)
                read = 0
                async for chunk in response.aiter_bytes():
                    read += len(chunk)
                    if read >= MAX_WEBHOOK_BODY_BYTES:
                        break
        except WebhookError:
            raise
        except httpx.HTTPError as exc:
            raise WebhookError(f"Webhook request failed: {exc}") from exc
