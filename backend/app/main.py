"""FastAPI 应用入口。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI

from app.api.v1.health import router as health_router
from app.config import Settings, get_settings
from app.db.session import Database
from app.logging_setup import configure_logging

logger = logging.getLogger("jw.api")


def create_app(
    settings: Settings | None = None,
    database: Database | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    db = database or Database(
        settings.database_url,
        probe_timeout_seconds=settings.db_probe_timeout_seconds,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings
        app.state.db = db
        logger.info("API starting env=%s", settings.app_env)
        try:
            yield
        finally:
            await db.dispose()
            logger.info("API stopped")

    application = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        docs_url="/api/v1/docs",
        redoc_url=None,
        openapi_url="/api/v1/openapi.json",
        lifespan=lifespan,
    )
    application.state.settings = settings
    application.state.db = db
    application.include_router(health_router, prefix="/api/v1")
    return application


app = create_app()
