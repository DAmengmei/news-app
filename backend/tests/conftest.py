"""Pytest 公共配置：强制测试库隔离并自动创建一次性测试数据库。"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from pathlib import Path

import asyncpg
import pytest
from sqlalchemy.engine import make_url

from app.config import Settings, get_settings
from app.db.guard import assert_safe_test_database

BACKEND_DIR = Path(__file__).resolve().parents[1]


def run_alembic_or_raise(*args: str, database_url: str) -> subprocess.CompletedProcess[str]:
    """对指定测试库运行 Alembic CLI（子进程，避免与 pytest 事件循环冲突）。"""
    executable = shutil.which("alembic")
    if not executable:
        raise RuntimeError("alembic executable not found in PATH")
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url
    env["PYTHONUNBUFFERED"] = "1"
    completed = subprocess.run(
        [executable, *args],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"alembic {' '.join(args)} failed ({completed.returncode})\n"
            f"STDOUT:\n{completed.stdout}\nSTDERR:\n{completed.stderr}"
        )
    return completed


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


@pytest.fixture(scope="session", autouse=True)
def _prepare_test_database(
    test_settings: Settings,
    _guard_test_database: None,
) -> str:
    """创建独立测试库并迁移到 head；仅对 *_test 库执行。"""
    assert test_settings.test_database_url is not None
    database_name = assert_safe_test_database(
        test_settings.test_database_url,
        test_settings.database_url,
    )
    asyncio.run(_ensure_test_database(test_settings.test_database_url, database_name))
    run_alembic_or_raise("upgrade", "head", database_url=test_settings.test_database_url)
    return test_settings.test_database_url


@pytest.fixture(scope="session")
def isolated_test_database_url(
    test_settings: Settings,
    _prepare_test_database: str,
) -> str:
    assert test_settings.test_database_url is not None
    return test_settings.test_database_url


@pytest.fixture(scope="session")
def run_test_alembic(test_settings: Settings):
    def _run(*args: str) -> subprocess.CompletedProcess[str]:
        assert test_settings.test_database_url is not None
        return run_alembic_or_raise(
            *args,
            database_url=test_settings.test_database_url,
        )

    return _run
