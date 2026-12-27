"""运维：任务租约队列、全口径费用账本、来源健康日志与隐私墓碑。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class JobQueue(Base):
    __tablename__ = "job_queue"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'leased', 'done', 'failed', 'cancelled')",
            name="ck_job_queue_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_type: Mapped[str] = mapped_column(String(64), nullable=False)
    dedup_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="pending"
    )
    run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    lease_owner: Mapped[str | None] = mapped_column(String(160), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("3")
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class OpsCostLedger(Base):
    __tablename__ = "ops_cost_ledger"
    __table_args__ = (
        CheckConstraint(
            "cost_category IN ('infra_fixed', 'llm_summary', 'llm_translate', "
            "'llm_retry', 'llm_long_article', 'email_otp', 'email_security', "
            "'email_fallback', 'push_test', 'push_retry', 'fetch_body_req')",
            name="ck_ops_cost_ledger_cost_category",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    billing_month: Mapped[str] = mapped_column(CHAR(7), nullable=False)
    cost_category: Mapped[str] = mapped_column(String(32), nullable=False)
    ref_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    model_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quantity: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1")
    )
    estimated_cost_cny: Mapped[Decimal] = mapped_column(
        Numeric(10, 4), nullable=False, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SourceHealthLog(Base):
    __tablename__ = "source_health_logs"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('fetch_list_ok', 'fetch_body_ok', 'fetch_fail', "
            "'quota_hit', 'policy_changed', 'article_load_fail')",
            name="ck_source_health_logs_event_type",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sources.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    http_status: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class DeletionTombstone(Base):
    __tablename__ = "deletion_tombstones"
    __table_args__ = (
        CheckConstraint(
            "entity_type IN ('user')", name="ck_deletion_tombstones_entity_type"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="user"
    )
    target_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    email_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    deleted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


Index(
    "idx_job_queue_claim",
    JobQueue.run_at,
    JobQueue.id,
    postgresql_where=text("status IN ('pending', 'leased')"),
)
Index(
    "idx_job_queue_user_pending",
    JobQueue.user_id,
    postgresql_where=text("user_id IS NOT NULL AND status IN ('pending', 'leased')"),
)
Index("ix_ops_cost_ledger_billing_month", OpsCostLedger.billing_month)
Index("ix_source_health_logs_created_at", SourceHealthLog.created_at)
Index("ix_deletion_tombstones_email_hash", DeletionTombstone.email_hash)
Index("ix_deletion_tombstones_target_user_id", DeletionTombstone.target_user_id)
