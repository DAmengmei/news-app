"""Pytest 公共配置：强制测试库隔离并自动创建一次性测试数据库。"""

from __future__ import annotations

import asyncio

import asyncpg
import pytest
from sqlalchemy.engine import make_url

from app.config import Settings, get_settings
from app.db.guard import assert_safe_test_database


@pytest.fixture(scope="session")
def test_settings() -> Settings:
    return get_settings()


@pytest.fixture(scope="session", autouse=True)
def _guard_test_database(test_settings: Settings) -> None:
    # 即使只运行不碰数据库的单元测试，也要求 TEST_DATABASE_URL 指向独立的 *_test 库。
    assert_safe_test_database(test_settings.test_database_url, test_settings.database_url)


async def _ensure_test_database(url: str, database_name: str) -> None:
    parsed = make_url(url)
    connection = await asyncpg.connect(
        user=parsed.username,
        password=parsed.password,
        host=parsed.host or "localhost",
        port=parsed.port or 5432,
        database="postgres",
        timeout=5,
    )
    try:
        exists = await connection.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1",
            database_name,
        )
        if not exists:
            quoted = database_name.replace('"', '""')
            await connection.execute(f'CREATE DATABASE "{quoted}"')
    finally:
        await connection.close()


@pytest.fixture(scope="session")
def isolated_test_database_url(
    test_settings: Settings,
    _guard_test_database: None,
) -> str:
    """返回已创建的独立测试库连接串；仅在 *_test 库上执行。"""
    assert test_settings.test_database_url is not None
    database_name = assert_safe_test_database(
        test_settings.test_database_url,
        test_settings.database_url,
    )
    asyncio.run(_ensure_test_database(test_settings.test_database_url, database_name))
    return test_settings.test_database_url
