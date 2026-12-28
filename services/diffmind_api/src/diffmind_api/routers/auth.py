import uuid
from datetime import UTC, datetime, timedelta

from diffmind_core.db import RecoveryCode, RefreshSession, User, WebAuthnCredential
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from diffmind_api.audit import record_audit
from diffmind_api.db import DbSessionDep
from diffmind_api.email_outbox import PASSWORD_RESET_KIND, cancel_pending_emails
from diffmind_api.email_verification import (
    cancel_pending_verification_emails,
    hash_token,
    hash_verification_token,
    queue_verification_email,
)
from diffmind_api.models import (
    ChangePasswordRequest,
    EmailResendResponse,
    EmailVerificationResponse,
    ForgotPasswordRequest,
    LoginRequest,
    PasswordActionResponse,
    PasswordResetResponse,
    RecoveryCodesResponse,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    SessionOut,
    TokenResponse,
    TrustedDeviceOut,
    TwoFactorChallengeResponse,
    TwoFactorCodeRequest,
    TwoFactorDisableRequest,
    TwoFactorEnableResponse,
    TwoFactorLoginRequest,
    TwoFactorSetupResponse,
    UserOut,
    VerifyEmailRequest,
)
from diffmind_api.password_reset import queue_password_reset_email
from diffmind_api.password_security import ensure_password_not_breached
from diffmind_api.rate_limit import client_ip, enforce_rate_limit
from diffmind_api.security import (
    DUMMY_PASSWORD_HASH,
    CurrentAuthDep,
    clear_refresh_cookie,
    create_access_token,
    hash_password,
    set_refresh_cookie,
    verify_password,
)
from diffmind_api.sessions import (
    REFRESH_COOKIE_NAME,
    SessionError,
    create_session,
    revoke_all_sessions,
    revoke_session_by_token,
    rotate_refresh_token,
)
from diffmind_api.settings import settings
from diffmind_api.timezones import apply_request_timezone, request_timezone
from diffmind_api.totp import (
    build_otpauth_uri,
    consume_challenge_token,
    create_challenge_token,
    decode_challenge_token,
    decrypt_secret,
    encrypt_secret,
    generate_secret,
    replace_recovery_codes,
    verify_and_consume_code,
    verify_totp_code,
)
from diffmind_api.trusted_devices import (
    TRUSTED_DEVICE_COOKIE_NAME,
    clear_trusted_device_cookie,
    create_trusted_device,
    list_trusted_devices,
    revoke_all_trusted_devices,
    set_trusted_device_cookie,
    verify_trusted_device,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _token_response(
    user_id: int, session_id: uuid.UUID, refresh_token: str, response: Response
) -> TokenResponse:
    set_refresh_cookie(response, refresh_token)
    return TokenResponse(
        access_token=create_access_token(user_id, session_id),
        expires_in=settings.access_token_ttl_minutes * 60,
    )


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=UserOut)
async def register(
    req: RegisterRequest, request: Request, db_session: DbSessionDep
) -> User:
    await enforce_rate_limit(
        "register:ip",
        client_ip(request),
        settings.rate_limit_register_per_ip_per_hour,
        3600,
    )
    now = datetime.now(UTC)
    password = req.password.get_secret_value()
    await ensure_password_not_breached(password)
    password_hash = hash_password(password)
    stmt = (
        pg_insert(User)
        .values(
            email=str(req.email),
            password_hash=password_hash,
            timezone=request_timezone(request),
            email_verified_at=None if settings.email_verification_enabled else now,
        )
        .on_conflict_do_nothing(index_elements=[func.lower(User.email)])
        .returning(User)
    )
    result = await db_session.execute(stmt)
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User with this email already exists",
        )
    if settings.email_verification_enabled:
        await queue_verification_email(db_session, user, now)
    await record_audit(
        db_session,
        user_id=user.id,
        event="account_registered",
        request=request,
    )
    await db_session.commit()
    return user


