"""应用配置：环境变量优先，.env 仅作本地补充。"""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "今日经纬"
    app_env: Literal["development", "test", "production"] = "development"
    app_origin: str = "https://localhost:8443"
    log_level: str = "INFO"

    # 数据库连接串为必填项；不提供默认凭据。
    database_url: str = Field(min_length=1)
    test_database_url: str | None = None
    db_probe_timeout_seconds: float = Field(default=2.0, gt=0, le=10)

    # M1 默认离线演练；真实外部调用必须由后续任务显式开启。
    source_mode: Literal["fixture", "live"] = "fixture"
    llm_mode: Literal["stub", "live"] = "stub"
    mail_mode: Literal["capture", "live"] = "capture"
    push_mode: Literal["stub", "live"] = "stub"

    worker_heartbeat_seconds: float = Field(default=5.0, gt=0, le=300)
    worker_heartbeat_stale_seconds: float = Field(default=15.0, gt=0)
    worker_heartbeat_file: str = "/tmp/jw-worker-heartbeat"
    worker_poll_seconds: float = Field(default=1.0, gt=0, le=60)
    worker_lease_seconds: float = Field(default=60.0, gt=0, le=3600)
    worker_jobs_per_poll: int = Field(default=20, ge=1, le=500)

    # M1-05 同版摘要与月度全口径预算（默认 stub；真实模型必须显式配置并获负责人批准）。
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: str = ""
    llm_input_price_cny_per_mtok: Decimal = Decimal("10")
    llm_output_price_cny_per_mtok: Decimal = Decimal("40")
    llm_max_output_tokens: int = Field(default=220, ge=60, le=4000)
    fixed_monthly_cny: Decimal = Decimal("80")
    budget_warn_cny: Decimal = Decimal("120")
    budget_cap_cny: Decimal = Decimal("150")

    # M2 账号与安全（默认开发/测试回退密钥，生产环境必须显式配置）。
    session_secret: str = ""
    totp_encryption_key: str = ""
    password_blocklist_path: str = ""
    session_cookie_name: str = "jw_sid"
    anon_csrf_cookie_name: str = "jw_csrf_anon"
    session_keep_days: int = Field(default=30, ge=1, le=30)
    session_short_hours: int = Field(default=12, ge=1, le=72)
    anon_csrf_ttl_seconds: int = Field(default=1800, ge=60, le=86400)
    login_rate_limit_attempts: int = Field(default=5, ge=1, le=100)
    login_rate_limit_window_seconds: int = Field(default=900, ge=1, le=86400)
    login_ip_rate_limit_attempts: int = Field(default=20, ge=1, le=1000)
    totp_challenge_ttl_seconds: int = Field(default=300, ge=30, le=1800)

    # M2-02 受邀注册、登录恢复与找回密码。
    invite_expire_hours: int = Field(default=48, ge=1, le=720)
    registration_otp_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    registration_otp_resend_cooldown_seconds: int = Field(default=60, ge=1, le=3600)
    registration_otp_max_attempts: int = Field(default=5, ge=1, le=20)
    register_ticket_ttl_seconds: int = Field(default=900, ge=60, le=3600)
    password_reset_token_ttl_seconds: int = Field(default=900, ge=60, le=3600)
    registration_start_email_limit: int = Field(default=10, ge=1, le=1000)
    registration_start_ip_limit: int = Field(default=30, ge=1, le=1000)
    registration_start_window_seconds: int = Field(default=900, ge=60, le=86400)
    password_reset_email_limit: int = Field(default=3, ge=1, le=1000)
    password_reset_ip_limit: int = Field(default=10, ge=1, le=1000)
    password_reset_window_seconds: int = Field(default=900, ge=60, le=86400)
    # 仅本地测试/E2E：启用只读 capture 收件箱端点；生产环境永远不启用。
    allow_test_mailbox: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
