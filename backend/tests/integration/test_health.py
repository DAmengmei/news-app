"""健康探针集成测试：真实 PostgreSQL 与真实不可达数据库两种路径。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

UNREACHABLE_DATABASE_URL = "postgresql+asyncpg://jw:jw@127.0.0.1:1/jw_test"


def test_liveness_returns_200_without_database(test_settings: Settings) -> None:
    settings = test_settings.model_copy(
        update={
            "app_env": "test",
            "database_url": UNREACHABLE_DATABASE_URL,
            "db_probe_timeout_seconds": 0.5,
        }
    )
    with TestClient(create_app(settings=settings)) as client:
        response = client.get("/api/v1/health/live")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["data"] == {
        "status": "alive",
        "service": "api",
        "environment": "test",
    }
    assert payload["meta"]["server_time"].endswith("Z")


def test_readiness_returns_200_when_postgres_is_available(
    test_settings: Settings,
    isolated_test_database_url: str,
) -> None:
    settings = test_settings.model_copy(
        update={
            "app_env": "test",
            "database_url": isolated_test_database_url,
            "db_probe_timeout_seconds": 2.0,
        }
    )
    with TestClient(create_app(settings=settings)) as client:
        response = client.get("/api/v1/health/ready")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["data"] == {"status": "ready", "database": "ok"}
    assert payload["meta"]["server_time"].endswith("Z")


def test_readiness_returns_503_with_error_envelope_when_database_is_down(
    test_settings: Settings,
) -> None:
    settings = test_settings.model_copy(
        update={
            "app_env": "test",
            "database_url": UNREACHABLE_DATABASE_URL,
            "db_probe_timeout_seconds": 0.5,
        }
    )
    with TestClient(create_app(settings=settings)) as client:
        live = client.get("/api/v1/health/live")
        response = client.get("/api/v1/health/ready")
    assert live.status_code == 200
    assert response.status_code == 503
    payload = response.json()
    assert payload["ok"] is False
    assert payload["error"] == {
        "code": "NOT_READY",
        "message": "数据库暂不可用，请稍后重试",
        "retry_after_sec": None,
    }
    assert payload["meta"]["server_time"].endswith("Z")
