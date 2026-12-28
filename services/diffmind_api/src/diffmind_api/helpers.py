import logging
import time
from datetime import UTC, datetime

from diffmind_core.db import (
    Change,
    ChangeEmbedding,
    Folder,
    PageTag,
    Tag,
    TrackedPage,
    User,
)
from diffmind_core.embeddings import EmbeddingError
from diffmind_core.llm import (
    MAX_CHANGES_FOR_QA,
    LLMError,
    answer_question,
    answer_question_across_pages,
)
from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from diffmind_api.llm import get_embedding_client, get_llm_client
from diffmind_api.metrics import LLM_DURATION, LLM_REQUESTS
from diffmind_api.models import AlertCondition, FolderBrief, PageOut, TagBrief

logger = logging.getLogger(__name__)

MAX_SEMANTIC_CHANGES = 8
MAX_RECENT_CHANGES = 4


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt is not None else None


def page_to_out(
    page: TrackedPage,
    last_change_at: datetime | None = None,
    tags: list[TagBrief] | None = None,
    folder: FolderBrief | None = None,
) -> PageOut:
    return PageOut(
        id=page.id,
        url=page.url,
        title=page.title,
        display_name=page.display_name,
        selector=page.selector,
        wait_for_selector=page.wait_for_selector,
        wait_after_load_ms=page.wait_after_load_ms,
        scroll_page=bool(page.scroll_page),
        ignore_patterns=list(page.ignore_patterns or []),
        tags=tags or [],
        folder=folder,
        interval_seconds=page.interval_seconds,
        is_active=page.is_active,
        notify_enabled=bool(page.notify_enabled),
        alert_condition=(
            AlertCondition.model_validate(page.alert_condition)
            if page.alert_condition
            else None
        ),
        next_check_at=iso(page.next_check_at),
        last_checked_at=iso(page.last_checked_at),
        last_status=page.last_status,
        last_error=page.last_error,
        created_at=iso(page.created_at),
        last_change_at=iso(last_change_at),
        baseline_reset_pending=bool(page.baseline_reset_pending),
    )


async def set_page_notify_enabled(
    db_session: AsyncSession, page: TrackedPage, enabled: bool
) -> None:
    """Update page mute state and suppress pending changes on transitions.

    Muting suppresses changes already waiting for delivery. Re-enabling also
    closes changes accumulated while muted so only future changes notify.
    """
    previous = bool(page.notify_enabled)
    page.notify_enabled = enabled
    if enabled and previous:
        return
    now = datetime.now(UTC)
    reason = (
        "Notifications disabled for this page"
        if not enabled
        else "Notifications re-enabled; older pending changes suppressed"
    )
    await db_session.execute(
        update(Change)
        .where(
            Change.page_id == page.id,
            Change.notified_at.is_(None),
        )
        .values(
            notified_at=now,
            notification_error=reason,
            notification_next_attempt_at=None,
        )
    )


async def get_owned_page(
    db_session: AsyncSession, user_id: int, page_id: int
) -> TrackedPage:
    result = await db_session.execute(
        select(TrackedPage).where(
            TrackedPage.id == page_id, TrackedPage.user_id == user_id
        )
    )
    page = result.scalar_one_or_none()
    if page is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Page not found"
        )
    return page


async def last_change_map(
    db_session: AsyncSession, page_ids: list[int]
) -> dict[int, datetime]:
    if not page_ids:
        return {}
    result = await db_session.execute(
        select(Change.page_id, func.max(Change.created_at))
        .where(Change.page_id.in_(page_ids))
        .group_by(Change.page_id)
    )
    return dict(result.all())


async def tags_by_page(
    db_session: AsyncSession, page_ids: list[int]
) -> dict[int, list[TagBrief]]:
    if not page_ids:
        return {}
    result = await db_session.execute(
        select(PageTag.page_id, Tag)
        .join(Tag, Tag.id == PageTag.tag_id)
        .where(PageTag.page_id.in_(page_ids))
        .order_by(func.lower(Tag.name), Tag.id)
    )
    tags: dict[int, list[TagBrief]] = {}
    for page_id, tag in result.all():
        tags.setdefault(page_id, []).append(
            TagBrief(id=tag.id, name=tag.name, color=tag.color)
        )
    return tags


async def get_owned_tags(
    db_session: AsyncSession, user_id: int, tag_ids: list[int]
) -> dict[int, Tag]:
    if not tag_ids:
        return {}
    result = await db_session.execute(
        select(Tag).where(Tag.id.in_(tag_ids), Tag.user_id == user_id)
    )
    tags = {tag.id: tag for tag in result.scalars().all()}
    if len(tags) != len(set(tag_ids)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Tag not found"
        )
    return tags


async def get_owned_folder(
    db_session: AsyncSession, user_id: int, folder_id: int
) -> Folder:
    result = await db_session.execute(
        select(Folder).where(Folder.id == folder_id, Folder.user_id == user_id)
    )
    folder = result.scalar_one_or_none()
    if folder is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found"
        )
    return folder


async def folders_by_page(
    db_session: AsyncSession, pages: list[TrackedPage]
) -> dict[int, FolderBrief]:
    folder_ids = {page.folder_id for page in pages if page.folder_id is not None}
    if not folder_ids:
        return {}
    result = await db_session.execute(select(Folder).where(Folder.id.in_(folder_ids)))
    folders = {
        folder.id: FolderBrief(id=folder.id, name=folder.name)
        for folder in result.scalars().all()
    }
    return {
        page.id: folders[page.folder_id]
        for page in pages
        if page.folder_id is not None and page.folder_id in folders
    }


