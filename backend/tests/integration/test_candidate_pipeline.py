"""M1-05 候选流水线集成测试：摘要缓存、版本绑定、许可/错配拦截、预算熔断与 Worker。"""

from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import delete, func, select, text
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
from app.db.models.ops import JobQueue, OpsCostLedger, SourceHealthLog
from app.delivery.job_runner import JobContext, process_due_jobs
from app.ingestion.dedup_cluster import (
    DedupClusterService,
    ExtractedArticle,
    body_text_hash,
)
from app.ingestion.robots_guard import RobotsGuard
from app.ingestion.safe_http import SafeHttpClient
from app.ingestion.service import IngestionService
from app.ingestion.llm_client import StubSummaryClient, summary_char_count
from app.ingestion.summary_service import (
    PROMPT_TEMPLATE_VERSION,
    SummaryService,
    summary_cache_key,
)
from app.services.eligibility import is_window_candidate
from app.worker_main import JOB_HANDLERS

UTC = timezone.utc
BASE = datetime(2026, 12, 27, 2, 0, 0, tzinfo=UTC)
NOW = datetime(2026, 12, 27, 10, 0, 0, tzinfo=UTC)
FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "sources"


async def _public_resolver(host: str) -> list[str]:
    return ["93.184.216.34"]


@pytest.fixture
async def pipeline_env(isolated_test_database_url: str):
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
                ids = (
                    await session.execute(
                        select(Source.id).where(Source.code.like("m105_%"))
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
                    if event_ids:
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
                        delete(RawItem).where(RawItem.source_id.in_(ids))
                    )
                    await session.execute(
                        delete(SourceHealthLog).where(SourceHealthLog.source_id.in_(ids))
                    )
                    await session.execute(delete(Source).where(Source.id.in_(ids)))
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


async def _create_source(
    factory,
    *,
    name: str = "Synthetic Wire",
    allow_summary: bool = True,
    allow_distribution: bool = True,
    allow_fetch: bool = True,
    display_mode: str = "full",
    entry_url: str = "https://fixtures.example.test/feed.xml",
    allowed_paths: list[str] | None = None,
) -> Source:
    code = f"m105_{uuid4().hex[:12]}"
    async with factory() as session:
        async with session.begin():
            source = Source(
                code=code,
                name=name,
                source_type="rss",
                region_scope=["asia"],
                base_domain="fixtures.example.test",
                allowed_paths=allowed_paths or ["/feed.xml", "/articles/"],
                entry_url=entry_url,
                default_timezone="UTC",
                fetch_interval_min=30,
                allow_fetch=allow_fetch,
                allow_summary=allow_summary,
                allow_distribution=allow_distribution,
                display_mode=display_mode,
                allow_images=False,
                allow_offline_cache=False,
                allow_public_url_share=False,
                allow_summary_share=False,
                status="active",
                next_fetch_at=datetime.now(UTC) - timedelta(minutes=1),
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
    published_at: datetime,
    paragraphs: list[str],
    external_key: str | None = None,
    metadata: dict[str, Any] | None = None,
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
        fetched_at=published_at + timedelta(minutes=20),
        external_event_key=external_key,
        metadata=dict(metadata or {}),
        source_item_id=url.rsplit("/", 1)[-1],
        license_snapshot={
            "allow_fetch": bool(source.allow_fetch),
            "allow_summary": bool(source.allow_summary),
            "allow_distribution": bool(source.allow_distribution),
            "display_mode": source.display_mode,
            "third_party_exception": False,
        },
    )


async def _ingest_service(factory, source: Source):
    log: list[str] = []
    routes = {
        "/feed.xml": (200, (FIXTURES / "synthetic_feed.xml").read_bytes(), "application/rss+xml"),
        "/articles/full.html": (200, (FIXTURES / "full.html").read_text(encoding="utf-8"), "text/html; charset=utf-8"),
        "/articles/third_party.html": (
            200,
            (FIXTURES / "third_party.html").read_text(encoding="utf-8"),
            "text/html; charset=utf-8",
        ),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        log.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n", headers={"content-type": "text/plain"})
        route = routes.get(request.url.path)
        if route is None:
            return httpx.Response(404, text="not found")
        status_code, body, content_type = route
        content = body if isinstance(body, bytes) else body.encode("utf-8")
        return httpx.Response(status_code, content=content, headers={"content-type": content_type})

    inner = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)
    http = SafeHttpClient(client=inner, resolver=_public_resolver)
    guard = RobotsGuard(http)
    service = IngestionService(factory, http_client=http, robots_guard=guard)
    return service, inner, log


async def test_twenty_members_same_version_generate_once_and_other_version_binds_cache(
    pipeline_env,
) -> None:
    factory = pipeline_env
    settings = _settings()
    original_source = await _create_source(factory, name="Synthetic Wire")
    repost_source = await _create_source(factory, name="Synthetic Repost")
    dedup = DedupClusterService(factory)
    paragraphs = [
        "东京议会拟议一项交通法案，涉及3项合成调整与20%的票务变化。",
        "该提案仅用于自动化测试，不代表真实立法。",
    ]
    original = await dedup.ingest_article(
        _extracted(
            original_source,
            url="https://fixtures.example.test/articles/summary-a",
            title="东京议会拟议交通法案",
            published_at=BASE,
            paragraphs=paragraphs,
        )
    )
    assert original.raw_status == "processed" and original.article_id is not None
    repost = await dedup.ingest_article(
        _extracted(
            repost_source,
            url="https://fixtures.example.test/articles/summary-a-repost",
            title="【转载】东京议会拟议交通法案",
            published_at=BASE + timedelta(hours=1),
            paragraphs=paragraphs,
            metadata={"repost_source": "Synthetic Wire"},
        )
    )
    assert repost.raw_status == "dedup_merged" and repost.article_id is not None

    client = StubSummaryClient()
    service = SummaryService(factory, settings=settings, llm_client=client)
    results = await asyncio.gather(
        *[
            service.get_or_generate_article_summary(
                int(original.article_id), int(original.version_id), now=NOW
            )
            for _ in range(20)
        ]
    )
    assert all(item.summary_id is not None for item in results)
    assert all(item.status in {"created", "existing"} for item in results)
    assert len({item.summary_id for item in results}) == 1
    assert client.calls == 1
    assert results[0].headline_zh and results[0].summary_zh
    assert 60 <= summary_char_count(results[0].summary_zh) <= 120

    async with factory() as session:
        article = await session.get(Article, int(original.article_id))
        version = await session.get(ArticleVersion, int(original.version_id))
        assert article is not None and version is not None
        summaries = (
            await session.execute(
                select(ArticleSummary).where(
                    ArticleSummary.article_version_id == version.id
                )
            )
        ).scalars().all()
        assert len(summaries) == 1
        summary = summaries[0]
        assert summary.prompt_template_version == PROMPT_TEMPLATE_VERSION
        assert summary.summary_cache_key == summary_cache_key(
            article.origin_group_key, version.body_text_hash or ""
        )
        assert summary.binding_verified_at == NOW
        assert summary.model_name == "stub-summary-v1"
        assert body_text_hash(version.body_blocks_json or []) == version.body_text_hash

    repost_result = await service.get_or_generate_article_summary(
        int(repost.article_id), int(repost.version_id), now=NOW
    )
    assert repost_result.status == "cached_binding"
    assert repost_result.cache_hit is True
    assert repost_result.summary_id != results[0].summary_id
    assert client.calls == 1
    async with factory() as session:
        first = await session.get(ArticleSummary, int(results[0].summary_id))
        second = await session.get(ArticleSummary, int(repost_result.summary_id))
        assert first is not None and second is not None
        assert first.article_version_id != second.article_version_id
        assert first.summary_cache_key == second.summary_cache_key
        assert first.summary_zh == second.summary_zh
        assert first.headline_zh == second.headline_zh

    again = await asyncio.gather(
        *[
            service.get_or_generate_article_summary(
                int(repost.article_id), int(repost.version_id), now=NOW
            )
            for _ in range(20)
        ]
    )
    assert all(item.summary_id == repost_result.summary_id for item in again)
    assert client.calls == 1

    status = await service.budget.evaluate_monthly_budget("2026-12", now=NOW)
    assert status.actual_total_cny >= Decimal("80.0000")
    async with factory() as session:
        ledger_rows = (
            await session.execute(
                select(OpsCostLedger).where(OpsCostLedger.billing_month == "2026-12")
            )
        ).scalars().all()
        assert any(row.cost_category == "infra_fixed" for row in ledger_rows)
        assert len([row for row in ledger_rows if row.cost_category == "llm_summary"]) == 1
        assert all(row.model_name != "reserved" for row in ledger_rows)
        ledger_sum = sum((row.estimated_cost_cny for row in ledger_rows), Decimal("0"))
        assert ledger_sum == status.actual_total_cny


async def test_two_body_versions_bind_own_summary_and_publish_event_versions(
    pipeline_env,
) -> None:
    factory = pipeline_env
    settings = _settings()
    source = await _create_source(factory, name="Synthetic Parliament Wire")
    dedup = DedupClusterService(factory)
    t0 = BASE
    proposed = await dedup.ingest_article(
        _extracted(
            source,
            url="https://fixtures.example.test/articles/bill-proposed",
            title="东京议会拟议交通法案",
            published_at=t0,
            paragraphs=[
                "东京议会拟议一项交通法案，拟调整合成交通线路。",
                "合成样本第一段，用于验证。",
            ],
        )
    )
    passed_at = t0 + timedelta(hours=6)
    passed = await dedup.ingest_article(
        _extracted(
            source,
            url="https://fixtures.example.test/articles/bill-passed",
            title="东京议会表决通过交通法案",
            published_at=passed_at,
            paragraphs=[
                "东京议会表决通过该交通法案，计划调整合成公交线路与票务安排。",
                "合成样本第二段，包含独立表述。",
            ],
        )
    )
    assert proposed.pending_progress is not None
    assert passed.pending_progress is not None
    assert proposed.event_id == passed.event_id

    client = StubSummaryClient()
    service = SummaryService(factory, settings=settings, llm_client=client)
    first = await service.process_pending_progress(
        proposed.pending_progress, now=t0 + timedelta(hours=8)
    )
    assert first.status == "published"
    assert first.event_version_id is not None
    assert first.article_version_id == proposed.version_id
    second = await service.process_pending_progress(
        passed.pending_progress, now=passed_at + timedelta(hours=4)
    )
    assert second.status == "published"
    assert second.event_version_id is not None
    assert second.article_version_id == passed.version_id
    assert second.summary_id != first.summary_id
    assert second.summary_zh != first.summary_zh
    assert client.calls == 2

    async with factory() as session:
        event = await session.get(Event, int(proposed.event_id))
        assert event is not None
        assert event.current_version_no == 2
        assert event.latest_news_at == passed_at
        versions = (
            await session.execute(
                select(EventVersion)
                .where(EventVersion.event_id == event.id)
                .order_by(EventVersion.version_no)
            )
        ).scalars().all()
        assert [item.version_no for item in versions] == [1, 2]
        assert versions[0].primary_article_version_id == proposed.version_id
        assert versions[0].primary_summary_id == first.summary_id
        assert versions[0].change_note is None
        assert versions[1].primary_article_version_id == passed.version_id
        assert versions[1].primary_summary_id == second.summary_id
        assert versions[1].change_note == "表决通过"
        assert versions[1].news_at == passed_at
        assert versions[0].search_vector is not None
        assert versions[1].search_vector is not None
        matched = await session.scalar(
            select(
                EventVersion.search_vector.op("@@")(
                    func.plainto_tsquery("simple", "东京")
                )
            ).where(EventVersion.id == versions[1].id)
        )
        assert matched is True

        summary1 = await session.get(ArticleSummary, int(first.summary_id))
        summary2 = await session.get(ArticleSummary, int(second.summary_id))
        version1 = await session.get(ArticleVersion, int(proposed.version_id))
        version2 = await session.get(ArticleVersion, int(passed.version_id))
        assert summary1 is not None and summary2 is not None
        assert version1 is not None and version2 is not None
        assert summary1.article_version_id == version1.id
        assert summary2.article_version_id == version2.id
        assert summary1.summary_cache_key == summary_cache_key(
            (await session.get(Article, int(proposed.article_id))).origin_group_key,
            version1.body_text_hash or "",
        )
        assert "拟调整合成交通线路" in summary1.summary_zh
        assert "合成公交线路与票务安排" in summary2.summary_zh

    repeat = await service.process_pending_progress(
        passed.pending_progress, now=passed_at + timedelta(hours=5)
    )
    assert repeat.status == "existing"
    assert repeat.event_version_id == second.event_version_id
    assert client.calls == 2


async def test_mismatch_empty_and_license_are_rejected_with_fallback_primary(
    pipeline_env,
) -> None:
    factory = pipeline_env
    settings = _settings()
    good_source = await _create_source(factory, name="Synthetic Good Wire")
    bad_source = await _create_source(
        factory, name="Synthetic Restricted Wire", allow_summary=False
    )
    dedup = DedupClusterService(factory)
    bad = await dedup.ingest_article(
        _extracted(
            bad_source,
            url="https://fixtures.example.test/articles/bad-license",
            title="东京议会拟议交通法案",
            published_at=BASE,
            paragraphs=[
                "受限来源的合成正文，描述东京议会拟议交通法案。",
                "受限来源的第二段合成正文。",
            ],
        )
    )
    assert bad.pending_progress is not None
    repair_service = SummaryService(factory, settings=settings, llm_client=StubSummaryClient())
    rejected = await repair_service.process_pending_progress(
        bad.pending_progress, now=NOW
    )
    # 事件内暂无其他合规出处：不调用模型、不写占位摘要/EventVersion。
    assert rejected.status == "no_eligible_candidate"
    assert rejected.reason == "allow_summary_false"
    assert repair_service.llm_client.calls == 0

    fallback = await dedup.ingest_article(
        _extracted(
            good_source,
            url="https://fixtures.example.test/articles/good-fallback",
            title="东京议会拟议交通法案",
            published_at=BASE + timedelta(minutes=10),
            paragraphs=[
                "合规来源的合成正文，说明东京议会拟议一项交通法案。",
                "合规来源的第二段合成正文，可与受限来源区分。",
            ],
        )
    )
    assert fallback.event_id == bad.event_id
    assert fallback.pending_progress is None

    client = StubSummaryClient()
    service = SummaryService(factory, settings=settings, llm_client=client)
    published = await service.process_pending_progress(bad.pending_progress, now=NOW)
    assert published.status == "published"
    assert published.article_version_id == fallback.version_id
    assert published.article_version_id != bad.version_id
    assert client.calls == 1
    async with factory() as session:
        event_version = await session.get(EventVersion, int(published.event_version_id))
        assert event_version is not None
        assert event_version.primary_article_version_id == fallback.version_id
        assert event_version.primary_summary_id == published.summary_id
        bad_summary = await session.scalar(
            select(ArticleSummary).where(
                ArticleSummary.article_version_id == bad.version_id
            )
        )
        fallback_summary = await session.scalar(
            select(ArticleSummary).where(
                ArticleSummary.article_version_id == fallback.version_id
            )
        )
        assert bad_summary is None
        assert fallback_summary is not None
        assert fallback_summary.id == published.summary_id
        assert "合规来源" in fallback_summary.summary_zh

    # 正文哈希被篡改、空正文均不得进入候选，且不调用模型。
    tampered_source = await _create_source(factory, name="Synthetic Tamper Wire")
    tampered = await dedup.ingest_article(
        _extracted(
            tampered_source,
            url="https://fixtures.example.test/articles/tampered",
            title="大阪议会拟议交通法案",
            published_at=BASE + timedelta(hours=1),
            paragraphs=["合成篡改样本正文，包含3项合成调整。", "第二段合成正文。"],
        )
    )
    async with factory() as session:
        async with session.begin():
            version = await session.get(ArticleVersion, int(tampered.version_id))
            assert version is not None
            version.body_text_hash = "0" * 64
    client2 = StubSummaryClient()
    service2 = SummaryService(factory, settings=settings, llm_client=client2)
    tampered_result = await service2.get_or_generate_article_summary(
        int(tampered.article_id), int(tampered.version_id), now=NOW
    )
    assert tampered_result.status == "rejected"
    assert tampered_result.reason == "body_hash_mismatch"

    empty_source = await _create_source(factory, name="Synthetic Empty Wire")
    empty = await dedup.ingest_article(
        _extracted(
            empty_source,
            url="https://fixtures.example.test/articles/empty-heading-only",
            title="札幌议会拟议交通法案",
            published_at=BASE + timedelta(hours=2),
            paragraphs=[],
        )
    )
    empty_result = await service2.get_or_generate_article_summary(
        int(empty.article_id), int(empty.version_id), now=NOW
    )
    assert empty_result.status == "rejected"
    assert empty_result.reason == "body_hash_missing"
    assert client2.calls == 0

    direct_license = await service2.get_or_generate_article_summary(
        int(bad.article_id), int(bad.version_id), now=NOW
    )
    assert direct_license.status == "rejected"
    assert direct_license.reason == "allow_summary_false"
    assert client2.calls == 0
    async with factory() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(ArticleSummary)
                .where(ArticleSummary.article_version_id == tampered.version_id)
            )
            == 0
        )
        assert (
            await session.scalar(
                select(func.count())
                .select_from(EventVersion)
                .where(EventVersion.event_id == tampered.event_id)
            )
            == 0
        )