@router.post("/login", response_model=TokenResponse | TwoFactorChallengeResponse)
async def login(
    req: LoginRequest,
    request: Request,
    response: Response,
    db_session: DbSessionDep,
) -> TokenResponse | TwoFactorChallengeResponse:
    await enforce_rate_limit(
        "login:ip",
        client_ip(request),
        settings.rate_limit_login_per_ip_per_minute,
        60,
    )
    await enforce_rate_limit(
        "login:email",
        str(req.email).lower(),
        settings.rate_limit_login_per_email_per_minute,
        60,
    )
    result = await db_session.execute(
        select(User).where(func.lower(User.email) == str(req.email).lower())
    )
    user = result.scalar_one_or_none()
    password_valid = verify_password(
        req.password.get_secret_value(),
        user.password_hash if user is not None else DUMMY_PASSWORD_HASH,
    )
    if user is None or not password_valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    if settings.email_verification_enabled and user.email_verified_at is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Email is not verified. Check your inbox or request a new "
                "verification email."
            ),
        )
    now = datetime.now(UTC)
    if user.totp_enabled_at is not None:
        trusted_token = request.cookies.get(TRUSTED_DEVICE_COOKIE_NAME)
        if not await verify_trusted_device(db_session, user.id, trusted_token, now=now):
            challenge_token = await create_challenge_token(user.id, now=now)
            response.status_code = status.HTTP_202_ACCEPTED
            return TwoFactorChallengeResponse(
                challenge_token=challenge_token,
                expires_in=settings.two_factor_challenge_ttl_seconds,
            )
        tokens = create_session(db_session, user.id, request, now=now)
        apply_request_timezone(request, user)
        await record_audit(
            db_session,
            user_id=user.id,
            event="login_2fa_trusted",
            request=request,
        )
        await db_session.commit()
        return _token_response(
            user.id, tokens.session.id, tokens.refresh_token, response
        )
    tokens = create_session(db_session, user.id, request, now=now)
    apply_request_timezone(request, user)
    await record_audit(
        db_session,
        user_id=user.id,
        event="login",
        request=request,
    )
    await db_session.commit()
    return _token_response(user.id, tokens.session.id, tokens.refresh_token, response)


@router.post("/login/2fa", response_model=TokenResponse)
async def login_two_factor(
    req: TwoFactorLoginRequest,
    request: Request,
    response: Response,
    db_session: DbSessionDep,
) -> TokenResponse:
    await enforce_rate_limit(
        "2fa:ip",
        client_ip(request),
        settings.rate_limit_2fa_per_ip_per_minute,
        60,
    )
    decoded = decode_challenge_token(req.challenge_token)
    if decoded is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired two-factor challenge",
        )
    user_id, _jti = decoded
    await enforce_rate_limit(
        "2fa:user",
        str(user_id),
        settings.rate_limit_2fa_per_user_per_minute,
        60,
    )
    result = await db_session.execute(
        select(User).where(User.id == user_id).with_for_update()
    )
    user = result.scalar_one_or_none()
    if user is None or user.totp_enabled_at is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired two-factor challenge",
        )
    now = datetime.now(UTC)
    if not await verify_and_consume_code(
        db_session, user, req.code.get_secret_value(), now=now
    ):
        await db_session.rollback()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication code",
        )
    consumed_user_id = await consume_challenge_token(req.challenge_token)
    if consumed_user_id != user.id:
        await db_session.rollback()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired two-factor challenge",
        )
    tokens = create_session(db_session, user.id, request, now=now)
    apply_request_timezone(request, user)
    if req.trust_device:
        trusted_token = await create_trusted_device(
            db_session, user.id, request, now=now
        )
        set_trusted_device_cookie(response, trusted_token)
    await record_audit(
        db_session,
        user_id=user.id,
        event="login_2fa",
        request=request,
        details={"trusted_device": req.trust_device},
    )
    await db_session.commit()
    return _token_response(user.id, tokens.session.id, tokens.refresh_token, response)


