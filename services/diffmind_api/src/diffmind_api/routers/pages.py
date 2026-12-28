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
    folders_by_page,
    get_owned_folder,
    get_owned_page,
    get_owned_tags,
    last_change_map,
    page_to_out,
    set_page_notify_enabled,
    tags_by_page,
)
from diffmind_api.models import (
    MAX_IMPORT_URLS,
    MAX_TAGS_PER_PAGE,
    CheckQueuedResponse,
    PageBulkRequest,
    PageBulkResponse,
    PageCreate,
    PageImportRequest,
    PageImportResponse,
    PageImportSkipped,
    PageOut,
    PagePreviewRequest,
    PagePreviewResponse,
    PageUpdate,
)
from diffmind_api.page_import import (
    MAX_PREVIEW_CHARS,
    extract_bookmark_urls,
    fetch_page_preview,
    normalize_import_url,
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
    folder_id: Annotated[int | None, Query(ge=1)] = None,
    unfiled: bool = False,
    status_filter: Annotated[
        Literal["active", "paused", "error"] | None, Query(alias="status")
    ] = None,
    sort: Literal["created", "last_checked", "last_change"] = "created",
    order: Literal["asc", "desc"] = "desc",
) -> list[PageOut]:
    if folder_id is not None and unfiled:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Cannot filter by both folder_id and unfiled",
        )
    query = select(TrackedPage).where(TrackedPage.user_id == user.id)
    if q and q.strip():
        pattern = f"%{_escape_like(q.strip())}%"
        query = query.where(
            or_(
                TrackedPage.display_name.ilike(pattern, escape="\\"),
                TrackedPage.title.ilike(pattern, escape="\\"),
                TrackedPage.url.ilike(pattern, escape="\\"),
            )
        )
    if folder_id is not None:
        await get_owned_folder(db_session, user.id, folder_id)
        query = query.where(TrackedPage.folder_id == folder_id)
    elif unfiled:
        query = query.where(TrackedPage.folder_id.is_(None))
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
    folders = await folders_by_page(db_session, pages)
    return [
        page_to_out(
            page,
            changes.get(page.id),
            tags.get(page.id, []),
            folders.get(page.id),
        )
        for page in pages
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
    if req.folder_id is not None:
        await get_owned_folder(db_session, user.id, req.folder_id)
    now = datetime.now(UTC)
    page = TrackedPage(
        user_id=user.id,
        url=str(req.url),
        display_name=req.display_name,
        folder_id=req.folder_id,
        selector=_clean_selector(req.selector),
        wait_for_selector=req.wait_for_selector,
        wait_after_load_ms=req.wait_after_load_ms,
        scroll_page=req.scroll_page,
        ignore_patterns=req.ignore_patterns,
        interval_seconds=req.interval_seconds,
        notify_enabled=req.notify_enabled,
        alert_condition=(
            req.alert_condition.model_dump() if req.alert_condition else None
        ),
        next_check_at=now,
    )
    db_session.add(page)
    await db_session.flush()
    for tag_id in req.tag_ids:
        db_session.add(PageTag(page_id=page.id, tag_id=tag_id))
    await db_session.refresh(page)
    await db_session.commit()
    tags = await tags_by_page(db_session, [page.id])
    folders = await folders_by_page(db_session, [page])
    return page_to_out(page, tags=tags.get(page.id, []), folder=folders.get(page.id))


@router.post("/bulk", response_model=PageBulkResponse)
async def bulk_update_pages(
    req: PageBulkRequest, user: CurrentUserDep, db_session: DbSessionDep
) -> PageBulkResponse:
    result = await db_session.execute(
        select(TrackedPage)
        .where(
            TrackedPage.user_id == user.id,
            TrackedPage.id.in_(req.page_ids),
        )
        .with_for_update()
    )
    pages = list(result.scalars().all())
    if len(pages) != len(req.page_ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or more pages not found",
        )

    if req.action == "delete":
        for page in pages:
            await db_session.delete(page)
        await db_session.commit()
        return PageBulkResponse(updated=0, deleted=len(pages))

    if req.action in ("pause", "resume"):
        enabled = req.action == "resume"
        now = datetime.now(UTC)
        for page in pages:
            page.is_active = enabled
            if enabled:
                page.next_check_at = now
    elif req.action in ("mute", "unmute"):
        enabled = req.action == "unmute"
        for page in pages:
            await set_page_notify_enabled(db_session, page, enabled)
    elif req.action == "move_folder":
        if req.folder_id is not None:
            await get_owned_folder(db_session, user.id, req.folder_id)
        for page in pages:
            page.folder_id = req.folder_id
    elif req.action in ("add_tags", "remove_tags"):
        if not req.tag_ids:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Select at least one tag",
            )
        await get_owned_tags(db_session, user.id, req.tag_ids)
        page_ids = [page.id for page in pages]
        existing_result = await db_session.execute(
            select(PageTag).where(PageTag.page_id.in_(page_ids))
        )
        existing: dict[int, set[int]] = {page_id: set() for page_id in page_ids}
        for link in existing_result.scalars().all():
            existing.setdefault(link.page_id, set()).add(link.tag_id)

        if req.action == "add_tags":
            for page_id in page_ids:
                merged = existing.get(page_id, set()) | set(req.tag_ids)
                if len(merged) > MAX_TAGS_PER_PAGE:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=f"At most {MAX_TAGS_PER_PAGE} tags are allowed per page",
                    )
                for tag_id in req.tag_ids:
                    if tag_id not in existing.get(page_id, set()):
                        db_session.add(PageTag(page_id=page_id, tag_id=tag_id))
        else:
            await db_session.execute(
                delete(PageTag).where(
                    PageTag.page_id.in_(page_ids),
                    PageTag.tag_id.in_(req.tag_ids),
                )
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unsupported bulk action",
        )

    await db_session.commit()
    return PageBulkResponse(updated=len(pages))


