from datetime import UTC, datetime
from typing import Annotated, Literal

from diffmind_core.db import (
    Change,
    PageTag,
    Tag,
    TrackedPage,
    User,
)
from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import delete, exists, func, or_, select

from diffmind_api.db import DbSessionDep
from diffmind_api.helpers import (
    get_owned_page,
    get_owned_tags,
    last_change_map,
    page_to_out,
    set_page_notify_enabled,
    tags_by_page,
)
from diffmind_api.models import (
    CheckQueuedResponse,
    PageCreate,
    PageOut,
    PageUpdate,
)
from diffmind_api.rate_limit import enforce_rate_limit
from diffmind_api.security import CurrentUserDep
from diffmind_api.settings import settings

router = APIRouter(prefix="/pages", tags=["pages"])


def _clean_selector(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("", response_model=list[PageOut])
async def list_pages(
    user: CurrentUserDep,
    db_session: DbSessionDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    tag_id: Annotated[list[int] | None, Query()] = None,
    status_filter: Annotated[
        Literal["active", "paused", "error"] | None, Query(alias="status")
    ] = None,
    sort: Literal["created", "last_checked", "last_change"] = "created",
    order: Literal["asc", "desc"] = "desc",
) -> list[PageOut]:
    query = select(TrackedPage).where(TrackedPage.user_id == user.id)
    if q and q.strip():
        pattern = f"%{_escape_like(q.strip())}%"
        query = query.where(
            or_(
                TrackedPage.title.ilike(pattern, escape="\\"),
                TrackedPage.url.ilike(pattern, escape="\\"),
            )
        )
    tag_ids = list(dict.fromkeys(tag_id or []))
    if tag_ids:
        matching_tag = (
            select(PageTag.page_id)
            .join(Tag, Tag.id == PageTag.tag_id)
            .where(
                PageTag.page_id == TrackedPage.id,
                PageTag.tag_id.in_(tag_ids),
                Tag.user_id == user.id,
            )
        )
        query = query.where(exists(matching_tag))
    if status_filter == "active":
        query = query.where(TrackedPage.is_active.is_(True))
    elif status_filter == "paused":
        query = query.where(TrackedPage.is_active.is_(False))
    elif status_filter == "error":
        query = query.where(TrackedPage.last_status == "error")

    if sort == "last_checked":
        sort_column = TrackedPage.last_checked_at
    elif sort == "last_change":
        sort_column = (
            select(func.max(Change.created_at))
            .where(Change.page_id == TrackedPage.id)
            .scalar_subquery()
        )
    else:
        sort_column = TrackedPage.created_at
    order_expression = sort_column.asc() if order == "asc" else sort_column.desc()
    query = query.order_by(order_expression.nulls_last(), TrackedPage.id.desc())

    result = await db_session.execute(query)
    pages = list(result.scalars().all())
    page_ids = [page.id for page in pages]
    changes = await last_change_map(db_session, page_ids)
    tags = await tags_by_page(db_session, page_ids)
    return [
        page_to_out(page, changes.get(page.id), tags.get(page.id, [])) for page in pages
    ]


@router.post("", status_code=status.HTTP_201_CREATED, response_model=PageOut)
async def create_page(
    req: PageCreate, user: CurrentUserDep, db_session: DbSessionDep
) -> PageOut:
    # Serialize page creation per user so concurrent requests cannot bypass the quota.
    await db_session.execute(
        select(User.id).where(User.id == user.id).with_for_update()
    )
    count_result = await db_session.execute(
        select(func.count())
        .select_from(TrackedPage)
        .where(TrackedPage.user_id == user.id)
    )
    if int(count_result.scalar_one()) >= settings.max_pages_per_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Page limit reached ({settings.max_pages_per_user} pages). "
                "Delete an older page before adding a new one."
            ),
        )
    await get_owned_tags(db_session, user.id, req.tag_ids)
    now = datetime.now(UTC)
    page = TrackedPage(
        user_id=user.id,
        url=str(req.url),
        selector=_clean_selector(req.selector),
        ignore_patterns=req.ignore_patterns,
        interval_seconds=req.interval_seconds,
        notify_enabled=req.notify_enabled,
        next_check_at=now,
    )
    db_session.add(page)
    await db_session.flush()
    for tag_id in req.tag_ids:
        db_session.add(PageTag(page_id=page.id, tag_id=tag_id))
    await db_session.refresh(page)
    await db_session.commit()
    tags = await tags_by_page(db_session, [page.id])
    return page_to_out(page, tags=tags.get(page.id, []))


