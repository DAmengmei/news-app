"""成员偏好、关注、屏蔽与字典服务（M2-02 基础读写；M3 再接调度计算）。"""

from __future__ import annotations

from datetime import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.content import Category
from app.db.models.user import User, UserBlock, UserFollow, UserPreference
from app.schemas.common import ApiError
from app.schemas.me import user_public_data
from app.schemas.preferences import PreferencesUpdateRequest

REGIONS: tuple[dict[str, str], ...] = (
    {
        "key": "asia",
        "label": "亚洲",
        "description": "东亚、东南亚、南亚、中亚与西亚",
    },
    {
        "key": "north_america",
        "label": "北美",
        "description": "美国、加拿大与墨西哥",
    },
    {
        "key": "europe",
        "label": "欧洲",
        "description": "欧洲各分区",
    },
)
REGION_KEYS = frozenset(region["key"] for region in REGIONS)
CONTENT_TYPES: tuple[dict[str, str], ...] = (
    {"key": "report", "label": "报道"},
    {"key": "interview", "label": "专访"},
    {"key": "press_briefing", "label": "记者会"},
    {"key": "paper", "label": "论文"},
    {"key": "official_notice", "label": "官方公告"},
)


def default_preference(user_id: int) -> UserPreference:
    """显式默认值，避免异步 ORM 对 server_default 的隐式刷新。"""
    return UserPreference(
        user_id=int(user_id),
        timezone="Asia/Shanghai",
        slot_morning_enabled=True,
        slot_noon_enabled=True,
        slot_evening_enabled=True,
        slot_morning=time(7, 30),
        slot_noon=time(12, 30),
        slot_evening=time(19, 30),
        dnd_start=time(22, 0),
        dnd_end=time(7, 0),
        silent_on_empty=False,
        only_followed_mode=False,
        show_preview_in_push=False,
        fallback_email_enabled=False,
        primary_channel="web_push",
        font_size_step=1,
        ui_lang="zh-CN",
        version=1,
    )


def _format_time(value: time | None) -> str | None:
    return value.strftime("%H:%M") if value is not None else None


