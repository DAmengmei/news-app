"""M2-01 安全基础单元测试：匿名 CSRF、挑战令牌、限流、TOTP 加密与日志脱敏。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import pytest

from app.config import get_settings
from app.security.csrf import (
    get_signing_secret,
    hash_token,
    issue_anonymous_csrf,
    issue_challenge_token,
    verify_anonymous_csrf,
    verify_challenge_payload,
    verify_challenge_token,
)
from app.security.rate_limit import RateLimiter
from app.security.redaction import RedactingFilter, redact_text
from app.security.totp import (
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_recovery_codes,
    match_recovery_code,
    recovery_code_hash,
)

UTC = timezone.utc


def _settings():
    return get_settings().model_copy(
        update={
            "app_env": "test",
            "session_secret": "unit-test-session-secret-32-bytes-minimum",
            "totp_encryption_key": "unit-test-totp-encryption-key",
        }
    )


def test_anonymous_csrf_round_trip_and_expiry() -> None:
    settings = _settings()
    now = datetime(2026, 12, 28, 2, 0, tzinfo=UTC)
    cookie_value, csrf_token, ttl = issue_anonymous_csrf(settings, now=now)
    assert ttl == 1800
    assert verify_anonymous_csrf(
        settings, cookie_value=cookie_value, csrf_token=csrf_token, now=now
    ) is True
    assert verify_anonymous_csrf(
        settings, cookie_value=cookie_value, csrf_token="wrong", now=now
    ) is False
    assert verify_anonymous_csrf(
        settings,
        cookie_value=cookie_value,
        csrf_token=csrf_token,
        now=now + timedelta(seconds=ttl + 1),
    ) is False
    assert verify_anonymous_csrf(
        settings, cookie_value="tampered", csrf_token=csrf_token, now=now
    ) is False


def test_admin_challenge_token_round_trip_and_purpose() -> None:
    settings = _settings()
    now = datetime(2026, 12, 28, 2, 0, tzinfo=UTC)
    token = issue_challenge_token(
        settings,
        user_id=42,
        purpose="admin_totp",
        ttl_seconds=300,
        extra={"keep_logged_in": True},
        now=now,
    )
    assert verify_challenge_token(
        settings, token, purpose="admin_totp", now=now
    ) == 42
    payload = verify_challenge_payload(
        settings, token, purpose="admin_totp", now=now
    )
    assert payload is not None and payload["keep_logged_in"] is True
    assert verify_challenge_token(
        settings, token, purpose="other", now=now
    ) is None
    assert verify_challenge_token(
        settings, token, purpose="admin_totp", now=now + timedelta(seconds=301)
    ) is None


@pytest.mark.asyncio
async def test_rate_limiter_account_and_ip_dimensions_reset_after_window() -> None:
    now = [1000.0]
    limiter = RateLimiter(
        max_account_failures=5,
        max_ip_failures=8,
        window_seconds=900,
        clock=lambda: now[0],
    )
    for _ in range(5):
        await limiter.record_failure("login:a@example.test", "ip:1.2.3.4")
    assert await limiter.retry_after("login:a@example.test", "ip:1.2.3.4") > 0
    assert await limiter.retry_after("login:b@example.test", "ip:1.2.3.4") == 0
    now[0] += 901
    assert await limiter.retry_after("login:a@example.test", "ip:1.2.3.4") == 0

    for _ in range(8):
        await limiter.record_failure(f"login:c{_}@example.test", "ip:5.6.7.8")
    assert await limiter.retry_after("login:new@example.test", "ip:5.6.7.8") > 0
    await limiter.reset("login:a@example.test")
    assert await limiter.retry_after("login:a@example.test", "ip:5.6.7.8") > 0


def test_totp_secret_is_encrypted_and_recovery_codes_are_hashed() -> None:
    settings = _settings()
    secret = "JBSWY3DPEHPK3PXP"
    encrypted = encrypt_totp_secret(settings, secret)
    assert secret.encode("utf-8") not in encrypted
    assert decrypt_totp_secret(settings, encrypted) == secret
    codes = generate_recovery_codes()
    assert len(codes) == 8
    assert len(set(codes)) == 8
    hashes = [recovery_code_hash(code) for code in codes]
    assert all(len(value) == 64 for value in hashes)
    assert match_recovery_code(codes[0], hashes) is True
    assert match_recovery_code("AAAA-AAAA", hashes) is False
    assert hash_token(codes[0]) != codes[0]


def test_totp_encryption_dev_fallback_and_production_key_requirement() -> None:
    dev_settings = get_settings().model_copy(
        update={
            "app_env": "development",
            "session_secret": "",
            "totp_encryption_key": "",
        }
    )
    secret = "JBSWY3DPEHPK3PXP"
    encrypted = encrypt_totp_secret(dev_settings, secret)
    assert secret.encode("utf-8") not in encrypted
    assert decrypt_totp_secret(dev_settings, encrypted) == secret

    production_settings = get_settings().model_copy(
        update={"app_env": "production", "totp_encryption_key": ""}
    )
    with pytest.raises(RuntimeError):
        encrypt_totp_secret(production_settings, secret)


def test_signing_secret_dev_fallback_and_production_requirement() -> None:
    dev_settings = get_settings().model_copy(
        update={"app_env": "development", "session_secret": ""}
    )
    assert len(get_signing_secret(dev_settings)) >= 32

    production_settings = get_settings().model_copy(
        update={"app_env": "production", "session_secret": ""}
    )
    with pytest.raises(RuntimeError):
        get_signing_secret(production_settings)


def test_log_redaction_removes_passwords_tokens_cookies_and_csrf() -> None:
    text = (
        "password=SuperSecret123 csrf_token=abc123def "
        "Cookie: jw_sid=raw-session-token; other=1 "
        "Authorization: Bearer bearer-token-value"
    )
    redacted = redact_text(text)
    assert "SuperSecret123" not in redacted
    assert "abc123def" not in redacted
    assert "raw-session-token" not in redacted
    assert "bearer-token-value" not in redacted
    assert "[REDACTED]" in redacted

    record = logging.LogRecord(
        "jw.test",
        logging.INFO,
        __file__,
        1,
        "login failed password=%s csrf_token=%s",
        ("AnotherSecret!", "csrf-secret"),
        None,
    )
    RedactingFilter().filter(record)
    message = record.getMessage()
    assert "AnotherSecret!" not in message
    assert "csrf-secret" not in message
    assert "[REDACTED]" in message
