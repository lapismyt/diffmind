import base64
import binascii
import json
import time
from datetime import UTC, datetime
from typing import Annotated

from diffmind_core.db import Change, TrackedPage
from diffmind_core.llm import LLMError, summarize_change
from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select, tuple_

from diffmind_api.db import DbSessionDep
from diffmind_api.helpers import (
    ask_page_question,
    ask_user_question,
    get_owned_page,
    iso,
)
from diffmind_api.llm import get_llm_client
from diffmind_api.metrics import LLM_DURATION, LLM_REQUESTS
from diffmind_api.models import (
    AskRequest,
    AskResponse,
    ChangeListItem,
    ChangeOut,
    ChangePage,
)
from diffmind_api.rate_limit import enforce_rate_limit
from diffmind_api.security import CurrentUserDep
from diffmind_api.settings import settings

router = APIRouter(tags=["changes"])

DEFAULT_CHANGES_LIMIT = 50
MAX_CHANGES_LIMIT = 100


def _encode_change_cursor(page_id: int, change: Change) -> str:
    payload = {
        "page_id": page_id,
        "created_at": change.created_at.isoformat(),
        "id": change.id,
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_change_cursor(value: str, page_id: int) -> tuple[datetime, int]:
    try:
        padded = value + "=" * (-len(value) % 4)
        raw = base64.b64decode(padded, altchars=b"-_", validate=True)
        payload = json.loads(raw.decode())
        if not isinstance(payload, dict):
            raise TypeError("Cursor is not an object")  # noqa: TRY301
        cursor_page_id = payload.get("page_id")
        cursor_change_id = payload.get("id")
        cursor_created_at = payload.get("created_at")
        if type(cursor_page_id) is not int or cursor_page_id != page_id:
            raise ValueError("Cursor belongs to another page")  # noqa: TRY301
        if type(cursor_change_id) is not int or cursor_change_id <= 0:
            raise ValueError("Invalid change id")  # noqa: TRY301
        if not isinstance(cursor_created_at, str):
            raise TypeError("Invalid creation time")  # noqa: TRY301
        created_at = datetime.fromisoformat(cursor_created_at)
        if created_at.tzinfo is None:
            raise ValueError("Cursor time must include a timezone")  # noqa: TRY301
    except (ValueError, TypeError, KeyError, UnicodeDecodeError, binascii.Error) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid change cursor",
        ) from exc
    return created_at, cursor_change_id


def _encode_global_cursor(change: Change) -> str:
    payload = {"created_at": change.created_at.isoformat(), "id": change.id}
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_global_cursor(value: str) -> tuple[datetime, int]:
    try:
        padded = value + "=" * (-len(value) % 4)
        raw = base64.b64decode(padded, altchars=b"-_", validate=True)
        payload = json.loads(raw.decode())
        if not isinstance(payload, dict):
            raise TypeError("Cursor is not an object")  # noqa: TRY301
        cursor_change_id = payload.get("id")
        cursor_created_at = payload.get("created_at")
        if type(cursor_change_id) is not int or cursor_change_id <= 0:
            raise ValueError("Invalid change id")  # noqa: TRY301
        if not isinstance(cursor_created_at, str):
            raise TypeError("Invalid creation time")  # noqa: TRY301
        created_at = datetime.fromisoformat(cursor_created_at)
        if created_at.tzinfo is None:
            raise ValueError("Cursor time must include a timezone")  # noqa: TRY301
    except (ValueError, TypeError, KeyError, UnicodeDecodeError, binascii.Error) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid change cursor",
        ) from exc
    return created_at, cursor_change_id


def _change_list_item(
    change: Change, page: TrackedPage | None = None
) -> ChangeListItem:
    return ChangeListItem(
        id=change.id,
        page_id=change.page_id,
        created_at=change.created_at.isoformat(),
        page_title=(page.display_name or page.title or page.url) if page else None,
        page_url=page.url if page else None,
        summary=change.summary,
        notified_at=iso(change.notified_at),
        diff_length=len(change.diff),
    )


async def _get_owned_change(
    db_session: DbSessionDep, user_id: int, change_id: int
) -> tuple[Change, TrackedPage]:
    result = await db_session.execute(
        select(Change, TrackedPage)
        .join(TrackedPage, TrackedPage.id == Change.page_id)
        .where(Change.id == change_id, TrackedPage.user_id == user_id)
    )
    row = result.first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Change not found"
        )
    return row[0], row[1]


def change_to_out(change: Change) -> ChangeOut:
    return ChangeOut(
        id=change.id,
        page_id=change.page_id,
        created_at=change.created_at.isoformat(),
        diff=change.diff,
        summary=change.summary,
        notified_at=iso(change.notified_at),
    )


