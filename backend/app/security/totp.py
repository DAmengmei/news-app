"""管理员 TOTP 密钥的应用层加密与恢复码工具。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import datetime

from cryptography.fernet import Fernet, InvalidToken

from app.security.csrf import DEV_SESSION_SECRET

_DEV_TOTP_KEY_MATERIAL = b"jw-development-totp-encryption-key-not-for-production"


def _derive_key(material: bytes) -> bytes:
    digest = hashlib.sha256(material).digest()
    return base64.urlsafe_b64encode(digest)


def get_totp_fernet(settings) -> Fernet:
    configured = (getattr(settings, "totp_encryption_key", "") or "").strip()
    if configured:
        material = configured.encode("utf-8")
        # 接受 urlsafe base64 的 32 字节 Fernet 密钥，也接受任意字符串派生。
        try:
            decoded = base64.urlsafe_b64decode(configured + "=" * (-len(configured) % 4))
            if len(decoded) == 32:
                return Fernet(configured.encode("ascii"))
        except Exception:  # noqa: BLE001 - 回退到派生
            pass
        return Fernet(_derive_key(material))
    if getattr(settings, "app_env", "development") == "production":
        raise RuntimeError("TOTP_ENCRYPTION_KEY must be configured in production")
    return Fernet(
        _derive_key(_DEV_TOTP_KEY_MATERIAL + DEV_SESSION_SECRET.encode("utf-8"))
    )


def encrypt_totp_secret(settings, secret: str) -> bytes:
    return get_totp_fernet(settings).encrypt(secret.encode("utf-8"))


def decrypt_totp_secret(settings, encrypted: bytes | None) -> str | None:
    if not encrypted:
        return None
    try:
        return get_totp_fernet(settings).decrypt(encrypted).decode("utf-8")
    except (InvalidToken, ValueError, TypeError):
        return None


_RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_recovery_codes(count: int = 8) -> list[str]:
    codes: list[str] = []
    for _ in range(count):
        part1 = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(4))
        part2 = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(4))
        codes.append(f"{part1}-{part2}")
    return codes


def recovery_code_hash(code: str) -> str:
    normalized = code.strip().upper()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def match_recovery_code(code: str, hashes: list[str] | None) -> bool:
    if not hashes:
        return False
    candidate_hash = recovery_code_hash(code)
    return any(hmac.compare_digest(candidate_hash, stored) for stored in hashes)
