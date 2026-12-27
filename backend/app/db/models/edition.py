"""个人简报、进展去重、更正提示与通知投递表。"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class UserEdition(Base):
    __tablename__ = "user_editions"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "local_date", "slot", name="uq_user_editions_user_date_slot"
        ),
        CheckConstraint(
            "slot IN ('morning', 'noon', 'evening')",
            name="ck_user_editions_slot",
        ),
        CheckConstraint(
            "edition_status IN ('ready', 'empty', 'partial_delay')",
            name="ck_user_editions_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    local_date: Mapped[date] = mapped_column(Date, nullable=False)
    slot: Mapped[str] = mapped_column(String(10), nullable=False)
    cutoff_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    preference_version: Mapped[int] = mapped_column(Integer, nullable=False)
    edition_status: Mapped[str] = mapped_column(String(16), nullable=False)
    item_count: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EditionItem(Base):
    __tablename__ = "edition_items"
    __table_args__ = (
        UniqueConstraint(
            "edition_id", "event_id", name="uq_edition_items_edition_event"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    edition_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("user_editions.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("events.id"), nullable=False
    )
    event_version_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("event_versions.id"), nullable=False
    )
    rank_no: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    total_score: Mapped[Decimal] = mapped_column(Numeric(5, 1), nullable=False)
    score_breakdown: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    reason_text: Mapped[str] = mapped_column(String(160), nullable=False)
    reason_targets: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    is_fallback_hot: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )


class UserEventDelivery(Base):
    __tablename__ = "user_event_deliveries"

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    event_version_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("event_versions.id"), primary_key=True
    )
    first_edition_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("user_editions.id"), nullable=False
    )
    delivered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class UserCorrectionNotice(Base):
    __tablename__ = "user_correction_notices"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    event_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("events.id"), nullable=False
    )
    new_event_version_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("event_versions.id"), nullable=False
    )
    edition_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("user_editions.id", ondelete="SET NULL"),
        nullable=True,
    )
    notice_text: Mapped[str] = mapped_column(String(240), nullable=False)
    is_major: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class NotificationDelivery(Base):
    __tablename__ = "notification_deliveries"
    __table_args__ = (
        UniqueConstraint(
            "edition_id", name="uq_notification_deliveries_edition_id"
        ),
        CheckConstraint(
            "channel IN ('web_push', 'email', 'none')",
            name="ck_notification_deliveries_channel",
        ),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'unknown_pending_reconcile', "
            "'delivered', 'opened', 'failed', 'expired', 'suppressed_dnd', 'suppressed_silent')",
            name="ck_notification_deliveries_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    edition_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("user_editions.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    channel: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="none"
    )
    device_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("user_devices.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="pending"
    )
    ttl_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    retry_count: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("0")
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provider_receipt_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    device_received_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    opened_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


Index(
    "ix_notification_deliveries_user_status",
    NotificationDelivery.user_id,
    NotificationDelivery.status,
)
Index("ix_edition_items_event_id", EditionItem.event_id)
Index("ix_user_correction_notices_user", UserCorrectionNotice.user_id)