@router.post("/import", response_model=PageImportResponse)
async def import_pages(
    req: PageImportRequest, user: CurrentUserDep, db_session: DbSessionDep
) -> PageImportResponse:
    await enforce_rate_limit(
        "page-import:user",
        str(user.id),
        settings.rate_limit_checks_per_user_per_minute,
        60,
    )
    await db_session.execute(
        select(User.id).where(User.id == user.id).with_for_update()
    )
    existing_result = await db_session.execute(
        select(TrackedPage.url).where(TrackedPage.user_id == user.id)
    )
    existing_urls = set(existing_result.scalars().all())
    count_result = await db_session.execute(
        select(func.count())
        .select_from(TrackedPage)
        .where(TrackedPage.user_id == user.id)
    )
    existing_count = int(count_result.scalar_one())
    remaining = max(0, settings.max_pages_per_user - existing_count)
    await get_owned_tags(db_session, user.id, req.tag_ids)
    if req.folder_id is not None:
        await get_owned_folder(db_session, user.id, req.folder_id)

    raw_urls = list(req.urls)
    if req.bookmarks_html:
        raw_urls.extend(extract_bookmark_urls(req.bookmarks_html))

    now = datetime.now(UTC)
    created: list[TrackedPage] = []
    skipped: list[PageImportSkipped] = []
    seen: set[str] = set()
    for raw in raw_urls[:MAX_IMPORT_URLS]:
        normalized = normalize_import_url(raw)
        if normalized is None:
            skipped.append(
                PageImportSkipped(url=raw.strip()[:2048], reason="Invalid URL")
            )
            continue
        if normalized in seen:
            continue
        seen.add(normalized)
        if normalized in existing_urls:
            skipped.append(PageImportSkipped(url=normalized, reason="Already tracked"))
            continue
        if len(created) >= remaining:
            skipped.append(
                PageImportSkipped(url=normalized, reason="Page limit reached")
            )
            continue
        page = TrackedPage(
            user_id=user.id,
            url=normalized,
            folder_id=req.folder_id,
            interval_seconds=req.interval_seconds,
            notify_enabled=req.notify_enabled,
            next_check_at=now,
        )
        db_session.add(page)
        await db_session.flush()
        for tag_id in req.tag_ids:
            db_session.add(PageTag(page_id=page.id, tag_id=tag_id))
        created.append(page)

    await db_session.commit()
    for page in created:
        await db_session.refresh(page)
    page_ids = [page.id for page in created]
    tags = await tags_by_page(db_session, page_ids)
    folders = await folders_by_page(db_session, created)
    return PageImportResponse(
        created=[
            page_to_out(
                page,
                tags=tags.get(page.id, []),
                folder=folders.get(page.id),
            )
            for page in created
        ],
        skipped=skipped,
    )


