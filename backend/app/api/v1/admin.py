"""管理员基础接口（M2-01 仅提供受 TOTP 保护的概览；邀请/成员管理留待 M2-02/M2-03）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.db.models.content import Source
from app.db.models.ops import JobQueue
from app.db.models.user import User
from app.db.session import get_session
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
                "invites": "coming_in_M2-02",
                "members": "coming_in_M2-03",
                "sources": "read_only_placeholder",
            },
        }
    )
