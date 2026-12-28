"""FastAPI 应用入口。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1.admin import router as admin_router
from app.api.v1.auth import router as auth_router
from app.api.v1.health import router as health_router
from app.api.v1.me import router as me_router
from app.api.v1.meta import router as meta_router
from app.api.v1.test_mailbox import router as test_mailbox_router
from app.config import Settings, get_settings
from app.db.session import Database
from app.logging_setup import configure_logging
from app.schemas.common import ApiError, error_payload
from app.security.rate_limit import RateLimiter
from app.services.auth_service import AuthService
from app.services.invite_service import InviteService
from app.services.mail_service import MailService
from app.services.preferences_service import PreferencesService
from app.services.verification_service import VerificationService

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
    application.state.rate_limiter = RateLimiter(
        max_account_failures=settings.login_rate_limit_attempts,
        max_ip_failures=settings.login_ip_rate_limit_attempts,
        window_seconds=settings.login_rate_limit_window_seconds,
    )
    mail_service = MailService(
        settings=settings, session_factory=db.session_factory
    )
    application.state.mail_service = mail_service
    invite_service = InviteService(settings=settings)
    application.state.invite_service = invite_service
    verification_service = VerificationService(
        settings=settings,
        mail_service=mail_service,
        invite_service=invite_service,
    )
    application.state.verification_service = verification_service
    application.state.auth_service = AuthService(
        settings=settings,
        invite_service=invite_service,
        verification_service=verification_service,
    )
    application.state.preferences_service = PreferencesService()

    @application.exception_handler(ApiError)
    async def _api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
        headers = None
        if exc.retry_after_sec is not None:
            headers = {"Retry-After": str(exc.retry_after_sec)}
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(
                exc.code, exc.message, retry_after_sec=exc.retry_after_sec
            ),
            headers=headers,
        )

    @application.exception_handler(RequestValidationError)
    async def _validation_error_handler(
        _request: Request, _exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=error_payload("VALIDATION_ERROR", "请求参数无效"),
        )

    @application.exception_handler(StarletteHTTPException)
    async def _http_error_handler(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        mapping = {
            401: ("AUTH_REQUIRED", "请先登录"),
            403: ("FORBIDDEN", "无权限访问"),
            404: ("NOT_FOUND", "资源不存在"),
            405: ("METHOD_NOT_ALLOWED", "请求方法不受支持"),
        }
        code, message = mapping.get(
            exc.status_code, ("HTTP_ERROR", "请求失败，请稍后重试")
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(code, message),
            headers=getattr(exc, "headers", None),
        )

    @application.exception_handler(Exception)
    async def _unhandled_error_handler(
        _request: Request, exc: Exception
    ) -> JSONResponse:
        logger.error("unhandled error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content=error_payload("INTERNAL_ERROR", "服务暂不可用，请稍后重试"),
        )

    application.include_router(auth_router, prefix="/api/v1")
    application.include_router(me_router, prefix="/api/v1")
    application.include_router(admin_router, prefix="/api/v1")
    application.include_router(meta_router, prefix="/api/v1")
    application.include_router(health_router, prefix="/api/v1")
    if (
        settings.allow_test_mailbox
        and settings.app_env != "production"
        and settings.mail_mode == "capture"
    ):
        application.include_router(test_mailbox_router, prefix="/api/v1")
    return application


app = create_app()
