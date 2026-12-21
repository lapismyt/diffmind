from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from diffmind_core.db import User
from fastapi import Request

TIMEZONE_HEADER = "X-Timezone"
MAX_TIMEZONE_LENGTH = 64


def normalize_timezone(value: str | None) -> str | None:
    """Return a valid IANA timezone name, or None for missing/invalid input."""
    if not value:
        return None
    candidate = value.strip()
    if not candidate or len(candidate) > MAX_TIMEZONE_LENGTH:
        return None
    try:
        ZoneInfo(candidate)
    except ZoneInfoNotFoundError, ValueError, OSError:
        return None
    return candidate


def request_timezone(request: Request) -> str | None:
    return normalize_timezone(request.headers.get(TIMEZONE_HEADER))


def apply_request_timezone(request: Request, user: User) -> None:
    """Store the browser timezone for a user when it changed."""
    timezone = request_timezone(request)
    if timezone is not None and user.timezone != timezone:
        user.timezone = timezone