@router.post("/refresh", response_model=TokenResponse)
async def refresh_tokens(
    request: Request, response: Response, db_session: DbSessionDep
):
    await enforce_rate_limit(
        "refresh:ip",
        client_ip(request),
        settings.rate_limit_refresh_per_ip_per_minute,
        60,
    )
    refresh_token = request.cookies.get(REFRESH_COOKIE_NAME)
    try:
        tokens = await rotate_refresh_token(db_session, refresh_token, request)
    except SessionError as exc:
        await db_session.rollback()
        failure = JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": str(exc)},
        )
        clear_refresh_cookie(failure)
        return failure
    await db_session.commit()
    return _token_response(
        tokens.session.user_id,
        tokens.session.id,
        tokens.refresh_token,
        response,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response, db_session: DbSessionDep):
    refresh_token = request.cookies.get(REFRESH_COOKIE_NAME)
    user_id = await revoke_session_by_token(db_session, refresh_token)
    if user_id is not None:
        await record_audit(db_session, user_id=user_id, event="logout", request=request)
    await db_session.commit()
    clear_refresh_cookie(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.post("/verify-email", response_model=EmailVerificationResponse)
async def verify_email(
    req: VerifyEmailRequest, request: Request, db_session: DbSessionDep
) -> EmailVerificationResponse:
    await enforce_rate_limit(
        "verify:ip",
        client_ip(request),
        settings.rate_limit_verify_per_ip_per_minute,
        60,
    )
    now = datetime.now(UTC)
    token_hash = hash_verification_token(req.token.strip())
    result = await db_session.execute(
        select(User)
        .where(User.email_verification_token_hash == token_hash)
        .with_for_update()
    )
    user = result.scalar_one_or_none()
    if (
        user is None
        or user.email_verification_expires_at is None
        or user.email_verification_expires_at <= now
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification link is invalid or expired",
        )

    user.email_verified_at = now
    user.email_verification_token_hash = None
    user.email_verification_expires_at = None
    user.email_verification_sent_at = None
    await cancel_pending_verification_emails(db_session, user.id, now)
    await record_audit(
        db_session, user_id=user.id, event="email_verified", request=request
    )
    await db_session.commit()
    return EmailVerificationResponse()


@router.post(
    "/verify-email/resend",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=EmailResendResponse,
)
async def resend_verification_email(
    req: ResendVerificationRequest, request: Request, db_session: DbSessionDep
) -> EmailResendResponse:
    ip = client_ip(request)
    email = str(req.email).lower()
    limit = settings.rate_limit_email_per_ip_per_hour
    await enforce_rate_limit("email:ip", ip, limit, 3600)
    await enforce_rate_limit("verify-resend:email", email, limit, 3600)
    now = datetime.now(UTC)
    result = await db_session.execute(
        select(User)
        .where(func.lower(User.email) == str(req.email).lower())
        .with_for_update()
    )
    user = result.scalar_one_or_none()
    if (
        settings.email_verification_enabled
        and user is not None
        and user.email_verified_at is None
    ):
        cooldown = timedelta(
            seconds=settings.email_verification_resend_cooldown_seconds
        )
        if (
            user.email_verification_sent_at is None
            or user.email_verification_sent_at <= now - cooldown
        ):
            await queue_verification_email(db_session, user, now)
    await db_session.commit()
    return EmailResendResponse()


@router.post(
    "/password/forgot",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=PasswordActionResponse,
)
async def forgot_password(
    req: ForgotPasswordRequest, request: Request, db_session: DbSessionDep
) -> PasswordActionResponse:
    ip = client_ip(request)
    email = str(req.email).lower()
    limit = settings.rate_limit_email_per_ip_per_hour
    await enforce_rate_limit("email:ip", ip, limit, 3600)
    await enforce_rate_limit("password-forgot:email", email, limit, 3600)
    now = datetime.now(UTC)
    result = await db_session.execute(
        select(User)
        .where(func.lower(User.email) == str(req.email).lower())
        .with_for_update()
    )
    user = result.scalar_one_or_none()
    if settings.password_reset_enabled and user is not None:
        cooldown = timedelta(seconds=settings.password_reset_cooldown_seconds)
        if (
            user.password_reset_sent_at is None
            or user.password_reset_sent_at <= now - cooldown
        ):
            await queue_password_reset_email(db_session, user, now)
    await db_session.commit()
    return PasswordActionResponse()


@router.post("/password/reset", response_model=PasswordResetResponse)
async def reset_password(
    req: ResetPasswordRequest,
    request: Request,
    response: Response,
    db_session: DbSessionDep,
) -> PasswordResetResponse:
    await enforce_rate_limit(
        "password-reset:ip",
        client_ip(request),
        settings.rate_limit_password_reset_per_ip_per_minute,
        60,
    )
    now = datetime.now(UTC)
    token_hash = hash_token(req.token.strip())
    result = await db_session.execute(
        select(User)
        .where(User.password_reset_token_hash == token_hash)
        .with_for_update()
    )
    user = result.scalar_one_or_none()
    if (
        user is None
        or user.password_reset_expires_at is None
        or user.password_reset_expires_at <= now
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password reset link is invalid or expired",
        )

    new_password = req.new_password.get_secret_value()
    await ensure_password_not_breached(new_password)
    user.password_hash = hash_password(new_password)
    user.password_reset_token_hash = None
    user.password_reset_expires_at = None
    user.password_reset_sent_at = None
    await cancel_pending_emails(db_session, user.id, PASSWORD_RESET_KIND, now)
    await revoke_all_sessions(db_session, user.id, now=now)
    await revoke_all_trusted_devices(db_session, user.id)
    await db_session.execute(
        delete(WebAuthnCredential).where(WebAuthnCredential.user_id == user.id)
    )
    await record_audit(
        db_session, user_id=user.id, event="password_reset", request=request
    )
    await db_session.commit()
    clear_trusted_device_cookie(response)
    return PasswordResetResponse()


@router.post("/password/change", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    req: ChangePasswordRequest,
    request: Request,
    auth: CurrentAuthDep,
    response: Response,
    db_session: DbSessionDep,
) -> Response:
    user = auth.user
    await enforce_rate_limit(
        "password-change:user",
        str(user.id),
        settings.rate_limit_password_change_per_user_per_minute,
        60,
    )
    if not verify_password(req.current_password.get_secret_value(), user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )
    now = datetime.now(UTC)
    new_password = req.new_password.get_secret_value()
    await ensure_password_not_breached(new_password)
    user.password_hash = hash_password(new_password)
    user.password_reset_token_hash = None
    user.password_reset_expires_at = None
    user.password_reset_sent_at = None
    await cancel_pending_emails(db_session, user.id, PASSWORD_RESET_KIND, now)
    await revoke_all_sessions(db_session, user.id, now=now)
    await revoke_all_trusted_devices(db_session, user.id)
    await db_session.execute(
        delete(WebAuthnCredential).where(WebAuthnCredential.user_id == user.id)
    )
    await record_audit(
        db_session, user_id=user.id, event="password_changed", request=request
    )
    await db_session.commit()
    clear_refresh_cookie(response)
    clear_trusted_device_cookie(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(
    auth: CurrentAuthDep, db_session: DbSessionDep
) -> list[SessionOut]:
    now = datetime.now(UTC)
    result = await db_session.execute(
        select(RefreshSession)
        .where(
            RefreshSession.user_id == auth.user.id,
            RefreshSession.revoked_at.is_(None),
            RefreshSession.expires_at > now,
        )
        .order_by(RefreshSession.created_at.desc(), RefreshSession.id)
    )
    sessions = result.scalars().all()
    return [
        SessionOut(
            id=str(session.id),
            created_at=session.created_at.isoformat(),
            last_used_at=(
                session.last_used_at.isoformat()
                if session.last_used_at is not None
                else None
            ),
            expires_at=session.expires_at.isoformat(),
            user_agent=session.user_agent,
            ip_address=session.ip_address,
            is_current=session.id == auth.session.id,
        )
        for session in sessions
    ]


@router.delete("/sessions", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_other_sessions(
    request: Request, auth: CurrentAuthDep, db_session: DbSessionDep
) -> Response:
    await revoke_all_sessions(
        db_session, auth.user.id, except_session_id=auth.session.id
    )
    await record_audit(
        db_session,
        user_id=auth.user.id,
        event="sessions_revoked",
        request=request,
    )
    await db_session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: uuid.UUID,
    request: Request,
    auth: CurrentAuthDep,
    db_session: DbSessionDep,
) -> Response:
    result = await db_session.execute(
        select(RefreshSession)
        .where(
            RefreshSession.id == session_id,
            RefreshSession.user_id == auth.user.id,
        )
        .with_for_update()
    )
    session = result.scalar_one_or_none()
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Session not found"
        )
    was_current = session.id == auth.session.id
    if session.revoked_at is None:
        session.revoked_at = datetime.now(UTC)
    await record_audit(
        db_session,
        user_id=auth.user.id,
        event="session_revoked",
        request=request,
        details={"session_id": str(session.id)},
    )
    await db_session.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    if was_current:
        clear_refresh_cookie(response)
    return response


@router.post("/2fa/setup", response_model=TwoFactorSetupResponse)
async def setup_two_factor(
    auth: CurrentAuthDep,
    db_session: DbSessionDep,
) -> TwoFactorSetupResponse:
    await enforce_rate_limit(
        "2fa-manage:user",
        str(auth.user.id),
        settings.rate_limit_2fa_manage_per_user_per_minute,
        60,
    )
    result = await db_session.execute(
        select(User).where(User.id == auth.user.id).with_for_update()
    )
    user = result.scalar_one()
    if user.totp_enabled_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Two-factor authentication is already enabled",
        )
    secret = generate_secret()
    user.totp_secret_encrypted = encrypt_secret(secret)
    user.totp_last_used_step = None
    await db_session.commit()
    return TwoFactorSetupResponse(
        secret=secret,
        otpauth_uri=build_otpauth_uri(secret, user.email),
    )


