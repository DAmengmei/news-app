"""M1-04 去重、转载链、事件聚类、实质进展与拆分集成测试（仅合成样本）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.models.content import (
    Article,
    ArticleSummary,
    ArticleVersion,
    Event,
    EventVersion,
    RawItem,
    Source,
)
from app.ingestion.dedup_cluster import (
    DedupClusterService,
    ExtractedArticle,
    canonicalize_url,
)

UTC = timezone.utc
BASE = datetime(2026, 12, 27, 2, 0, 0, tzinfo=UTC)


@pytest.fixture
async def session_factory(isolated_test_database_url: str):
    engine = create_async_engine(isolated_test_database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        async with factory() as session:
            async with session.begin():
                ids = (
                    await session.execute(
                        select(Source.id).where(Source.code.like("m104_%"))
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
                    await session.execute(
                        delete(RawItem).where(RawItem.source_id.in_(ids))
                    )
                    await session.execute(
                        delete(Article).where(Article.source_id.in_(ids))
                    )
                    if event_ids:
                        await session.execute(
                            delete(Event).where(Event.id.in_(event_ids))
                        )
                    await session.execute(delete(Source).where(Source.id.in_(ids)))
        await engine.dispose()


async def _create_source(session_factory, name: str) -> tuple[int, str, str]:
    code = f"m104_{uuid4().hex[:12]}"
    async with session_factory() as session:
        async with session.begin():
            source = Source(
                code=code,
                name=name,
                source_type="rss",
                region_scope=["asia"],
                base_domain="fixtures.example.test",
                allowed_paths=["/"],
                entry_url="https://fixtures.example.test/feed.xml",
                default_timezone="UTC",
                fetch_interval_min=30,
                allow_fetch=False,
                allow_summary=True,
                allow_distribution=True,
                display_mode="full",
                status="disabled",
            )
            session.add(source)
            await session.flush()
            return int(source.id), code, name


def _blocks(title: str, paragraphs: list[str]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = [
        {"index": 0, "type": "heading", "level": 1, "text": title}
    ]
    for index, paragraph in enumerate(paragraphs, start=1):
        blocks.append({"index": index, "type": "paragraph", "text": paragraph})
    return blocks


def _article(
    source: tuple[int, str, str],
    *,
    url: str,
    title: str,
    published_at: datetime,
    paragraphs: list[str],
    fetched_at: datetime | None = None,
    external_key: str | None = None,
    metadata: dict[str, Any] | None = None,
    author: str | None = None,
    source_item_id: str | None = None,
) -> ExtractedArticle:
    source_id, code, name = source
    return ExtractedArticle(
        source_id=source_id,
        source_name=name,
        source_code=code,
        canonical_url=url,
        title=title,
        blocks=_blocks(title, paragraphs),
        original_lang="zh-CN",
        published_at=published_at,
        fetched_at=fetched_at or published_at + timedelta(hours=1),
        external_event_key=external_key,
        metadata=dict(metadata or {}),
        author=author,
        source_item_id=source_item_id or url.rsplit("/", 1)[-1],
        license_snapshot={
            "display_mode": "full",
            "allow_summary": True,
            "allow_distribution": True,
        },
    )


async def _count(session_factory, model, *filters) -> int:
    async with session_factory() as session:
        statement = select(func.count()).select_from(model)
        for condition in filters:
            statement = statement.where(condition)
        return int((await session.execute(statement)).scalar_one())


async def test_two_hundred_reposts_share_one_origin_group_and_preserve_chain(
    session_factory,
) -> None:
    service = DedupClusterService(session_factory)
    original_source = await _create_source(session_factory, "Synthetic Wire")
    repost_source = await _create_source(session_factory, "Synthetic Repost")
    paragraphs = [
        "东京议会拟议一项交通法案，用于合成测试。",
        "该法案计划调整合成公交线路与票务安排。",
        "支持者与反对者在合成听证会上陈述意见。",
    ]
    original_url = "https://fixtures.example.test/articles/wire-original"
    original = await service.ingest_article(
        _article(
            original_source,
            url=original_url,
            title="东京议会拟议交通法案",
            published_at=BASE,
            paragraphs=paragraphs,
        )
    )
    assert original.raw_status == "processed"
    assert original.created_event is True
    assert original.pending_progress is not None
    assert original.event_id is not None
    original_event = original.event_id
    original_id = original.article_id

    translated = [
        "The Tokyo assembly proposed a synthetic transport bill for testing.",
        "The plan covers synthetic bus routes and fare arrangements.",
        "Supporters and opponents spoke at a synthetic hearing.",
    ]
    for index in range(200):
        published = BASE + timedelta(minutes=index + 1)
        if index % 3 == 1:
            article = _article(
                repost_source,
                url=f"https://fixtures.example.test/reposts/en-{index}",
                title="Tokyo assembly proposes transport bill",
                published_at=published,
                paragraphs=translated,
                metadata={"repost_source": "Synthetic Wire"},
            )
        else:
            suffix = "转载" if index % 3 == 0 else "标题改写"
            article = _article(
                repost_source,
                url=f"https://fixtures.example.test/reposts/{index}",
                title=f"东京议会拟议交通法案（{suffix}{index}）",
                published_at=published,
                paragraphs=paragraphs,
            )
        outcome = await service.ingest_article(article)
        assert outcome.raw_status == "dedup_merged", index
        assert outcome.event_id == original_event, index
        assert outcome.pending_progress is None, index

    async with session_factory() as session:
        event = await session.get(Event, original_event)
        assert event is not None
        assert event.independent_source_groups == 1
        assert event.current_version_no == 0
        articles = (
            await session.execute(select(Article).where(Article.event_id == original_event))
        ).scalars().all()
        assert len(articles) == 201
        assert len({article.origin_group_key for article in articles}) == 1
        earliest = next(article for article in articles if article.id == original_id)
        assert earliest.earliest_source_article_id is None
        assert earliest.repost_chain_json == []
        for article in articles:
            if article.id == original_id:
                continue
            assert article.earliest_source_article_id == original_id
            assert article.repost_chain_json
            assert article.repost_chain_json[0]["canonical_url"] == canonicalize_url(original_url)
            assert article.repost_chain_json[0]["relation"] == "original"

    assert (
        await _count(
            session_factory, EventVersion, EventVersion.event_id == original_event
        )
        == 0
    )
    async with session_factory() as session:
        summary_count = await session.scalar(
            select(func.count())
            .select_from(ArticleSummary)
            .join(
                ArticleVersion,
                ArticleVersion.id == ArticleSummary.article_version_id,
            )
            .join(Article, Article.id == ArticleVersion.article_id)
            .where(Article.event_id == original_event)
        )
        assert int(summary_count or 0) == 0


async def test_same_city_different_quake_ids_stay_separate_and_same_id_reuses_event(
    session_factory,
) -> None:
    service = DedupClusterService(session_factory)
    source = await _create_source(session_factory, "USGS Synthetic")
    first = await service.ingest_article(
        _article(
            source,
            url="https://fixtures.example.test/quakes/quake-a",
            title="东京地震",
            published_at=BASE,
            paragraphs=[
                "东京北部发生里氏六点一级地震，合成震源深度为十公里。",
                "合成气象部门表示，东京部分轨道交通暂停运行。",
                "本次合成事件编号为 quake-A，仅用于自动化测试。",
            ],
            external_key="quake-A",
            source_item_id="quake-A",
        )
    )
    second = await service.ingest_article(
        _article(
            source,
            url="https://fixtures.example.test/quakes/quake-b",
            title="东京地震",
            published_at=BASE + timedelta(minutes=5),
            paragraphs=[
                "东京南部海域记录到里氏四点三级地震，合成震源深度为三十公里。",
                "合成实验室评估称，本次事件不会引发海啸。",
                "本次合成事件编号为 quake-B，仅用于自动化测试。",
            ],
            external_key="quake-B",
            source_item_id="quake-B",
        )
    )
    assert first.raw_status == "processed"
    assert second.raw_status == "processed"
    assert first.event_id != second.event_id

    update = await service.ingest_article(
        _article(
            source,
            url="https://fixtures.example.test/quakes/quake-a-update",
            title="东京地震后续通报",
            published_at=BASE + timedelta(hours=2),
            paragraphs=[
                "合成气象部门发布东京地震后续通报，震感区域有所扩大。",
                "合成交通部门称，部分线路将在稍后恢复。",
                "合成样本正文，用于验证相同编号归入同一事件。",
            ],
            external_key="quake-A",
            source_item_id="quake-A-update",
        )
    )
    assert update.event_id == first.event_id
    assert update.created_event is False
    assert update.pending_progress is None

    async with session_factory() as session:
        events = (await session.execute(select(Event))).scalars().all()
        relevant = [event for event in events if event.id in {first.event_id, second.event_id}]
        assert len(relevant) == 2
        assert {event.external_event_key for event in relevant} == {"quake-A", "quake-B"}
        assert all(event.region == "asia" for event in relevant)
        assert all(event.location_label == "东京" for event in relevant)
        update_article = await session.get(Article, update.article_id)
        assert update_article is not None
        assert update_article.event_id == first.event_id


async def test_proposed_to_passed_creates_progress_but_title_translation_and_late_fetch_do_not(
    session_factory,
) -> None:
    service = DedupClusterService(session_factory)
    first_source = await _create_source(session_factory, "Synthetic Parliament Wire")
    second_source = await _create_source(session_factory, "Synthetic Second Wire")
    t0 = BASE
    proposed = await service.ingest_article(
        _article(
            first_source,
            url="https://fixtures.example.test/bill/proposed",
            title="东京议会拟议交通法案",
            published_at=t0,
            fetched_at=t0 + timedelta(hours=1),
            paragraphs=[
                "东京议会拟议一项交通法案，用于合成测试。",
                "该法案拟调整合成交通线路。",
                "合成样本第一段。",
            ],
        )
    )
    assert proposed.raw_status == "processed"
    assert proposed.pending_progress is not None
    first_progress = proposed.pending_progress
    assert first_progress.is_initial is True
    assert first_progress.action == "propose"
    assert first_progress.stage == 1
    assert first_progress.news_at == t0
    event_id = proposed.event_id

    # 改标题的同稿转载：不产生新进展，也不刷新事件时间。
    repost = await service.ingest_article(
        _article(
            second_source,
            url="https://fixtures.example.test/bill/proposed-repost",
            title="【转载】东京议会拟议交通法案（标题更新）",
            published_at=t0 + timedelta(hours=2),
            fetched_at=t0 + timedelta(hours=3),
            paragraphs=[
                "东京议会拟议一项交通法案，用于合成测试。",
                "该法案拟调整合成交通线路。",
                "合成样本第一段。",
            ],
        )
    )
    assert repost.raw_status == "dedup_merged"
    assert repost.event_id == event_id
    assert repost.pending_progress is None

    # 补译稿（正文替换为英文，保留转载署名）：仍识别为同稿，不产生新进展。
    translation = await service.ingest_article(
        _article(
            second_source,
            url="https://fixtures.example.test/bill/proposed-en",
            title="Tokyo assembly proposes transport bill",
            published_at=t0 + timedelta(hours=3),
            fetched_at=t0 + timedelta(hours=4),
            paragraphs=[
                "The Tokyo assembly proposed a synthetic transport bill for testing.",
                "The plan would adjust synthetic transport routes.",
                "Synthetic sample paragraph one.",
            ],
            metadata={"repost_source": "Synthetic Parliament Wire"},
        )
    )
    assert translation.raw_status == "dedup_merged"
    assert translation.event_id == event_id
    assert translation.pending_progress is None

    passed_at = t0 + timedelta(hours=6)
    fetched_late = t0 + timedelta(hours=8)
    passed = await service.ingest_article(
        _article(
            second_source,
            url="https://fixtures.example.test/bill/passed",
            title="东京议会表决通过交通法案",
            published_at=passed_at,
            fetched_at=fetched_late,
            paragraphs=[
                "东京议会表决通过该交通法案，合成样本。",
                "法案将提交合成市长签署。",
                "合成样本第二段。",
            ],
        )
    )
    assert passed.raw_status == "processed"
    assert passed.event_id == event_id
    assert passed.pending_progress is not None
    second_progress = passed.pending_progress
    assert second_progress.is_initial is False
    assert second_progress.action == "approve"
    assert second_progress.stage == 3
    assert second_progress.news_at == passed_at
    assert second_progress.news_at != fetched_late
    assert second_progress.change_note == "表决通过"

    # 晚抓取同一通过稿：同一 URL 同正文，不新增版本、不刷新发布时间或抓取时间。
    refetch = await service.ingest_article(
        _article(
            second_source,
            url="https://fixtures.example.test/bill/passed",
            title="东京议会表决通过交通法案",
            published_at=passed_at,
            fetched_at=t0 + timedelta(hours=12),
            paragraphs=[
                "东京议会表决通过该交通法案，合成样本。",
                "法案将提交合成市长签署。",
                "合成样本第二段。",
            ],
        )
    )
    assert refetch.raw_status == "dedup_merged"
    assert refetch.created_version is False
    assert refetch.pending_progress is None

    async with session_factory() as session:
        event = await session.get(Event, event_id)
        assert event is not None
        # M1-04 不写占位摘要/EventVersion：正式进展与 latest_news_at 由 M1-05 发布时推进。
        assert event.current_version_no == 0
        assert event.latest_news_at == t0
        assert event.first_published_at == t0
        assert event.independent_source_groups == 2
        passed_article = await session.get(Article, passed.article_id)
        assert passed_article is not None
        assert passed_article.published_at == passed_at
        assert passed_article.fetched_at == fetched_late
        versions = (
            await session.execute(
                select(ArticleVersion).where(ArticleVersion.article_id == passed.article_id)
            )
        ).scalars().all()
        assert len(versions) == 1


async def test_only_nationality_is_skipped_but_a_real_location_is_included(
    session_factory,
) -> None:
    service = DedupClusterService(session_factory)
    source = await _create_source(session_factory, "Synthetic Region Wire")
    excluded = await service.ingest_article(
        _article(
            source,
            url="https://fixtures.example.test/region/nationality-only",
            title="美国公民被捕",
            published_at=BASE,
            paragraphs=[
                "一名美国公民因涉嫌合成盗窃案被捕。",
                "合成案件仍在调查中。",
                "合成样本正文。",
            ],
            metadata={"nationality": "US"},
        )
    )
    assert excluded.raw_status == "skipped_region"
    assert excluded.skip_reason == "region:nationality_only"
    assert excluded.article_id is None
    assert excluded.event_id is None

    included = await service.ingest_article(
        _article(
            source,
            url="https://fixtures.example.test/region/tokyo-us-national",
            title="美国公民在东京被捕",
            published_at=BASE + timedelta(minutes=10),
            paragraphs=[
                "一名美国公民在东京因涉嫌合成案件被捕。",
                "东京合成警方表示案件仍在调查中。",
                "合成样本正文。",
            ],
            metadata={"nationality": "US"},
        )
    )
    assert included.raw_status == "processed"
    assert included.event_id is not None
    async with session_factory() as session:
        event = await session.get(Event, included.event_id)
        assert event is not None
        assert event.region == "asia"
        assert event.location_label == "东京"


async def test_mismerged_event_can_be_split_and_old_link_resolves(session_factory) -> None:
    service = DedupClusterService(session_factory)
    source = await _create_source(session_factory, "Synthetic Quake Wire")
    first = await service.ingest_article(
        _article(
            source,
            url="https://fixtures.example.test/quakes/split-a",
            title="东京地震报告",
            published_at=BASE,
            paragraphs=[
                "东京北部发生里氏五点零级地震，震源深度十公里。",
                "合成地震样本甲，仅用于测试。",
                "第一份合成正文。",
            ],
            external_key="quake-A",
            source_item_id="quake-A",
        )
    )
    keyless = await service.ingest_article(
        _article(
            source,
            url="https://fixtures.example.test/quakes/split-b",
            title="东京地震报告",
            published_at=BASE + timedelta(minutes=15),
            paragraphs=[
                "东京南部记录到一次合成地震活动，相关数据仍在核对。",
                "合成研究机构发布了另一组完全不同的观测段落。",
                "第二份合成正文，地点与动作相似但事实不同。",
            ],
            source_item_id="split-b-keyless",
        )
    )
    assert keyless.raw_status == "processed"
    assert keyless.event_id == first.event_id

    # 后续材料补上不同的地震编号：自动拆分并保留旧事件链接可解析。
    corrected = await service.ingest_article(
        _article(
            source,
            url="https://fixtures.example.test/quakes/split-b",
            title="东京地震报告",
            published_at=BASE + timedelta(minutes=15),
            paragraphs=[
                "东京南部记录到一次合成地震活动，相关数据仍在核对。",
                "合成研究机构发布了另一组完全不同的观测段落。",
                "第二份合成正文，地点与动作相似但事实不同。",
            ],
            external_key="quake-B-2",
            source_item_id="split-b-keyless",
        )
    )
    assert corrected.event_id is not None
    new_event_id = corrected.event_id
    old_event_id = first.event_id
    assert new_event_id != old_event_id

    async with session_factory() as session:
        old_event = await session.get(Event, old_event_id)
        new_event = await session.get(Event, new_event_id)
        assert old_event is not None and new_event is not None
        assert old_event.status == "split"
        assert old_event.split_into_event_ids == [new_event_id]
        assert new_event.status == "active"
        assert new_event.external_event_key == "quake-B-2"
        first_article = await session.get(Article, first.article_id)
        moved_article = await session.get(Article, keyless.article_id)
        assert first_article is not None and first_article.event_id == old_event_id
        assert moved_article is not None and moved_article.event_id == new_event_id
        assert first_article.origin_group_key != moved_article.origin_group_key
    assert await service.resolve_event_target(old_event_id) == new_event_id
