"""当前成员信息与管理员 TOTP 绑定/恢复码接口。"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    clear_session_cookie,
    get_current_auth,
    require_admin_setup,
    require_admin_verified_write,
    require_session_csrf,
)
from app.db.models.user import UserPreference
from app.db.session import get_session
from app.schemas.auth import (
    RecoveryCodesRegenerateRequest,
    TotpConfirmRequest,
    TotpSetupRequest,
)
from app.schemas.common import json_ok
from app.schemas.me import user_public_data
from app.schemas.preferences import PreferencesUpdateRequest
from app.services.auth_service import AuthContext

router = APIRouter(prefix="/me", tags=["me"])


@router.get("")
async def get_me(
    auth: AuthContext = Depends(get_current_auth),
    session: AsyncSession = Depends(get_session),
):
    preference = await session.get(UserPreference, int(auth.user.id))
    return json_ok(user_public_data(auth.user, preference))


@router.get("/preferences")
async def get_preferences(
    request: Request,
    auth: AuthContext = Depends(get_current_auth),
    session: AsyncSession = Depends(get_session),
):
    data = await request.app.state.preferences_service.get_payload(
        session, int(auth.user.id)
    )
    return json_ok(data)


@router.put("/preferences")
async def update_preferences(
    payload: PreferencesUpdateRequest,
    request: Request,
    auth: AuthContext = Depends(require_session_csrf),
    session: AsyncSession = Depends(get_session),
):
    data = await request.app.state.preferences_service.update(
        session, auth.user, payload
    )
    await session.commit()
    return json_ok(data)


@router.post("/onboarding/complete")
async def complete_onboarding(
    request: Request,
    auth: AuthContext = Depends(require_session_csrf),
    session: AsyncSession = Depends(get_session),
):
    data = await request.app.state.preferences_service.complete_onboarding(
        session, auth.user
    )
    await session.commit()
    return json_ok(data)


@router.post("/totp/setup")
async def totp_setup(
    payload: TotpSetupRequest,
    request: Request,
    auth: AuthContext = Depends(require_admin_setup),
    session: AsyncSession = Depends(get_session),
):
    secret, otpauth_uri = await request.app.state.auth_service.start_totp_setup(
        session,
        auth.user,
        current_password=payload.current_password,
        now=datetime.now(timezone.utc),
    )
    await session.commit()
    return json_ok(
        {
            "secret": secret,
            "otpauth_uri": otpauth_uri,
            "manual_entry_key": secret,
        }
    )


@router.post("/totp/confirm")
async def totp_confirm(
    payload: TotpConfirmRequest,
    request: Request,
    auth: AuthContext = Depends(require_admin_setup),
    session: AsyncSession = Depends(get_session),
):
    recovery_codes = await request.app.state.auth_service.confirm_totp(
        session,
        auth.user,
        totp_code=payload.totp_code,
        now=datetime.now(timezone.utc),
    )
    await session.commit()
    response = json_ok(
        {
            "recovery_codes": recovery_codes,
            "message": "管理员二次验证已启用。请妥善保存恢复码，并重新登录完成二次验证。",
        }
    )
    clear_session_cookie(response, request.app.state.settings)
    return response


@router.post("/totp/recovery-codes/regenerate")
async def regenerate_recovery_codes(
    payload: RecoveryCodesRegenerateRequest,
    request: Request,
    auth: AuthContext = Depends(require_admin_verified_write),
    session: AsyncSession = Depends(get_session),
):
    codes = await request.app.state.auth_service.regenerate_recovery_codes(
        session,
        auth.user,
        current_password=payload.current_password,
        totp_code=payload.totp_code,
        now=datetime.now(timezone.utc),
    )
    await session.commit()
    return json_ok({"recovery_codes": codes})
