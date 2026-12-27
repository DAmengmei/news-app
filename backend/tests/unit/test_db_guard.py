"""测试数据库守卫单测：指向业务库或命名不安全时必须拒绝。"""

from __future__ import annotations

import pytest

from app.db.guard import UnsafeTestDatabaseError, assert_safe_test_database

BUSINESS_URL = "postgresql+asyncpg://jw_app:local@postgres:5432/jw_app"


def test_accepts_distinct_test_database() -> None:
    assert (
        assert_safe_test_database(
            "postgresql+asyncpg://jw_app:local@postgres:5432/jw_test",
            BUSINESS_URL,
        )
        == "jw_test"
    )


@pytest.mark.parametrize(
    "test_url",
    [
        None,
        "",
        BUSINESS_URL,
        "postgresql+asyncpg://jw_app:local@postgres:5432/jw_app",
        "postgresql+asyncpg://jw_app:local@postgres:5432/other",
    ],
)
def test_rejects_missing_or_unsafe_test_database(test_url: str | None) -> None:
    with pytest.raises(UnsafeTestDatabaseError):
        assert_safe_test_database(test_url, BUSINESS_URL)


def test_rejects_when_business_database_itself_uses_the_test_name() -> None:
    business_url = "postgresql+asyncpg://jw_app:local@postgres:5432/jw_app_test"
    with pytest.raises(UnsafeTestDatabaseError):
        assert_safe_test_database(business_url, business_url)
