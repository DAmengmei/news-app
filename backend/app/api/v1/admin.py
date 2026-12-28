"""管理员基础接口：概览与邀请码管理（均需管理员且已完成 TOTP）。"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin, require_admin_verified_write
from app.db.models.content import Source
from app.db.models.ops import JobQueue
from app.db.models.user import User
from app.db.session import get_session
from app.schemas.admin import InviteCreateRequest
from app.schemas.common import json_ok
from app.services.auth_service import AuthContext

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/overview")
async def admin_overview(
    auth: AuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    active_users = await session.scalar(
        select(func.count()).select_from(User).where(User.status == "active")
    )
    active_sources = await session.scalar(
        select(func.count()).select_from(Source).where(Source.status == "active")
    )
    pending_jobs = await session.scalar(
        select(func.count())
        .select_from(JobQueue)
        .where(JobQueue.status.in_(("pending", "leased")))
    )
    return json_ok(
        {
            "admin": {
                "user_id": int(auth.user.id),
                "email": auth.user.email,
                "role": auth.user.role,
                "totp_enabled": auth.user.totp_enabled_at is not None,
            },
            "counts": {
                "active_users": int(active_users or 0),
                "active_sources": int(active_sources or 0),
                "pending_jobs": int(pending_jobs or 0),
            },
            "modules": {
                "invites": "available",
                "members": "coming_in_M2-03",
                "sources": "read_only_placeholder",
            },
        }
    )


@router.get("/invites")
async def list_invites(
    request: Request,
    auth: AuthContext = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    invite_service = request.app.state.invite_service
    items = await invite_service.list_invites(
        session, now=datetime.now(timezone.utc)
    )
    return json_ok({"items": items, "count": len(items)})


@router.post("/invites")
async def create_invite(
    payload: InviteCreateRequest,
    request: Request,
    auth: AuthContext = Depends(require_admin_verified_write),
    session: AsyncSession = Depends(get_session),
):
    invite_service = request.app.state.invite_service
    moment = datetime.now(timezone.utc)
    invite, code = await invite_service.create_invite(
        session,
        admin_user_id=int(auth.user.id),
        note=payload.note,
        now=moment,
    )
    await session.commit()
    return json_ok(
        {
            "invite": invite_service.serialize_invite(
                invite, moment, code=code
            ),
            "message": "邀请码仅显示这一次，请立即复制并告知受邀人。",
        }
    )


@router.delete("/invites/{invite_id}")
async def revoke_invite(
    invite_id: int,
    request: Request,
    auth: AuthContext = Depends(require_admin_verified_write),
    session: AsyncSession = Depends(get_session),
):
    invite_service = request.app.state.invite_service
    moment = datetime.now(timezone.utc)
    invite = await invite_service.revoke(session, invite_id, now=moment)
    await session.commit()
    return json_ok(
        {
            "revoked": True,
            "invite": invite_service.serialize_invite(invite, moment),
        }
    )
