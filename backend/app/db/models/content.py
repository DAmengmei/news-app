"""共享内容库：分类、来源、原始条目、实体、事件、报道、版本与摘要。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CHAR,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = (
        CheckConstraint("id BETWEEN 1 AND 14", name="ck_categories_id_range"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    name_zh: Mapped[str] = mapped_column(String(32), nullable=False)
    is_legacy: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    sort_order: Mapped[int] = mapped_column(SmallInteger, nullable=False)


class Source(Base):
    __tablename__ = "sources"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('api', 'rss', 'web')",
            name="ck_sources_source_type",
        ),
        CheckConstraint(
            "display_mode IN ('full', 'excerpt', 'restricted')",
            name="ck_sources_display_mode",
        ),
        CheckConstraint(
            "status IN ('active', 'paused_quota', 'paused_error', 'paused_policy', 'disabled')",
            name="ck_sources_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)
    region_scope: Mapped[list[str]] = mapped_column(ARRAY(String(16)), nullable=False)
    base_domain: Mapped[str] = mapped_column(String(255), nullable=False)
    allowed_paths: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    entry_url: Mapped[str] = mapped_column(Text, nullable=False)
    default_timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fetch_interval_min: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("30")
    )
    daily_quota_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    daily_quota_used: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    # 记录 daily_quota_used 所属的 UTC 日期，用于跨 UTC 日原子归零。
    quota_day: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        server_default=text("(now() AT TIME ZONE 'UTC')::date"),
    )
    license_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    license_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_policy_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # M0-02 建议的独立采集许可字段：与摘要/分发许可分开，默认关闭。
    allow_fetch: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    allow_summary: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    allow_distribution: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    display_mode: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="restricted"
    )
    allow_images: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    allow_offline_cache: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    cache_ttl_hours: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("24")
    )
    allow_public_url_share: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    allow_summary_share: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="disabled"
    )
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    next_fetch_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_success_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class RawItem(Base):
    __tablename__ = "raw_items"
    __table_args__ = (
        CheckConstraint(
            "ingest_status IN ('processed', 'dedup_merged', 'skipped_timestamp', "
            "'skipped_license', 'skipped_region', 'failed')",
            name="ck_raw_items_ingest_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sources.id"), nullable=False
    )
    raw_url: Mapped[str] = mapped_column(Text, nullable=False)
    url_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    source_item_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    raw_title: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_published_str: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    ingest_status: Mapped[str] = mapped_column(String(24), nullable=False)
    article_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("articles.id"), nullable=True
    )
    skip_reason: Mapped[str | None] = mapped_column(String(160), nullable=True)


class Entity(Base):
    __tablename__ = "entities"
    __table_args__ = (
        CheckConstraint(
            "entity_type IN ('person', 'topic', 'org', 'event_series')",
            name="ck_entities_entity_type",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String(24), nullable=False)
    canonical_name_zh: Mapped[str | None] = mapped_column(String(200), nullable=True)
    canonical_name_en: Mapped[str | None] = mapped_column(String(200), nullable=True)
    disambiguation_hint: Mapped[str | None] = mapped_column(String(120), nullable=True)
    primary_category_id: Mapped[int | None] = mapped_column(
        SmallInteger, ForeignKey("categories.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EntityAlias(Base):
    __tablename__ = "entity_aliases"
    __table_args__ = (
        UniqueConstraint("entity_id", "alias_norm", name="uq_entity_aliases_entity_alias"),
        CheckConstraint(
            "lang IN ('zh', 'en', 'ja', 'other')",
            name="ck_entity_aliases_lang",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    entity_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("entities.id", ondelete="CASCADE"), nullable=False
    )
    alias_text: Mapped[str] = mapped_column(Text, nullable=False)
    alias_norm: Mapped[str] = mapped_column(String(240), nullable=False)
    lang: Mapped[str] = mapped_column(
        String(8), nullable=False, server_default="other"
    )


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint(
            "region IN ('asia', 'north_america', 'europe')",
            name="ck_events_region",
        ),
        CheckConstraint(
            "content_type IN ('report', 'interview', 'press_briefing', 'paper', 'official_notice')",
            name="ck_events_content_type",
        ),
        CheckConstraint(
            "status IN ('active', 'corrected', 'retracted', 'split')",
            name="ck_events_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    region: Mapped[str] = mapped_column(String(16), nullable=False)
    location_label: Mapped[str] = mapped_column(String(80), nullable=False)
    primary_category_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("categories.id"), nullable=False
    )
    content_type: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default="report"
    )
    external_event_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    competition_year: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    current_version_no: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1")
    )
    independent_source_groups: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1")
    )
    occurred_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    first_published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    latest_news_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="active"
    )
    retraction_notice: Mapped[str | None] = mapped_column(Text, nullable=True)
    split_into_event_ids: Mapped[list[int] | None] = mapped_column(
        ARRAY(BigInteger), nullable=True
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


class EventCategory(Base):
    __tablename__ = "event_categories"

    event_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("events.id", ondelete="CASCADE"),
        primary_key=True,
    )
    category_id: Mapped[int] = mapped_column(
        SmallInteger, ForeignKey("categories.id"), primary_key=True
    )
    is_primary: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )


class EventEntity(Base):
    __tablename__ = "event_entities"

    event_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("events.id", ondelete="CASCADE"),
        primary_key=True,
    )
    entity_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("entities.id", ondelete="CASCADE"),
        primary_key=True,
    )
    role: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default="topic"
    )


class Article(Base):
    __tablename__ = "articles"
    __table_args__ = (
        CheckConstraint(
            "published_precision IN ('second', 'minute', 'hour', 'day')",
            name="ck_articles_published_precision",
        ),
        CheckConstraint(
            "display_status IN ('full', 'excerpt', 'restricted', 'unavailable', 'retracted')",
            name="ck_articles_display_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("events.id"), nullable=False
    )
    source_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sources.id"), nullable=False
    )
    origin_group_key: Mapped[str] = mapped_column(String(64), nullable=False)
    earliest_source_article_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("articles.id"), nullable=True
    )
    repost_chain_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    statement_kind: Mapped[str | None] = mapped_column(String(24), nullable=True)
    canonical_url: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    url_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False, unique=True)
    source_item_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    content_simhash: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    original_lang: Mapped[str] = mapped_column(String(16), nullable=False)
    occurred_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    published_tz_offset: Mapped[str | None] = mapped_column(String(16), nullable=True)
    published_precision: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="second"
    )
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    last_rechecked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    recheck_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    http_etag: Mapped[str | None] = mapped_column(String(128), nullable=True)
    http_last_modified: Mapped[str | None] = mapped_column(String(64), nullable=True)
    current_version_no: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1")
    )
    display_status: Mapped[str] = mapped_column(String(20), nullable=False)
    retracted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class ArticleVersion(Base):
    __tablename__ = "article_versions"
    __table_args__ = (
        UniqueConstraint(
            "article_id", "version_no", name="uq_article_versions_article_version"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    article_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("articles.id", ondelete="CASCADE"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    title_original: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str | None] = mapped_column(String(160), nullable=True)
    body_blocks_json: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    body_text_hash: Mapped[str | None] = mapped_column(CHAR(64), nullable=True)
    source_modified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    license_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    is_correction: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    corrected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    correction_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ArticleSummary(Base):
    __tablename__ = "article_summaries"
    __table_args__ = (
        UniqueConstraint(
            "article_version_id",
            "prompt_template_version",
            name="uq_article_summaries_version_template",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    article_version_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("article_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    prompt_template_version: Mapped[str] = mapped_column(String(32), nullable=False)
    summary_cache_key: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    headline_zh: Mapped[str] = mapped_column(String(120), nullable=False)
    summary_zh: Mapped[str] = mapped_column(Text, nullable=False)
    disputed_claims_json: Mapped[list[Any] | None] = mapped_column(
        JSONB, nullable=True
    )
    model_name: Mapped[str] = mapped_column(String(64), nullable=False)
    binding_verified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EventVersion(Base):
    __tablename__ = "event_versions"
    __table_args__ = (
        UniqueConstraint(
            "event_id", "version_no", name="uq_event_versions_event_version"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("events.id", ondelete="CASCADE"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    primary_article_version_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("article_versions.id"), nullable=False
    )
    primary_summary_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("article_summaries.id"), nullable=False
    )
    headline_zh: Mapped[str] = mapped_column(String(120), nullable=False)
    summary_zh: Mapped[str] = mapped_column(Text, nullable=False)
    change_note: Mapped[str | None] = mapped_column(String(120), nullable=True)
    is_major_correction: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    occurred_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    news_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    summarized_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    search_vector: Mapped[Any | None] = mapped_column(TSVECTOR, nullable=True)
    is_eligible_for_push: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )


# ── 关键索引（设计 4.5 节及少量运维补充）─────────────────────────
Index(
    "idx_event_versions_window",
    EventVersion.news_at.desc(),
    EventVersion.summarized_at,
    postgresql_where=text("is_eligible_for_push = true"),
)
Index(
    "idx_entity_aliases_trgm",
    EntityAlias.alias_norm,
    postgresql_using="gin",
    postgresql_ops={"alias_norm": "gin_trgm_ops"},
)
Index("idx_event_versions_fts", EventVersion.search_vector, postgresql_using="gin")
Index(
    "idx_events_region_cat_time",
    Event.region,
    Event.primary_category_id,
    Event.latest_news_at.desc(),
    postgresql_where=text("status <> 'retracted'"),
)
Index("idx_article_summaries_cache_key", ArticleSummary.summary_cache_key)
Index(
    "idx_articles_recheck",
    Article.recheck_until,
    Article.last_rechecked_at,
    postgresql_where=text("display_status <> 'retracted'"),
)
Index(
    "idx_events_external_key",
    Event.external_event_key,
    postgresql_where=text("external_event_key IS NOT NULL"),
)
Index("ix_raw_items_fetched_at", RawItem.fetched_at)
