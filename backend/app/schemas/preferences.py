"""成员偏好与字典相关请求模型。"""

from __future__ import annotations

from datetime import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FollowInput(_StrictModel):
    target_type: Literal["region", "category", "person", "topic"]
    target_key: str = Field(min_length=1, max_length=64)

    @field_validator("target_key")
    @classmethod
    def _clean_target_key(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("关注项不能为空")
        return cleaned


class BlockInput(_StrictModel):
    target_type: Literal["category", "entity", "keyword"]
    target_key: str = Field(min_length=1, max_length=120)

    @field_validator("target_key")
    @classmethod
    def _clean_target_key(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("屏蔽项不能为空")
        return cleaned


class PreferencesUpdateRequest(_StrictModel):
    timezone: str | None = Field(default=None, max_length=64)
    slot_morning_enabled: bool | None = None
    slot_noon_enabled: bool | None = None
    slot_evening_enabled: bool | None = None
    slot_morning: time | None = None
    slot_noon: time | None = None
    slot_evening: time | None = None
    dnd_start: time | None = None
    dnd_end: time | None = None
    silent_on_empty: bool | None = None
    only_followed_mode: bool | None = None
    show_preview_in_push: bool | None = None
    fallback_email_enabled: bool | None = None
    primary_channel: Literal["web_push", "email", "inbox_only"] | None = None
    font_size_step: int | None = Field(default=None, ge=0, le=2)
    ui_lang: Literal["zh-CN", "zh-TW", "en"] | None = None
    follows: list[FollowInput] | None = None
    blocks: list[BlockInput] | None = None
