import json
from datetime import UTC, datetime

from diffmind_core.db import User, WebAuthnCredential
from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import func, select

from diffmind_api.audit import record_audit
from diffmind_api.db import DbSessionDep
from diffmind_api.models import (
    PasskeyDeleteRequest,
    PasskeyLoginOptionsRequest,
    PasskeyLoginOptionsResponse,
    PasskeyLoginVerifyRequest,
    PasskeyOut,
    PasskeyRegisterRequest,
    PasskeyRegistrationOptionsResponse,
    TokenResponse,
)
from diffmind_api.rate_limit import client_ip, enforce_rate_limit
from diffmind_api.security import (
    CurrentUserDep,
    create_access_token,
    set_refresh_cookie,
    verify_password,
)
from diffmind_api.sessions import create_session
from diffmind_api.settings import settings
from diffmind_api.timezones import apply_request_timezone
from diffmind_api.webauthn import (
    WebAuthnError,
    WebAuthnUnavailableError,
    b64url_decode,
    b64url_encode,
    consume_challenge,
    new_challenge,
    rp_details,
    store_challenge,
    verify_assertion,
    verify_registration,
)

router = APIRouter(prefix="/auth/passkeys", tags=["passkeys"])

MAX_PASSKEYS_PER_USER = 10
RATE_LIMIT_WINDOW = 60


def _passkey_out(credential: WebAuthnCredential) -> PasskeyOut:
    return PasskeyOut(
        id=credential.id,
        name=credential.name,
        created_at=credential.created_at.isoformat(),
        last_used_at=(
            credential.last_used_at.isoformat() if credential.last_used_at else None
        ),
        transports=[item for item in (credential.transports or "").split(",") if item],
    )


def _unavailable(exc: WebAuthnUnavailableError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
    )


def _invalid() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Passkey verification failed",
    )


@router.get("", response_model=list[PasskeyOut])
async def list_passkeys(
    user: CurrentUserDep, db_session: DbSessionDep
) -> list[PasskeyOut]:
    result = await db_session.execute(
        select(WebAuthnCredential)
        .where(WebAuthnCredential.user_id == user.id)
        .order_by(WebAuthnCredential.created_at.desc(), WebAuthnCredential.id.desc())
    )
    return [_passkey_out(item) for item in result.scalars().all()]


@router.delete("/{passkey_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_passkey(
    passkey_id: int,
    req: PasskeyDeleteRequest,
    request: Request,
    user: CurrentUserDep,
    db_session: DbSessionDep,
) -> Response:
    await enforce_rate_limit(
        "passkey:manage",
        str(user.id),
        settings.rate_limit_2fa_manage_per_user_per_minute,
        RATE_LIMIT_WINDOW,
    )
    if not verify_password(req.password.get_secret_value(), user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )
    result = await db_session.execute(
        select(WebAuthnCredential).where(
            WebAuthnCredential.id == passkey_id,
            WebAuthnCredential.user_id == user.id,
        )
    )
    credential = result.scalar_one_or_none()
    if credential is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Passkey not found"
        )
    await db_session.delete(credential)
    await record_audit(
        db_session,
        user_id=user.id,
        event="passkey_deleted",
        request=request,
        details={"passkey_id": passkey_id},
    )
    await db_session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/register/options", response_model=PasskeyRegistrationOptionsResponse)
async def register_options(
    user: CurrentUserDep,
    db_session: DbSessionDep,
) -> PasskeyRegistrationOptionsResponse:
    await enforce_rate_limit(
        "passkey:manage",
        str(user.id),
        settings.rate_limit_2fa_manage_per_user_per_minute,
        RATE_LIMIT_WINDOW,
    )
    try:
        rp_id, rp_name, _origin = rp_details()
    except WebAuthnError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    result = await db_session.execute(
        select(WebAuthnCredential).where(WebAuthnCredential.user_id == user.id)
    )
    existing = list(result.scalars().all())
    if len(existing) >= MAX_PASSKEYS_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"You can register at most {MAX_PASSKEYS_PER_USER} passkeys",
        )
    challenge = new_challenge()
    try:
        await store_challenge("reg", challenge, user.id)
    except WebAuthnUnavailableError as exc:
        raise _unavailable(exc) from exc
    exclude = [
        {
            "type": "public-key",
            "id": item.credential_id,
            "transports": [
                value for value in (item.transports or "").split(",") if value
            ],
        }
        for item in existing
    ]
    return PasskeyRegistrationOptionsResponse(
        challenge=challenge,
        rp={"id": rp_id, "name": rp_name},
        user={
            "id": b64url_encode(f"diffmind-user-{user.id}".encode()),
            "name": user.email,
            "displayName": user.email,
        },
        pubKeyCredParams=[
            {"type": "public-key", "alg": -7},
            {"type": "public-key", "alg": -257},
        ],
        timeout=settings.webauthn_challenge_ttl_seconds * 1000,
        attestation="none",
        authenticatorSelection={
            "residentKey": "preferred",
            "userVerification": "required",
        },
        excludeCredentials=exclude,
    )