class PreferencesService:
    @staticmethod
    async def get_taxonomy(session: AsyncSession) -> dict:
        categories = (
            await session.scalars(select(Category).order_by(Category.sort_order))
        ).all()
        return {
            "regions": [dict(region) for region in REGIONS],
            "categories": [
                {
                    "id": int(category.id),
                    "code": category.code,
                    "name_zh": category.name_zh,
                    "is_legacy": bool(category.is_legacy),
                    "sort_order": int(category.sort_order),
                }
                for category in categories
            ],
            "content_types": [dict(item) for item in CONTENT_TYPES],
        }

    @staticmethod
    async def get_or_create_preferences(
        session: AsyncSession, user_id: int
    ) -> UserPreference:
        preference = await session.get(UserPreference, int(user_id))
        if preference is None:
            preference = default_preference(user_id)
            session.add(preference)
            await session.flush()
        return preference

    @staticmethod
    async def _fetch_follows(session: AsyncSession, user_id: int) -> list[dict]:
        rows = (
            await session.scalars(
                select(UserFollow)
                .where(UserFollow.user_id == int(user_id))
                .order_by(UserFollow.id)
            )
        ).all()
        return [
            {"target_type": row.target_type, "target_key": row.target_key}
            for row in rows
        ]

    @staticmethod
    async def _fetch_blocks(session: AsyncSession, user_id: int) -> list[dict]:
        rows = (
            await session.scalars(
                select(UserBlock)
                .where(UserBlock.user_id == int(user_id))
                .order_by(UserBlock.id)
            )
        ).all()
        return [
            {"target_type": row.target_type, "target_key": row.target_key}
            for row in rows
        ]

    async def serialize(
        self, session: AsyncSession, preference: UserPreference
    ) -> dict:
        follows = await self._fetch_follows(session, int(preference.user_id))
        blocks = await self._fetch_blocks(session, int(preference.user_id))
        version = int(preference.version)
        return {
            "timezone": preference.timezone,
            "slot_morning_enabled": bool(preference.slot_morning_enabled),
            "slot_noon_enabled": bool(preference.slot_noon_enabled),
            "slot_evening_enabled": bool(preference.slot_evening_enabled),
            "slot_morning": _format_time(preference.slot_morning),
            "slot_noon": _format_time(preference.slot_noon),
            "slot_evening": _format_time(preference.slot_evening),
            "dnd_start": _format_time(preference.dnd_start),
            "dnd_end": _format_time(preference.dnd_end),
            "silent_on_empty": bool(preference.silent_on_empty),
            "only_followed_mode": bool(preference.only_followed_mode),
            "show_preview_in_push": bool(preference.show_preview_in_push),
            "fallback_email_enabled": bool(preference.fallback_email_enabled),
            "primary_channel": preference.primary_channel,
            "font_size_step": int(preference.font_size_step),
            "ui_lang": preference.ui_lang,
            "version": version,
            "preference_version": version,
            "follows": follows,
            "blocks": blocks,
        }

    async def get_payload(self, session: AsyncSession, user_id: int) -> dict:
        preference = await self.get_or_create_preferences(session, int(user_id))
        return await self.serialize(session, preference)

    async def _valid_category_keys(self, session: AsyncSession) -> set[str]:
        rows = await session.scalars(select(Category.id))
        return {str(int(category_id)) for category_id in rows}

    def _normalize_follows(
        self, raw_follows: list[dict], valid_category_keys: set[str]
    ) -> list[dict]:
        normalized: dict[tuple[str, str], dict] = {}
        for item in raw_follows:
            target_type = item["target_type"]
            target_key = item["target_key"].strip()
            if target_type == "region" and target_key not in REGION_KEYS:
                raise ApiError("INVALID_FOLLOW_TARGET", "关注地域无效", status_code=400)
            if target_type == "category" and target_key not in valid_category_keys:
                raise ApiError("INVALID_FOLLOW_TARGET", "关注分类无效", status_code=400)
            normalized[(target_type, target_key)] = {
                "target_type": target_type,
                "target_key": target_key,
            }
        return list(normalized.values())

    def _normalize_blocks(
        self, raw_blocks: list[dict], valid_category_keys: set[str]
    ) -> list[dict]:
        normalized: dict[tuple[str, str], dict] = {}
        for item in raw_blocks:
            target_type = item["target_type"]
            target_key = item["target_key"].strip()
            if target_type == "category" and target_key not in valid_category_keys:
                raise ApiError("INVALID_BLOCK_TARGET", "屏蔽分类无效", status_code=400)
            normalized[(target_type, target_key)] = {
                "target_type": target_type,
                "target_key": target_key,
            }
        return list(normalized.values())

    async def update(
        self,
        session: AsyncSession,
        user: User,
        payload: PreferencesUpdateRequest,
    ) -> dict:
        user_id = int(user.id)
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"jw:preferences:{user_id}"},
        )
        preference = await self.get_or_create_preferences(session, user_id)
        values = payload.model_dump(exclude_unset=True)
        raw_follows = values.pop("follows", None)
        raw_blocks = values.pop("blocks", None)

        if "timezone" in values and values["timezone"] is not None:
            timezone_name = str(values["timezone"]).strip()
            try:
                ZoneInfo(timezone_name)
            except (ZoneInfoNotFoundError, ValueError):
                raise ApiError(
                    "INVALID_TIMEZONE", "时区无效，请使用合法 IANA 时区", status_code=400
                ) from None
            values["timezone"] = timezone_name
        for field, value in values.items():
            if value is None:
                continue
            setattr(preference, field, value)

        if len(
            {preference.slot_morning, preference.slot_noon, preference.slot_evening}
        ) < 3:
            raise ApiError(
                "PREFERENCE_TIME_CONFLICT",
                "早、午、晚三个提醒时段不得相同",
                status_code=400,
            )

        valid_categories = await self._valid_category_keys(session)
        if raw_follows is not None:
            normalized_follows = self._normalize_follows(raw_follows, valid_categories)
            await session.execute(
                delete(UserFollow).where(UserFollow.user_id == user_id)
            )
            for item in normalized_follows:
                session.add(UserFollow(user_id=user_id, **item))
        if raw_blocks is not None:
            normalized_blocks = self._normalize_blocks(raw_blocks, valid_categories)
            await session.execute(delete(UserBlock).where(UserBlock.user_id == user_id))
            for item in normalized_blocks:
                session.add(UserBlock(user_id=user_id, **item))

        preference.version = int(preference.version or 0) + 1
        await session.flush()
        return await self.serialize(session, preference)

    async def complete_onboarding(self, session: AsyncSession, user: User) -> dict:
        preference = await self.get_or_create_preferences(session, int(user.id))
        user.onboarding_completed = True
        await session.flush()
        return {
            "onboarding_completed": True,
            "user": user_public_data(user, preference),
        }
