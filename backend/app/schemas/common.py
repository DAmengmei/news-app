"""统一响应包装与服务端错误类型。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi.responses import JSONResponse


class ApiError(Exception):
    """带统一错误码与 HTTP 状态码的业务错误。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        retry_after_sec: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retry_after_sec = retry_after_sec


def server_time() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def ok_payload(data: Any) -> dict[str, Any]:
    return {"ok": True, "data": data, "meta": {"server_time": server_time()}}


def error_payload(
    code: str, message: str, *, retry_after_sec: int | None = None
) -> dict[str, Any]:
    return {
        "ok": False,
        "error": {
            "code": code,
            "message": message,
            "retry_after_sec": retry_after_sec,
        },
        "meta": {"server_time": server_time()},
    }


def json_ok(
    data: Any,
    *,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=ok_payload(data),
        headers=headers,
    )
