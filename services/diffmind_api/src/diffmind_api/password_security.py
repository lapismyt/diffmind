import hashlib
import logging
import secrets

import httpx
from fastapi import HTTPException, status

from diffmind_api.settings import settings

logger = logging.getLogger(__name__)

HIBP_RANGE_URL = "https://api.pwnedpasswords.com/range"


async def ensure_password_not_breached(password: str) -> None:
    """Reject passwords that appear in Have I Been Pwned using k-anonymity.

    Only the first five characters of the SHA-1 hash leave the process. The check
    fails open when the remote service is unavailable so sign-up is not blocked by
    a third-party outage.
    """
    if not settings.password_breach_check_enabled or not password:
        return

    digest = hashlib.sha1(password.encode("utf-8")).hexdigest().upper()  # noqa: S324
    prefix, suffix = digest[:5], digest[5:]
    try:
        async with httpx.AsyncClient(
            timeout=settings.hibp_timeout_seconds, trust_env=False
        ) as client:
            response = await client.get(
                f"{HIBP_RANGE_URL}/{prefix}",
                headers={
                    "Add-Padding": "true",
                    "User-Agent": "DiffMind password strength check",
                },
            )
            response.raise_for_status()
    except Exception as exc:  # noqa: BLE001 - fail open on third-party outages
        logger.warning("Password breach check unavailable, allowing password: %s", exc)
        return

    for line in response.text.splitlines():
        candidate, _, raw_count = line.strip().partition(":")
        if not raw_count or not secrets.compare_digest(candidate.upper(), suffix):
            continue
        try:
            count = int(raw_count)
        except ValueError:
            continue
        if count > 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "This password has appeared in a known data breach. "
                    "Choose a different password."
                ),
            )
