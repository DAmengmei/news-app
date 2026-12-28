"""管理员邀请管理请求模型。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class InviteCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=80)

    @field_validator("note")
    @classmethod
    def _clean_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None