@router.post("/preview", response_model=PagePreviewResponse)
async def preview_page(
    req: PagePreviewRequest, user: CurrentUserDep
) -> PagePreviewResponse:
    await enforce_rate_limit(
        "page-preview:user",
        str(user.id),
        settings.rate_limit_checks_per_user_per_minute,
        60,
    )
    data = await fetch_page_preview(
        url=str(req.url),
        selector=req.selector,
        ignore_patterns=req.ignore_patterns,
        wait_for_selector=req.wait_for_selector,
        wait_after_load_ms=req.wait_after_load_ms,
        scroll_page=req.scroll_page,
    )
    content = str(data.get("content") or "")
    truncated = len(content) > MAX_PREVIEW_CHARS
    if truncated:
        content = content[:MAX_PREVIEW_CHARS]
    title = data.get("title")
    return PagePreviewResponse(
        final_url=str(data.get("final_url") or req.url),
        title=title if isinstance(title, str) else "",
        content=content,
        content_length=len(str(data.get("content") or "")),
        truncated=truncated,
    )


@router.get("/{page_id}", response_model=PageOut)
async def get_page(
    page_id: int, user: CurrentUserDep, db_session: DbSessionDep
) -> PageOut:
    page = await get_owned_page(db_session, user.id, page_id)
    changes = await last_change_map(db_session, [page.id])
    tags = await tags_by_page(db_session, [page.id])
    folders = await folders_by_page(db_session, [page])
    return page_to_out(
        page,
        changes.get(page.id),
        tags.get(page.id, []),
        folders.get(page.id),
    )


@router.patch("/{page_id}", response_model=PageOut)
async def update_page(
    page_id: int, req: PageUpdate, user: CurrentUserDep, db_session: DbSessionDep
) -> PageOut:
    page = await get_owned_page(db_session, user.id, page_id)
    previous_selector = page.selector
    previous_patterns = list(page.ignore_patterns or [])
    previous_render = (
        page.wait_for_selector,
        page.wait_after_load_ms,
        bool(page.scroll_page),
    )

    if "display_name" in req.model_fields_set:
        page.display_name = req.display_name
    if "folder_id" in req.model_fields_set:
        if req.folder_id is not None:
            await get_owned_folder(db_session, user.id, req.folder_id)
        page.folder_id = req.folder_id
    if "selector" in req.model_fields_set:
        page.selector = _clean_selector(req.selector)
    if "wait_for_selector" in req.model_fields_set:
        page.wait_for_selector = req.wait_for_selector
    if (
        "wait_after_load_ms" in req.model_fields_set
        and req.wait_after_load_ms is not None
    ):
        page.wait_after_load_ms = req.wait_after_load_ms
    if "scroll_page" in req.model_fields_set and req.scroll_page is not None:
        page.scroll_page = req.scroll_page
    if "ignore_patterns" in req.model_fields_set and req.ignore_patterns is not None:
        page.ignore_patterns = req.ignore_patterns
    current_render = (
        page.wait_for_selector,
        page.wait_after_load_ms,
        bool(page.scroll_page),
    )
    if (
        page.selector != previous_selector
        or list(page.ignore_patterns or []) != previous_patterns
        or current_render != previous_render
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
    if "alert_condition" in req.model_fields_set:
        page.alert_condition = (
            req.alert_condition.model_dump() if req.alert_condition else None
        )

    await db_session.flush()
    await db_session.refresh(page)
    await db_session.commit()
    changes = await last_change_map(db_session, [page.id])
    tags = await tags_by_page(db_session, [page.id])
    folders = await folders_by_page(db_session, [page])
    return page_to_out(
        page,
        changes.get(page.id),
        tags.get(page.id, []),
        folders.get(page.id),
    )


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
