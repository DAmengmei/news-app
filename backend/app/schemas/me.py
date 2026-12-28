"""当前成员信息序列化（不暴露密码散列、TOTP 密钥或恢复码哈希）。"""

from __future__ import annotations

from typing import Any


def user_public_data(user, preference=None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": int(user.id),
        "email": user.email,
        "role": user.role,
        "status": user.status,
        "totp_enabled": user.totp_enabled_at is not None,
        "onboarding_completed": bool(user.onboarding_completed),
    }
    if preference is not None:
        data["preferences"] = {
            "timezone": preference.timezone,
            "version": int(preference.version),
            "primary_channel": preference.primary_channel,
            "slot_morning_enabled": bool(preference.slot_morning_enabled),
            "slot_noon_enabled": bool(preference.slot_noon_enabled),
            "slot_evening_enabled": bool(preference.slot_evening_enabled),
            "only_followed_mode": bool(preference.only_followed_mode),
            "ui_lang": preference.ui_lang,
        }
    return data