async def test_model_outage_and_budget_cap_preserve_full_text_and_reconcile_ledger(
    pipeline_env,
) -> None:
    factory = pipeline_env
    settings = _settings()
    source = await _create_source(factory, name="Synthetic Resilient Wire")
    dedup = DedupClusterService(factory)
    t0 = BASE
    passed_at = t0 + timedelta(hours=6)
    proposed = await dedup.ingest_article(
        _extracted(
            source,
            url="https://fixtures.example.test/articles/resilient-proposed",
            title="东京议会拟议交通法案",
            published_at=t0,
            paragraphs=[
                "东京议会拟议一项交通法案，拟调整合成交通线路。",
                "合成样本第一段。",
            ],
        )
    )
    passed = await dedup.ingest_article(
        _extracted(
            source,
            url="https://fixtures.example.test/articles/resilient-passed",
            title="东京议会表决通过交通法案",
            published_at=passed_at,
            paragraphs=[
                "东京议会表决通过该交通法案，计划调整合成公交线路与票务安排。",
                "合成样本第二段。",
            ],
        )
    )
    third = await dedup.ingest_article(
        _extracted(
            source,
            url="https://fixtures.example.test/articles/resilient-third",
            title="东京议会公布交通法案实施细则",
            published_at=passed_at + timedelta(minutes=30),
            paragraphs=[
                "东京议会公布交通法案实施细则，合成样本。",
                "合成样本第三段，用于预算熔断测试。",
            ],
        )
    )
    assert proposed.pending_progress is not None
    assert passed.pending_progress is not None
    assert third.pending_progress is not None

    first_now = t0 + timedelta(hours=8)
    working_client = StubSummaryClient()
    service = SummaryService(factory, settings=settings, llm_client=working_client)
    first = await service.process_pending_progress(proposed.pending_progress, now=first_now)
    assert first.status == "published"

    failing_client = StubSummaryClient(fail_times=1)
    failing_service = SummaryService(factory, settings=settings, llm_client=failing_client)
    outage = await failing_service.process_pending_progress(
        passed.pending_progress, now=first_now + timedelta(minutes=30)
    )
    assert outage.status == "llm_error"
    assert failing_client.calls == 1
    async with factory() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(EventVersion)
                .where(EventVersion.event_id == proposed.event_id)
            )
            == 1
        )
        assert (
            await session.scalar(
                select(func.count())
                .select_from(ArticleSummary)
                .where(ArticleSummary.article_version_id == passed.version_id)
            )
            == 0
        )
        for article_id in (proposed.article_id, passed.article_id):
            article = await session.get(Article, int(article_id))
            assert article is not None and article.display_status == "full"
        version_row = await session.get(EventVersion, int(first.event_version_id))
        assert version_row is not None and version_row.is_eligible_for_push is True
        assert is_window_candidate(
            version_row.news_at,
            version_row.summarized_at,
            first_now + timedelta(hours=1),
        ) is True

    retry_now = first_now + timedelta(hours=1)
    retry = await service.process_pending_progress(passed.pending_progress, now=retry_now)
    assert retry.status == "published"
    assert retry.event_version_id != first.event_version_id

    async with factory() as session:
        reserved = (
            await session.execute(
                select(OpsCostLedger).where(OpsCostLedger.model_name == "reserved")
            )
        ).scalars().all()
        assert reserved == []
        ledger_rows = (
            await session.execute(
                select(OpsCostLedger).where(OpsCostLedger.billing_month == "2026-12")
            )
        ).scalars().all()
        current_actual = sum(
            (row.estimated_cost_cny for row in ledger_rows), Decimal("0")
        )
        assert len([row for row in ledger_rows if row.cost_category == "llm_summary"]) == 2
        await session.execute(
            text(
                "INSERT INTO ops_cost_ledger (billing_month, cost_category, ref_id, quantity, estimated_cost_cny, created_at) "
                "VALUES ('2026-12', 'email_otp', 'test:cap', 1, :amount, now())"
            ),
            {"amount": (Decimal("150.00") - current_actual + Decimal("0.0100"))},
        )
        await session.commit()

    capped = await service.budget.evaluate_monthly_budget("2026-12", now=retry_now)
    assert capped.cap_reached is True
    calls_before_block = working_client.calls
    blocked = await service.get_or_generate_article_summary(
        int(third.article_id), int(third.version_id), now=retry_now
    )
    assert blocked.status == "blocked_budget"
    assert blocked.reason in {"cap_reached", "would_reach_cap"}
    assert working_client.calls == calls_before_block

    async with factory() as session:
        assert (
            await session.scalar(
                select(func.count())
                .select_from(ArticleSummary)
                .where(ArticleSummary.article_version_id == third.version_id)
            )
            == 0
        )
        for article_id in (proposed.article_id, passed.article_id, third.article_id):
            article = await session.get(Article, int(article_id))
            assert article is not None and article.display_status == "full"
        second_version = await session.get(EventVersion, int(retry.event_version_id))
        assert second_version is not None and second_version.is_eligible_for_push is True
        assert is_window_candidate(
            second_version.news_at,
            second_version.summarized_at,
            retry_now + timedelta(hours=1),
        ) is True

        final_status = await service.budget.evaluate_monthly_budget(
            "2026-12", now=retry_now
        )
        ledger_rows = (
            await session.execute(
                select(OpsCostLedger).where(OpsCostLedger.billing_month == "2026-12")
            )
        ).scalars().all()
        assert all(row.model_name != "reserved" for row in ledger_rows)
        assert sum((row.estimated_cost_cny for row in ledger_rows), Decimal("0")) == final_status.actual_total_cny
        assert final_status.actual_total_cny >= Decimal("150.0000")


