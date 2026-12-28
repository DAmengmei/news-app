"""认证与管理员 TOTP 相关请求模型。"""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DEVICE_TYPES = {"ios_pwa", "android_pwa", "desktop_web", "mobile_web"}


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginRequest(_StrictModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=512)
    keep_logged_in: bool = False
    device_name: str | None = Field(default=None, max_length=120)
    device_type: str = Field(default="desktop_web", max_length=24)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        cleaned = value.strip()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("邮箱格式不正确")
        return cleaned

    @field_validator("device_type")
    @classmethod
    def _validate_device_type(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if cleaned not in _DEVICE_TYPES:
            raise ValueError("设备类型不受支持")
        return cleaned


class TotpLoginRequest(_StrictModel):
    challenge_token: str = Field(min_length=10, max_length=4096)
    totp_or_recovery_code: str = Field(min_length=4, max_length=64)
    device_name: str | None = Field(default=None, max_length=120)
    device_type: str = Field(default="desktop_web", max_length=24)

    @field_validator("device_type")
    @classmethod
    def _validate_device_type(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if cleaned not in _DEVICE_TYPES:
            raise ValueError("设备类型不受支持")
        return cleaned


class TotpSetupRequest(_StrictModel):
    current_password: str = Field(min_length=1, max_length=512)


class TotpConfirmRequest(_StrictModel):
    totp_code: str = Field(min_length=6, max_length=64)


class RecoveryCodesRegenerateRequest(_StrictModel):
    current_password: str = Field(min_length=1, max_length=512)
    totp_code: str = Field(min_length=6, max_length=64)


class RegisterStartRequest(_StrictModel):
    invite_code: str = Field(min_length=1, max_length=64)
    email: str = Field(min_length=3, max_length=254)
    accepted_terms: bool

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        cleaned = value.strip()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("邮箱格式不正确")
        return cleaned


class RegisterVerifyRequest(_StrictModel):
    email: str = Field(min_length=3, max_length=254)
    otp_code: str = Field(min_length=6, max_length=12)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        cleaned = value.strip()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("邮箱格式不正确")
        return cleaned

    @field_validator("otp_code")
    @classmethod
    def _validate_otp_code(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if len(cleaned) != 6 or not cleaned.isdigit():
            raise ValueError("请输入 6 位数字验证码")
        return cleaned


class RegisterCompleteRequest(_StrictModel):
    invite_code: str = Field(min_length=1, max_length=64)
    register_ticket: str = Field(min_length=10, max_length=4096)
    password: str = Field(min_length=1, max_length=512)
    password_confirm: str = Field(min_length=1, max_length=512)
    device_name: str | None = Field(default=None, max_length=120)
    device_type: str = Field(default="desktop_web", max_length=24)

    @field_validator("device_type")
    @classmethod
    def _validate_device_type(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if cleaned not in _DEVICE_TYPES:
            raise ValueError("设备类型不受支持")
        return cleaned


class ForgotPasswordRequest(_StrictModel):
    email: str = Field(min_length=3, max_length=254)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        cleaned = value.strip()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("邮箱格式不正确")
        return cleaned


class ResetPasswordConfirmRequest(_StrictModel):
    reset_token: str = Field(min_length=16, max_length=4096)
    new_password: str = Field(min_length=1, max_length=512)
    new_password_confirm: str = Field(min_length=1, max_length=512)
