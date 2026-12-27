"""存活与就绪探针。"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/health", tags=["health"])


def _server_time() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


@router.get("/live")
async def live(request: Request) -> JSONResponse:
    """进程存活即 200，不依赖数据库。"""
    settings = request.app.state.settings
    return JSONResponse(
        {
            "ok": True,
            "data": {
                "status": "alive",
                "service": "api",
                "environment": settings.app_env,
            },
            "meta": {"server_time": _server_time()},
        }
    )


@router.get("/ready")
async def ready(request: Request) -> JSONResponse:
    """数据库可用才返回 200，否则返回统一的 503 错误包装。"""
    database = request.app.state.db
    is_ready = await database.ping()
    meta = {"server_time": _server_time()}
    if is_ready:
        return JSONResponse(
            {
                "ok": True,
                "data": {"status": "ready", "database": "ok"},
                "meta": meta,
            }
        )
    return JSONResponse(
        status_code=503,
        content={
            "ok": False,
            "error": {
                "code": "NOT_READY",
                "message": "数据库暂不可用，请稍后重试",
                "retry_after_sec": None,
            },
            "meta": meta,
        },
    )
