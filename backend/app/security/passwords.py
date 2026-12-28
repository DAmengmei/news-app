"""密码策略与 Argon2id 散列（m=65536, t=3, p=1）。

- 密码长度 15～128（可粘贴，允许空格）；
- 比对本地常见泄露密码哈希库（内置 + 可选 PASSWORD_BLOCKLIST_PATH 文件）；
- 拒绝与邮箱高度重合的密码；
- 存储只保存 Argon2id 带盐散列，不保存明文。
"""

from __future__ import annotations

import hashlib
import os
from functools import lru_cache
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from argon2.low_level import Type

ARGON2_TIME_COST = 3
ARGON2_MEMORY_COST = 65536
ARGON2_PARALLELISM = 1
ARGON2_HASH_LEN = 32
ARGON2_SALT_LEN = 16
PASSWORD_MIN_LENGTH = 15
PASSWORD_MAX_LENGTH = 128

_hasher = PasswordHasher(
    time_cost=ARGON2_TIME_COST,
    memory_cost=ARGON2_MEMORY_COST,
    parallelism=ARGON2_PARALLELISM,
    hash_len=ARGON2_HASH_LEN,
    salt_len=ARGON2_SALT_LEN,
    type=Type.ID,
)

# 常见泄露密码的本地哈希库（仅保存 SHA-256；大小写不敏感的候选同时比对）。
COMMON_PASSWORD_SAMPLES = (
    "123456789012345",
    "1234567890123456",
    "12345678901234567",
    "1234567890qwerty",
    "1234567890qwertyuiop",
    "qwerty123456789",
    "qwerty1234567890",
    "qwertyuiopasdfgh",
    "qwertyuiopasdfghjkl",
    "asdfghjklzxcvbn",
    "asdfghjklzxcvbnm",
    "zxcvbnmasdfghjk",
    "zxcvbnm123456789",
    "1q2w3e4r5t6y7u8i",
    "1qaz2wsx3edc4rfv",
    "1qaz2wsx3edc4rfv5tgb",
    "zaq12wsxcde34rfv",
    "qazwsxedcrfvtgb",
    "qazwsxedc123456",
    "abcdefghijklmno",
    "abcdefghijklmnop",
    "abcdefghijklmnopq",
    "passwordpassword",
    "password123456789",
    "password12345678",
    "password1234567",
    "password123456",
    "password12345",
    "password!123456",
    "PasswordPassword",
    "P@ssw0rdP@ssw0rd",
    "Passw0rdPassw0rd",
    "adminadmin123456",
    "admin1234567890",
    "administrator123",
    "administrator1234",
    "welcome123456789",
    "welcome12345678",
    "welcomewelcome1",
    "letmein123456789",
    "letmeinletmein1",
    "iloveyou1234567",
    "iloveyouiloveyou",
    "monkey123456789",
    "monkeymonkey123",
    "dragon123456789",
    "dragon12345678",
    "football123456",
    "football1234567",
    "baseball123456",
    "baseball1234567",
    "sunshine123456",
    "princess123456",
    "superman123456",
    "trustno123456789",
    "starwars123456",
    "whatever123456",
    "trustno1trustno1",
    "changeme1234567",
    "changeme12345678",
    "secret123456789",
    "secretsecret123",
    "master123456789",
    "shadow123456789",
    "michael123456789",
    "jennifer123456",
    "jordan123456789",
    "hunter123456789",
    "hunter2hunter2",
    "computer1234567",
    "internet1234567",
    "samsung12345678",
    "google123456789",
    "facebook1234567",
    "linkedin1234567",
    "linkedin12345678",
    "microsoft123456",
    "apple1234567890",
    "amazon123456789",
    "welcome@12345678",
    "Admin@123456789",
    "P@ssw0rd1234567",
    "P@ssw0rd12345678",
    "qwerty@12345678",
    "abc123abc123abc",
    "123abc123abc123",
    "a123456789012345",
    "aa12345678901234",
    "abcd1234abcd1234",
    "abcd1234abcd12345",
    "woaini1314520abc",
    "woaini5201314abc",
    "52013145201314",
    "13145201314520",
    "111111111111111",
    "000000000000000",
    "222222222222222",
    "888888888888888",
    "aaaaaaaaaaaaaaa",
    "zzzzzzzzzzzzzzz",
    "qqqqqqqqqqqqqqq",
    "p@ssword12345678",
    "Pa55w0rd12345678",
    "Password@123456",
    "Admin@1234567890",
    "Welcome@123456",
    "letmein@12345678",
)

