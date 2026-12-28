"""仅本地/E2E 的 capture 收件箱读取端点（生产环境不挂载）。"""

from __future__ import annotations

from datetime import timezone

from fastapi import APIRouter, Request

from app.schemas.common import json_ok

router = APIRouter(prefix="/test", tags=["test-only"])


def _iso(value) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


@router.get("/mailbox")
async def read_capture_mailbox(
    request: Request,
    to: str | None = None,
    category: str | None = None,
):
    if not (
        request.app.state.settings.allow_test_mailbox
        and request.app.state.settings.app_env != "production"
        and request.app.state.settings.mail_mode == "capture"
    ):
        from fastapi import HTTPException

        raise HTTPException(status_code=404)
    target = (to or "").strip().lower()
    items = []
    for message in request.app.state.mail_service.capture_outbox:
        if target and message.to.strip().lower() != target:
            continue
        if category and message.category != category:
            continue
        items.append(
            {
                "id": message.id,
                "to": message.to,
                "subject": message.subject,
                "body": message.body,
                "category": message.category,
                "ref_id": message.ref_id,
                "created_at": _iso(message.created_at),
            }
        )
    return json_ok({"items": items, "count": len(items)})