@router.post("/register/verify", response_model=PasskeyOut)
async def register_verify(
    req: PasskeyRegisterRequest,
    request: Request,
    user: CurrentUserDep,
    db_session: DbSessionDep,
) -> PasskeyOut:
    await enforce_rate_limit(
        "passkey:manage",
        str(user.id),
        settings.rate_limit_2fa_manage_per_user_per_minute,
        RATE_LIMIT_WINDOW,
    )
    if not verify_password(req.password.get_secret_value(), user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect",
        )
    payload = req.credential
    if payload.id != payload.rawId:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Credential id mismatch",
        )
    response = payload.response
    if not response.attestationObject:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Missing attestation object",
        )
    try:
        challenge = _challenge_from_client_data(response.clientDataJSON)
        stored_user_id = await consume_challenge("reg", challenge)
    except WebAuthnUnavailableError as exc:
        raise _unavailable(exc) from exc
    except WebAuthnError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid passkey response",
        ) from exc
    if stored_user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired passkey challenge",
        )
    try:
        rp_id, _rp_name, origin = rp_details()
        parsed = verify_registration(
            credential_id=payload.id,
            client_data_json=response.clientDataJSON,
            attestation_object=response.attestationObject,
            expected_challenge=challenge,
            expected_origin=origin,
            rp_id=rp_id,
        )
    except WebAuthnError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    duplicate = await db_session.execute(
        select(WebAuthnCredential.id).where(
            WebAuthnCredential.credential_id == payload.id
        )
    )
    if duplicate.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This passkey is already registered",
        )
    count_result = await db_session.execute(
        select(func.count())
        .select_from(WebAuthnCredential)
        .where(WebAuthnCredential.user_id == user.id)
    )
    if int(count_result.scalar_one()) >= MAX_PASSKEYS_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"You can register at most {MAX_PASSKEYS_PER_USER} passkeys",
        )
    transports = sorted(
        {
            item
            for item in response.transports
            if item in ("usb", "nfc", "ble", "hybrid", "internal")
        }
    )
    credential = WebAuthnCredential(
        user_id=user.id,
        credential_id=payload.id,
        public_key_pem=parsed.public_key_pem or "",
        algorithm=parsed.algorithm or "",
        sign_count=parsed.sign_count,
        name=req.name.strip(),
        aaguid=parsed.aaguid,
        transports=",".join(transports) or None,
    )
    db_session.add(credential)
    await db_session.flush()
    await record_audit(
        db_session,
        user_id=user.id,
        event="passkey_registered",
        request=request,
        details={"passkey_id": credential.id},
    )
    await db_session.commit()
    await db_session.refresh(credential)
    return _passkey_out(credential)


def _challenge_from_client_data(client_data_json: str) -> str:
    try:
        data = json.loads(b64url_decode(client_data_json).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, WebAuthnError) as exc:
        raise WebAuthnError("Invalid client data") from exc
    if not isinstance(data, dict):
        raise WebAuthnError("Missing WebAuthn challenge")
    challenge = data.get("challenge")
    if not isinstance(challenge, str):
        raise WebAuthnError("Missing WebAuthn challenge")
    return challenge


