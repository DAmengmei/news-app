"""数据库唯一约束集成测试：重复建版、重复收藏、重复投递与跨版去重。"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool


async def _insert_returning(session, sql: str, params: dict) -> int:
    result = await session.execute(text(sql), params)
    return int(result.scalar_one())


async def _insert_once(session_factory, sql: str, params: dict) -> int:
    async with session_factory() as session:
        async with session.begin():
            return await _insert_returning(session, sql, params)


async def _expect_unique_violation(
    session_factory,
    sql: str,
    params: dict,
    constraint_name: str,
) -> None:
    with pytest.raises(IntegrityError) as exc_info:
        async with session_factory() as session:
            async with session.begin():
                await session.execute(text(sql), params)
    assert constraint_name in str(exc_info.value.orig)


async def _create_minimal_graph(session_factory) -> dict[str, object]:
    suffix = uuid4().hex
    now = datetime.now(timezone.utc)
    user_id = await _insert_once(
        session_factory,
        "INSERT INTO users (email, email_verified_at, password_hash) "
        "VALUES (:email, now(), 'test-only-hash') RETURNING id",
        {"email": f"constraint-{suffix}@example.test"},
    )
    source_id = await _insert_once(
        session_factory,
        "SELECT id FROM sources ORDER BY id LIMIT 1",
        {},
    )
    event_id = await _insert_once(
        session_factory,
        "INSERT INTO events (region, location_label, primary_category_id, "
        "first_published_at, latest_news_at) "
        "VALUES ('asia', '测试地点', 1, now(), now()) RETURNING id",
        {},
    )
    article_id = await _insert_once(
        session_factory,
        "INSERT INTO articles (event_id, source_id, origin_group_key, canonical_url, "
        "url_hash, original_lang, published_at, fetched_at, display_status) "
        "VALUES (:event_id, :source_id, :group, :url, :hash, 'zh-CN', now(), now(), 'full') "
        "RETURNING id",
        {
            "event_id": event_id,
            "source_id": source_id,
            "group": f"group-{suffix}",
            "url": f"https://example.test/articles/{suffix}",
            "hash": suffix * 2,
        },
    )
    article_version_id = await _insert_once(
        session_factory,
        "INSERT INTO article_versions (article_id, version_no, title_original, license_snapshot) "
        "VALUES (:article_id, 1, '测试原文标题', '{}'::jsonb) RETURNING id",
        {"article_id": article_id},
    )
    summary_id = await _insert_once(
        session_factory,
        "INSERT INTO article_summaries (article_version_id, prompt_template_version, "
        "summary_cache_key, headline_zh, summary_zh, model_name, binding_verified_at) "
        "VALUES (:version_id, 'test_v1', :cache_key, '测试标题', '测试摘要', 'stub', now()) "
        "RETURNING id",
        {"version_id": article_version_id, "cache_key": suffix * 2},
    )
    event_version_id = await _insert_once(
        session_factory,
        "INSERT INTO event_versions (event_id, version_no, primary_article_version_id, "
        "primary_summary_id, headline_zh, summary_zh, news_at, summarized_at) "
        "VALUES (:event_id, 1, :version_id, :summary_id, '测试标题', '测试摘要', now(), now()) "
        "RETURNING id",
        {
            "event_id": event_id,
            "version_id": article_version_id,
            "summary_id": summary_id,
        },
    )
    return {
        "user_id": user_id,
        "event_id": event_id,
        "event_version_id": event_version_id,
        "now": now,
        "source_id": source_id,
    }


async def test_duplicate_edition_is_rejected_by_database(
    isolated_test_database_url: str,
) -> None:
    engine = create_async_engine(isolated_test_database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        graph = await _create_minimal_graph(session_factory)
        params = {
            "user_id": graph["user_id"],
            "slot": "morning",
        }
        edition_sql = (
            "INSERT INTO user_editions (user_id, local_date, slot, cutoff_utc, "
            "preference_version, edition_status) "
            "VALUES (:user_id, current_date, :slot, now(), 1, 'empty') RETURNING id"
        )
        edition_id = await _insert_once(session_factory, edition_sql, params)
        await _expect_unique_violation(
            session_factory,
            edition_sql,
            params,
            "uq_user_editions_user_date_slot",
        )

        # 重复通知投递（同一 edition 只能有一条投递记录）。
        delivery_sql = (
            "INSERT INTO notification_deliveries (edition_id, user_id, channel, status) "
            "VALUES (:edition_id, :user_id, 'none', 'pending') RETURNING id"
        )
        delivery_params = {"edition_id": edition_id, "user_id": graph["user_id"]}
        await _insert_once(session_factory, delivery_sql, delivery_params)
        await _expect_unique_violation(
            session_factory,
            delivery_sql,
            delivery_params,
            "uq_notification_deliveries_edition_id",
        )
    finally:
        await engine.dispose()


async def test_duplicate_bookmark_and_cross_edition_delivery_are_rejected(
    isolated_test_database_url: str,
) -> None:
    engine = create_async_engine(isolated_test_database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        graph = await _create_minimal_graph(session_factory)
        bookmark_sql = (
            "INSERT INTO bookmarks (user_id, event_id, saved_event_version_id) "
            "VALUES (:user_id, :event_id, :event_version_id) RETURNING id"
        )
        bookmark_params = {
            "user_id": graph["user_id"],
            "event_id": graph["event_id"],
            "event_version_id": graph["event_version_id"],
        }
        await _insert_once(session_factory, bookmark_sql, bookmark_params)
        await _expect_unique_violation(
            session_factory,
            bookmark_sql,
            bookmark_params,
            "uq_bookmarks_user_event",
        )

        edition_id = await _insert_once(
            session_factory,
            "INSERT INTO user_editions (user_id, local_date, slot, cutoff_utc, "
            "preference_version, edition_status) "
            "VALUES (:user_id, current_date, 'noon', now(), 1, 'ready') RETURNING id",
            {"user_id": graph["user_id"]},
        )
        delivery_sql = (
            "INSERT INTO user_event_deliveries (user_id, event_version_id, first_edition_id) "
            "VALUES (:user_id, :event_version_id, :edition_id)"
        )
        delivery_params = {
            "user_id": graph["user_id"],
            "event_version_id": graph["event_version_id"],
            "edition_id": edition_id,
        }
        async with session_factory() as session:
            async with session.begin():
                await session.execute(text(delivery_sql), delivery_params)
        with pytest.raises(IntegrityError) as exc_info:
            async with session_factory() as session:
                async with session.begin():
                    await session.execute(text(delivery_sql), delivery_params)
        assert "user_event_deliveries" in str(exc_info.value.orig)
    finally:
        await engine.dispose()
