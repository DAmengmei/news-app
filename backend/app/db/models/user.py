"""账号、安全、设备、偏好、收藏与阅读状态表。"""

from __future__ import annotations

from datetime import datetime, time

from sqlalchemy import (
    BigInteger,
    Boolean,
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('member', 'admin')", name="ck_users_role"),
        CheckConstraint(
            "status IN ('active', 'suspended')", name="ck_users_status"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(CITEXT, nullable=False, unique=True)
    email_verified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="member"
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="active"
    )
    totp_secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    totp_enabled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    recovery_codes_hash: Mapped[list[str] | None] = mapped_column(
        ARRAY(Text), nullable=True
    )
    onboarding_completed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class Invite(Base):
    __tablename__ = "invites"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'redeemed', 'revoked', 'expired')",
            name="ck_invites_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False, unique=True)
    code_prefix: Mapped[str] = mapped_column(String(8), nullable=False)
    note: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="active"
    )
    redeemed_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    redeemed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class VerificationToken(Base):
    __tablename__ = "verification_tokens"
    __table_args__ = (
        CheckConstraint(
            "purpose IN ('register_otp', 'register_ticket', 'password_reset', 'email_change')",
            name="ck_verification_tokens_purpose",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    purpose: Mapped[str] = mapped_column(String(24), nullable=False)
    target_email: Mapped[str] = mapped_column(CITEXT, nullable=False)
    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    token_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    failed_attempts: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("0")
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    invalidated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class UserDevice(Base):
    __tablename__ = "user_devices"
    __table_args__ = (
        CheckConstraint(
            "device_type IN ('ios_pwa', 'android_pwa', 'desktop_web', 'mobile_web')",
            name="ck_user_devices_device_type",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    device_name: Mapped[str] = mapped_column(String(120), nullable=False)
    device_type: Mapped[str] = mapped_column(String(20), nullable=False)
    user_agent_summary: Mapped[str | None] = mapped_column(String(240), nullable=True)
    is_primary_push: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    allow_offline_cache: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    push_endpoint: Mapped[str | None] = mapped_column(Text, nullable=True)
    push_p256dh: Mapped[str | None] = mapped_column(Text, nullable=True)
    push_auth: Mapped[str | None] = mapped_column(Text, nullable=True)
    push_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    last_active_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class UserSession(Base):
    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    device_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("user_devices.id", ondelete="CASCADE"),
        nullable=False,
    )
    session_token_hash: Mapped[str] = mapped_column(
        CHAR(64), nullable=False, unique=True
    )
    csrf_token_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    keep_logged_in: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    ip_prefix: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class UserPreference(Base):
    __tablename__ = "user_preferences"
    __table_args__ = (
        CheckConstraint(
            "primary_channel IN ('web_push', 'email', 'inbox_only')",
            name="ck_user_preferences_primary_channel",
        ),
        CheckConstraint(
            "font_size_step BETWEEN 0 AND 2",
            name="ck_user_preferences_font_size_step",
        ),
        CheckConstraint(
            "ui_lang IN ('zh-CN', 'zh-TW', 'en')",
            name="ck_user_preferences_ui_lang",
        ),
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, server_default="Asia/Shanghai"
    )
    slot_morning_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    slot_noon_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    slot_evening_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    slot_morning: Mapped[time] = mapped_column(
        Time, nullable=False, server_default=text("'07:30'")
    )
    slot_noon: Mapped[time] = mapped_column(
        Time, nullable=False, server_default=text("'12:30'")
    )
    slot_evening: Mapped[time] = mapped_column(
        Time, nullable=False, server_default=text("'19:30'")
    )
    dnd_start: Mapped[time] = mapped_column(
        Time, nullable=False, server_default=text("'22:00'")
    )
    dnd_end: Mapped[time] = mapped_column(
        Time, nullable=False, server_default=text("'07:00'")
    )
    silent_on_empty: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    only_followed_mode: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    show_preview_in_push: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    fallback_email_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    primary_channel: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="web_push"
    )
    font_size_step: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("1")
    )
    ui_lang: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="zh-CN"
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1")
    )


class UserFollow(Base):
    __tablename__ = "user_follows"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "target_type", "target_key", name="uq_user_follows_user_target"
        ),
        CheckConstraint(
            "target_type IN ('region', 'category', 'person', 'topic')",
            name="ck_user_follows_target_type",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)
    target_key: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class UserBlock(Base):
    __tablename__ = "user_blocks"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "target_type", "target_key", name="uq_user_blocks_user_target"
        ),
        CheckConstraint(
            "target_type IN ('category', 'entity', 'keyword')",
            name="ck_user_blocks_target_type",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)
    target_key: Mapped[str] = mapped_column(String(120), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class BookmarkFolder(Base):
    __tablename__ = "bookmark_folders"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_bookmark_folders_user_name"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(40), nullable=False)
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Bookmark(Base):
    __tablename__ = "bookmarks"
    __table_args__ = (
        UniqueConstraint("user_id", "event_id", name="uq_bookmarks_user_event"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    event_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("events.id"), nullable=False
    )
    saved_event_version_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("event_versions.id"), nullable=False
    )
    folder_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("bookmark_folders.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ReadProgress(Base):
    __tablename__ = "read_progress"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "article_id",
            "article_version_no",
            name="uq_read_progress_user_article_version",
        ),
        CheckConstraint(
            "scroll_ratio >= 0 AND scroll_ratio <= 1",
            name="ck_read_progress_scroll_ratio",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    article_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("articles.id"), nullable=False
    )
    article_version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    last_paragraph_index: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    scroll_ratio: Mapped[float] = mapped_column(
        Numeric(4, 3), nullable=False, server_default=text("0")
    )
    is_read_confirmed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class UserEventRead(Base):
    __tablename__ = "user_event_reads"

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    event_version_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("event_versions.id"), primary_key=True
    )
    event_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("events.id"), nullable=False
    )
    read_article_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("articles.id"), nullable=False
    )
    read_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ReadLog(Base):
    __tablename__ = "read_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    event_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    region: Mapped[str] = mapped_column(String(16), nullable=False)
    primary_category_id: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    read_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


Index("idx_bookmarks_user_time", Bookmark.user_id, Bookmark.created_at.desc())
Index("ix_user_devices_user_id", UserDevice.user_id)
Index("ix_sessions_user_id", UserSession.user_id)
Index("ix_sessions_device_id", UserSession.device_id)
Index(
    "ix_verification_tokens_lookup",
    VerificationToken.purpose,
    VerificationToken.target_email,
)
Index("ix_read_logs_read_at", ReadLog.read_at)
Index("ix_read_logs_user_read_at", ReadLog.user_id, ReadLog.read_at.desc())
