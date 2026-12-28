"""FastAPI 依赖：会话鉴权、CSRF 校验与管理员权限。"""

from __future__ import annotations

from fastapi import Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.schemas.common import ApiError
from app.security.csrf import constant_time_equals, hash_token, verify_anonymous_csrf
from app.services.auth_service import AuthContext

CSRF_HEADER = "X-CSRF-Token"


def set_session_cookie(response: Response, settings, bundle) -> None:
    max_age = None
    if bundle.session.keep_logged_in:
        max_age = int(settings.session_keep_days) * 24 * 3600
    response.set_cookie(
        key=settings.session_cookie_name,
        value=bundle.session_token,
        max_age=max_age,
        path="/",
        secure=True,
        httponly=True,
        samesite="Lax",
    )


def clear_session_cookie(response: Response, settings) -> None:
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        secure=True,
        httponly=True,
        samesite="Lax",
    )


def set_anon_csrf_cookie(response: Response, settings, cookie_value: str, ttl: int) -> None:
    response.set_cookie(
        key=settings.anon_csrf_cookie_name,
        value=cookie_value,
        max_age=int(ttl),
        path="/",
        secure=True,
        httponly=True,
        samesite="Lax",
    )


def clear_anon_csrf_cookie(response: Response, settings) -> None:
    response.delete_cookie(
        key=settings.anon_csrf_cookie_name,
        path="/",
        secure=True,
        httponly=True,
        samesite="Lax",
    )


def client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _csrf_header(request: Request) -> str | None:
    value = request.headers.get(CSRF_HEADER)
    return value.strip() if value else None


def _check_session_csrf(request: Request, auth: AuthContext) -> None:
    header_value = _csrf_header(request)
    if not header_value:
        raise ApiError("CSRF_MISSING", "缺少 CSRF 令牌", status_code=403)
    if not constant_time_equals(
        hash_token(header_value), auth.session.csrf_token_hash
    ):
        raise ApiError("CSRF_INVALID", "CSRF 令牌无效", status_code=403)


async def get_current_auth(
    request: Request, session: AsyncSession = Depends(get_session)
) -> AuthContext:
    settings = request.app.state.settings
    raw_token = request.cookies.get(settings.session_cookie_name)
    auth = await request.app.state.auth_service.get_auth_context(session, raw_token)
    if auth is None:
        raise ApiError("AUTH_REQUIRED", "登录状态已失效，请重新登录", status_code=401)
    return auth


async def require_session_csrf(
    request: Request, auth: AuthContext = Depends(get_current_auth)
) -> AuthContext:
    _check_session_csrf(request, auth)
    return auth


async def require_admin_setup(
    request: Request, auth: AuthContext = Depends(get_current_auth)
) -> AuthContext:
    _check_session_csrf(request, auth)
    if auth.user.role != "admin":
        raise ApiError("ADMIN_REQUIRED", "需要管理员权限", status_code=403)
    return auth


async def require_admin(
    auth: AuthContext = Depends(get_current_auth),
) -> AuthContext:
    if auth.user.role != "admin":
        raise ApiError("ADMIN_REQUIRED", "需要管理员权限", status_code=403)
    if auth.user.totp_enabled_at is None:
        raise ApiError(
            "TOTP_SETUP_REQUIRED", "请先完成管理员二次验证绑定", status_code=403
        )
    return auth


async def require_admin_verified_write(
    request: Request, auth: AuthContext = Depends(require_admin)
) -> AuthContext:
    _check_session_csrf(request, auth)
    return auth


async def verify_public_csrf(request: Request) -> None:
    settings = request.app.state.settings
    header_value = _csrf_header(request)
    if not header_value:
        raise ApiError("CSRF_MISSING", "缺少 CSRF 令牌", status_code=403)
    cookie_value = request.cookies.get(settings.anon_csrf_cookie_name)
    if not verify_anonymous_csrf(
        settings, cookie_value=cookie_value, csrf_token=header_value
    ):
        raise ApiError("CSRF_INVALID", "CSRF 令牌无效", status_code=403)


async def verify_public_or_session_csrf(
    request: Request, session: AsyncSession = Depends(get_session)
) -> None:
    """找回/重置密码等公开流程：接受匿名令牌，也接受已登录会话的令牌。"""
    settings = request.app.state.settings
    header_value = _csrf_header(request)
    if not header_value:
        raise ApiError("CSRF_MISSING", "缺少 CSRF 令牌", status_code=403)
    cookie_value = request.cookies.get(settings.anon_csrf_cookie_name)
    if verify_anonymous_csrf(
        settings, cookie_value=cookie_value, csrf_token=header_value
    ):
        return
    raw_session = request.cookies.get(settings.session_cookie_name)
    if raw_session:
        auth = await request.app.state.auth_service.get_auth_context(
            session, raw_session
        )
        if auth is not None and constant_time_equals(
            hash_token(header_value), auth.session.csrf_token_hash
        ):
            return
    raise ApiError("CSRF_INVALID", "CSRF 令牌无效", status_code=403)
