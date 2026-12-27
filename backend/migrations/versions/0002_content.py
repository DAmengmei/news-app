"""Shared content library tables

Revision ID: 0002_content
Revises: 0001_extensions
Create Date: 2026-12-27
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0002_content'
down_revision: Union[str, None] = '0001_extensions'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('categories',
    sa.Column('id', sa.SmallInteger(), autoincrement=False, nullable=False),
    sa.Column('code', sa.String(length=32), nullable=False),
    sa.Column('name_zh', sa.String(length=32), nullable=False),
    sa.Column('is_legacy', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('sort_order', sa.SmallInteger(), nullable=False),
    sa.CheckConstraint('id BETWEEN 1 AND 14', name='ck_categories_id_range'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code')
    )
    op.create_table('sources',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('code', sa.String(length=64), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('source_type', sa.String(length=20), nullable=False),
    sa.Column('region_scope', postgresql.ARRAY(sa.String(length=16)), nullable=False),
    sa.Column('base_domain', sa.String(length=255), nullable=False),
    sa.Column('allowed_paths', postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
    sa.Column('entry_url', sa.Text(), nullable=False),
    sa.Column('default_timezone', sa.String(length=64), nullable=True),
    sa.Column('fetch_interval_min', sa.Integer(), server_default=sa.text('30'), nullable=False),
    sa.Column('daily_quota_limit', sa.Integer(), nullable=True),
    sa.Column('daily_quota_used', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('license_url', sa.Text(), nullable=True),
    sa.Column('license_note', sa.Text(), nullable=True),
    sa.Column('last_policy_checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('allow_fetch', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('allow_summary', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('allow_distribution', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('display_mode', sa.String(length=20), server_default='restricted', nullable=False),
    sa.Column('allow_images', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('allow_offline_cache', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('cache_ttl_hours', sa.Integer(), server_default=sa.text('24'), nullable=False),
    sa.Column('allow_public_url_share', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('allow_summary_share', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('status', sa.String(length=20), server_default='disabled', nullable=False),
    sa.Column('consecutive_failures', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('next_fetch_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_success_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("display_mode IN ('full', 'excerpt', 'restricted')", name='ck_sources_display_mode'),
    sa.CheckConstraint("source_type IN ('api', 'rss', 'web')", name='ck_sources_source_type'),
    sa.CheckConstraint("status IN ('active', 'paused_quota', 'paused_error', 'paused_policy', 'disabled')", name='ck_sources_status'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code')
    )
    op.create_table('entities',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('entity_type', sa.String(length=24), nullable=False),
    sa.Column('canonical_name_zh', sa.String(length=200), nullable=True),
    sa.Column('canonical_name_en', sa.String(length=200), nullable=True),
    sa.Column('disambiguation_hint', sa.String(length=120), nullable=True),
    sa.Column('primary_category_id', sa.SmallInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("entity_type IN ('person', 'topic', 'org', 'event_series')", name='ck_entities_entity_type'),
    sa.ForeignKeyConstraint(['primary_category_id'], ['categories.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('events',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('region', sa.String(length=16), nullable=False),
    sa.Column('location_label', sa.String(length=80), nullable=False),
    sa.Column('primary_category_id', sa.SmallInteger(), nullable=False),
    sa.Column('content_type', sa.String(length=24), server_default='report', nullable=False),
    sa.Column('external_event_key', sa.String(length=128), nullable=True),
    sa.Column('competition_year', sa.SmallInteger(), nullable=True),
    sa.Column('current_version_no', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.Column('independent_source_groups', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('first_published_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('latest_news_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('status', sa.String(length=20), server_default='active', nullable=False),
    sa.Column('retraction_notice', sa.Text(), nullable=True),
    sa.Column('split_into_event_ids', postgresql.ARRAY(sa.BigInteger()), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("content_type IN ('report', 'interview', 'press_briefing', 'paper', 'official_notice')", name='ck_events_content_type'),
    sa.CheckConstraint("region IN ('asia', 'north_america', 'europe')", name='ck_events_region'),
    sa.CheckConstraint("status IN ('active', 'corrected', 'retracted', 'split')", name='ck_events_status'),
    sa.ForeignKeyConstraint(['primary_category_id'], ['categories.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('articles',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('event_id', sa.BigInteger(), nullable=False),
    sa.Column('source_id', sa.BigInteger(), nullable=False),
    sa.Column('origin_group_key', sa.String(length=64), nullable=False),
    sa.Column('earliest_source_article_id', sa.BigInteger(), nullable=True),
    sa.Column('repost_chain_json', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('statement_kind', sa.String(length=24), nullable=True),
    sa.Column('canonical_url', sa.Text(), nullable=False),
    sa.Column('url_hash', sa.CHAR(length=64), nullable=False),
    sa.Column('source_item_id', sa.String(length=128), nullable=True),
    sa.Column('content_simhash', sa.BigInteger(), nullable=True),
    sa.Column('original_lang', sa.String(length=16), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('published_tz_offset', sa.String(length=16), nullable=True),
    sa.Column('published_precision', sa.String(length=16), server_default='second', nullable=False),
    sa.Column('fetched_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_rechecked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('recheck_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('http_etag', sa.String(length=128), nullable=True),
    sa.Column('http_last_modified', sa.String(length=64), nullable=True),
    sa.Column('current_version_no', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.Column('display_status', sa.String(length=20), nullable=False),
    sa.Column('retracted_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("display_status IN ('full', 'excerpt', 'restricted', 'unavailable', 'retracted')", name='ck_articles_display_status'),
    sa.CheckConstraint("published_precision IN ('second', 'minute', 'hour', 'day')", name='ck_articles_published_precision'),
    sa.ForeignKeyConstraint(['earliest_source_article_id'], ['articles.id'], ),
    sa.ForeignKeyConstraint(['event_id'], ['events.id'], ),
    sa.ForeignKeyConstraint(['source_id'], ['sources.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('canonical_url'),
    sa.UniqueConstraint('url_hash')
    )
    op.create_table('article_versions',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('article_id', sa.BigInteger(), nullable=False),
    sa.Column('version_no', sa.Integer(), nullable=False),
    sa.Column('title_original', sa.Text(), nullable=False),
    sa.Column('author', sa.String(length=160), nullable=True),
    sa.Column('body_blocks_json', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('body_text_hash', sa.CHAR(length=64), nullable=True),
    sa.Column('source_modified_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('license_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('is_correction', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('corrected_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('correction_note', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['article_id'], ['articles.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('article_id', 'version_no', name='uq_article_versions_article_version')
    )
    op.create_table('article_summaries',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('article_version_id', sa.BigInteger(), nullable=False),
    sa.Column('prompt_template_version', sa.String(length=32), nullable=False),
    sa.Column('summary_cache_key', sa.CHAR(length=64), nullable=False),
    sa.Column('headline_zh', sa.String(length=120), nullable=False),
    sa.Column('summary_zh', sa.Text(), nullable=False),
    sa.Column('disputed_claims_json', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('model_name', sa.String(length=64), nullable=False),
    sa.Column('binding_verified_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['article_version_id'], ['article_versions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('article_version_id', 'prompt_template_version', name='uq_article_summaries_version_template')
    )
    op.create_table('event_versions',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('event_id', sa.BigInteger(), nullable=False),
    sa.Column('version_no', sa.Integer(), nullable=False),
    sa.Column('primary_article_version_id', sa.BigInteger(), nullable=False),
    sa.Column('primary_summary_id', sa.BigInteger(), nullable=False),
    sa.Column('headline_zh', sa.String(length=120), nullable=False),
    sa.Column('summary_zh', sa.Text(), nullable=False),
    sa.Column('change_note', sa.String(length=120), nullable=True),
    sa.Column('is_major_correction', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('news_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('summarized_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('search_vector', postgresql.TSVECTOR(), nullable=True),
    sa.Column('is_eligible_for_push', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.ForeignKeyConstraint(['event_id'], ['events.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['primary_article_version_id'], ['article_versions.id'], ),
    sa.ForeignKeyConstraint(['primary_summary_id'], ['article_summaries.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('event_id', 'version_no', name='uq_event_versions_event_version')
    )
    op.create_table('raw_items',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('source_id', sa.BigInteger(), nullable=False),
    sa.Column('raw_url', sa.Text(), nullable=False),
    sa.Column('url_hash', sa.CHAR(length=64), nullable=False),
    sa.Column('source_item_id', sa.String(length=128), nullable=True),
    sa.Column('raw_title', sa.Text(), nullable=True),
    sa.Column('raw_published_str', sa.String(length=64), nullable=True),
    sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('ingest_status', sa.String(length=24), nullable=False),
    sa.Column('article_id', sa.BigInteger(), nullable=True),
    sa.Column('skip_reason', sa.String(length=160), nullable=True),
    sa.CheckConstraint("ingest_status IN ('processed', 'dedup_merged', 'skipped_timestamp', 'skipped_license', 'skipped_region', 'failed')", name='ck_raw_items_ingest_status'),
    sa.ForeignKeyConstraint(['article_id'], ['articles.id'], ),
    sa.ForeignKeyConstraint(['source_id'], ['sources.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('entity_aliases',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('entity_id', sa.BigInteger(), nullable=False),
    sa.Column('alias_text', sa.Text(), nullable=False),
    sa.Column('alias_norm', sa.String(length=240), nullable=False),
    sa.Column('lang', sa.String(length=8), server_default='other', nullable=False),
    sa.CheckConstraint("lang IN ('zh', 'en', 'ja', 'other')", name='ck_entity_aliases_lang'),
    sa.ForeignKeyConstraint(['entity_id'], ['entities.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('entity_id', 'alias_norm', name='uq_entity_aliases_entity_alias')
    )
    op.create_table('event_categories',
    sa.Column('event_id', sa.BigInteger(), nullable=False),
    sa.Column('category_id', sa.SmallInteger(), nullable=False),
    sa.Column('is_primary', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.ForeignKeyConstraint(['category_id'], ['categories.id'], ),
    sa.ForeignKeyConstraint(['event_id'], ['events.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('event_id', 'category_id')
    )
    op.create_table('event_entities',
    sa.Column('event_id', sa.BigInteger(), nullable=False),
    sa.Column('entity_id', sa.BigInteger(), nullable=False),
    sa.Column('role', sa.String(length=24), server_default='topic', nullable=False),
    sa.ForeignKeyConstraint(['entity_id'], ['entities.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['event_id'], ['events.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('event_id', 'entity_id')
    )


def downgrade() -> None:
    op.drop_table('event_entities')
    op.drop_table('event_categories')
    op.drop_table('entity_aliases')
    op.drop_table('raw_items')
    op.drop_table('event_versions')
    op.drop_table('article_summaries')
    op.drop_table('article_versions')
    op.drop_table('articles')
    op.drop_table('events')
    op.drop_table('entities')
    op.drop_table('sources')
    op.drop_table('categories')
