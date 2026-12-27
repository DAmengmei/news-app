"""采集集成测试：仅用合成原料、注入 MockTransport 与假 DNS；绝不访问真实来源。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.models.content import Article, Event, RawItem, Source
from app.db.models.ops import JobQueue, OpsCostLedger, SourceHealthLog
from app.ingestion.adapters.gdelt import GdeltAdapter
from app.ingestion.robots_guard import RobotsGuard
from app.ingestion.safe_http import SafeHttpClient
from app.ingestion.service import IngestionService
from app.ingestion.source_policy import (
    QuotaExhaustedError,
    QuotaResult,
    consume_source_quota,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]
FIXTURES = BACKEND_DIR / "tests" / "fixtures" / "sources"
APPROVED_SOURCE_CODES = (
    "fed_press_rss",
    "ec_press_rss",
    "cna",
    "china_news_service",
)


async def _public_resolver(host: str) -> list[str]:
    return ["93.184.216.34"]


@pytest.fixture
async def session_factory(isolated_test_database_url: str):
    engine = create_async_engine(isolated_test_database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    # 测试只处理自建的 fixture_* 来源：把负责人批准的四个真实来源的到期时间推后，
    # 避免 run_due_sources 在测试中选中它们（真实联调由受控 CLI 单独执行）。
    async with factory() as session:
        async with session.begin():
            await session.execute(
                update(Source)
                .where(Source.code.in_(APPROVED_SOURCE_CODES))
                .values(
                    next_fetch_at=datetime.now(timezone.utc) + timedelta(days=1)
                )
            )
    try:
        yield factory
    finally:
        async with factory() as session:
            async with session.begin():
                ids = (
                    await session.execute(
                        select(Source.id).where(Source.code.like("fixture_%"))
                    )
                ).scalars().all()
                if ids:
                    event_ids = (
                        await session.execute(
                            select(Article.event_id)
                            .where(Article.source_id.in_(ids))
                            .distinct()
                        )
                    ).scalars().all()
                    await session.execute(delete(RawItem).where(RawItem.source_id.in_(ids)))
                    await session.execute(
                        delete(SourceHealthLog).where(SourceHealthLog.source_id.in_(ids))
                    )
                    await session.execute(delete(Article).where(Article.source_id.in_(ids)))
                    if event_ids:
                        await session.execute(delete(Event).where(Event.id.in_(event_ids)))
                    await session.execute(delete(Source).where(Source.id.in_(ids)))
                await session.execute(
                    delete(JobQueue).where(JobQueue.dedup_key.like("summary.progress:%"))
                )
                await session.execute(delete(OpsCostLedger))
        await engine.dispose()


async def _create_source(
    session_factory,
    *,
    code: str | None = None,
    source_type: str = "rss",
    base_domain: str = "fixtures.example.test",
    entry_url: str = "https://fixtures.example.test/feed.xml",
    allowed_paths: list[str] | None = None,
    **overrides: Any,
) -> int:
    values = dict(
        code=code or f"fixture_{uuid4().hex[:12]}",
        name="Synthetic Fixture Source",
        source_type=source_type,
        region_scope=["asia"],
        base_domain=base_domain,
        allowed_paths=allowed_paths or ["/feed.xml", "/articles/"],
        entry_url=entry_url,
        default_timezone="UTC",
        fetch_interval_min=30,
        allow_fetch=True,
        allow_summary=True,
        allow_distribution=True,
        display_mode="full",
        allow_images=True,
        allow_offline_cache=False,
        allow_public_url_share=False,
        allow_summary_share=False,
        status="active",
        next_fetch_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    values.update(overrides)
    async with session_factory() as session:
        async with session.begin():
            source = Source(**values)
            session.add(source)
            await session.flush()
            return int(source.id)


def _make_service(
    session_factory,
    routes: dict[str, tuple[int, str | bytes, str]],
    *,
    robots_body: str = "User-agent: *\nAllow: /\n",
    request_log: list[str] | None = None,
    adapters: dict | None = None,
):
    log = request_log if request_log is not None else []

    def handler(request: httpx.Request) -> httpx.Response:
        log.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(
                200,
                text=robots_body,
                headers={"content-type": "text/plain; charset=utf-8"},
            )
        route = routes.get(request.url.path)
        if route is None:
            return httpx.Response(404, text="synthetic route not found")
        status, body, content_type = route
        content = body if isinstance(body, bytes) else body.encode("utf-8")
        return httpx.Response(
            status,
            content=content,
            headers={"content-type": content_type},
        )

    inner = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        follow_redirects=False,
    )
    http = SafeHttpClient(client=inner, resolver=_public_resolver)
    guard = RobotsGuard(http)
    service = IngestionService(
        session_factory,
        http_client=http,
        robots_guard=guard,
        adapters=adapters,
    )
    return service, inner, log


def _fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


async def test_disabled_and_allow_fetch_false_sources_issue_no_requests(
    session_factory,
) -> None:
    async with session_factory() as session:
        seeded = (
            await session.execute(select(Source).where(Source.code == "gdelt_doc"))
        ).scalar_one()
    assert seeded.status == "disabled"
    assert seeded.allow_fetch is False

    service, inner, log = _make_service(
        session_factory,
        {"/api/v2/doc/doc": (200, _fixture_bytes("gdelt_api.json"), "application/json")},
    )
    try:
        blocked = await service.run_source_fetch(seeded.id)
        assert blocked.status == "skipped"
        assert log == []

        active_but_no_fetch_permission = await _create_source(
            session_factory,
            allow_fetch=False,
            status="active",
        )
        due_results = await service.run_due_sources()
        assert due_results == []
        skipped = await service.run_source_fetch(active_but_no_fetch_permission)
        assert skipped.status == "skipped"
        assert log == []
    finally:
        await inner.aclose()


async def test_utc_midnight_quota_reset_and_atomic_concrete_quota(session_factory) -> None:
    source_id = await _create_source(session_factory, daily_quota_limit=1)
    day1 = datetime(2026, 12, 27, 23, 59, tzinfo=timezone.utc)
    async with session_factory() as session:
        async with session.begin():
            first = await consume_source_quota(session, source_id, now=day1)
    assert first.used == 1
    assert first.limit == 1
    assert first.day.isoformat() == "2026-12-27"

    async with session_factory() as session:
        async with session.begin():
            with pytest.raises(QuotaExhaustedError):
                await consume_source_quota(session, source_id, now=day1)

    day2 = datetime(2026, 12, 28, 0, 1, tzinfo=timezone.utc)
    async with session_factory() as session:
        async with session.begin():
            second = await consume_source_quota(session, source_id, now=day2)
    assert second.used == 1
    assert second.day.isoformat() == "2026-12-28"

    day3 = datetime(2026, 12, 29, 0, 5, tzinfo=timezone.utc)
    barrier = asyncio.Barrier(2)

    async def consume_once():
        await barrier.wait()
        async with session_factory() as session:
            async with session.begin():
                return await consume_source_quota(session, source_id, now=day3)

    outcomes = await asyncio.gather(
        consume_once(),
        consume_once(),
        return_exceptions=True,
    )
    successes = [item for item in outcomes if isinstance(item, QuotaResult)]
    exhausted = [item for item in outcomes if isinstance(item, QuotaExhaustedError)]
    assert len(successes) == 1
    assert len(exhausted) == 1
    assert successes[0].used == 1


async def test_two_concurrent_fetches_with_last_quota_issue_one_request(
    session_factory,
) -> None:
    empty_feed = (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        "<title>Empty synthetic feed</title></channel></rss>"
    )
    source_id = await _create_source(
        session_factory,
        entry_url="https://fixtures.example.test/empty.xml",
        allowed_paths=["/empty.xml"],
        daily_quota_limit=1,
    )
    service, inner, log = _make_service(
        session_factory,
        {"/empty.xml": (200, empty_feed, "application/rss+xml")},
    )
    try:
        now = datetime.now(timezone.utc)
        results = await asyncio.gather(
            service.run_source_fetch(source_id, now=now),
            service.run_source_fetch(source_id, now=now),
        )
        assert sorted(result.status for result in results) == [
            "ok",
            "quota_exhausted",
        ]
        list_requests = [url for url in log if "/empty.xml" in url]
        assert len(list_requests) == 1
        async with session_factory() as session:
            source = await session.get(Source, source_id)
            assert source is not None
            assert source.status == "paused_quota"
            assert source.daily_quota_used == 1
        async with session_factory() as session:
            quota_logs = (
                await session.execute(
                    select(SourceHealthLog).where(
                        SourceHealthLog.source_id == source_id,
                        SourceHealthLog.event_type == "quota_hit",
                    )
                )
            ).scalars().all()
            assert len(quota_logs) == 1
            assert quota_logs[0].detail is not None
            assert "quota_exhausted" in quota_logs[0].detail
    finally:
        await inner.aclose()


async def test_synthetic_rss_pipeline_records_audit_health_and_body_ledger(
    session_factory,
) -> None:
    source_id = await _create_source(
        session_factory,
        allowed_paths=["/feed.xml", "/articles/"],
        allow_images=True,
    )
    service, inner, log = _make_service(
        session_factory,
        {
            "/feed.xml": (200, _fixture_bytes("synthetic_feed.xml"), "application/rss+xml"),
            "/articles/full.html": (200, _fixture_text("full.html"), "text/html; charset=utf-8"),
            "/articles/third_party.html": (
                200,
                _fixture_text("third_party.html"),
                "text/html; charset=utf-8",
            ),
        },
    )
    now = datetime.now(timezone.utc)
    try:
        result = await service.run_source_fetch(source_id, now=now)
    finally:
        await inner.aclose()

    assert result.status == "ok"
    assert result.discovered == 2
    assert result.processed == 1
    assert result.skipped == 1
    assert result.failed == 0
    first, second = result.items
    assert first.ingest_status == "processed"
    assert first.display_status == "full"
    assert first.blocks and first.blocks[0]["type"] == "heading"
    assert any(block["type"] == "image" for block in first.blocks)
    assert all("script text must not enter body" not in str(block) for block in first.blocks)
    assert second.ingest_status == "skipped_license"
    assert second.skip_reason == "third_party_exception"
    assert second.third_party_exception is True
    assert second.blocks == []
    assert second.display_status == "restricted"
    assert sum(1 for url in log if url.endswith("/articles/full.html")) == 1
    assert sum(1 for url in log if url.endswith("/robots.txt")) == 1

    async with session_factory() as session:
        raw_rows = (
            await session.execute(
                select(RawItem).where(RawItem.source_id == source_id).order_by(RawItem.id)
            )
        ).scalars().all()
        assert [row.ingest_status for row in raw_rows] == ["processed", "skipped_license"]
        assert all(len(row.url_hash) == 64 for row in raw_rows)
        assert raw_rows[1].skip_reason == "third_party_exception"
        assert raw_rows[0].source_item_id == "fixture-full-0001"
        health = (
            await session.execute(
                select(SourceHealthLog).where(SourceHealthLog.source_id == source_id)
            )
        ).scalars().all()
        event_types = [row.event_type for row in health]
        assert event_types.count("fetch_list_ok") == 1
        assert event_types.count("fetch_body_ok") == 2
        ledger = (await session.execute(select(OpsCostLedger))).scalars().all()
        assert len(ledger) == 2
        assert all(row.cost_category == "fetch_body_req" for row in ledger)
        assert all(row.estimated_cost_cny == 0 for row in ledger)
        source = await session.get(Source, source_id)
        assert source is not None
        assert source.consecutive_failures == 0
        assert source.last_success_at is not None
        assert source.next_fetch_at > now


async def test_rate_limited_source_paused_other_source_continues_and_cached_article_remains(
    session_factory,
) -> None:
    now = datetime.now(timezone.utc)
    source_a = await _create_source(
        session_factory,
        entry_url="https://fixtures.example.test/feed-a.xml",
        allowed_paths=["/feed-a.xml"],
    )
    source_b = await _create_source(
        session_factory,
        entry_url="https://fixtures.example.test/feed-b.xml",
        allowed_paths=["/feed-b.xml", "/articles/"],
    )
    feed_b = (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        "<title>Synthetic B</title>"
        "<item><title>合成条目 B</title>"
        "<link>https://fixtures.example.test/articles/full.html</link>"
        "<guid>fixture-b-0001</guid>"
        "<pubDate>Sun, 27 Dec 2026 10:15:00 GMT</pubDate></item>"
        "</channel></rss>"
    )
    service, inner, log = _make_service(
        session_factory,
        {
            "/feed-a.xml": (429, "rate limited", "text/plain"),
            "/feed-b.xml": (200, feed_b, "application/rss+xml"),
            "/articles/full.html": (200, _fixture_text("full.html"), "text/html; charset=utf-8"),
        },
    )
    cached_event_id: int | None = None
    cached_article_id: int | None = None
    try:
        async with session_factory() as session:
            async with session.begin():
                cached_event_id = int(
                    (
                        await session.execute(
                            text(
                                "INSERT INTO events (region, location_label, primary_category_id, "
                                "first_published_at, latest_news_at) "
                                "VALUES ('asia', '合成缓存地点', 1, now(), now()) RETURNING id"
                            )
                        )
                    ).scalar_one()
                )
                suffix = uuid4().hex
                cached_article_id = int(
                    (
                        await session.execute(
                            text(
                                "INSERT INTO articles (event_id, source_id, origin_group_key, "
                                "canonical_url, url_hash, original_lang, published_at, fetched_at, "
                                "display_status) VALUES (:event_id, :source_id, 'cached-group', "
                                ":url, :hash, 'zh-CN', now(), now(), 'full') RETURNING id"
                            ),
                            {
                                "event_id": cached_event_id,
                                "source_id": source_a,
                                "url": f"https://fixtures.example.test/cached/{suffix}",
                                "hash": suffix * 2,
                            },
                        )
                    ).scalar_one()
                )

        results = await service.run_due_sources(now=now)
        by_source = {result.source_id: result for result in results}
        assert by_source[source_a].status == "rate_limited"
        assert by_source[source_b].status == "ok"
        assert by_source[source_b].processed == 1

        async with session_factory() as session:
            row_a = await session.get(Source, source_a)
            row_b = await session.get(Source, source_b)
            assert row_a is not None and row_a.status == "paused_quota"
            assert row_b is not None and row_b.status == "active"
            cached = await session.get(Article, cached_article_id)
            assert cached is not None
            assert cached.display_status == "full"
            assert cached.source_id == source_a
            ledger = (await session.execute(select(OpsCostLedger))).scalars().all()
            assert len(ledger) == 1
            assert ledger[0].cost_category == "fetch_body_req"
            assert ledger[0].estimated_cost_cny == 0
            paid = (
                await session.execute(
                    select(OpsCostLedger).where(OpsCostLedger.estimated_cost_cny > 0)
                )
            ).scalars().all()
            assert paid == []
        assert any(url.endswith("/feed-a.xml") for url in log)
        assert any(url.endswith("/feed-b.xml") for url in log)
    finally:
        await inner.aclose()
        async with session_factory() as session:
            async with session.begin():
                if cached_article_id is not None:
                    await session.execute(
                        delete(Article).where(Article.id == cached_article_id)
                    )
                if cached_event_id is not None:
                    await session.execute(
                        text("DELETE FROM events WHERE id = :id"),
                        {"id": cached_event_id},
                    )


async def test_max_items_limits_processed_items_but_keeps_discovered_count(
    session_factory,
) -> None:
    source_id = await _create_source(
        session_factory,
        allowed_paths=["/feed.xml", "/articles/"],
    )
    service, inner, log = _make_service(
        session_factory,
        {
            "/feed.xml": (200, _fixture_bytes("synthetic_feed.xml"), "application/rss+xml"),
            "/articles/full.html": (200, _fixture_text("full.html"), "text/html; charset=utf-8"),
            "/articles/third_party.html": (
                200,
                _fixture_text("third_party.html"),
                "text/html; charset=utf-8",
            ),
        },
    )
    try:
        result = await service.run_source_fetch(source_id, max_items=1)
    finally:
        await inner.aclose()
    assert result.status == "ok"
    assert result.discovered == 2
    assert len(result.items) == 1
    assert result.processed == 1
    assert result.skipped == 0
    assert result.failed == 0
    assert not any(url.endswith("/articles/third_party.html") for url in log)
    async with session_factory() as session:
        raw = (
            await session.execute(
                select(RawItem).where(RawItem.source_id == source_id)
            )
        ).scalars().all()
        assert len(raw) == 1
        ledger = (await session.execute(select(OpsCostLedger))).scalars().all()
        assert len(ledger) == 1


async def test_empty_extraction_is_failed_unavailable_and_not_stored_as_body(
    session_factory,
) -> None:
    source_id = await _create_source(session_factory)
    feed = (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        "<title>Empty body</title>"
        "<item><title>合成空正文</title>"
        "<link>https://fixtures.example.test/articles/empty.html</link>"
        "<guid>fixture-empty-0001</guid>"
        "<pubDate>Sun, 27 Dec 2026 10:15:00 GMT</pubDate></item>"
        "</channel></rss>"
    )
    service, inner, log = _make_service(
        session_factory,
        {
            "/feed.xml": (200, feed, "application/rss+xml"),
            "/articles/empty.html": (
                200,
                "<html><body><script>var x = 'no body';</script><div></div></body></html>",
                "text/html; charset=utf-8",
            ),
        },
    )
    try:
        result = await service.run_source_fetch(source_id)
    finally:
        await inner.aclose()
    assert result.status == "ok"
    assert result.discovered == 1
    assert result.processed == 0
    assert result.failed == 1
    item = result.items[0]
    assert item.ingest_status == "failed"
    assert item.skip_reason == "empty_content"
    assert item.display_status == "unavailable"
    assert item.blocks == []
    async with session_factory() as session:
        raw = (
            await session.execute(
                select(RawItem).where(RawItem.source_id == source_id)
            )
        ).scalars().all()
        assert len(raw) == 1 and raw[0].ingest_status == "failed"
        events = (
            await session.execute(
                select(SourceHealthLog.event_type).where(
                    SourceHealthLog.source_id == source_id
                )
            )
        ).scalars().all()
        assert sorted(events) == ["article_load_fail", "fetch_list_ok"]
        ledger = (await session.execute(select(OpsCostLedger))).scalars().all()
        assert len(ledger) == 1 and ledger[0].cost_category == "fetch_body_req"


async def test_day_only_timestamp_without_page_refinement_is_skipped(
    session_factory,
) -> None:
    source_id = await _create_source(session_factory)
    feed = (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        "<title>Day-only timestamp</title>"
        "<item><title>合成仅日期条目</title>"
        "<link>https://fixtures.example.test/articles/full.html</link>"
        "<guid>fixture-day-0001</guid>"
        "<pubDate>27 Dec 2026</pubDate></item>"
        "</channel></rss>"
    )
    service, inner, log = _make_service(
        session_factory,
        {
            "/feed.xml": (200, feed, "application/rss+xml"),
            "/articles/full.html": (200, _fixture_text("full.html"), "text/html; charset=utf-8"),
        },
    )
    try:
        result = await service.run_source_fetch(source_id)
    finally:
        await inner.aclose()
    assert result.status == "ok"
    assert result.discovered == 1
    assert result.processed == 0
    assert result.skipped == 1
    assert result.failed == 0
    item = result.items[0]
    assert item.ingest_status == "skipped_timestamp"
    assert item.skip_reason is not None and "day_precision" in item.skip_reason
    assert item.blocks == []
    assert item.display_status == "unavailable"
    assert item.article_id is None
    assert item.event_id is None
    async with session_factory() as session:
        raw = (
            await session.execute(
                select(RawItem).where(RawItem.source_id == source_id)
            )
        ).scalars().all()
        assert len(raw) == 1
        assert raw[0].ingest_status == "skipped_timestamp"
        assert raw[0].article_id is None
        articles = (
            await session.execute(select(Article).where(Article.source_id == source_id))
        ).scalars().all()
        assert articles == []
        ledger = (await session.execute(select(OpsCostLedger))).scalars().all()
        assert len(ledger) == 1


async def test_only_nationality_region_match_is_skipped_without_creating_articles(
    session_factory,
) -> None:
    source_id = await _create_source(session_factory)
    feed = (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        "<title>Nationality only</title>"
        "<item><title>美国公民被捕</title>"
        "<link>https://fixtures.example.test/articles/no-region.html</link>"
        "<guid>fixture-region-0001</guid>"
        "<pubDate>Sun, 27 Dec 2026 10:15:00 GMT</pubDate></item>"
        "</channel></rss>"
    )
    html = (
        "<html><body><article><h1>美国公民被捕</h1>"
        "<p>一名美国公民因涉嫌合成盗窃案被捕，合成警方表示案件仍在调查中，案件细节仅用于测试。</p>"
        "<p>第二段合成正文。</p></article></body></html>"
    )
    service, inner, log = _make_service(
        session_factory,
        {
            "/feed.xml": (200, feed, "application/rss+xml"),
            "/articles/no-region.html": (200, html, "text/html; charset=utf-8"),
        },
    )
    try:
        result = await service.run_source_fetch(source_id)
    finally:
        await inner.aclose()
    assert result.status == "ok"
    assert result.discovered == 1
    assert result.processed == 0
    assert result.skipped == 1
    assert result.failed == 0
    item = result.items[0]
    assert item.ingest_status == "skipped_region"
    assert item.skip_reason == "region:nationality_only"
    assert item.blocks == []
    assert item.article_id is None
    assert item.event_id is None
    async with session_factory() as session:
        raw = (
            await session.execute(
                select(RawItem).where(RawItem.source_id == source_id)
            )
        ).scalars().all()
        assert len(raw) == 1
        assert raw[0].ingest_status == "skipped_region"
        assert raw[0].article_id is None
        articles = (
            await session.execute(select(Article).where(Article.source_id == source_id))
        ).scalars().all()
        assert articles == []


async def test_robots_disallow_pauses_policy_and_never_requests_target(
    session_factory,
) -> None:
    source_id = await _create_source(
        session_factory,
        entry_url="https://fixtures.example.test/blocked/feed.xml",
        allowed_paths=["/blocked/"],
    )
    empty_feed = '<?xml version="1.0"?><rss version="2.0"><channel/></rss>'
    service, inner, log = _make_service(
        session_factory,
        {"/blocked/feed.xml": (200, empty_feed, "application/rss+xml")},
        robots_body="User-agent: *\nDisallow: /blocked/\n",
    )
    try:
        result = await service.run_source_fetch(source_id)
    finally:
        await inner.aclose()
    assert result.status == "policy_paused"
    assert not any("/blocked/feed.xml" in url for url in log)
    assert any(url.endswith("/robots.txt") for url in log)
    async with session_factory() as session:
        source = await session.get(Source, source_id)
        assert source is not None and source.status == "paused_policy"
        logs = (
            await session.execute(
                select(SourceHealthLog).where(SourceHealthLog.source_id == source_id)
            )
        ).scalars().all()
        assert [row.event_type for row in logs] == ["policy_changed"]


async def test_gdelt_clue_only_pipeline_does_not_request_original_publisher(
    session_factory,
) -> None:
    code = f"fixture_gdelt_{uuid4().hex[:8]}"
    source_id = await _create_source(
        session_factory,
        code=code,
        source_type="api",
        entry_url="https://fixtures.example.test/gdelt",
        allowed_paths=["/gdelt"],
    )
    service, inner, log = _make_service(
        session_factory,
        {"/gdelt": (200, _fixture_bytes("gdelt_api.json"), "application/json")},
        adapters={code: GdeltAdapter()},
    )
    try:
        result = await service.run_source_fetch(source_id)
    finally:
        await inner.aclose()
    assert result.status == "ok"
    assert result.discovered == 1
    assert result.skipped == 1
    assert result.processed == 0
    item = result.items[0]
    assert item.ingest_status == "skipped_license"
    assert item.skip_reason is not None and "clue_only" in item.skip_reason
    assert item.blocks == []
    assert item.display_status == "restricted"
    assert not any("publisher.example.test" in url for url in log)
    async with session_factory() as session:
        raw = (
            await session.execute(
                select(RawItem).where(RawItem.source_id == source_id)
            )
        ).scalars().all()
        assert len(raw) == 1
        assert raw[0].ingest_status == "skipped_license"
        assert raw[0].raw_title == "Synthetic quake update from a clue"
        ledger = (await session.execute(select(OpsCostLedger))).scalars().all()
        assert ledger == []
