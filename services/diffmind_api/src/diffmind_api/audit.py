from typing import Any

from diffmind_core.db import AuditEvent
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession


def _request_metadata(request: Request | None) -> tuple[str | None, str | None]:
    if request is None:
        return None, None
    user_agent = request.headers.get("user-agent")
    ip_address = request.client.host if request.client else None
    return (user_agent[:512] if user_agent else None, ip_address)


async def record_audit(
    db_session: AsyncSession,
    *,
    user_id: int,
    event: str,
    request: Request | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Add a security audit event to the current transaction (no commit)."""
    user_agent, ip_address = _request_metadata(request)
    db_session.add(
        AuditEvent(
            user_id=user_id,
            event=event[:64],
            ip_address=ip_address,
            user_agent=user_agent,
            details=details or {},
        )
    )
