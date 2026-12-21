import secrets
from datetime import UTC, datetime, time, timedelta

from fastapi import APIRouter, HTTPException, Response, status

from diffmind_api.db import DbSessionDep
from diffmind_api.models import (
    DeleteAccountRequest,
    NotificationSettingsOut,
    NotificationSettingsUpdate,
    TelegramLinkResponse,
    TelegramStatusResponse,
    UpdateUserRequest,
    UserOut,
)
from diffmind_api.rate_limit import enforce_rate_limit
from diffmind_api.security import (
    CurrentUserDep,
    clear_refresh_cookie,
    verify_password,
)
from diffmind_api.settings import settings

router = APIRouter(prefix="/users/me", tags=["users"])

LINK_CODE_TTL_MINUTES = 15


def _format_time(value: time | None) -> str | None:
    return value.strftime("%H:%M") if value is not None else None


def notification_settings_out(user) -> NotificationSettingsOut:
    return NotificationSettingsOut(
        mode=user.notification_mode,
        digest_hour=user.digest_hour,
        digest_weekday=user.digest_weekday,
        quiet_hours_start=_format_time(user.quiet_hours_start),
        quiet_hours_end=_format_time(user.quiet_hours_end),
        timezone=user.timezone or "UTC",
    )


@router.get("", response_model=UserOut)
async def get_me(user: CurrentUserDep) -> UserOut:
    return UserOut.model_validate(user)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(
    req: DeleteAccountRequest,
    user: CurrentUserDep,
    db_session: DbSessionDep,
) -> Response:
    await enforce_rate_limit("account-delete:user", str(user.id), 5, 3600)
    if not verify_password(req.password.get_secret_value(), user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )
    await db_session.delete(user)
    await db_session.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_refresh_cookie(response)
    return response


@router.patch("", response_model=UserOut)
async def update_me(
    req: UpdateUserRequest, user: CurrentUserDep, db_session: DbSessionDep
) -> UserOut:
    user.timezone = req.timezone
    await db_session.commit()
    await db_session.refresh(user)
    return UserOut.model_validate(user)


@router.get("/notifications", response_model=NotificationSettingsOut)
async def get_notification_settings(
    user: CurrentUserDep,
) -> NotificationSettingsOut:
    return notification_settings_out(user)


@router.patch("/notifications", response_model=NotificationSettingsOut)
async def update_notification_settings(
    req: NotificationSettingsUpdate,
    user: CurrentUserDep,
    db_session: DbSessionDep,
) -> NotificationSettingsOut:
    payload = req.model_dump(exclude_unset=True)
    for field in ("mode", "digest_hour", "digest_weekday"):
        if field in payload and payload[field] is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"{field.replace('_', ' ').capitalize()} cannot be empty",
            )

    quiet_start = payload.get("quiet_hours_start", user.quiet_hours_start)
    quiet_end = payload.get("quiet_hours_end", user.quiet_hours_end)
    if (quiet_start is None) != (quiet_end is None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Set both quiet hours start and end, or clear both",
        )
    if quiet_start is not None and quiet_start == quiet_end:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Quiet hours start and end must differ",
        )

    if "mode" in payload:
        user.notification_mode = payload["mode"]
    if "digest_hour" in payload:
        user.digest_hour = payload["digest_hour"]
    if "digest_weekday" in payload:
        user.digest_weekday = payload["digest_weekday"]
    user.quiet_hours_start = quiet_start
    user.quiet_hours_end = quiet_end
    await db_session.commit()
    await db_session.refresh(user)
    return notification_settings_out(user)


@router.post("/telegram/link", response_model=TelegramLinkResponse)
async def create_telegram_link(
    user: CurrentUserDep, db_session: DbSessionDep
) -> TelegramLinkResponse:
    code = secrets.token_urlsafe(24)
    expires_at = datetime.now(UTC) + timedelta(minutes=LINK_CODE_TTL_MINUTES)
    user.tg_link_code = code
    user.tg_link_expires_at = expires_at
    await db_session.commit()
    deep_link = f"https://t.me/{settings.telegram_bot_username}?start={code}"
    return TelegramLinkResponse(
        code=code, deep_link=deep_link, expires_at=expires_at.isoformat()
    )


@router.delete("/telegram/link", response_model=TelegramStatusResponse)
async def unlink_telegram(
    user: CurrentUserDep, db_session: DbSessionDep
) -> TelegramStatusResponse:
    user.tg_id = None
    user.tg_link_code = None
    user.tg_link_expires_at = None
    await db_session.commit()
    return TelegramStatusResponse(linked=False)