async def _semantic_changes(
    db_session: AsyncSession, page_id: int, question: str
) -> list[Change]:
    client = get_embedding_client()
    if not client.configured:
        return []
    started = time.perf_counter()
    try:
        vectors = await client.embed([question])
    except EmbeddingError as exc:
        LLM_REQUESTS.labels(operation="embedding", status="error").inc()
        logger.warning("Falling back to recent changes for page %s: %s", page_id, exc)
        return []
    finally:
        LLM_DURATION.labels(operation="embedding").observe(
            time.perf_counter() - started
        )
    LLM_REQUESTS.labels(operation="embedding", status="ok").inc()
    result = await db_session.execute(
        select(Change)
        .join(ChangeEmbedding, ChangeEmbedding.change_id == Change.id)
        .where(
            Change.page_id == page_id,
            ChangeEmbedding.model == (client.config.model or ""),
        )
        .order_by(ChangeEmbedding.embedding.cosine_distance(vectors[0]))
        .limit(MAX_SEMANTIC_CHANGES)
    )
    return list(result.scalars().all())


async def _recent_changes(
    db_session: AsyncSession, page_id: int, limit: int
) -> list[Change]:
    result = await db_session.execute(
        select(Change)
        .where(Change.page_id == page_id)
        .order_by(Change.created_at.desc(), Change.id.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def ask_page_question(
    db_session: AsyncSession, page: TrackedPage, question: str
) -> str:
    page_id = page.id
    page_title = page.display_name or page.title
    page_url = page.url
    client = get_llm_client()
    if not client.configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI features are not configured",
        )

    # Release the connection opened by the ownership lookup before external calls.
    await db_session.commit()
    semantic = await _semantic_changes(db_session, page_id, question)
    if semantic:
        recent = await _recent_changes(db_session, page_id, MAX_RECENT_CHANGES)
        merged = {change.id: change for change in [*semantic, *recent]}
        changes = sorted(
            merged.values(),
            key=lambda change: (change.created_at, change.id),
            reverse=True,
        )[:MAX_CHANGES_FOR_QA]
    else:
        changes = await _recent_changes(db_session, page_id, MAX_CHANGES_FOR_QA)
    history = [
        (change.created_at.isoformat(), change.diff, change.summary)
        for change in changes
    ]
    # No database transaction may stay open while waiting for the LLM provider.
    await db_session.commit()

    started = time.perf_counter()
    try:
        answer = await answer_question(
            client,
            page_title=page_title,
            url=page_url,
            changes=history,
            question=question,
        )
    except LLMError as exc:
        LLM_REQUESTS.labels(operation="ask", status="error").inc()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc
    finally:
        LLM_DURATION.labels(operation="ask").observe(time.perf_counter() - started)
    LLM_REQUESTS.labels(operation="ask", status="ok").inc()
    return answer


async def _semantic_user_changes(
    db_session: AsyncSession, user_id: int, question: str
) -> list[tuple[Change, TrackedPage]]:
    client = get_embedding_client()
    if not client.configured:
        return []
    started = time.perf_counter()
    try:
        vectors = await client.embed([question])
    except EmbeddingError as exc:
        LLM_REQUESTS.labels(operation="embedding", status="error").inc()
        logger.warning("Falling back to recent changes for user %s: %s", user_id, exc)
        return []
    finally:
        LLM_DURATION.labels(operation="embedding").observe(
            time.perf_counter() - started
        )
    LLM_REQUESTS.labels(operation="embedding", status="ok").inc()
    result = await db_session.execute(
        select(Change, TrackedPage)
        .join(TrackedPage, TrackedPage.id == Change.page_id)
        .join(ChangeEmbedding, ChangeEmbedding.change_id == Change.id)
        .where(
            TrackedPage.user_id == user_id,
            ChangeEmbedding.model == (client.config.model or ""),
        )
        .order_by(ChangeEmbedding.embedding.cosine_distance(vectors[0]))
        .limit(MAX_SEMANTIC_CHANGES)
    )
    return [(row[0], row[1]) for row in result.all()]


async def _recent_user_changes(
    db_session: AsyncSession, user_id: int, limit: int
) -> list[tuple[Change, TrackedPage]]:
    result = await db_session.execute(
        select(Change, TrackedPage)
        .join(TrackedPage, TrackedPage.id == Change.page_id)
        .where(TrackedPage.user_id == user_id)
        .order_by(Change.created_at.desc(), Change.id.desc())
        .limit(limit)
    )
    return [(row[0], row[1]) for row in result.all()]


async def ask_user_question(db_session: AsyncSession, user: User, question: str) -> str:
    """Answer a question across all pages owned by the user."""
    client = get_llm_client()
    if not client.configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI features are not configured",
        )
    user_id = user.id
    # Release the connection opened by the ownership lookup before external calls.
    await db_session.commit()
    semantic = await _semantic_user_changes(db_session, user_id, question)
    recent = await _recent_user_changes(db_session, user_id, MAX_RECENT_CHANGES)
    merged: dict[int, tuple[Change, TrackedPage]] = {
        change.id: (change, page) for change, page in [*semantic, *recent]
    }
    rows = sorted(
        merged.values(),
        key=lambda item: (item[0].created_at, item[0].id),
        reverse=True,
    )[:MAX_CHANGES_FOR_QA]
    history = [
        (
            page.display_name or page.title,
            page.url,
            change.created_at.isoformat(),
            change.diff,
            change.summary,
        )
        for change, page in rows
    ]
    await db_session.commit()

    started = time.perf_counter()
    try:
        answer = await answer_question_across_pages(
            client,
            changes=history,
            question=question,
        )
    except LLMError as exc:
        LLM_REQUESTS.labels(operation="ask", status="error").inc()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc
    finally:
        LLM_DURATION.labels(operation="ask").observe(time.perf_counter() - started)
    LLM_REQUESTS.labels(operation="ask", status="ok").inc()
    return answer
