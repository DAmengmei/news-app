"""insert the four owner-approved sources for the controlled real pilot

Revision ID: 0007_approved_pilot_sources
Revises: 0006_source_quota_day
Create Date: 2026-12-27
"""

from datetime import datetime, timezone
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0007_approved_pilot_sources"
down_revision: Union[str, None] = "0006_source_quota_day"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APPROVED_CODES = (
    "fed_press_rss",
    "ec_press_rss",
    "cna",
    "china_news_service",
)
CHECKED_AT = datetime(2026, 12, 27, tzinfo=timezone.utc)


def upgrade() -> None:
    sources = sa.table(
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
        sa.column("last_policy_checked_at", sa.DateTime(timezone=True)),
        sa.column("allow_fetch", sa.Boolean()),
        sa.column("allow_summary", sa.Boolean()),
        sa.column("allow_distribution", sa.Boolean()),
        sa.column("display_mode", sa.String()),
        sa.column("allow_images", sa.Boolean()),
        sa.column("allow_offline_cache", sa.Boolean()),
        sa.column("allow_public_url_share", sa.Boolean()),
        sa.column("allow_summary_share", sa.Boolean()),
        sa.column("status", sa.String()),
    )
    common = dict(
        source_type="rss",
        fetch_interval_min=30,
        last_policy_checked_at=CHECKED_AT,
        allow_fetch=True,
        allow_summary=True,
        allow_distribution=True,
        display_mode="full",
        allow_images=False,
        allow_offline_cache=False,
        allow_public_url_share=False,
        allow_summary_share=False,
        status="active",
    )
    op.bulk_insert(
        sources,
        [
            {
                **common,
                "code": "fed_press_rss",
                "name": "美联储新闻稿 RSS",
                "region_scope": ["north_america"],
                "base_domain": "www.federalreserve.gov",
                "allowed_paths": ["/feeds/", "/newsevents/"],
                "entry_url": "https://www.federalreserve.gov/feeds/press_all.xml",
                "default_timezone": "America/New_York",
                "license_url": "https://www.federalreserve.gov/disclaimer.htm",
                "license_note": "负责人 2026-12-27 批准真实联调：采集/全文展示/摘要/成员分发；网站信息一般属公有领域，第三方素材例外；图片/离线缓存/外发仍未授权。",
            },
            {
                **common,
                "code": "ec_press_rss",
                "name": "欧盟委员会 Press Corner RSS",
                "region_scope": ["europe"],
                "base_domain": "ec.europa.eu",
                "allowed_paths": [
                    "/commission/presscorner/api/rss",
                    "/commission/presscorner/detail/",
                ],
                "entry_url": "https://ec.europa.eu/commission/presscorner/api/rss?language=en",
                "default_timezone": "Europe/Brussels",
                "license_url": "https://commission.europa.eu/legal-notice_en",
                "license_note": "负责人 2026-12-27 批准真实联调（采集/全文展示/摘要/成员分发）；再利用/署名/第三方例外条款仍待人工复核；真实探测发现详情页为 JS 渲染，M1-03 静态抽取无正文，按空正文安全失败。",
            },
            {
                **common,
                "code": "cna",
                "name": "CNA（亚洲新闻台）",
                "region_scope": ["asia"],
                "base_domain": "www.channelnewsasia.com",
                "allowed_paths": [
                    "/api/v1/rss-outbound-feed",
                    "/asia/",
                    "/business/",
                    "/east-asia/",
                    "/lifestyle/",
                    "/luxury/",
                    "/singapore/",
                    "/sport/",
                    "/world/",
                ],
                "entry_url": "https://www.channelnewsasia.com/api/v1/rss-outbound-feed?_format=xml",
                "default_timezone": "Asia/Singapore",
                "license_url": "https://www.channelnewsasia.com/rss/rssterms",
                "license_note": "负责人 2026-12-27 确认已取得明确许可，批准采集/全文展示/摘要/成员分发；robots.txt 要求 Crawl-delay 10 秒；原始核查中的个人非商业/不得再分发条款以负责人确认的明确许可为准。",
            },
            {
                **common,
                "code": "china_news_service",
                "name": "中国新闻网",
                "region_scope": ["asia"],
                "base_domain": "www.chinanews.com.cn",
                "allowed_paths": [
                    "/rss/scroll-news.xml",
                    "/cj/",
                    "/cul/",
                    "/dwq/",
                    "/dxw/",
                    "/gj/",
                    "/gn/",
                    "/sh/",
                    "/tp/",
                    "/ty/",
                ],
                "entry_url": "https://www.chinanews.com.cn/rss/scroll-news.xml",
                "default_timezone": "Asia/Shanghai",
                "license_url": "https://www.chinanews.com.cn/news/mianze.html",
                "license_note": "负责人 2026-12-27 确认已取得明确/书面许可，批准采集/全文展示/摘要/成员分发；版权声明与授权记录由负责人保存；图片/离线缓存/外发仍未授权。",
            },
        ],
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM sources WHERE code IN "
            "('fed_press_rss', 'ec_press_rss', 'cna', 'china_news_service')"
        )
    )
