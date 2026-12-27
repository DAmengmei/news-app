"""迁移集成测试：单头、全表、升级→降级→再升级与初始种子。"""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import models  # noqa: F401
from app.db.base import Base

BACKEND_DIR = Path(__file__).resolve().parents[2]

DESIGN_TABLES = {
    "categories",
    "sources",
    "raw_items",
    "entities",
    "entity_aliases",
    "events",
    "event_categories",
    "event_entities",
    "articles",
    "article_versions",
    "article_summaries",
    "event_versions",
    "users",
    "invites",
    "verification_tokens",
    "user_devices",
    "sessions",
    "user_preferences",
    "user_follows",
    "user_blocks",
    "user_editions",
    "edition_items",
    "user_event_deliveries",
    "user_correction_notices",
    "notification_deliveries",
    "bookmark_folders",
    "bookmarks",
    "read_progress",
    "user_event_reads",
    "read_logs",
    "job_queue",
    "ops_cost_ledger",
    "source_health_logs",
    "deletion_tombstones",
}

CORE_SOURCE_CODES = {
    "gdelt_doc",
    "hk_gnmis_rss",
    "gov_uk_api",
    "usgs_quake",
    "nasa_news_rss",
    "ecb_press_rss",
}


async def _fetch_all(database_url: str, sql: str) -> list:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text(sql))
            return list(result.all())
    finally:
        await engine.dispose()


async def _fetch_scalar(database_url: str, sql: str):
    rows = await _fetch_all(database_url, sql)
    return rows[0][0] if rows else None


def test_models_register_exact_design_tables_and_single_migration_head() -> None:
    assert set(Base.metadata.tables) == DESIGN_TABLES
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    script = ScriptDirectory.from_config(config)
    assert script.get_heads() == ["0006_source_quota_day"]


async def test_upgrade_downgrade_upgrade_in_disposable_test_database(
    isolated_test_database_url: str,
    run_test_alembic,
) -> None:
    # 1) 升到 head（幂等）并核对结构与种子。
    run_test_alembic("upgrade", "head")
    table_rows = await _fetch_all(
        isolated_test_database_url,
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'",
    )
    actual_tables = {row[0] for row in table_rows}
    assert DESIGN_TABLES.issubset(actual_tables)
    assert await _fetch_scalar(
        isolated_test_database_url, "SELECT version_num FROM alembic_version"
    ) == "0006_source_quota_day"
    extensions = {
        row[0]
        for row in await _fetch_all(
            isolated_test_database_url,
            "SELECT extname FROM pg_extension WHERE extname IN ('pg_trgm', 'unaccent', 'citext')",
        )
    }
    assert extensions == {"pg_trgm", "unaccent", "citext"}

    categories = await _fetch_all(
        isolated_test_database_url,
        "SELECT id, code, name_zh, is_legacy, sort_order FROM categories ORDER BY id",
    )
    assert [row.id for row in categories] == list(range(1, 15))
    assert [row.sort_order for row in categories] == list(range(1, 15))
    assert all(row.is_legacy for row in categories[:8])
    assert not any(row.is_legacy for row in categories[8:])
    assert len({row.code for row in categories}) == 14
    assert categories[0].name_zh == "科技"
    assert categories[8].name_zh == "国际关系与安全"
    assert categories[13].name_zh == "灾害与应急"

    source_rows = await _fetch_all(
        isolated_test_database_url,
        "SELECT code, status, allow_fetch, allow_summary, allow_distribution, display_mode, "
        "allow_images, allow_offline_cache, allow_public_url_share, allow_summary_share "
        "FROM sources",
    )
    assert len(source_rows) >= 6
    source_codes = {row.code for row in source_rows}
    assert CORE_SOURCE_CODES.issubset(source_codes)
    assert all(row.status == "disabled" for row in source_rows)
    assert all(row.allow_fetch is False for row in source_rows)
    assert all(row.allow_summary is False for row in source_rows)
    assert all(row.allow_distribution is False for row in source_rows)
    assert all(row.display_mode == "restricted" for row in source_rows)
    assert all(row.allow_images is False for row in source_rows)
    assert all(row.allow_offline_cache is False for row in source_rows)
    assert all(row.allow_public_url_share is False for row in source_rows)
    assert all(row.allow_summary_share is False for row in source_rows)
    assert (
        await _fetch_scalar(
            isolated_test_database_url,
            "SELECT count(*) FROM sources WHERE status = 'active'",
        )
        == 0
    )

    # 2) 完整降级到 base：这是可丢弃的测试库；先清空其他测试可能留下的业务数据，
    #    只保留结构与种子，再验证表、种子与扩展被迁移完整清除。
    truncate_sql = (
        "TRUNCATE TABLE "
        + ", ".join(f'"{name}"' for name in sorted(DESIGN_TABLES))
        + " RESTART IDENTITY CASCADE"
    )
    engine = create_async_engine(isolated_test_database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(truncate_sql))
    finally:
        await engine.dispose()
    run_test_alembic("downgrade", "base")
    remaining_tables = await _fetch_all(
        isolated_test_database_url,
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'",
    )
    remaining_names = {row[0] for row in remaining_tables}
    assert DESIGN_TABLES.isdisjoint(remaining_names)
    remaining_extensions = {
        row[0]
        for row in await _fetch_all(
            isolated_test_database_url,
            "SELECT extname FROM pg_extension WHERE extname IN ('pg_trgm', 'unaccent', 'citext')",
        )
    }
    assert remaining_extensions == set()

    # 3) 再升级回 head，结构与种子必须恢复一致。
    run_test_alembic("upgrade", "head")
    assert (
        await _fetch_scalar(
            isolated_test_database_url, "SELECT count(*) FROM categories"
        )
        == 14
    )
    assert (
        await _fetch_scalar(
            isolated_test_database_url,
            "SELECT count(*) FROM sources WHERE status = 'active'",
        )
        == 0
    )
    assert await _fetch_scalar(
        isolated_test_database_url, "SELECT version_num FROM alembic_version"
    ) == "0006_source_quota_day"