@router.post("/2fa/enable", response_model=TwoFactorEnableResponse)
async def enable_two_factor(
    req: TwoFactorCodeRequest,
    request: Request,
    auth: CurrentAuthDep,
    db_session: DbSessionDep,
) -> TwoFactorEnableResponse:
    await enforce_rate_limit(
        "2fa-manage:user",
        str(auth.user.id),
        settings.rate_limit_2fa_manage_per_user_per_minute,
        60,
    )
    result = await db_session.execute(
        select(User).where(User.id == auth.user.id).with_for_update()
    )
    user = result.scalar_one()
    if user.totp_enabled_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Two-factor authentication is already enabled",
        )
    if user.totp_secret_encrypted is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Start two-factor setup first",
        )
    now = datetime.now(UTC)
    secret = decrypt_secret(user.totp_secret_encrypted)
    step = verify_totp_code(secret, req.code.get_secret_value(), now=now)
    if step is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid authentication code",
        )
    user.totp_enabled_at = now
    user.totp_last_used_step = step
    recovery_codes = await replace_recovery_codes(db_session, user.id)
    await revoke_all_sessions(
        db_session, user.id, except_session_id=auth.session.id, now=now
    )
    await record_audit(
        db_session, user_id=user.id, event="2fa_enabled", request=request
    )
    await db_session.commit()
    return TwoFactorEnableResponse(recovery_codes=recovery_codes)


