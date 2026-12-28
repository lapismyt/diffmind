import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from diffmind_core.db import RefreshSession
from fastapi import Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from diffmind_api.settings import settings

REFRESH_COOKIE_NAME = "diffmind_refresh"


class SessionError(Exception):
    pass


@dataclass
class SessionTokens:
    session: RefreshSession
    refresh_token: str


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _request_metadata(request: Request | None) -> tuple[str | None, str | None]:
    if request is None:
        return None, None
    user_agent = request.headers.get("user-agent")
    ip_address = request.client.host if request.client else None
    return (user_agent[:512] if user_agent else None, ip_address)


def create_session(
    db_session: AsyncSession,
    user_id: int,
    request: Request | None = None,
    now: datetime | None = None,
    family_id: uuid.UUID | None = None,
) -> SessionTokens:
    now = now or datetime.now(UTC)
    refresh_token = secrets.token_urlsafe(48)
    user_agent, ip_address = _request_metadata(request)
    session = RefreshSession(
        id=uuid.uuid4(),
        user_id=user_id,
        token_hash=hash_refresh_token(refresh_token),
        family_id=family_id or uuid.uuid4(),
        expires_at=now + timedelta(days=settings.refresh_token_ttl_days),
        last_used_at=now,
        user_agent=user_agent,
        ip_address=ip_address,
    )
    db_session.add(session)
    return SessionTokens(session=session, refresh_token=refresh_token)


async def revoke_all_sessions(
    db_session: AsyncSession,
    user_id: int,
    *,
    except_session_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> None:
    now = now or datetime.now(UTC)
    statement = (
        update(RefreshSession)
        .where(
            RefreshSession.user_id == user_id,
            RefreshSession.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    if except_session_id is not None:
        statement = statement.where(RefreshSession.id != except_session_id)
    await db_session.execute(statement)


async def revoke_session_by_token(
    db_session: AsyncSession,
    refresh_token: str | None,
    now: datetime | None = None,
) -> int | None:
    if not refresh_token:
        return None
    now = now or datetime.now(UTC)
    result = await db_session.execute(
        select(RefreshSession)
        .where(RefreshSession.token_hash == hash_refresh_token(refresh_token))
        .with_for_update()
    )
    session = result.scalar_one_or_none()
    if session is None:
        return None
    if session.revoked_at is None:
        session.revoked_at = now
    return session.user_id


async def rotate_refresh_token(
    db_session: AsyncSession,
    refresh_token: str | None,
    request: Request | None = None,
    now: datetime | None = None,
) -> SessionTokens:
    if not refresh_token:
        raise SessionError("Refresh token is missing")
    now = now or datetime.now(UTC)
    result = await db_session.execute(
        select(RefreshSession)
        .where(RefreshSession.token_hash == hash_refresh_token(refresh_token))
        .with_for_update()
    )
    current = result.scalar_one_or_none()
    if current is None:
        raise SessionError("Invalid refresh token")
    if current.revoked_at is not None:
        # Replays outside the grace window invalidate only the token family, so a
        # stolen old token cannot log the user out of unrelated devices.
        grace = timedelta(seconds=max(0, settings.refresh_reuse_grace_seconds))
        if current.revoked_at < now - grace:
            await db_session.execute(
                update(RefreshSession)
                .where(
                    RefreshSession.user_id == current.user_id,
                    RefreshSession.family_id == current.family_id,
                    RefreshSession.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
            await db_session.commit()
            raise SessionError("Refresh token has been revoked")
        raise SessionError("Refresh token has already been rotated")
    if current.expires_at <= now:
        current.revoked_at = now
        await db_session.commit()
        raise SessionError("Refresh token has expired")

    current.revoked_at = now
    current.last_used_at = now
    return create_session(
        db_session,
        current.user_id,
        request,
        now,
        family_id=current.family_id,
    )
