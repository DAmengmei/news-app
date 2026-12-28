"""CSRF 令牌与短期签名挑战令牌。

- 会话 CSRF：随机值下发给客户端，服务端仅保存 SHA-256；
- 匿名 CSRF：签名短期令牌 Cookie + 响应返回的明文令牌（写请求头携带），
  供登录等公开写接口使用；登录后轮换为会话 CSRF；
- 管理员 TOTP 登录挑战令牌：HMAC 签名、短期有效、只用于二次验证。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timezone

DEV_SESSION_SECRET = "jw-development-session-secret-not-for-production-2026"
CSRF_COOKIE_NAME = "jw_csrf_anon"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token(n_bytes: int = 32) -> str:
    return secrets.token_urlsafe(n_bytes)


def constant_time_equals(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def get_signing_secret(settings) -> bytes:
    configured = (getattr(settings, "session_secret", "") or "").strip()
    if configured:
        return configured.encode("utf-8")
    if getattr(settings, "app_env", "development") == "production":
        raise RuntimeError("SESSION_SECRET must be configured in production")
    return DEV_SESSION_SECRET.encode("utf-8")


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _sign(settings, payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    signature = hmac.new(get_signing_secret(settings), raw, hashlib.sha256).digest()
    return f"{_b64url_encode(raw)}.{_b64url_encode(signature)}"


def _verify(settings, token: str) -> dict | None:
    try:
        payload_part, signature_part = token.split(".", 1)
    except ValueError:
        return None
    try:
        raw = _b64url_decode(payload_part)
        supplied_signature = _b64url_decode(signature_part)
    except (ValueError, TypeError):
        return None
    expected = hmac.new(get_signing_secret(settings), raw, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, supplied_signature):
        return None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None


def issue_anonymous_csrf(settings, *, now: datetime | None = None) -> tuple[str, str, int]:
    """返回 (cookie_value, csrf_token, expires_in_sec)。"""
    now_value = now or utcnow()
    ttl = int(getattr(settings, "anon_csrf_ttl_seconds", 1800))
    csrf_token = new_token(32)
    expires_epoch = int(now_value.timestamp()) + ttl
    payload = {
        "purpose": "anon_csrf",
        "nonce": new_token(12),
        "csrf_hash": hash_token(csrf_token),
        "exp": expires_epoch,
    }
    return _sign(settings, payload), csrf_token, ttl


def verify_anonymous_csrf(
    settings,
    *,
    cookie_value: str | None,
    csrf_token: str | None,
    now: datetime | None = None,
) -> bool:
    if not cookie_value or not csrf_token:
        return False
    payload = _verify(settings, cookie_value)
    if not payload or payload.get("purpose") != "anon_csrf":
        return False
    try:
        expires = int(payload.get("exp", 0))
    except (TypeError, ValueError):
        return False
    current = now or utcnow()
    if expires <= int(current.timestamp()):
        return False
    expected_hash = str(payload.get("csrf_hash") or "")
    return constant_time_equals(expected_hash, hash_token(csrf_token))


def issue_challenge_token(
    settings,
    *,
    user_id: int,
    purpose: str,
    ttl_seconds: int,
    extra: dict | None = None,
    now: datetime | None = None,
) -> str:
    now_value = now or utcnow()
    payload = {
        "purpose": purpose,
        "user_id": int(user_id),
        "nonce": new_token(12),
        "iat": int(now_value.timestamp()),
        "exp": int(now_value.timestamp()) + int(ttl_seconds),
    }
    if extra:
        payload.update(extra)
    return _sign(settings, payload)


def verify_challenge_payload(
    settings,
    token: str | None,
    *,
    purpose: str,
    now: datetime | None = None,
) -> dict | None:
    if not token:
        return None
    payload = _verify(settings, token)
    if not payload or payload.get("purpose") != purpose:
        return None
    try:
        expires = int(payload.get("exp", 0))
        int(payload.get("user_id"))
    except (TypeError, ValueError):
        return None
    current = now or utcnow()
    if expires <= int(current.timestamp()):
        return None
    return payload


def verify_challenge_token(
    settings,
    token: str | None,
    *,
    purpose: str,
    now: datetime | None = None,
) -> int | None:
    payload = verify_challenge_payload(
        settings, token, purpose=purpose, now=now
    )
    if payload is None:
        return None
    return int(payload["user_id"])
