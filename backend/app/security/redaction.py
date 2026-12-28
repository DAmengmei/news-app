"""日志脱敏：禁止明文凭据、令牌、Cookie 与 CSRF 进入日志。"""

from __future__ import annotations

import logging
import re

SENSITIVE_KEYS = (
    "password",
    "password_confirm",
    "new_password",
    "current_password",
    "csrf_token",
    "x-csrf-token",
    "totp_code",
    "totp_or_recovery_code",
    "recovery_code",
    "recovery_codes",
    "session_token",
    "session_token_hash",
    "totp_secret",
    "jw_sid",
    "secret",
    "api_key",
    "access_token",
    "refresh_token",
    "authorization",
)

_KEY_VALUE_RE = re.compile(
    r"(?i)((?:"
    + "|".join(re.escape(key) for key in SENSITIVE_KEYS)
    + r")\s*[\"']?\s*[:=]\s*[\"']?)([^\"'\s,;&}\]]+)"
)
_COOKIE_HEADER_RE = re.compile(r"(?i)\b(cookie|set-cookie)\s*:\s*[^\r\n]+")
_BEARER_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+")


def redact_text(value: str | None) -> str:
    if not value:
        return ""
    redacted = _KEY_VALUE_RE.sub(r"\1[REDACTED]", str(value))
    redacted = _COOKIE_HEADER_RE.sub(r"\1: [REDACTED]", redacted)
    redacted = _BEARER_RE.sub(r"\1 [REDACTED]", redacted)
    return redacted


class RedactingFilter(logging.Filter):
    """在日志记录格式化前脱敏消息与参数。"""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - 日志过滤不能抛出
            message = str(record.msg)
        record.msg = redact_text(message)
        record.args = None
        if record.exc_text:
            record.exc_text = redact_text(record.exc_text)
        return True


def build_redacting_filter() -> RedactingFilter:
    return RedactingFilter()
