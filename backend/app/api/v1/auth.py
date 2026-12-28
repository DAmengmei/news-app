"""认证接口：匿名/会话 CSRF、密码登录、TOTP 二次验证与退出。"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    clear_anon_csrf_cookie,
    clear_session_cookie,
    client_ip,
    require_session_csrf,
    set_anon_csrf_cookie,
    set_session_cookie,
    verify_public_csrf,
    verify_public_or_session_csrf,
)
from app.db.session import get_session
from app.schemas.auth import (
    ForgotPasswordRequest,
    LoginRequest,
    RegisterCompleteRequest,
    RegisterStartRequest,
    RegisterVerifyRequest,
    ResetPasswordConfirmRequest,
    TotpLoginRequest,
)
from app.schemas.common import ApiError, json_ok
from app.schemas.me import user_public_data
from app.security.csrf import issue_anonymous_csrf
from app.services.auth_service import AuthContext, ip_prefix, utcnow

router = APIRouter(prefix="/auth", tags=["auth"])


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


@router.get("/csrf")
async def get_csrf(request: Request, session: AsyncSession = Depends(get_session)):
    settings = request.app.state.settings
    raw_session = request.cookies.get(settings.session_cookie_name)
    rotated = await request.app.state.auth_service.rotate_session_csrf(
        session, raw_session
    )
    if rotated is not None:
        _user, user_session, csrf_token = rotated
        await session.commit()
        remaining = max(
            1,
            int(
                (
                    user_session.expires_at
                    - datetime.now(timezone.utc)
                ).total_seconds()
            ),
        )
        response = json_ok(
            {
                "mode": "session",
                "csrf_token": csrf_token,
                "expires_in_sec": remaining,
            }
        )
        clear_anon_csrf_cookie(response, settings)
        return response
    cookie_value, csrf_token, ttl = issue_anonymous_csrf(
        settings, now=datetime.now(timezone.utc)
    )
    response = json_ok(
        {
            "mode": "anonymous",
            "csrf_token": csrf_token,
            "expires_in_sec": ttl,
        }
    )
    set_anon_csrf_cookie(response, settings, cookie_value, ttl)
    return response


@router.get("/invites/{code}/check")
async def invite_check(
    code: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    available = await request.app.state.invite_service.is_available(session, code)
    return json_ok({"available": bool(available)})


@router.post("/register/start", dependencies=[Depends(verify_public_csrf)])
async def register_start(
    payload: RegisterStartRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    result = await request.app.state.verification_service.register_start(
        session,
        invite_code=payload.invite_code,
        email=payload.email,
        accepted_terms=payload.accepted_terms,
        ip_value=client_ip(request),
        now=datetime.now(timezone.utc),
    )
    await session.commit()
    return json_ok(result)


@router.post("/register/verify", dependencies=[Depends(verify_public_csrf)])
async def register_verify(
    payload: RegisterVerifyRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    try:
        result = await request.app.state.verification_service.register_verify(
            session,
            email=payload.email,
            otp_code=payload.otp_code,
            now=datetime.now(timezone.utc),
        )
    except ApiError as exc:
        # 失败次数、验证码作废等状态需要在返回错误前持久化。
        if exc.code == "OTP_INVALID":
            await session.commit()
        raise
    await session.commit()
    return json_ok(result)


@router.post("/register/complete", dependencies=[Depends(verify_public_csrf)])
async def register_complete(
    payload: RegisterCompleteRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    settings = request.app.state.settings
    bundle = await request.app.state.auth_service.complete_registration(
        session,
        invite_code=payload.invite_code,
        register_ticket=payload.register_ticket,
        password=payload.password,
        password_confirm=payload.password_confirm,
        device_name=payload.device_name,
        device_type=payload.device_type,
        user_agent=request.headers.get("user-agent"),
        ip_prefix_value=ip_prefix(client_ip(request)),
        now=datetime.now(timezone.utc),
    )
    await session.commit()
    response = json_ok(
        {
            "status": "authenticated",
            "user": user_public_data(bundle.user),
            "csrf_token": bundle.csrf_token,
            "keep_logged_in": False,
            "expires_at": _iso(bundle.expires_at),
        }
    )
    set_session_cookie(response, settings, bundle)
    clear_anon_csrf_cookie(response, settings)
    return response


@router.post("/password/forgot", dependencies=[Depends(verify_public_or_session_csrf)])
async def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    result = await request.app.state.verification_service.request_password_reset(
        session,
        email=payload.email,
        ip_value=client_ip(request),
        now=datetime.now(timezone.utc),
    )
    await session.commit()
    return json_ok(result)


@router.get("/password/reset/verify")
async def verify_password_reset(
    request: Request,
    token: str = "",
    session: AsyncSession = Depends(get_session),
):
    result = await request.app.state.verification_service.verify_password_reset_token(
        session,
        token=token,
        now=datetime.now(timezone.utc),
    )
    return json_ok(result)


@router.post(
    "/password/reset/confirm", dependencies=[Depends(verify_public_or_session_csrf)]
)
async def confirm_password_reset(
    payload: ResetPasswordConfirmRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    result = await request.app.state.auth_service.confirm_password_reset(
        session,
        reset_token=payload.reset_token,
        new_password=payload.new_password,
        new_password_confirm=payload.new_password_confirm,
        now=datetime.now(timezone.utc),
    )
    await session.commit()
    return json_ok(result)


@router.post("/login", dependencies=[Depends(verify_public_csrf)])
async def login(
    payload: LoginRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    settings = request.app.state.settings
    auth_service = request.app.state.auth_service
    outcome = await auth_service.authenticate(
        session,
        email=payload.email,
        password=payload.password,
        keep_logged_in=payload.keep_logged_in,
        device_name=payload.device_name,
        device_type=payload.device_type,
        user_agent=request.headers.get("user-agent"),
        ip_value=client_ip(request),
        limiter=request.app.state.rate_limiter,
        now=datetime.now(timezone.utc),
    )
    if outcome.status == "totp_required":
        return json_ok(
            {
                "status": "totp_required",
                "challenge_token": outcome.challenge_token,
                "expires_in_sec": outcome.challenge_expires_in,
            }
        )
    assert outcome.bundle is not None and outcome.user is not None
    await session.commit()
    response = json_ok(
        {
            "status": outcome.status,
            "user": user_public_data(outcome.user),
            "csrf_token": outcome.bundle.csrf_token,
            "keep_logged_in": bool(payload.keep_logged_in),
            "expires_at": _iso(outcome.bundle.expires_at),
        }
    )
    set_session_cookie(response, settings, outcome.bundle)
    clear_anon_csrf_cookie(response, settings)
    return response


@router.post("/login/totp", dependencies=[Depends(verify_public_csrf)])
async def login_totp(
    payload: TotpLoginRequest,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    settings = request.app.state.settings
    auth_service = request.app.state.auth_service
    outcome = await auth_service.complete_totp_login(
        session,
        challenge_token=payload.challenge_token,
        code=payload.totp_or_recovery_code,
        device_name=payload.device_name,
        device_type=payload.device_type,
        user_agent=request.headers.get("user-agent"),
        ip_value=client_ip(request),
        limiter=request.app.state.rate_limiter,
        now=datetime.now(timezone.utc),
    )
    assert outcome.bundle is not None and outcome.user is not None
    await session.commit()
    response = json_ok(
        {
            "status": "authenticated",
            "user": user_public_data(outcome.user),
            "csrf_token": outcome.bundle.csrf_token,
            "keep_logged_in": bool(outcome.bundle.session.keep_logged_in),
            "expires_at": _iso(outcome.bundle.expires_at),
        }
    )
    set_session_cookie(response, settings, outcome.bundle)
    clear_anon_csrf_cookie(response, settings)
    return response


@router.post("/logout")
async def logout(
    request: Request,
    auth: AuthContext = Depends(require_session_csrf),
    session: AsyncSession = Depends(get_session),
):
    settings = request.app.state.settings
    await request.app.state.auth_service.revoke_session(
        session, auth, now=utcnow()
    )
    await session.commit()
    response = json_ok({"logged_out": True})
    clear_session_cookie(response, settings)
    return response
