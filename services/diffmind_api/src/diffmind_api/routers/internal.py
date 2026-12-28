import secrets
from datetime import UTC, datetime
from typing import Annotated

from diffmind_core.db import Change, TrackedPage, User
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from diffmind_api.audit import record_audit
from diffmind_api.db import DbSessionDep
from diffmind_api.helpers import (
    ask_page_question,
    folders_by_page,
    get_owned_page,
    last_change_map,
    page_to_out,
    set_page_notify_enabled,
    tags_by_page,
)
from diffmind_api.models import (
    AskResponse,
    ChangeOut,
    InternalAskRequest,
    InternalLinkRequest,
    InternalPageNotificationUpdate,
    NotificationSettingsOut,
    PageOut,
    UserOut,
)
from diffmind_api.rate_limit import enforce_rate_limit
from diffmind_api.routers.changes import change_to_out
from diffmind_api.routers.users import notification_settings_out
from diffmind_api.settings import settings

router = APIRouter(prefix="/internal/telegram", tags=["internal"])


async def verify_internal_token(
    x_internal_token: Annotated[str | None, Header()] = None,
) -> None:
    if not x_internal_token or not secrets.compare_digest(
        x_internal_token, settings.internal_token
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")


InternalAuthDep = Annotated[None, Depends(verify_internal_token)]


async def _get_user_by_tg_id(db_session: DbSessionDep, tg_id: int) -> User:
    result = await db_session.execute(select(User).where(User.tg_id == tg_id))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Telegram account is not linked",
        )
    return user


@router.post(
    "/link", response_model=UserOut, dependencies=[Depends(verify_internal_token)]
)
async def link_telegram(
    req: InternalLinkRequest, request: Request, db_session: DbSessionDep
) -> User:
    now = datetime.now(UTC)
    result = await db_session.execute(
        select(User)
        .where(
            User.tg_link_code == req.code,
            User.tg_link_expires_at.is_not(None),
            User.tg_link_expires_at > now,
        )
        .with_for_update()
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invalid or expired link code",
        )

    await db_session.execute(
        update(User)
        .where(User.tg_id == req.tg_id, User.id != user.id)
        .values(tg_id=None)
    )
    user.tg_id = req.tg_id
    user.tg_link_code = None
    user.tg_link_expires_at = None
    try:
        await db_session.flush()
        await record_audit(
            db_session,
            user_id=user.id,
            event="telegram_linked",
            request=request,
        )
        await db_session.commit()
    except IntegrityError as exc:
        await db_session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Telegram account is already linked",
        ) from exc
    return user


@router.get(
    "/{tg_id}/pages",
    response_model=list[PageOut],
    dependencies=[Depends(verify_internal_token)],
)
async def telegram_list_pages(tg_id: int, db_session: DbSessionDep) -> list[PageOut]:
    user = await _get_user_by_tg_id(db_session, tg_id)
    result = await db_session.execute(
        select(TrackedPage)
        .where(TrackedPage.user_id == user.id)
        .order_by(TrackedPage.created_at.desc(), TrackedPage.id.desc())
    )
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


@router.get(
    "/{tg_id}/settings",
    response_model=NotificationSettingsOut,
    dependencies=[Depends(verify_internal_token)],
)
async def telegram_settings(
    tg_id: int, db_session: DbSessionDep
) -> NotificationSettingsOut:
    user = await _get_user_by_tg_id(db_session, tg_id)
    return notification_settings_out(user)


@router.patch(
    "/{tg_id}/pages/{page_id}/notifications",
    response_model=PageOut,
    dependencies=[Depends(verify_internal_token)],
)
async def telegram_set_page_notifications(
    tg_id: int,
    page_id: int,
    req: InternalPageNotificationUpdate,
    db_session: DbSessionDep,
) -> PageOut:
    user = await _get_user_by_tg_id(db_session, tg_id)
    page = await get_owned_page(db_session, user.id, page_id)
    await set_page_notify_enabled(db_session, page, req.notify_enabled)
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


@router.get(
    "/{tg_id}/pages/{page_id}/last-change",
    response_model=ChangeOut,
    dependencies=[Depends(verify_internal_token)],
)
async def telegram_last_change(
    tg_id: int, page_id: int, db_session: DbSessionDep
) -> ChangeOut:
    user = await _get_user_by_tg_id(db_session, tg_id)
    page = await get_owned_page(db_session, user.id, page_id)
    result = await db_session.execute(
        select(Change)
        .where(Change.page_id == page.id)
        .order_by(Change.created_at.desc(), Change.id.desc())
        .limit(1)
    )
    change = result.scalar_one_or_none()
    if change is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="No changes yet"
        )
    return change_to_out(change)


@router.post(
    "/{tg_id}/ask",
    response_model=AskResponse,
    dependencies=[Depends(verify_internal_token)],
)
async def telegram_ask(
    tg_id: int, req: InternalAskRequest, db_session: DbSessionDep
) -> AskResponse:
    user = await _get_user_by_tg_id(db_session, tg_id)
    page = await get_owned_page(db_session, user.id, req.page_id)
    await enforce_rate_limit(
        "ai:user",
        str(user.id),
        settings.rate_limit_ai_per_user_per_hour,
        3600,
    )
    answer = await ask_page_question(db_session, page, req.question)
    return AskResponse(answer=answer)