COMMON_PASSWORD_HASHES: frozenset[str] = frozenset(
    hashlib.sha256(item.lower().encode("utf-8")).hexdigest()
    for item in COMMON_PASSWORD_SAMPLES
)


class PasswordPolicyError(ValueError):
    """密码不符合策略。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _sha256_lower(value: str) -> str:
    return hashlib.sha256(value.strip().lower().encode("utf-8")).hexdigest()


def _external_blocklist_hashes() -> set[str]:
    path_value = os.environ.get("PASSWORD_BLOCKLIST_PATH", "").strip()
    if not path_value:
        return set()
    path = Path(path_value)
    if not path.exists():
        return set()
    hashes: set[str] = set()
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            if len(text) == 64 and all(ch in "0123456789abcdefABCDEF" for ch in text):
                hashes.add(text.lower())
            else:
                hashes.add(hashlib.sha256(text.lower().encode("utf-8")).hexdigest())
    except OSError:
        return set()
    return hashes


def validate_password(password: str, email: str, *, blocklist_path: str | None = None) -> None:
    """校验密码策略；不符合时抛出 PasswordPolicyError。"""
    if not isinstance(password, str):
        raise PasswordPolicyError("PASSWORD_INVALID", "密码格式不正确")
    length = len(password)
    if length < PASSWORD_MIN_LENGTH:
        raise PasswordPolicyError(
            "PASSWORD_TOO_SHORT",
            f"密码长度需为 {PASSWORD_MIN_LENGTH}～{PASSWORD_MAX_LENGTH} 个字符",
        )
    if length > PASSWORD_MAX_LENGTH:
        raise PasswordPolicyError(
            "PASSWORD_TOO_LONG",
            f"密码长度需为 {PASSWORD_MIN_LENGTH}～{PASSWORD_MAX_LENGTH} 个字符",
        )
    normalized_hash = _sha256_lower(password)
    if normalized_hash in COMMON_PASSWORD_HASHES:
        raise PasswordPolicyError("PASSWORD_COMMON", "该密码常见于泄露列表，请更换更强的密码")
    external = _external_blocklist_hashes()
    if blocklist_path:
        path = Path(blocklist_path)
        if path.exists():
            try:
                for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    text = line.strip()
                    if not text or text.startswith("#"):
                        continue
                    candidate_hash = (
                        text.lower()
                        if len(text) == 64 and all(ch in "0123456789abcdefABCDEF" for ch in text)
                        else hashlib.sha256(text.lower().encode("utf-8")).hexdigest()
                    )
                    external.add(candidate_hash)
            except OSError:
                pass
    if external and normalized_hash in external:
        raise PasswordPolicyError("PASSWORD_COMMON", "该密码常见于泄露列表，请更换更强的密码")

    email_clean = (email or "").strip().lower()
    if "@" in email_clean:
        local_part = email_clean.split("@", 1)[0]
        lowered = password.lower()
        if len(local_part) >= 3 and local_part in lowered:
            raise PasswordPolicyError("PASSWORD_EMAIL_SIMILAR", "密码不能包含邮箱账号")
        if len(email_clean) >= 6 and email_clean in lowered:
            raise PasswordPolicyError("PASSWORD_EMAIL_SIMILAR", "密码不能包含邮箱地址")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    if not password_hash or not isinstance(password, str):
        return False
    try:
        return bool(_hasher.verify(password_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError, ValueError, TypeError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except (InvalidHashError, ValueError, TypeError):
        return False


@lru_cache(maxsize=1)
def get_dummy_password_hash() -> str:
    """用于未知邮箱登录时做等时 Argon2 校验，避免邮箱枚举。"""
    return hash_password("jw-dummy-password-never-used-for-login")
