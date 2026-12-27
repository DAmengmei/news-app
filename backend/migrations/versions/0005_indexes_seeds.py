"""Key indexes and initial seeds

Revision ID: 0005_indexes_seeds
Revises: 0004_editions_ops
Create Date: 2026-12-27
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0005_indexes_seeds'
down_revision: Union[str, None] = '0004_editions_ops'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index('ix_deletion_tombstones_email_hash', 'deletion_tombstones', ['email_hash'], unique=False)
    op.create_index('ix_deletion_tombstones_target_user_id', 'deletion_tombstones', ['target_user_id'], unique=False)
    op.create_index('ix_ops_cost_ledger_billing_month', 'ops_cost_ledger', ['billing_month'], unique=False)
    op.create_index('idx_events_external_key', 'events', ['external_event_key'], unique=False, postgresql_where=sa.text('external_event_key IS NOT NULL'))
    op.create_index('idx_events_region_cat_time', 'events', ['region', 'primary_category_id', sa.text('latest_news_at DESC')], unique=False, postgresql_where=sa.text("status <> 'retracted'"))
    op.create_index('idx_job_queue_claim', 'job_queue', ['run_at', 'id'], unique=False, postgresql_where=sa.text("status IN ('pending', 'leased')"))
    op.create_index('idx_job_queue_user_pending', 'job_queue', ['user_id'], unique=False, postgresql_where=sa.text("user_id IS NOT NULL AND status IN ('pending', 'leased')"))
    op.create_index('ix_read_logs_read_at', 'read_logs', ['read_at'], unique=False)
    op.create_index('ix_read_logs_user_read_at', 'read_logs', ['user_id', sa.text('read_at DESC')], unique=False)
    op.create_index('ix_source_health_logs_created_at', 'source_health_logs', ['created_at'], unique=False)
    op.create_index('ix_user_devices_user_id', 'user_devices', ['user_id'], unique=False)
    op.create_index('ix_verification_tokens_lookup', 'verification_tokens', ['purpose', 'target_email'], unique=False)
    op.create_index('idx_articles_recheck', 'articles', ['recheck_until', 'last_rechecked_at'], unique=False, postgresql_where=sa.text("display_status <> 'retracted'"))
    op.create_index('idx_entity_aliases_trgm', 'entity_aliases', ['alias_norm'], unique=False, postgresql_using='gin', postgresql_ops={'alias_norm': 'gin_trgm_ops'})
    op.create_index('ix_notification_deliveries_user_status', 'notification_deliveries', ['user_id', 'status'], unique=False)
    op.create_index('ix_sessions_device_id', 'sessions', ['device_id'], unique=False)
    op.create_index('ix_sessions_user_id', 'sessions', ['user_id'], unique=False)
    op.create_index('ix_raw_items_fetched_at', 'raw_items', ['fetched_at'], unique=False)
    op.create_index('idx_article_summaries_cache_key', 'article_summaries', ['summary_cache_key'], unique=False)
    op.create_index('idx_event_versions_fts', 'event_versions', ['search_vector'], unique=False, postgresql_using='gin')
    op.create_index('idx_event_versions_window', 'event_versions', [sa.text('news_at DESC'), 'summarized_at'], unique=False, postgresql_where=sa.text('is_eligible_for_push = true'))
    op.create_index('idx_bookmarks_user_time', 'bookmarks', ['user_id', sa.text('created_at DESC')], unique=False)
    op.create_index('ix_edition_items_event_id', 'edition_items', ['event_id'], unique=False)
    op.create_index('ix_user_correction_notices_user', 'user_correction_notices', ['user_id'], unique=False)

    categories_table = sa.table(
        "categories",
        sa.column("id", sa.SmallInteger()),
        sa.column("code", sa.String()),
        sa.column("name_zh", sa.String()),
        sa.column("is_legacy", sa.Boolean()),
        sa.column("sort_order", sa.SmallInteger()),
    )
    op.bulk_insert(
        categories_table,
        [
            {"id": 1, "code": "tech", "name_zh": "科技", "is_legacy": True, "sort_order": 1},
            {"id": 2, "code": "sports", "name_zh": "体育", "is_legacy": True, "sort_order": 2},
            {"id": 3, "code": "academic", "name_zh": "学术", "is_legacy": True, "sort_order": 3},
            {"id": 4, "code": "finance_business", "name_zh": "财经与商业", "is_legacy": True, "sort_order": 4},
            {"id": 5, "code": "public_affairs", "name_zh": "公共事务", "is_legacy": True, "sort_order": 5},
            {"id": 6, "code": "society_health", "name_zh": "社会与健康", "is_legacy": True, "sort_order": 6},
            {"id": 7, "code": "culture_entertainment", "name_zh": "文化娱乐", "is_legacy": True, "sort_order": 7},
            {"id": 8, "code": "environment_climate", "name_zh": "环境与气候", "is_legacy": True, "sort_order": 8},
            {"id": 9, "code": "international_security", "name_zh": "国际关系与安全", "is_legacy": False, "sort_order": 9},
            {"id": 10, "code": "law_justice", "name_zh": "法律与司法", "is_legacy": False, "sort_order": 10},
            {"id": 11, "code": "education_employment", "name_zh": "教育与就业", "is_legacy": False, "sort_order": 11},
            {"id": 12, "code": "energy_resources", "name_zh": "能源与资源", "is_legacy": False, "sort_order": 12},
            {"id": 13, "code": "transport_infrastructure", "name_zh": "交通与基建", "is_legacy": False, "sort_order": 13},
            {"id": 14, "code": "disaster_emergency", "name_zh": "灾害与应急", "is_legacy": False, "sort_order": 14},
        ],
    )

    # 首批来源模板：全部保持 disabled、allow_fetch=false、display_mode=restricted，
    # 其余许可字段由数据库默认 false 提供；负责人逐项确认前不启用。
    sources_table = sa.table(
        "sources",
        sa.column("code", sa.String()),
        sa.column("name", sa.String()),
        sa.column("source_type", sa.String()),
        sa.column("region_scope", postgresql.ARRAY(sa.String())),
        sa.column("base_domain", sa.String()),
        sa.column("allowed_paths", postgresql.ARRAY(sa.Text())),
        sa.column("entry_url", sa.Text()),
        sa.column("default_timezone", sa.String()),
        sa.column("fetch_interval_min", sa.Integer()),
        sa.column("license_url", sa.Text()),
        sa.column("license_note", sa.Text()),
    )
    op.bulk_insert(
        sources_table,
        [
            {
                "code": "gdelt_doc",
                "name": "GDELT DOC API",
                "source_type": "api",
                "region_scope": ["asia", "north_america", "europe"],
                "base_domain": "api.gdeltproject.org",
                "allowed_paths": [],
                "entry_url": "https://api.gdeltproject.org/api/v2/doc/doc",
                "default_timezone": "UTC",
                "fetch_interval_min": 30,
                "license_url": "https://www.gdeltproject.org/about.html",
                "license_note": "仅作热点发现线索并回原发布方重新核权；聚合片段不得当作全文或摘要原文。M0-02 待负责人确认。",
            },
            {
                "code": "hk_gnmis_rss",
                "name": "香港政府新闻公报",
                "source_type": "rss",
                "region_scope": ["asia"],
                "base_domain": "www.info.gov.hk",
                "allowed_paths": ["/gia/"],
                "entry_url": "https://www.info.gov.hk/gia/rss/general_zh.xml",
                "default_timezone": "Asia/Hong_Kong",
                "fetch_interval_min": 30,
                "license_url": None,
                "license_note": "新闻公报 RSS 模板；使用条款、署名与外发许可待 M0-02 核查与负责人确认。",
            },
            {
                "code": "gov_uk_api",
                "name": "GOV.UK Content API",
                "source_type": "api",
                "region_scope": ["europe"],
                "base_domain": "www.gov.uk",
                "allowed_paths": ["/api/content/"],
                "entry_url": "https://www.gov.uk/api/content",
                "default_timezone": "Europe/London",
                "fetch_interval_min": 30,
                "license_url": "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/",
                "license_note": "Open Government Licence v3.0 材料需署名；第三方版权例外不得按开放全文展示。M0-02 待负责人确认。",
            },
            {
                "code": "usgs_quake",
                "name": "USGS Earthquake Feed",
                "source_type": "api",
                "region_scope": ["asia", "north_america", "europe"],
                "base_domain": "earthquake.usgs.gov",
                "allowed_paths": ["/earthquakes/feed/v1.0/"],
                "entry_url": "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson",
                "default_timezone": "UTC",
                "fetch_interval_min": 30,
                "license_url": "https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits",
                "license_note": "美国政府公开数据；保留外部事件编号与出处；只保留三地范围内事件，同编号更新走复查。M0-02 待负责人确认。",
            },
            {
                "code": "nasa_news_rss",
                "name": "NASA News RSS",
                "source_type": "rss",
                "region_scope": ["north_america"],
                "base_domain": "www.nasa.gov",
                "allowed_paths": ["/feed/"],
                "entry_url": "https://www.nasa.gov/feed/",
                "default_timezone": "America/New_York",
                "fetch_interval_min": 30,
                "license_url": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
                "license_note": "NASA 内容通常不受版权保护，但可能含第三方素材；须按媒体使用指南署名并识别例外。M0-02 待负责人确认。",
            },
            {
                "code": "ecb_press_rss",
                "name": "欧洲央行新闻稿 RSS",
                "source_type": "rss",
                "region_scope": ["europe"],
                "base_domain": "www.ecb.europa.eu",
                "allowed_paths": ["/rss/", "/press/"],
                "entry_url": "https://www.ecb.europa.eu/rss/press.html",
                "default_timezone": "Europe/Berlin",
                "fetch_interval_min": 30,
                "license_url": "https://www.ecb.europa.eu/legal/copyright/html/index.en.html",
                "license_note": "须区分正式决定 formal_decision 与官员讲话观点 speech_opinion；条款与再分发许可待 M0-02 核查。",
            },
        ],
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM sources WHERE code IN "
            "('gdelt_doc', 'hk_gnmis_rss', 'gov_uk_api', 'usgs_quake', "
            "'nasa_news_rss', 'ecb_press_rss')"
        )
    )
    op.execute(sa.text("DELETE FROM categories WHERE id BETWEEN 1 AND 14"))
    op.drop_index('ix_user_correction_notices_user', table_name='user_correction_notices')
    op.drop_index('ix_edition_items_event_id', table_name='edition_items')
    op.drop_index('idx_bookmarks_user_time', table_name='bookmarks')
    op.drop_index('idx_event_versions_window', table_name='event_versions')
    op.drop_index('idx_event_versions_fts', table_name='event_versions')
    op.drop_index('idx_article_summaries_cache_key', table_name='article_summaries')
    op.drop_index('ix_raw_items_fetched_at', table_name='raw_items')
    op.drop_index('ix_sessions_user_id', table_name='sessions')
    op.drop_index('ix_sessions_device_id', table_name='sessions')
    op.drop_index('ix_notification_deliveries_user_status', table_name='notification_deliveries')
    op.drop_index('idx_entity_aliases_trgm', table_name='entity_aliases')
    op.drop_index('idx_articles_recheck', table_name='articles')
    op.drop_index('ix_verification_tokens_lookup', table_name='verification_tokens')
    op.drop_index('ix_user_devices_user_id', table_name='user_devices')
    op.drop_index('ix_source_health_logs_created_at', table_name='source_health_logs')
    op.drop_index('ix_read_logs_user_read_at', table_name='read_logs')
    op.drop_index('ix_read_logs_read_at', table_name='read_logs')
    op.drop_index('idx_job_queue_user_pending', table_name='job_queue')
    op.drop_index('idx_job_queue_claim', table_name='job_queue')
    op.drop_index('idx_events_region_cat_time', table_name='events')
    op.drop_index('idx_events_external_key', table_name='events')
    op.drop_index('ix_ops_cost_ledger_billing_month', table_name='ops_cost_ledger')
    op.drop_index('ix_deletion_tombstones_target_user_id', table_name='deletion_tombstones')
    op.drop_index('ix_deletion_tombstones_email_hash', table_name='deletion_tombstones')