@router.get("/pages/{page_id}/changes", response_model=ChangePage)
async def list_page_changes(
    page_id: int,
    user: CurrentUserDep,
    db_session: DbSessionDep,
    limit: Annotated[int, Query(ge=1, le=MAX_CHANGES_LIMIT)] = DEFAULT_CHANGES_LIMIT,
    before: Annotated[str | None, Query(max_length=512)] = None,
) -> ChangePage:
    page = await get_owned_page(db_session, user.id, page_id)
    query = select(Change).where(Change.page_id == page.id)
    if before:
        cursor_created_at, cursor_id = _decode_change_cursor(before, page.id)
        query = query.where(
            tuple_(Change.created_at, Change.id) < (cursor_created_at, cursor_id)
        )
    query = query.order_by(Change.created_at.desc(), Change.id.desc()).limit(limit + 1)
    changes = list((await db_session.execute(query)).scalars().all())
    has_more = len(changes) > limit
    page_changes = changes[:limit]
    next_cursor = (
        _encode_change_cursor(page.id, page_changes[-1])
        if has_more and page_changes
        else None
    )
    return ChangePage(
        items=[_change_list_item(change) for change in page_changes],
        next_cursor=next_cursor,
    )


@router.get("/changes", response_model=ChangePage)
async def list_user_changes(
    user: CurrentUserDep,
    db_session: DbSessionDep,
    limit: Annotated[int, Query(ge=1, le=MAX_CHANGES_LIMIT)] = DEFAULT_CHANGES_LIMIT,
    before: Annotated[str | None, Query(max_length=512)] = None,
) -> ChangePage:
    query = (
        select(Change, TrackedPage)
        .join(TrackedPage, TrackedPage.id == Change.page_id)
        .where(TrackedPage.user_id == user.id)
    )
    if before:
        cursor_created_at, cursor_id = _decode_global_cursor(before)
        query = query.where(
            tuple_(Change.created_at, Change.id) < (cursor_created_at, cursor_id)
        )
    query = query.order_by(Change.created_at.desc(), Change.id.desc()).limit(limit + 1)
    rows = [(row[0], row[1]) for row in (await db_session.execute(query)).all()]
    has_more = len(rows) > limit
    page_rows = rows[:limit]
    next_cursor = (
        _encode_global_cursor(page_rows[-1][0]) if has_more and page_rows else None
    )
    return ChangePage(
        items=[_change_list_item(change, page) for change, page in page_rows],
        next_cursor=next_cursor,
    )


@router.post("/ask", response_model=AskResponse)
async def ask_across_pages(
    req: AskRequest, user: CurrentUserDep, db_session: DbSessionDep
) -> AskResponse:
    await enforce_rate_limit(
        "ai:user",
        str(user.id),
        settings.rate_limit_ai_per_user_per_hour,
        3600,
    )
    answer = await ask_user_question(db_session, user, req.question)
    return AskResponse(answer=answer)


@router.get("/changes/{change_id}", response_model=ChangeOut)
async def get_change(
    change_id: int, user: CurrentUserDep, db_session: DbSessionDep
) -> ChangeOut:
    change, _ = await _get_owned_change(db_session, user.id, change_id)
    return change_to_out(change)


@router.post("/changes/{change_id}/summarize", response_model=ChangeOut)
async def summarize_change_endpoint(
    change_id: int, user: CurrentUserDep, db_session: DbSessionDep
) -> ChangeOut:
    change, page = await _get_owned_change(db_session, user.id, change_id)
    await enforce_rate_limit(
        "ai:user",
        str(user.id),
        settings.rate_limit_ai_per_user_per_hour,
        3600,
    )
    client = get_llm_client()
    if not client.configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI features are not configured",
        )
    started = time.perf_counter()
    page_title = page.title
    page_url = page.url
    diff = change.diff
    # Do not hold a database transaction/connection during the external LLM call.
    await db_session.commit()
    try:
        summary = await summarize_change(
            client, page_title=page_title, url=page_url, diff=diff
        )
    except LLMError as exc:
        LLM_REQUESTS.labels(operation="summary", status="error").inc()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc
    finally:
        LLM_DURATION.labels(operation="summary").observe(time.perf_counter() - started)
    LLM_REQUESTS.labels(operation="summary", status="ok").inc()

    change.summary = summary
    # Refreshing the summary makes the stored semantic embedding stale.
    change.embedding_attempts = 0
    change.embedding_error = None
    change.embedding_next_attempt_at = datetime.now(UTC)
    await db_session.flush()
    await db_session.refresh(change)
    await db_session.commit()
    return change_to_out(change)


@router.post("/pages/{page_id}/ask", response_model=AskResponse)
async def ask_about_page(
    page_id: int, req: AskRequest, user: CurrentUserDep, db_session: DbSessionDep
) -> AskResponse:
    page = await get_owned_page(db_session, user.id, page_id)
    await enforce_rate_limit(
        "ai:user",
        str(user.id),
        settings.rate_limit_ai_per_user_per_hour,
        3600,
    )
    answer = await ask_page_question(db_session, page, req.question)
    return AskResponse(answer=answer)
