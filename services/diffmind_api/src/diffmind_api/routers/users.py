import secrets
from datetime import UTC, datetime, time, timedelta

from diffmind_core.db import AuditEvent
from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from sqlalchemy import select

from diffmind_api.audit import record_audit
from diffmind_api.db import DbSessionDep
from diffmind_api.models import (
    AuditEventOut,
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
from diffmind_api.totp import decrypt_secret, encrypt_secret

router = APIRouter(prefix="/users/me", tags=["users"])

LINK_CODE_TTL_MINUTES = 15


def _format_time(value: time | None) -> str | None:
    return value.strftime("%H:%M") if value is not None else None


def notification_settings_out(
    user, *, include_secret: bool = False
) -> NotificationSettingsOut:
    webhook_secret = None
    if include_secret and user.webhook_secret:
        webhook_secret = decrypt_secret(user.webhook_secret)
    return NotificationSettingsOut(
        mode=user.notification_mode,
        digest_hour=user.digest_hour,
        digest_weekday=user.digest_weekday,
        quiet_hours_start=_format_time(user.quiet_hours_start),
        quiet_hours_end=_format_time(user.quiet_hours_end),
        timezone=user.timezone or "UTC",
        email_notifications_enabled=bool(user.email_notifications_enabled),
        webhook_url=user.webhook_url,
        webhook_secret=webhook_secret,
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


@router.get("/audit", response_model=list[AuditEventOut])
async def list_audit_events(
    user: CurrentUserDep,
    db_session: DbSessionDep,
    limit: int = Query(default=50, ge=1, le=100),
    before_id: int | None = Query(default=None, ge=1),
) -> list[AuditEventOut]:
    query = select(AuditEvent).where(AuditEvent.user_id == user.id)
    if before_id is not None:
        query = query.where(AuditEvent.id < before_id)
    query = query.order_by(AuditEvent.id.desc()).limit(limit)
    events = list((await db_session.execute(query)).scalars().all())
    return [
        AuditEventOut(
            id=event.id,
            event=event.event,
            created_at=event.created_at.isoformat(),
            ip_address=event.ip_address,
            user_agent=event.user_agent,
            details=dict(event.details or {}),
        )
        for event in events
    ]


@router.get("/notifications", response_model=NotificationSettingsOut)
async def get_notification_settings(
    user: CurrentUserDep,
) -> NotificationSettingsOut:
    return notification_settings_out(user)


@router.patch("/notifications", response_model=NotificationSettingsOut)
async def update_notification_settings(
    request: Request,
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
    if (
        "email_notifications_enabled" in payload
        and payload["email_notifications_enabled"] is None
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Email notifications cannot be empty",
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
    if "email_notifications_enabled" in payload:
        user.email_notifications_enabled = bool(payload["email_notifications_enabled"])
        if user.email_notifications_enabled and user.email_verified_at is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Verify your email address before enabling email notifications",
            )
    reveal_webhook_secret = False
    if "webhook_url" in payload:
        webhook_url = payload["webhook_url"]
        if webhook_url is None:
            user.webhook_url = None
            user.webhook_secret = None
        else:
            user.webhook_url = webhook_url
            if not user.webhook_secret:
                user.webhook_secret = encrypt_secret(secrets.token_urlsafe(32))
                reveal_webhook_secret = True
    await record_audit(
        db_session,
        user_id=user.id,
        event="notification_settings_updated",
        request=request,
        details={
            "email_notifications_enabled": bool(user.email_notifications_enabled),
            "webhook_enabled": user.webhook_url is not None,
        },
    )
    await db_session.commit()
    await db_session.refresh(user)
    return notification_settings_out(user, include_secret=reveal_webhook_secret)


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
    request: Request, user: CurrentUserDep, db_session: DbSessionDep
) -> TelegramStatusResponse:
    user.tg_id = None
    user.tg_link_code = None
    user.tg_link_expires_at = None
    await record_audit(
        db_session, user_id=user.id, event="telegram_unlinked", request=request
    )
    await db_session.commit()
    return TelegramStatusResponse(linked=False)