async def test_worker_processes_summary_progress_job_end_to_end(pipeline_env) -> None:
    factory = pipeline_env
    settings = _settings()
    source = await _create_source(factory, name="Synthetic Wire")
    service, inner, request_log = await _ingest_service(factory, source)
    try:
        result = await service.run_source_fetch(int(source.id))
    finally:
        await inner.aclose()
    assert result.processed == 1, (result, request_log)
    assert result.skipped == 1
    pending_item = next(item for item in result.items if item.ingest_status == "processed")
    assert pending_item.pending_progress is not None
    assert pending_item.article_id is not None

    async with factory() as session:
        jobs = (
            await session.execute(
                select(JobQueue).where(JobQueue.job_type == "summary.progress")
            )
        ).scalars().all()
        assert len(jobs) == 1
        assert jobs[0].status == "pending"
        job_id = int(jobs[0].id)
        payload = dict(jobs[0].payload)
        assert payload["event_id"] == pending_item.event_id
        assert payload["article_version_id"] == pending_item.pending_progress.article_version_id

    context = JobContext(
        settings=settings, session_factory=factory, worker_id="test-summary-worker"
    )
    processed = await process_due_jobs(
        factory,
        worker_id="test-summary-worker",
        handlers=JOB_HANDLERS,
        context=context,
        max_jobs=5,
    )
    assert processed >= 1
    async with factory() as session:
        job = await session.get(JobQueue, job_id)
        assert job is not None and job.status == "done"
        event = await session.get(Event, int(pending_item.event_id))
        assert event is not None
        assert event.current_version_no == 1
        assert event.latest_news_at == pending_item.published_at
        versions = (
            await session.execute(
                select(EventVersion).where(EventVersion.event_id == event.id)
            )
        ).scalars().all()
        assert len(versions) == 1
        assert versions[0].primary_article_version_id == pending_item.pending_progress.article_version_id
        assert versions[0].search_vector is not None
        summary = await session.get(ArticleSummary, int(versions[0].primary_summary_id))
        assert summary is not None
        assert summary.article_version_id == versions[0].primary_article_version_id
        assert 60 <= summary_char_count(summary.summary_zh) <= 120
        summary_version = await session.get(
            ArticleVersion, int(summary.article_version_id)
        )
        assert summary_version is not None
        assert body_text_hash(summary_version.body_blocks_json or []) == summary_version.body_text_hash
        ledger_rows = (
            await session.execute(
                select(OpsCostLedger).where(OpsCostLedger.billing_month == "2026-12")
            )
        ).scalars().all()
        assert any(row.cost_category == "infra_fixed" for row in ledger_rows)
        assert len([row for row in ledger_rows if row.cost_category == "llm_summary"]) == 1
        assert all(row.model_name != "reserved" for row in ledger_rows)
