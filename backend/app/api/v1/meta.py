"""成员可用的公共字典接口（地域、14 分类、5 种内容形式）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_auth
from app.db.session import get_session
from app.schemas.common import json_ok
from app.services.auth_service import AuthContext

router = APIRouter(prefix="/meta", tags=["meta"])


@router.get("/taxonomy")
async def get_taxonomy(
    request: Request,
    auth: AuthContext = Depends(get_current_auth),
    session: AsyncSession = Depends(get_session),
):
    data = await request.app.state.preferences_service.get_taxonomy(session)
    return json_ok(data)