@router.post("/2fa/disable", status_code=status.HTTP_204_NO_CONTENT)
async def disable_two_factor(
    req: TwoFactorDisableRequest,
    request: Request,
    auth: CurrentAuthDep,
    response: Response,
    db_session: DbSessionDep,
) -> Response:
    await enforce_rate_limit(
        "2fa-manage:user",
        str(auth.user.id),
        settings.rate_limit_2fa_manage_per_user_per_minute,
        60,
    )
    result = await db_session.execute(
        select(User).where(User.id == auth.user.id).with_for_update()
    )
    user = result.scalar_one()
    if user.totp_enabled_at is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Two-factor authentication is not enabled",
        )
    if not verify_password(req.password.get_secret_value(), user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )
    now = datetime.now(UTC)
    if not await verify_and_consume_code(
        db_session, user, req.code.get_secret_value(), now=now
    ):
        await db_session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid authentication code",
        )
    user.totp_secret_encrypted = None
    user.totp_enabled_at = None
    user.totp_last_used_step = None
    await db_session.execute(
        delete(RecoveryCode).where(RecoveryCode.user_id == user.id)
    )
    await revoke_all_sessions(
        db_session, user.id, except_session_id=auth.session.id, now=now
    )
    await revoke_all_trusted_devices(db_session, user.id)
    await record_audit(
        db_session, user_id=user.id, event="2fa_disabled", request=request
    )
    await db_session.commit()
    clear_trusted_device_cookie(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.post("/2fa/recovery-codes/regenerate", response_model=RecoveryCodesResponse)
async def regenerate_recovery_codes(
    req: TwoFactorDisableRequest,
    request: Request,
    auth: CurrentAuthDep,
    db_session: DbSessionDep,
) -> RecoveryCodesResponse:
    await enforce_rate_limit(
        "2fa-manage:user",
        str(auth.user.id),
        settings.rate_limit_2fa_manage_per_user_per_minute,
        60,
    )
    result = await db_session.execute(
        select(User).where(User.id == auth.user.id).with_for_update()
    )
    user = result.scalar_one()
    if user.totp_enabled_at is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Two-factor authentication is not enabled",
        )
    if not verify_password(req.password.get_secret_value(), user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )
    now = datetime.now(UTC)
    if not await verify_and_consume_code(
        db_session, user, req.code.get_secret_value(), now=now
    ):
        await db_session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid authentication code",
        )
    recovery_codes = await replace_recovery_codes(db_session, user.id)
    await record_audit(
        db_session,
        user_id=user.id,
        event="2fa_recovery_codes_regenerated",
        request=request,
    )
    await db_session.commit()
    return RecoveryCodesResponse(recovery_codes=recovery_codes)


@router.get("/2fa/trusted-devices", response_model=list[TrustedDeviceOut])
async def get_trusted_devices(
    auth: CurrentAuthDep, db_session: DbSessionDep
) -> list[TrustedDeviceOut]:
    devices = await list_trusted_devices(db_session, auth.user.id)
    return [
        TrustedDeviceOut(
            id=device.id,
            user_agent=device.user_agent,
            ip_address=device.ip_address,
            created_at=device.created_at.isoformat(),
            last_used_at=(
                device.last_used_at.isoformat()
                if device.last_used_at is not None
                else None
            ),
            expires_at=device.expires_at.isoformat(),
        )
        for device in devices
    ]


@router.delete("/2fa/trusted-devices", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_trusted_devices(
    request: Request,
    auth: CurrentAuthDep,
    db_session: DbSessionDep,
) -> Response:
    await enforce_rate_limit(
        "2fa-manage:user",
        str(auth.user.id),
        settings.rate_limit_2fa_manage_per_user_per_minute,
        60,
    )
    await revoke_all_trusted_devices(db_session, auth.user.id)
    await record_audit(
        db_session,
        user_id=auth.user.id,
        event="trusted_devices_revoked",
        request=request,
    )
    await db_session.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_trusted_device_cookie(response)
    return response
