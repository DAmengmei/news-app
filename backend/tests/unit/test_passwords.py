"""M2-01 密码策略与 Argon2id 单元测试。"""

from __future__ import annotations

import pytest

from app.security.passwords import (
    PasswordPolicyError,
    hash_password,
    needs_rehash,
    validate_password,
    verify_password,
)

PASSWORD_14 = "Abcdefgh12345!"  # 14
PASSWORD_15 = "Jw9!kQ2#mN7@pLx"  # 15
PASSWORD_128 = "Str0ng!Pass" + "x" * 117
PASSWORD_129 = PASSWORD_128 + "x"
EMAIL = "member.check@example.test"


def test_password_length_boundaries_14_15_128_129() -> None:
    with pytest.raises(PasswordPolicyError) as exc:
        validate_password(PASSWORD_14, EMAIL)
    assert exc.value.code == "PASSWORD_TOO_SHORT"

    validate_password(PASSWORD_15, EMAIL)
    validate_password(PASSWORD_128, EMAIL)

    with pytest.raises(PasswordPolicyError) as exc:
        validate_password(PASSWORD_129, EMAIL)
    assert exc.value.code == "PASSWORD_TOO_LONG"


@pytest.mark.parametrize(
    "common_password",
    [
        "password123456789",
        "123456789012345",
        "qwertyuiopasdfgh",
        "PasswordPassword",
        "admin1234567890",
    ],
)
def test_common_leaked_passwords_are_rejected(common_password: str) -> None:
    with pytest.raises(PasswordPolicyError) as exc:
        validate_password(common_password, EMAIL)
    assert exc.value.code == "PASSWORD_COMMON"


def test_password_similar_to_email_is_rejected() -> None:
    with pytest.raises(PasswordPolicyError) as exc:
        validate_password("member.check-Super-Secret-2026!", EMAIL)
    assert exc.value.code == "PASSWORD_EMAIL_SIMILAR"


def test_argon2id_hash_parameters_and_verification() -> None:
    first = hash_password(PASSWORD_15)
    second = hash_password(PASSWORD_15)
    assert first.startswith("$argon2id$v=19$m=65536,t=3,p=1$")
    assert second.startswith("$argon2id$v=19$m=65536,t=3,p=1$")
    assert first != second  # 随机盐
    assert verify_password(first, PASSWORD_15) is True
    assert verify_password(first, PASSWORD_15 + "!") is False
    assert verify_password("not-a-hash", PASSWORD_15) is False
    assert needs_rehash(first) is False