@router.get("/{page_id}", response_model=PageOut)
async def get_page(
    page_id: int, user: CurrentUserDep, db_session: DbSessionDep
) -> PageOut:
    page = await get_owned_page(db_session, user.id, page_id)
    changes = await last_change_map(db_session, [page.id])
    tags = await tags_by_page(db_session, [page.id])
    return page_to_out(page, changes.get(page.id), tags.get(page.id, []))


@router.patch("/{page_id}", response_model=PageOut)
async def update_page(
    page_id: int, req: PageUpdate, user: CurrentUserDep, db_session: DbSessionDep
) -> PageOut:
    page = await get_owned_page(db_session, user.id, page_id)
    previous_selector = page.selector
    previous_patterns = list(page.ignore_patterns or [])

    if "selector" in req.model_fields_set:
        page.selector = _clean_selector(req.selector)
    if "ignore_patterns" in req.model_fields_set and req.ignore_patterns is not None:
        page.ignore_patterns = req.ignore_patterns
    if (
        page.selector != previous_selector
        or list(page.ignore_patterns or []) != previous_patterns
    ):
        # The next check must become a new baseline instead of being diffed
        # against text extracted with the previous settings.
        page.baseline_reset_pending = True
        page.next_check_at = datetime.now(UTC)
    if "interval_seconds" in req.model_fields_set and req.interval_seconds is not None:
        page.interval_seconds = req.interval_seconds
        page.next_check_at = datetime.now(UTC)
    if "is_active" in req.model_fields_set and req.is_active is not None:
        page.is_active = req.is_active
        if req.is_active:
            page.next_check_at = datetime.now(UTC)
    if "tag_ids" in req.model_fields_set and req.tag_ids is not None:
        await get_owned_tags(db_session, user.id, req.tag_ids)
        await db_session.execute(delete(PageTag).where(PageTag.page_id == page.id))
        for tag_id in req.tag_ids:
            db_session.add(PageTag(page_id=page.id, tag_id=tag_id))
    if "notify_enabled" in req.model_fields_set and req.notify_enabled is not None:
        await set_page_notify_enabled(db_session, page, req.notify_enabled)

    await db_session.flush()
    await db_session.refresh(page)
    await db_session.commit()
    changes = await last_change_map(db_session, [page.id])
    tags = await tags_by_page(db_session, [page.id])
    return page_to_out(page, changes.get(page.id), tags.get(page.id, []))


@router.delete("/{page_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_page(
    page_id: int, user: CurrentUserDep, db_session: DbSessionDep
) -> Response:
    page = await get_owned_page(db_session, user.id, page_id)
    await db_session.delete(page)
    await db_session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{page_id}/check",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=CheckQueuedResponse,
)
async def queue_page_check(
    page_id: int, user: CurrentUserDep, db_session: DbSessionDep
) -> CheckQueuedResponse:
    page = await get_owned_page(db_session, user.id, page_id)
    await enforce_rate_limit(
        "page-check",
        str(user.id),
        settings.rate_limit_checks_per_user_per_minute,
        60,
    )
    if not page.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Page is paused; resume it before running a check",
        )
    page.next_check_at = datetime.now(UTC)
    await db_session.flush()
    await db_session.commit()
    return CheckQueuedResponse()
