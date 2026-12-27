"""M1-06 更正与撤回联动集成测试：严重更正提示去重、来源撤回降级与事件撤回说明。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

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
from app.db.models.edition import (
    UserCorrectionNotice,
    UserEventDelivery,
    UserEdition,
)
from app.db.models.ops import JobQueue, OpsCostLedger, SourceHealthLog
from app.db.models.user import Bookmark, User, UserEventRead
from app.ingestion.dedup_cluster import (
    DedupClusterService,
    ExtractedArticle,
    body_text_hash,
    compute_simhash,
)
from app.ingestion.llm_client import StubSummaryClient
from app.ingestion.retraction_sync import RetractionSyncService
from app.ingestion.summary_service import SummaryService

UTC = timezone.utc
BASE = datetime(2026, 12, 27, 2, 0, 0, tzinfo=UTC)
NOW = BASE + timedelta(hours=4)


@pytest.fixture
async def retraction_env(isolated_test_database_url: str):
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
                            delete(UserEventRead).where(UserEventRead.event_id.in_(event_ids))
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
                        delete(UserEventRead).where(UserEventRead.user_id.in_(user_ids))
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


async def _create_source(factory, name: str) -> Source:
    async with factory() as session:
        async with session.begin():
            source = Source(
                code=f"m106_{uuid4().hex[:12]}",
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


async def _create_user(factory, tag: str) -> int:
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


async def _new_correction_version(
    factory,
    article_id: int,
    *,
    title: str,
    paragraphs: list[str],
    version_no: int,
    corrected_at: datetime,
) -> int:
    blocks = _blocks(title, paragraphs)
    async with factory() as session:
        async with session.begin():
            article = await session.get(Article, article_id)
            assert article is not None
            previous = (
                await session.execute(
                    select(ArticleVersion).where(
                        ArticleVersion.article_id == article_id,
                        ArticleVersion.version_no == article.current_version_no,
                    )
                )
            ).scalar_one()
            new_version = ArticleVersion(
                article_id=article_id,
                version_no=version_no,
                title_original=title,
                author=previous.author,
                body_blocks_json=blocks,
                body_text_hash=body_text_hash(blocks),
                source_modified_at=corrected_at,
                license_snapshot=dict(previous.license_snapshot or {}),
                is_correction=True,
                corrected_at=corrected_at,
                correction_note="合成重大更正：关键数字已修正",
                created_at=corrected_at,
            )
            session.add(new_version)
            await session.flush()
            article.current_version_no = version_no
            article.content_simhash = compute_simhash(blocks)
            return int(new_version.id)


async def _publish_initial(factory, source: Source, *, url: str, title: str, paragraphs: list[str]):
    dedup = DedupClusterService(factory)
    outcome = await dedup.ingest_article(
        _extracted(source, url=url, title=title, paragraphs=paragraphs)
    )
    assert outcome.pending_progress is not None
    summary_service = SummaryService(
        factory, settings=_settings(), llm_client=StubSummaryClient()
    )
    published = await summary_service.process_pending_progress(
        outcome.pending_progress, now=BASE + timedelta(hours=2)
    )
    assert published.status == "published"
    return outcome, published, summary_service


async def test_major_correction_notifies_read_and_received_once_and_never_uncontacted(
    retraction_env,
) -> None:
    factory = retraction_env
    source = await _create_source(factory, "Synthetic Retraction Wire")
    article_outcome, published, summary_service = await _publish_initial(
        factory,
        source,
        url="https://fixtures.example.test/articles/major-correction",
        title="东京议会拟议交通法案",
        paragraphs=["合成正文第一段，说明东京议会拟议交通法案。", "合成正文第二段。"],
    )
    old_event_version_id = int(published.event_version_id)
    read_user = await _create_user(factory, "read")
    received_user = await _create_user(factory, "received")
    uncontacted_user = await _create_user(factory, "uncontacted")
    async with factory() as session:
        async with session.begin():
            edition = UserEdition(
                user_id=received_user,
                local_date=NOW.date(),
                slot="morning",
                cutoff_utc=NOW,
                preference_version=1,
                edition_status="ready",
                item_count=1,
                created_at=NOW,
            )
            session.add(edition)
            await session.flush()
            session.add(
                UserEventDelivery(
                    user_id=received_user,
                    event_version_id=old_event_version_id,
                    first_edition_id=int(edition.id),
                    delivered_at=NOW,
                )
            )
            session.add(
                UserEventRead(
                    user_id=read_user,
                    event_version_id=old_event_version_id,
                    event_id=int(article_outcome.event_id),
                    read_article_id=int(article_outcome.article_id),
                    read_at=NOW,
                )
            )
    assert published.article_version_id is not None
    new_version_id = await _new_correction_version(
        factory,
        int(article_outcome.article_id),
        title="东京议会拟议交通法案（重大更正）",
        paragraphs=[
            "东京议会拟议一项交通法案，更正后的正文包含7项合成调整与30%的票务变化。",
            "重大更正后的第二段合成说明。",
        ],
        version_no=2,
        corrected_at=NOW,
    )
    retraction = RetractionSyncService(
        factory, settings=_settings(), summary_service=summary_service
    )
    outcome = await retraction.handle_correction(
        int(article_outcome.article_id),
        new_version_id,
        is_major=True,
        now=NOW,
        correction_note="合成重大更正：关键数字已修正",
    )
    assert outcome.status == "corrected"
    assert outcome.event_version_id is not None
    assert outcome.notices_created == 2
    assert outcome.recipients == 2
    async with factory() as session:
        event = await session.get(Event, int(article_outcome.event_id))
        assert event is not None
        assert event.status == "corrected"
        assert event.current_version_no == 2
        event_versions = (
            await session.execute(
                select(EventVersion)
                .where(EventVersion.event_id == event.id)
                .order_by(EventVersion.version_no)
            )
        ).scalars().all()
        assert [item.version_no for item in event_versions] == [1, 2]
        assert event_versions[0].is_eligible_for_push is False
        assert event_versions[1].is_eligible_for_push is True
        assert event_versions[1].is_major_correction is True
        assert event_versions[1].primary_article_version_id == new_version_id
        new_summary = await session.get(
            ArticleSummary, int(event_versions[1].primary_summary_id)
        )
        assert new_summary is not None
        assert new_summary.article_version_id == new_version_id
        assert "更正后的正文" in new_summary.summary_zh
        notices = (
            await session.execute(
                select(UserCorrectionNotice).where(
                    UserCorrectionNotice.event_id == event.id
                )
            )
        ).scalars().all()
        assert len(notices) == 2
        assert {notice.user_id for notice in notices} == {read_user, received_user}
        assert uncontacted_user not in {notice.user_id for notice in notices}
        assert all(notice.is_major for notice in notices)
        assert all(
            notice.new_event_version_id == event_versions[1].id for notice in notices
        )
        assert all(0 < len(notice.notice_text) <= 240 for notice in notices)

    rerun = await retraction.handle_correction(
        int(article_outcome.article_id),
        new_version_id,
        is_major=True,
        now=NOW + timedelta(minutes=10),
        correction_note="合成重大更正：关键数字已修正",
    )
    assert rerun.status == "corrected"
    assert rerun.event_version_id == outcome.event_version_id
    assert rerun.notices_created == 0
    async with factory() as session:
        notices = (
            await session.execute(
                select(UserCorrectionNotice).where(
                    UserCorrectionNotice.event_id == int(article_outcome.event_id)
                )
            )
        ).scalars().all()
        assert len(notices) == 2
        event_versions = (
            await session.execute(
                select(EventVersion).where(
                    EventVersion.event_id == int(article_outcome.event_id)
                )
            )
        ).scalars().all()
        assert len(event_versions) == 2


async def test_retracting_source_a_keeps_b_then_last_source_leaves_event_retracted_notice(
    retraction_env,
) -> None:
    factory = retraction_env
    source_a = await _create_source(factory, "Synthetic Source A")
    source_b = await _create_source(factory, "Synthetic Source B")
    dedup = DedupClusterService(factory)
    a = await dedup.ingest_article(
        _extracted(
            source_a,
            url="https://fixtures.example.test/articles/source-a",
            title="东京议会拟议交通法案",
            paragraphs=[
                "甲源合成正文，说明东京议会拟议一项交通法案，包含3项合成调整。",
                "甲源第二段合成正文。",
            ],
        )
    )
    b = await dedup.ingest_article(
        _extracted(
            source_b,
            url="https://fixtures.example.test/articles/source-b",
            title="东京议会拟议交通法案",
            published_at=BASE + timedelta(minutes=10),
            paragraphs=[
                "乙源合成正文，描述东京议会提出交通法案并计划调整票务安排。",
                "乙源第二段合成正文，用于验证撤回后保留其他合规来源。",
            ],
        )
    )
    assert a.pending_progress is not None
    assert a.event_id == b.event_id
    assert a.article_id != b.article_id
    summary_service = SummaryService(
        factory, settings=_settings(), llm_client=StubSummaryClient()
    )
    published = await summary_service.process_pending_progress(
        a.pending_progress, now=BASE + timedelta(hours=2)
    )
    assert published.status == "published"
    old_event_version_id = int(published.event_version_id)
    b_summary = await summary_service.get_or_generate_article_summary(
        int(b.article_id), int(b.version_id), now=BASE + timedelta(hours=2, minutes=10)
    )
    assert b_summary.summary_id is not None
    retraction = RetractionSyncService(
        factory, settings=_settings(), summary_service=summary_service
    )

    retract_a = await retraction.mark_retracted(
        int(a.article_id), "发布方撤回甲源报道", now=NOW
    )
    assert retract_a.status == "source_retracted_with_alternative"
    assert retract_a.replacement_event_version_id is not None
    async with factory() as session:
        article_a = await session.get(Article, int(a.article_id))
        article_b = await session.get(Article, int(b.article_id))
        assert article_a is not None and article_a.display_status == "retracted"
        assert article_b is not None and article_b.display_status == "full"
        versions_a = (
            await session.execute(
                select(ArticleVersion).where(ArticleVersion.article_id == article_a.id)
            )
        ).scalars().all()
        versions_b = (
            await session.execute(
                select(ArticleVersion).where(ArticleVersion.article_id == article_b.id)
            )
        ).scalars().all()
        assert versions_a and all(version.body_blocks_json is None for version in versions_a)
        assert versions_b and all(version.body_blocks_json for version in versions_b)
        b_summary_row = await session.get(ArticleSummary, int(b_summary.summary_id))
        assert b_summary_row is not None
        old_event_version = await session.get(EventVersion, old_event_version_id)
        assert old_event_version is not None
        assert old_event_version.is_eligible_for_push is False
        assert old_event_version.search_vector is None
        replacement = await session.get(
            EventVersion, int(retract_a.replacement_event_version_id)
        )
        assert replacement is not None
        assert replacement.is_eligible_for_push is True
        assert replacement.primary_article_version_id == b.version_id
        assert replacement.primary_summary_id == b_summary.summary_id
        assert replacement.news_at == BASE
        assert replacement.search_vector is not None
        event = await session.get(Event, int(a.event_id))
        assert event is not None
        assert event.status == "active"
        assert event.retraction_notice is None
        assert event.current_version_no == replacement.version_no

    retract_b = await retraction.mark_retracted(
        int(b.article_id), "发布方撤回乙源报道", now=NOW + timedelta(hours=1)
    )
    assert retract_b.status == "event_retracted"
    async with factory() as session:
        article_b = await session.get(Article, int(b.article_id))
        assert article_b is not None and article_b.display_status == "retracted"
        versions_b = (
            await session.execute(
                select(ArticleVersion).where(ArticleVersion.article_id == article_b.id)
            )
        ).scalars().all()
        assert versions_b and all(version.body_blocks_json is None for version in versions_b)
        event = await session.get(Event, int(a.event_id))
        assert event is not None
        assert event.status == "retracted"
        assert event.retraction_notice == "发布方撤回乙源报道"
        event_versions = (
            await session.execute(
                select(EventVersion).where(EventVersion.event_id == event.id)
            )
        ).scalars().all()
        assert event_versions
        assert all(not item.is_eligible_for_push for item in event_versions)
        assert all(item.search_vector is None for item in event_versions)
        b_summary_row = await session.get(ArticleSummary, int(b_summary.summary_id))
        # 摘要行可保留作审计，但已随报道撤回而不可作为可推送内容；正文已清空。
        assert b_summary_row is not None
