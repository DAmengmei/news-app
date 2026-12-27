"""M1-06 同址复查集成测试：304、正文更正、模型中断、404/410 与撤回声明、收藏延长。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.db.models.content import (
    Article,
    ArticleSummary,
    ArticleVersion,
    Event,
    EventVersion,
    RawItem,
    Source,
)
from app.db.models.edition import UserCorrectionNotice, UserEventDelivery, UserEdition
from app.db.models.ops import JobQueue, OpsCostLedger, SourceHealthLog
from app.db.models.user import Bookmark, User
from app.ingestion.dedup_cluster import DedupClusterService, ExtractedArticle
from app.ingestion.llm_client import StubSummaryClient
from app.ingestion.retraction_sync import RetractionSyncService
from app.ingestion.robots_guard import RobotsGuard
from app.ingestion.safe_http import SafeHttpClient
from app.ingestion.service import IngestionService
from app.ingestion.summary_service import SummaryService

UTC = timezone.utc
BASE = datetime(2026, 12, 27, 2, 0, 0, tzinfo=UTC)
NOW = BASE + timedelta(hours=4)


async def _public_resolver(host: str) -> list[str]:
    return ["93.184.216.34"]


@pytest.fixture
async def recheck_env(isolated_test_database_url: str):
    engine = create_async_engine(isolated_test_database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        ledger_baseline = int(
            await session.scalar(
                select(func.coalesce(func.max(OpsCostLedger.id), 0))
            )
            or 0
        )
    try:
        yield factory
    finally:
        async with factory() as session:
            async with session.begin():
                source_ids = (
                    await session.execute(
                        select(Source.id).where(Source.code.like("m106_%"))
                    )
                ).scalars().all()
                user_ids = (
                    await session.execute(
                        select(User.id).where(User.email.like("m106_%@%"))
                    )
                ).scalars().all()
                if source_ids:
                    event_ids = (
                        await session.execute(
                            select(Article.event_id)
                            .where(Article.source_id.in_(source_ids))
                            .distinct()
                        )
                    ).scalars().all()
                    if event_ids:
                        await session.execute(
                            delete(UserCorrectionNotice).where(
                                UserCorrectionNotice.event_id.in_(event_ids)
                            )
                        )
                        await session.execute(
                            delete(Bookmark).where(Bookmark.event_id.in_(event_ids))
                        )
                        await session.execute(
                            delete(UserEventDelivery).where(
                                UserEventDelivery.event_version_id.in_(
                                    select(EventVersion.id).where(
                                        EventVersion.event_id.in_(event_ids)
                                    )
                                )
                            )
                        )
                        await session.execute(
                            delete(EventVersion).where(
                                EventVersion.event_id.in_(event_ids)
                            )
                        )
                        await session.execute(
                            delete(ArticleSummary).where(
                                ArticleSummary.article_version_id.in_(
                                    select(ArticleVersion.id)
                                    .join(Article, ArticleVersion.article_id == Article.id)
                                    .where(Article.event_id.in_(event_ids))
                                )
                            )
                        )
                        await session.execute(
                            delete(RawItem).where(
                                RawItem.article_id.in_(
                                    select(Article.id).where(
                                        Article.event_id.in_(event_ids)
                                    )
                                )
                            )
                        )
                        await session.execute(
                            delete(Article).where(Article.event_id.in_(event_ids))
                        )
                        await session.execute(
                            delete(Event).where(Event.id.in_(event_ids))
                        )
                    await session.execute(
                        delete(SourceHealthLog).where(
                            SourceHealthLog.source_id.in_(source_ids)
                        )
                    )
                    await session.execute(delete(Source).where(Source.id.in_(source_ids)))
                if user_ids:
                    await session.execute(
                        delete(UserCorrectionNotice).where(
                            UserCorrectionNotice.user_id.in_(user_ids)
                        )
                    )
                    await session.execute(
                        delete(Bookmark).where(Bookmark.user_id.in_(user_ids))
                    )
                    await session.execute(
                        delete(UserEventDelivery).where(
                            UserEventDelivery.user_id.in_(user_ids)
                        )
                    )
                    await session.execute(
                        delete(UserEdition).where(UserEdition.user_id.in_(user_ids))
                    )
                    await session.execute(delete(User).where(User.id.in_(user_ids)))
                await session.execute(
                    delete(JobQueue).where(JobQueue.dedup_key.like("summary.progress:%"))
                )
                await session.execute(
                    delete(OpsCostLedger).where(OpsCostLedger.id > ledger_baseline)
                )
        await engine.dispose()


def _settings():
    return get_settings().model_copy(
        update={
            "llm_mode": "stub",
            "llm_input_price_cny_per_mtok": Decimal("10"),
            "llm_output_price_cny_per_mtok": Decimal("40"),
            "llm_max_output_tokens": 220,
            "fixed_monthly_cny": Decimal("80"),
            "budget_warn_cny": Decimal("120"),
            "budget_cap_cny": Decimal("150"),
        }
    )


async def _create_source(factory, name: str = "Synthetic Recheck Wire") -> Source:
    code = f"m106_{uuid4().hex[:12]}"
    async with factory() as session:
        async with session.begin():
            source = Source(
                code=code,
                name=name,
                source_type="rss",
                region_scope=["asia"],
                base_domain="fixtures.example.test",
                allowed_paths=["/articles/"],
                entry_url="https://fixtures.example.test/feed.xml",
                default_timezone="UTC",
                fetch_interval_min=30,
                allow_fetch=True,
                allow_summary=True,
                allow_distribution=True,
                display_mode="full",
                allow_images=False,
                allow_offline_cache=False,
                allow_public_url_share=False,
                allow_summary_share=False,
                status="active",
                next_fetch_at=NOW - timedelta(minutes=5),
            )
            session.add(source)
            await session.flush()
            await session.refresh(source)
            return source


def _blocks(title: str, paragraphs: list[str]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = [
        {"index": 0, "type": "heading", "level": 1, "text": title}
    ]
    for index, paragraph in enumerate(paragraphs, start=1):
        blocks.append({"index": index, "type": "paragraph", "text": paragraph})
    return blocks


def _extracted(
    source: Source,
    *,
    url: str,
    title: str,
    paragraphs: list[str],
    published_at: datetime = BASE,
) -> ExtractedArticle:
    return ExtractedArticle(
        source_id=int(source.id),
        source_name=source.name,
        source_code=source.code,
        canonical_url=url,
        title=title,
        blocks=_blocks(title, paragraphs),
        original_lang="zh-CN",
        published_at=published_at,
        fetched_at=published_at + timedelta(minutes=10),
        source_item_id=url.rsplit("/", 1)[-1],
        license_snapshot={
            "allow_fetch": True,
            "allow_summary": True,
            "allow_distribution": True,
            "display_mode": "full",
            "third_party_exception": False,
        },
    )


async def _publish_initial(
    factory,
    source: Source,
    *,
    url: str,
    title: str,
    paragraphs: list[str],
    published_at: datetime = BASE,
):
    dedup = DedupClusterService(factory)
    extracted = _extracted(
        source, url=url, title=title, paragraphs=paragraphs, published_at=published_at
    )
    outcome = await dedup.ingest_article(extracted)
    assert outcome.pending_progress is not None
    summary_service = SummaryService(
        factory, settings=_settings(), llm_client=StubSummaryClient()
    )
    published = await summary_service.process_pending_progress(
        outcome.pending_progress, now=published_at + timedelta(hours=2)
    )
    assert published.status == "published"
    return outcome, published


def _http_service(
    factory,
    route_holder: dict[str, Any],
    *,
    retraction_sync: RetractionSyncService | None = None,
):
    log: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        log.append(
            (
                str(request.url),
                {key.lower(): value for key, value in request.headers.items()},
            )
        )
        if request.url.path == "/robots.txt":
            return httpx.Response(
                200,
                text="User-agent: *\nAllow: /\n",
                headers={"content-type": "text/plain; charset=utf-8"},
            )
        return httpx.Response(
            route_holder["status"],
            text=route_holder.get("body", ""),
            headers=route_holder.get("headers", {}),
        )

    inner = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=False
    )
    http = SafeHttpClient(client=inner, resolver=_public_resolver)
    guard = RobotsGuard(http)
    service = IngestionService(
        factory,
        http_client=http,
        robots_guard=guard,
        retraction_sync=retraction_sync,
        enqueue_summary_jobs=False,
    )
    return service, inner, log


async def _create_user(factory, *, tag: str) -> int:
    async with factory() as session:
        async with session.begin():
            user = User(
                email=f"m106_{tag}_{uuid4().hex[:8]}@example.test",
                email_verified_at=NOW,
                password_hash="synthetic-hash",
            )
            session.add(user)
            await session.flush()
            return int(user.id)


async def test_recheck_304_does_not_create_version_and_keeps_validators(
    recheck_env,
) -> None:
    factory = recheck_env
    source = await _create_source(factory)
    url = "https://fixtures.example.test/articles/recheck-304"
    article_outcome, published = await _publish_initial(
        factory,
        source,
        url=url,
        title="东京议会拟议交通法案",
        paragraphs=["合成正文第一段，说明东京议会拟议交通法案。", "合成正文第二段。"],
    )
    async with factory() as session:
        async with session.begin():
            article = await session.get(Article, int(article_outcome.article_id))
            assert article is not None
            article.http_etag = '"v1"'
            article.http_last_modified = "Sat, 27 Dec 2026 02:00:00 GMT"
    route = {"status": 304, "body": "", "headers": {"etag": '"v1"'}}
    service, inner, log = _http_service(factory, route)
    try:
        outcome = await service.recheck_article(int(article_outcome.article_id), now=NOW)
    finally:
        await inner.aclose()
    assert outcome.status == "not_modified"
    assert outcome.http_status == 304
    assert outcome.old_version_no == outcome.new_version_no == 1
    async with factory() as session:
        article = await session.get(Article, int(article_outcome.article_id))
        assert article is not None
        assert article.current_version_no == 1
        assert article.last_rechecked_at == NOW
        assert article.http_etag == '"v1"'
        versions = (
            await session.execute(
                select(ArticleVersion).where(
                    ArticleVersion.article_id == article.id
                )
            )
        ).scalars().all()
        assert len(versions) == 1
        event_versions = (
            await session.execute(
                select(EventVersion).where(EventVersion.event_id == article_outcome.event_id)
            )
        ).scalars().all()
        assert len(event_versions) == 1
    article_requests = [headers for target, headers in log if target.endswith("/articles/recheck-304")]
    assert len(article_requests) == 1
    assert article_requests[0].get("if-none-match") == '"v1"'
    assert article_requests[0].get("if-modified-since") == "Sat, 27 Dec 2026 02:00:00 GMT"
    assert any(target.endswith("/robots.txt") for target, _headers in log)


async def test_recheck_changed_body_creates_correction_version_and_new_event_version(
    recheck_env,
) -> None:
    factory = recheck_env
    source = await _create_source(factory)
    url = "https://fixtures.example.test/articles/recheck-update"
    article_outcome, published = await _publish_initial(
        factory,
        source,
        url=url,
        title="东京议会拟议交通法案",
        paragraphs=["合成正文第一段，说明东京议会拟议交通法案。", "合成正文第二段。"],
    )
    html = (
        "<html><head>"
        '<meta property="og:title" content="东京议会拟议交通法案（更正）">'
        '<meta property="article:modified_time" content="2026-12-27T06:00:00Z">'
        "</head><body><article>"
        "<h1>东京议会拟议交通法案（更正）</h1>"
        "<p>东京议会拟议一项交通法案，更正后的正文包含4项合成调整与25%的票务变化。</p>"
        "<p>更正后的第二段合成说明。</p>"
        "</article></body></html>"
    )
    route = {
        "status": 200,
        "body": html,
        "headers": {
            "content-type": "text/html; charset=utf-8",
            "etag": '"v2"',
            "last-modified": "Sun, 28 Dec 2026 06:00:00 GMT",
        },
    }
    retraction = RetractionSyncService(
        factory,
        settings=_settings(),
        summary_service=SummaryService(
            factory, settings=_settings(), llm_client=StubSummaryClient()
        ),
    )
    service, inner, _log = _http_service(factory, route, retraction_sync=retraction)
    try:
        outcome = await service.recheck_article(int(article_outcome.article_id), now=NOW)
    finally:
        await inner.aclose()
    assert outcome.status == "corrected"
    assert outcome.old_version_no == 1 and outcome.new_version_no == 2
    assert outcome.event_version_id is not None
    async with factory() as session:
        article = await session.get(Article, int(article_outcome.article_id))
        assert article is not None
        assert article.current_version_no == 2
        assert article.published_at == BASE
        assert article.last_rechecked_at == NOW
        assert article.http_etag == '"v2"'
        versions = (
            await session.execute(
                select(ArticleVersion)
                .where(ArticleVersion.article_id == article.id)
                .order_by(ArticleVersion.version_no)
            )
        ).scalars().all()
        assert [version.version_no for version in versions] == [1, 2]
        new_version = versions[1]
        assert new_version.is_correction is True
        assert new_version.corrected_at == NOW
        assert new_version.correction_note
        assert "更正" in (new_version.correction_note or "")
        assert new_version.source_modified_at == datetime(2026, 12, 27, 6, 0, tzinfo=UTC)
        assert body_text_hash_ok(new_version)
        event_versions = (
            await session.execute(
                select(EventVersion)
                .where(EventVersion.event_id == article_outcome.event_id)
                .order_by(EventVersion.version_no)
            )
        ).scalars().all()
        assert len(event_versions) == 2
        old_version, new_event_version = event_versions
        assert old_version.is_eligible_for_push is False
        assert old_version.search_vector is None
        assert new_event_version.is_eligible_for_push is True
        assert new_event_version.primary_article_version_id == new_version.id
        assert new_event_version.news_at == BASE
        assert new_event_version.summarized_at == NOW
        assert new_event_version.search_vector is not None
        event = await session.get(Event, int(article_outcome.event_id))
        assert event is not None
        assert event.status == "corrected"
        assert event.current_version_no == 2
        assert event.latest_news_at == BASE
        new_summary = await session.get(
            ArticleSummary, int(new_event_version.primary_summary_id)
        )
        assert new_summary is not None
        assert new_summary.article_version_id == new_version.id
        assert "更正后的正文" in new_summary.summary_zh


def body_text_hash_ok(version: ArticleVersion) -> bool:
    from app.ingestion.dedup_cluster import body_text_hash

    return bool(version.body_text_hash) and body_text_hash(
        version.body_blocks_json or []
    ) == version.body_text_hash


async def test_correction_model_outage_keeps_old_version_disabled_and_retry_succeeds(
    recheck_env,
) -> None:
    factory = recheck_env
    source = await _create_source(factory)
    url = "https://fixtures.example.test/articles/recheck-outage"
    article_outcome, published = await _publish_initial(
        factory,
        source,
        url=url,
        title="东京议会拟议交通法案",
        paragraphs=["合成正文第一段，说明东京议会拟议交通法案。", "合成正文第二段。"],
    )
    failing_summary = SummaryService(
        factory, settings=_settings(), llm_client=StubSummaryClient(fail_times=1)
    )
    retraction = RetractionSyncService(
        factory, settings=_settings(), summary_service=failing_summary
    )
    route = {
        "status": 200,
        "body": (
            "<html><head>"
            '<meta property="og:title" content="东京议会拟议交通法案（更新）">'
            "</head><body><article>"
            "<h1>东京议会拟议交通法案（更新）</h1>"
            "<p>东京议会拟议一项交通法案，模型中断测试中的更新正文包含6项合成调整。</p>"
            "<p>更新后的第二段合成说明。</p>"
            "</article></body></html>"
        ),
        "headers": {"content-type": "text/html; charset=utf-8"},
    }
    service, inner, _log = _http_service(factory, route, retraction_sync=retraction)
    try:
        outcome = await service.recheck_article(int(article_outcome.article_id), now=NOW)
    finally:
        await inner.aclose()
    assert outcome.status == "correction_summary_failed"
    assert outcome.new_version_no == 2
    async with factory() as session:
        old_event_version = await session.get(EventVersion, int(published.event_version_id))
        assert old_event_version is not None
        assert old_event_version.is_eligible_for_push is False
        assert old_event_version.search_vector is None
        versions = (
            await session.execute(
                select(ArticleVersion)
                .where(ArticleVersion.article_id == int(article_outcome.article_id))
                .order_by(ArticleVersion.version_no)
            )
        ).scalars().all()
        assert [version.version_no for version in versions] == [1, 2]
        new_version = versions[1]
        assert (
            await session.scalar(
                select(func.count())
                .select_from(ArticleSummary)
                .where(ArticleSummary.article_version_id == new_version.id)
            )
            == 0
        )
        assert (
            await session.scalar(
                select(func.count())
                .select_from(EventVersion)
                .where(EventVersion.event_id == article_outcome.event_id)
            )
            == 1
        )

    retry = await retraction.handle_correction(
        int(article_outcome.article_id),
        int(new_version.id),
        is_major=False,
        now=NOW + timedelta(hours=1),
    )
    assert retry.status == "corrected"
    assert retry.event_version_id is not None
    async with factory() as session:
        event_versions = (
            await session.execute(
                select(EventVersion)
                .where(EventVersion.event_id == article_outcome.event_id)
                .order_by(EventVersion.version_no)
            )
        ).scalars().all()
        assert len(event_versions) == 2
        assert event_versions[0].is_eligible_for_push is False
        assert event_versions[1].is_eligible_for_push is True
        assert event_versions[1].primary_article_version_id == new_version.id
        event = await session.get(Event, int(article_outcome.event_id))
        assert event is not None and event.status == "corrected"
        assert event.current_version_no == 2


async def test_recheck_410_and_explicit_retraction_notice_clear_body_and_versions(
    recheck_env,
) -> None:
    factory = recheck_env
    source = await _create_source(factory)
    first_url = "https://fixtures.example.test/articles/recheck-410"
    first_outcome, first_published = await _publish_initial(
        factory,
        source,
        url=first_url,
        title="东京议会拟议交通法案",
        paragraphs=["合成正文第一段，用于410撤回测试。", "合成正文第二段。"],
    )
    route = {"status": 410, "body": "", "headers": {}}
    service, inner, _log = _http_service(factory, route)
    try:
        outcome = await service.recheck_article(int(first_outcome.article_id), now=NOW)
    finally:
        await inner.aclose()
    assert outcome.status == "retracted"
    async with factory() as session:
        article = await session.get(Article, int(first_outcome.article_id))
        assert article is not None and article.display_status == "retracted"
        versions = (
            await session.execute(
                select(ArticleVersion).where(ArticleVersion.article_id == article.id)
            )
        ).scalars().all()
        assert versions and all(version.body_blocks_json is None for version in versions)
        event = await session.get(Event, int(first_outcome.event_id))
        assert event is not None
        assert event.status == "retracted"
        assert event.retraction_notice == "http_410"
        event_versions = (
            await session.execute(
                select(EventVersion).where(EventVersion.event_id == event.id)
            )
        ).scalars().all()
        assert event_versions and all(
            not item.is_eligible_for_push and item.search_vector is None
            for item in event_versions
        )

    second_url = "https://fixtures.example.test/articles/recheck-notice"
    second_outcome, _second_published = await _publish_initial(
        factory,
        source,
        url=second_url,
        title="大阪议会拟议交通法案",
        paragraphs=["大阪合成正文第一段，用于撤回声明测试。", "大阪合成正文第二段。"],
    )
    route2 = {
        "status": 200,
        "body": (
            "<html><body><article><h1>本文已撤回</h1>"
            "<p>该报道已由发布方撤回，仅保留撤回说明。</p></article></body></html>"
        ),
        "headers": {"content-type": "text/html; charset=utf-8"},
    }
    service2, inner2, _log2 = _http_service(factory, route2)
    try:
        outcome2 = await service2.recheck_article(int(second_outcome.article_id), now=NOW)
    finally:
        await inner2.aclose()
    assert outcome2.status == "retracted"
    async with factory() as session:
        article = await session.get(Article, int(second_outcome.article_id))
        assert article is not None and article.display_status == "retracted"
        event = await session.get(Event, int(second_outcome.event_id))
        assert event is not None and event.status == "retracted"
        assert event.retraction_notice and "撤回" in event.retraction_notice
        versions = (
            await session.execute(
                select(ArticleVersion).where(ArticleVersion.article_id == article.id)
            )
        ).scalars().all()
        assert versions and all(version.body_blocks_json is None for version in versions)


async def test_bookmark_extends_recheck_window(recheck_env) -> None:
    factory = recheck_env
    source = await _create_source(factory)
    url = "https://fixtures.example.test/articles/recheck-bookmark"
    article_outcome, published = await _publish_initial(
        factory,
        source,
        url=url,
        title="东京议会拟议交通法案",
        paragraphs=["合成正文第一段，说明东京议会拟议交通法案。", "合成正文第二段。"],
    )
    user_id = await _create_user(factory, tag="bookmark")
    async with factory() as session:
        async with session.begin():
            article = await session.get(Article, int(article_outcome.article_id))
            assert article is not None
            article.recheck_until = NOW - timedelta(hours=1)
            article.last_rechecked_at = None
            session.add(
                Bookmark(
                    user_id=user_id,
                    event_id=int(article_outcome.event_id),
                    saved_event_version_id=int(published.event_version_id),
                    created_at=NOW - timedelta(hours=2),
                )
            )
    route = {"status": 304, "body": "", "headers": {}}
    service, inner, _log = _http_service(factory, route)
    try:
        result = await service.recheck_existing_articles(now=NOW, batch_size=50)
    finally:
        await inner.aclose()
    assert result.checked == 1
    assert result.items[0].article_id == int(article_outcome.article_id)
    assert result.not_modified == 1
    async with factory() as session:
        article = await session.get(Article, int(article_outcome.article_id))
        assert article is not None
        assert article.last_rechecked_at == NOW
        assert article.recheck_until is not None
        assert article.recheck_until >= NOW + timedelta(hours=72)
