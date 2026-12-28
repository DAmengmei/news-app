"""亲友邀请码的生成、校验、管理与原子兑换。"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.user import Invite
from app.schemas.common import ApiError
from app.security.csrf import hash_token

UTC = timezone.utc
INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
INVITE_RAW_LENGTH = 16
INVITE_GROUP_SIZE = 4
INVITE_UNAVAILABLE_MESSAGE = "邀请码不可用，请联系邀请人"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


class InviteService:
    def __init__(self, *, settings, clock=utcnow) -> None:
        self.settings = settings
        self.clock = clock

    @staticmethod
    def normalize_code(value: str | None) -> str:
        return "".join(ch for ch in (value or "").strip().upper() if ch.isalnum())

    @classmethod
    def format_code(cls, code: str) -> str:
        raw = cls.normalize_code(code)
        return "-".join(
            raw[index : index + INVITE_GROUP_SIZE]
            for index in range(0, len(raw), INVITE_GROUP_SIZE)
        )

    @classmethod
    def hash_code(cls, code: str | None) -> str:
        return hash_token(cls.normalize_code(code))

    @staticmethod
    def effective_status(invite: Invite, now: datetime) -> str:
        if invite.status == "active" and invite.expires_at <= now:
            return "expired"
        return invite.status

    def _generate_raw_code(self) -> str:
        return "".join(
            secrets.choice(INVITE_ALPHABET) for _ in range(INVITE_RAW_LENGTH)
        )

    async def create_invite(
        self,
        session: AsyncSession,
        *,
        admin_user_id: int,
        note: str | None = None,
        now: datetime | None = None,
    ) -> tuple[Invite, str]:
        moment = (now or self.clock()).astimezone(UTC)
        raw_code = ""
        for _ in range(5):
            candidate = self._generate_raw_code()
            duplicate = await session.scalar(
                select(Invite.id).where(Invite.code_hash == hash_token(candidate))
            )
            if duplicate is None:
                raw_code = candidate
                break
        if not raw_code:
            raise RuntimeError("invite_code_generation_failed")
        invite = Invite(
            code_hash=hash_token(raw_code),
            code_prefix=raw_code[:6],
            note=(note or "").strip()[:80] or None,
            created_by_user_id=int(admin_user_id),
            expires_at=moment
            + timedelta(hours=int(self.settings.invite_expire_hours)),
            status="active",
        )
        session.add(invite)
        await session.flush()
        return invite, self.format_code(raw_code)

    async def list_invites(
        self, session: AsyncSession, *, now: datetime | None = None, limit: int = 200
    ) -> list[dict]:
        moment = (now or self.clock()).astimezone(UTC)
        rows = (
            await session.execute(
                select(Invite).order_by(Invite.id.desc()).limit(max(1, min(limit, 500)))
            )
        ).scalars()
        return [self.serialize_invite(row, moment) for row in rows]

    async def get_available(
        self,
        session: AsyncSession,
        code: str | None,
        *,
        now: datetime | None = None,
    ) -> Invite | None:
        moment = (now or self.clock()).astimezone(UTC)
        normalized = self.normalize_code(code)
        if not normalized:
            return None
        return await session.scalar(
            select(Invite).where(
                Invite.code_hash == hash_token(normalized),
                Invite.status == "active",
                Invite.expires_at > moment,
            )
        )

    async def is_available(
        self,
        session: AsyncSession,
        code: str | None,
        *,
        now: datetime | None = None,
    ) -> bool:
        return await self.get_available(session, code, now=now) is not None

    async def revoke(
        self,
        session: AsyncSession,
        invite_id: int,
        *,
        now: datetime | None = None,
    ) -> Invite:
        moment = (now or self.clock()).astimezone(UTC)
        result = await session.execute(
            update(Invite)
            .where(
                Invite.id == int(invite_id),
                Invite.status == "active",
                Invite.expires_at > moment,
            )
            .values(status="revoked")
            .returning(Invite.id)
        )
        revoked_id = result.scalar_one_or_none()
        if revoked_id is None:
            raise ApiError(
                "INVITE_NOT_REVOCABLE",
                "邀请码已失效、已撤销或已被使用",
                status_code=409,
            )
        invite = await session.get(Invite, int(invite_id))
        if invite is None:
            raise ApiError("INVITE_NOT_FOUND", "邀请码不存在", status_code=404)
        return invite

    async def redeem(
        self,
        session: AsyncSession,
        code: str | None,
        *,
        user_id: int,
        now: datetime | None = None,
    ) -> bool:
        """原子消费邀请码；并发时仅一个事务能成功返回 True。"""
        moment = (now or self.clock()).astimezone(UTC)
        normalized = self.normalize_code(code)
        if not normalized:
            return False
        result = await session.execute(
            update(Invite)
            .where(
                Invite.code_hash == hash_token(normalized),
                Invite.status == "active",
                Invite.expires_at > moment,
            )
            .values(
                status="redeemed",
                redeemed_by_user_id=int(user_id),
                redeemed_at=moment,
            )
            .returning(Invite.id)
        )
        return result.scalar_one_or_none() is not None

    def serialize_invite(
        self,
        invite: Invite,
        now: datetime,
        *,
        code: str | None = None,
    ) -> dict:
        data = {
            "id": int(invite.id),
            "code_prefix": invite.code_prefix,
            "note": invite.note,
            "status": self.effective_status(invite, now),
            "expires_at": iso_utc(invite.expires_at),
            "created_by_user_id": (
                int(invite.created_by_user_id)
                if invite.created_by_user_id is not None
                else None
            ),
            "redeemed_at": iso_utc(invite.redeemed_at),
            "redeemed_by_user_id": (
                int(invite.redeemed_by_user_id)
                if invite.redeemed_by_user_id is not None
                else None
            ),
        }
        if code is not None:
            data["code"] = code
        return data
