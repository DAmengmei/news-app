"""邮件发送基础服务（M2-01 仅实现本地 capture 收件箱与账本记账）。

默认 ``MAIL_MODE=capture``：不连接任何真实 SMTP，邮件只进入进程内捕获收件箱，
并按固定费用类别写入 ``ops_cost_ledger``。live 模式尚未启用，缺配置会明确拒绝。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.ops import OpsCostLedger

UTC = timezone.utc
ALLOWED_MAIL_CATEGORIES = {"email_otp", "email_security", "email_fallback"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class MailNotConfiguredError(RuntimeError):
    """live 邮件未启用或缺少配置。"""


@dataclass(slots=True)
class CapturedMail:
    id: str
    to: str
    subject: str
    body: str
    category: str
    ref_id: str | None
    created_at: datetime


class MailService:
    def __init__(
        self,
        *,
        settings,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        clock=utcnow,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.clock = clock
        self.capture_outbox: list[CapturedMail] = []

    async def send(
        self,
        *,
        to: str,
        subject: str,
        body: str,
        category: str = "email_otp",
        ref_id: str | None = None,
    ) -> CapturedMail:
        if getattr(self.settings, "mail_mode", "capture") != "capture":
            raise MailNotConfiguredError("live_mail_not_configured")
        if category not in ALLOWED_MAIL_CATEGORIES:
            raise ValueError("invalid_mail_category")
        moment = (self.clock()).astimezone(UTC)
        message = CapturedMail(
            id=uuid4().hex,
            to=to,
            subject=subject,
            body=body,
            category=category,
            ref_id=ref_id,
            created_at=moment,
        )
        self.capture_outbox.append(message)
        if self.session_factory is not None:
            async with self.session_factory() as session:
                async with session.begin():
                    session.add(
                        OpsCostLedger(
                            billing_month=moment.strftime("%Y-%m"),
                            cost_category=category,
                            ref_id=(ref_id or message.id)[:160],
                            model_name=None,
                            input_tokens=None,
                            output_tokens=None,
                            quantity=1,
                            estimated_cost_cny=Decimal("0.0000"),
                            created_at=moment,
                        )
                    )
        return message

    def drain_captured(self) -> list[CapturedMail]:
        items = list(self.capture_outbox)
        self.capture_outbox.clear()
        return items