@router.post("/login/options", response_model=PasskeyLoginOptionsResponse)
async def login_options(
    req: PasskeyLoginOptionsRequest,
    request: Request,
    db_session: DbSessionDep,
) -> PasskeyLoginOptionsResponse:
    email = str(req.email).lower()
    await enforce_rate_limit(
        "login:ip",
        client_ip(request),
        settings.rate_limit_login_per_ip_per_minute,
        RATE_LIMIT_WINDOW,
    )
    await enforce_rate_limit(
        "login:email",
        email,
        settings.rate_limit_login_per_email_per_minute,
        RATE_LIMIT_WINDOW,
    )
    try:
        rp_id, _rp_name, _origin = rp_details()
    except WebAuthnError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    user_result = await db_session.execute(
        select(User).where(func.lower(User.email) == email)
    )
    user = user_result.scalar_one_or_none()
    allow: list[dict[str, object]] = []
    bound_user_id = 0
    if user is not None:
        bound_user_id = user.id
        credentials = await db_session.execute(
            select(WebAuthnCredential).where(WebAuthnCredential.user_id == user.id)
        )
        for item in credentials.scalars().all():
            transports = [
                value for value in (item.transports or "").split(",") if value
            ]
            entry: dict[str, object] = {
                "type": "public-key",
                "id": item.credential_id,
            }
            if transports:
                entry["transports"] = transports
            allow.append(entry)
    challenge = new_challenge()
    try:
        await store_challenge("auth", challenge, bound_user_id)
    except WebAuthnUnavailableError as exc:
        raise _unavailable(exc) from exc
    return PasskeyLoginOptionsResponse(
        challenge=challenge,
        rpId=rp_id,
        timeout=settings.webauthn_challenge_ttl_seconds * 1000,
        userVerification="required",
        allowCredentials=allow,
    )


@router.post("/login/verify", response_model=TokenResponse)
async def login_verify(
    req: PasskeyLoginVerifyRequest,
    request: Request,
    response: Response,
    db_session: DbSessionDep,
) -> TokenResponse:
    await enforce_rate_limit(
        "login:ip",
        client_ip(request),
        settings.rate_limit_login_per_ip_per_minute,
        RATE_LIMIT_WINDOW,
    )
    payload = req.credential
    response_data = payload.response
    if not response_data.authenticatorData or not response_data.signature:
        raise _invalid()
    credential_result = await db_session.execute(
        select(WebAuthnCredential)
        .where(WebAuthnCredential.credential_id == payload.id)
        .with_for_update()
    )
    credential = credential_result.scalar_one_or_none()
    if credential is None:
        raise _invalid()
    await enforce_rate_limit(
        "passkey:login:user",
        str(credential.user_id),
        settings.rate_limit_login_per_email_per_minute,
        RATE_LIMIT_WINDOW,
    )
    try:
        challenge = _challenge_from_client_data(response_data.clientDataJSON)
        stored_user_id = await consume_challenge("auth", challenge)
    except WebAuthnUnavailableError as exc:
        raise _unavailable(exc) from exc
    except WebAuthnError as exc:
        raise _invalid() from exc
    if stored_user_id is None or stored_user_id not in (0, credential.user_id):
        raise _invalid()
    try:
        rp_id, _rp_name, origin = rp_details()
        returned_sign_count = verify_assertion(
            public_key_pem=credential.public_key_pem,
            algorithm=credential.algorithm,
            client_data_json=response_data.clientDataJSON,
            authenticator_data=response_data.authenticatorData,
            signature=response_data.signature,
            expected_challenge=challenge,
            expected_origin=origin,
            rp_id=rp_id,
        )
    except WebAuthnError as exc:
        raise _invalid() from exc
    if credential.sign_count > 0 and returned_sign_count <= credential.sign_count:
        raise _invalid()
    user_result = await db_session.execute(
        select(User).where(User.id == credential.user_id).with_for_update()
    )
    user = user_result.scalar_one_or_none()
    if user is None:
        raise _invalid()
    if settings.email_verification_enabled and user.email_verified_at is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Email is not verified. Check your inbox or request a new "
                "verification email."
            ),
        )
    now = datetime.now(UTC)
    credential.sign_count = max(credential.sign_count, returned_sign_count)
    credential.last_used_at = now
    tokens = create_session(db_session, user.id, request, now=now)
    apply_request_timezone(request, user)
    await record_audit(
        db_session,
        user_id=user.id,
        event="login_passkey",
        request=request,
        details={"passkey_id": credential.id},
    )
    await db_session.commit()
    set_refresh_cookie(response, tokens.refresh_token)
    return TokenResponse(
        access_token=create_access_token(user.id, tokens.session.id),
        expires_in=settings.access_token_ttl_minutes * 60,
    )
