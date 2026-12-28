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
)
from app.db.session import get_session
from app.schemas.auth import LoginRequest, TotpLoginRequest
from app.schemas.common import json_ok
from app.schemas.me import user_public_data
from app.security.csrf import issue_anonymous_csrf
from app.services.auth_service import AuthContext, utcnow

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
