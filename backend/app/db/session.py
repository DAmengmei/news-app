"""异步数据库引擎、就绪探针与会话依赖。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

logger = logging.getLogger("jw.db")


class Database:
    """封装异步引擎，使 API 与测试可以用不同连接串创建独立实例。"""

    def __init__(self, url: str, *, probe_timeout_seconds: float = 2.0) -> None:
        self.url = url
        self.probe_timeout_seconds = probe_timeout_seconds
        connect_args: dict[str, Any] = {}
        if url.startswith("postgresql+asyncpg://"):
            connect_args["timeout"] = probe_timeout_seconds
        self.engine: AsyncEngine = create_async_engine(
            url,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            connect_args=connect_args,
        )
        self.session_factory = async_sessionmaker(
            self.engine,
            expire_on_commit=False,
            autoflush=False,
        )

    async def ping(self) -> bool:
        """对数据库执行 SELECT 1；任何连接/查询失败均视为未就绪。"""
        try:
            async with asyncio.timeout(self.probe_timeout_seconds):
                async with self.engine.connect() as connection:
                    await connection.execute(text("SELECT 1"))
            return True
        except Exception as exc:  # noqa: BLE001 - 就绪探针必须把数据库异常转成 503
            logger.warning("database probe failed: %s", type(exc).__name__)
            return False

    async def dispose(self) -> None:
        await self.engine.dispose()


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI 依赖：每个请求一个数据库会话。"""
    database: Database = request.app.state.db
    async with database.session_factory() as session:
        yield session
