"""同址更正与撤回联动（M1-06）。

- 更正：先在独立事务中停用旧版并清除旧检索向量，再生成新版本摘要；
  模型/摘要失败时旧版保持停推；成功后同事务写入新 EventVersion；
- 严重更正：为已读或已收到该事件的成员写入单列 user_correction_notices，重跑幂等；
- 撤回：清空该报道全部历史正文块、停用其 EventVersion 并清空检索向量；
  若同事件仍有其他合规全文来源，改用其摘要重建 EventVersion；最后一个来源撤回时
  事件置 retracted 并写入撤回说明。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.content import (
    Article,
    ArticleSummary,
    ArticleVersion,
    Event,
    EventVersion,
    Source,
)
from app.db.models.edition import UserCorrectionNotice, UserEventDelivery
from app.db.models.user import UserEventRead

logger = logging.getLogger("jw.retraction")

UTC = timezone.utc

_RETRACTION_PATTERNS = (
    re.compile(r"(?:本文|该报道|此稿|该稿|本报道)\s*(?:已|被)?\s*撤回"),
    re.compile(r"撤稿声明|撤回声明"),
    re.compile(r"(?:this\s+)?(?:article|story|report)\s+(?:has\s+been|was)\s+(?:retracted|withdrawn|removed)", re.IGNORECASE),
    re.compile(r"\bretracted\s+by\s+the\s+publisher\b", re.IGNORECASE),
)
_MAJOR_CORRECTION_RE = re.compile(r"重大更正|严重更正|major\s+correction", re.IGNORECASE)
_CORRECTION_RE = re.compile(r"更正|修正|correction|editor'?s\s+note|更新说明|updated", re.IGNORECASE)


def detect_retraction_notice(text: str | None) -> str | None:
    """识别发布方撤稿声明；识别不到返回 None。"""
    if not text:
        return None
    for pattern in _RETRACTION_PATTERNS:
        match = pattern.search(text)
        if match:
            value = re.sub(r"\s+", " ", match.group(0)).strip()
            return value or "source_retracted"
    return None


def detect_correction_markers(text: str | None) -> tuple[bool, bool, str | None]:
    """返回 (is_correction, is_major, note)。"""
    if not text:
        return False, False, None
    major = _MAJOR_CORRECTION_RE.search(text)
    if major:
        return True, True, "重大更正"
    correction = _CORRECTION_RE.search(text)
    if correction:
        return True, False, "发布方更正"
    return False, False, None


@dataclass(slots=True)
class CorrectionOutcome:
    status: str
    event_id: int | None = None
    event_version_id: int | None = None
    summary_id: int | None = None
    old_versions_disabled: int = 0
    notices_created: int = 0
    recipients: int = 0
    reason: str | None = None
    reasons: list[str] = field(default_factory=list)


@dataclass(slots=True)
class RetractionOutcome:
    status: str
    event_id: int | None = None
    replacement_event_version_id: int | None = None
    disabled_event_versions: int = 0
    reason: str | None = None


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class RetractionSyncService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        settings=None,
        summary_service=None,
        clock=utcnow,
    ) -> None:
        self.session_factory = session_factory
        if settings is None:
            from app.config import get_settings

            settings = get_settings()
        self.settings = settings
        self._summary_service = summary_service
        self.clock = clock

    @property
    def summary_service(self):
        if self._summary_service is None:
            from app.ingestion.summary_service import build_summary_service

            self._summary_service = build_summary_service(
                self.session_factory, self.settings
            )
        return self._summary_service

    async def _lock_event(self, session: AsyncSession, event_id: int) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:name))"),
            {"name": f"jw:event:{event_id}"},
        )

    @staticmethod
    def _search_text(
        summary: ArticleSummary,
        event: Event,
        source: Source,
        version: ArticleVersion,
        change_note: str | None,
    ) -> str:
        return " ".join(
            part
            for part in (
                summary.headline_zh,
                summary.summary_zh,
                event.location_label,
                event.external_event_key or "",
                str(event.competition_year or ""),
                change_note or "",
                source.name,
                version.title_original,
            )
            if part
        )

    @staticmethod
    def _notice_text(
        article: Article,
        version: ArticleVersion,
        new_event_version: EventVersion,
        notice: str | None,
    ) -> str:
        base = version.correction_note or notice or "发布方已更正该报道。"
        title = (version.title_original or article.canonical_url or "")[:60]
        text_value = f"严重更正：{title} 已更新。{base}"
        return text_value[:240]

    async def _create_major_notices(
        self,
        session: AsyncSession,
        *,
        event: Event,
        article: Article,
        version: ArticleVersion,
        new_event_version: EventVersion,
        now: datetime,
        notice: str | None = None,
    ) -> tuple[int, int]:
        read_users = set(
            (
                await session.execute(
                    select(UserEventRead.user_id).where(UserEventRead.event_id == event.id)
                )
            ).scalars().all()
        )
        delivered_users = set(
            (
                await session.execute(
                    select(UserEventDelivery.user_id)
                    .join(
                        EventVersion,
                        EventVersion.id == UserEventDelivery.event_version_id,
                    )
                    .where(EventVersion.event_id == event.id)
                )
            ).scalars().all()
        )
        recipients = sorted(read_users | delivered_users)
        created = 0
        notice_text = self._notice_text(article, version, new_event_version, notice)
        for user_id in recipients:
            existing = await session.scalar(
                select(UserCorrectionNotice.id)
                .where(
                    UserCorrectionNotice.user_id == user_id,
                    UserCorrectionNotice.event_id == event.id,
                    UserCorrectionNotice.new_event_version_id == new_event_version.id,
                    UserCorrectionNotice.is_major.is_(True),
                )
                .limit(1)
            )
            if existing is not None:
                continue
            session.add(
                UserCorrectionNotice(
                    user_id=int(user_id),
                    event_id=int(event.id),
                    new_event_version_id=int(new_event_version.id),
                    edition_id=None,
                    notice_text=notice_text,
                    is_major=True,
                    acknowledged_at=None,
                    created_at=now,
                )
            )
            created += 1
        return created, len(recipients)

    async def _finalize_correction(
        self,
        *,
        article_id: int,
        new_version_id: int,
        summary_id: int,
        is_major: bool,
        anchor_news_at: datetime,
        anchor_occurred_at: datetime | None,
        anchor_change_note: str | None,
        now: datetime,
        notice: str | None = None,
    ) -> CorrectionOutcome:
        async with self.session_factory() as session:
            async with session.begin():
                article = await session.get(Article, article_id)
                if article is None:
                    raise ValueError("article_not_found")
                await self._lock_event(session, int(article.event_id))
                event = await session.get(Event, int(article.event_id))
                version = await session.get(ArticleVersion, new_version_id)
                summary = await session.get(ArticleSummary, summary_id)
                source = await session.get(Source, int(article.source_id))
                if event is None or version is None or summary is None or source is None:
                    raise ValueError("correction_graph_missing")

                existing = (
                    await session.execute(
                        select(EventVersion)
                        .where(
                            EventVersion.event_id == event.id,
                            EventVersion.primary_article_version_id == version.id,
                            EventVersion.is_eligible_for_push.is_(True),
                        )
                        .order_by(EventVersion.version_no.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                created = False
                if existing is not None:
                    event_version = existing
                    if is_major and not event_version.is_major_correction:
                        event_version.is_major_correction = True
                        event_version.summarized_at = now
                else:
                    max_version_no = await session.scalar(
                        select(func.coalesce(func.max(EventVersion.version_no), 0)).where(
                            EventVersion.event_id == event.id
                        )
                    )
                    version_no = int(max_version_no or 0) + 1
                    search_text = self._search_text(
                        summary, event, source, version, anchor_change_note
                    )
                    event_version = EventVersion(
                        event_id=event.id,
                        version_no=version_no,
                        primary_article_version_id=int(version.id),
                        primary_summary_id=int(summary.id),
                        headline_zh=summary.headline_zh[:120],
                        summary_zh=summary.summary_zh,
                        change_note=(
                            anchor_change_note[:120] if anchor_change_note else None
                        ),
                        is_major_correction=bool(is_major),
                        occurred_at=anchor_occurred_at or article.occurred_at,
                        news_at=anchor_news_at.astimezone(UTC),
                        summarized_at=now,
                        search_vector=func.to_tsvector("simple", search_text),
                        is_eligible_for_push=True,
                    )
                    session.add(event_version)
                    await session.flush()
                    created = True
                event.current_version_no = int(event_version.version_no)
                event.status = "corrected"
                if event.latest_news_at is None or anchor_news_at > event.latest_news_at:
                    event.latest_news_at = anchor_news_at.astimezone(UTC)
                event.updated_at = now
                notices_created = 0
                recipients = 0
                if is_major:
                    notices_created, recipients = await self._create_major_notices(
                        session,
                        event=event,
                        article=article,
                        version=version,
                        new_event_version=event_version,
                        now=now,
                        notice=notice,
                    )
                await session.flush()
        return CorrectionOutcome(
            status="corrected",
            event_id=int(event.id),
            event_version_id=int(event_version.id),
            summary_id=int(summary.id),
            notices_created=notices_created,
            recipients=recipients,
            reason=None if created else "existing_version_reused",
        )

    async def handle_correction(
        self,
        article_id: int,
        new_version: ArticleVersion | int,
        is_major: bool = False,
        *,
        now: datetime | None = None,
        correction_note: str | None = None,
    ) -> CorrectionOutcome:
        now_value = (now or self.clock()).astimezone(UTC)
        version_id = (
            int(new_version.id)
            if isinstance(new_version, ArticleVersion)
            else int(new_version)
        )
        old_disabled = 0
        anchor_news_at: datetime
        anchor_occurred_at: datetime | None
        anchor_change_note: str | None
        event_id: int

        # 第一阶段：先停用旧版（提交后再生成摘要），模型中断也不会继续推旧版。
        async with self.session_factory() as session:
            async with session.begin():
                article = await session.get(Article, article_id)
                if article is None:
                    raise ValueError("article_not_found")
                event_id = int(article.event_id)
                await self._lock_event(session, event_id)
                article = await session.get(Article, article_id)
                event = await session.get(Event, event_id)
                version = await session.get(ArticleVersion, version_id)
                if article is None or event is None or version is None:
                    raise ValueError("correction_graph_missing")
                if version.article_id != article.id:
                    raise ValueError("correction_version_article_mismatch")
                if version.version_no > article.current_version_no:
                    raise ValueError("correction_version_not_current")
                if version.version_no < article.current_version_no:
                    raise ValueError("stale_correction_version")
                if article.display_status != "full":
                    raise ValueError("article_not_full")
                if not version.body_text_hash or not version.body_blocks_json:
                    raise ValueError("correction_version_body_empty")

                latest = (
                    await session.execute(
                        select(EventVersion)
                        .where(EventVersion.event_id == event.id)
                        .order_by(EventVersion.version_no.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                anchor_news_at = (
                    latest.news_at if latest is not None else article.published_at
                )
                anchor_occurred_at = (
                    latest.occurred_at if latest is not None else article.occurred_at
                )
                anchor_change_note = latest.change_note if latest is not None else None
                old_versions = (
                    await session.execute(
                        select(ArticleVersion.id).where(
                            ArticleVersion.article_id == article.id,
                            ArticleVersion.version_no < version.version_no,
                        )
                    )
                ).scalars().all()
                if old_versions:
                    old_event_versions = (
                        await session.execute(
                            select(EventVersion).where(
                                EventVersion.event_id == event.id,
                                EventVersion.primary_article_version_id.in_(old_versions),
                            )
                        )
                    ).scalars().all()
                    for old_event_version in old_event_versions:
                        if old_event_version.is_eligible_for_push:
                            old_disabled += 1
                        old_event_version.is_eligible_for_push = False
                        old_event_version.search_vector = None
                article.current_version_no = int(version.version_no)
                article.display_status = "full"
                event.updated_at = now_value

        summary_outcome = await self.summary_service.get_or_generate_article_summary(
            article_id, version_id, now=now_value
        )
        if summary_outcome.summary_id is None:
            return CorrectionOutcome(
                status="summary_failed",
                event_id=event_id,
                old_versions_disabled=old_disabled,
                reason=summary_outcome.reason or summary_outcome.status,
                reasons=list(summary_outcome.reasons),
            )
        outcome = await self._finalize_correction(
            article_id=article_id,
            new_version_id=version_id,
            summary_id=int(summary_outcome.summary_id),
            is_major=bool(is_major),
            anchor_news_at=anchor_news_at,
            anchor_occurred_at=anchor_occurred_at,
            anchor_change_note=anchor_change_note,
            now=now_value,
            notice=correction_note,
        )
        outcome.old_versions_disabled = old_disabled
        return outcome

    async def _valid_alternative_candidates(
        self, session: AsyncSession, event_id: int, exclude_article_id: int
    ) -> list[tuple[Article, ArticleVersion, Source]]:
        from app.ingestion.summary_service import verify_license_reason

        rows = (
            await session.execute(
                select(Article, ArticleVersion, Source)
                .join(
                    ArticleVersion,
                    (ArticleVersion.article_id == Article.id)
                    & (ArticleVersion.version_no == Article.current_version_no),
                )
                .join(Source, Source.id == Article.source_id)
                .where(
                    Article.event_id == event_id,
                    Article.id != exclude_article_id,
                    Article.display_status == "full",
                )
                .order_by(Article.published_at.asc(), Article.id.asc())
            )
        ).all()
        candidates: list[tuple[Article, ArticleVersion, Source]] = []
        for article, version, source in rows:
            ok, _reason = verify_license_reason(source, article, version)
            if ok:
                candidates.append((article, version, source))
        return candidates

    async def mark_retracted(
        self,
        article_id: int,
        notice: str = "source_retracted",
        *,
        now: datetime | None = None,
    ) -> RetractionOutcome:
        now_value = (now or self.clock()).astimezone(UTC)
        disabled = 0
        anchor_news_at: datetime | None = None
        anchor_occurred_at: datetime | None = None
        anchor_change_note: str | None = None
        event_id: int

        # 第一阶段：清空该报道历史正文，停用其 EventVersion 并清空检索向量。
        async with self.session_factory() as session:
            async with session.begin():
                article = await session.get(Article, article_id)
                if article is None:
                    raise ValueError("article_not_found")
                event_id = int(article.event_id)
                await self._lock_event(session, event_id)
                article = await session.get(Article, article_id)
                event = await session.get(Event, event_id)
                if article is None or event is None:
                    raise ValueError("retraction_graph_missing")
                latest = (
                    await session.execute(
                        select(EventVersion)
                        .where(EventVersion.event_id == event.id)
                        .order_by(EventVersion.version_no.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                anchor_news_at = (
                    latest.news_at if latest is not None else article.published_at
                )
                anchor_occurred_at = (
                    latest.occurred_at if latest is not None else article.occurred_at
                )
                anchor_change_note = latest.change_note if latest is not None else None
                versions = (
                    await session.execute(
                        select(ArticleVersion).where(
                            ArticleVersion.article_id == article.id
                        )
                    )
                ).scalars().all()
                version_ids = [int(version.id) for version in versions]
                for version in versions:
                    version.body_blocks_json = None
                if version_ids:
                    event_versions = (
                        await session.execute(
                            select(EventVersion).where(
                                EventVersion.event_id == event.id,
                                EventVersion.primary_article_version_id.in_(version_ids),
                            )
                        )
                    ).scalars().all()
                    for event_version in event_versions:
                        if event_version.is_eligible_for_push:
                            disabled += 1
                        event_version.is_eligible_for_push = False
                        event_version.search_vector = None
                article.display_status = "retracted"
                article.retracted_at = now_value
                article.last_rechecked_at = now_value
                article.recheck_until = None

        # 第二阶段：查找仍有效的其他合规全文来源。
        async with self.session_factory() as session:
            candidates = await self._valid_alternative_candidates(
                session, event_id, article_id
            )
        chosen = None
        for candidate_article, candidate_version, candidate_source in candidates:
            async with self.session_factory() as session:
                summary = (
                    await session.execute(
                        select(ArticleSummary)
                        .where(ArticleSummary.article_version_id == candidate_version.id)
                        .order_by(ArticleSummary.id.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
            if summary is not None:
                chosen = (candidate_article, candidate_version, candidate_source, summary)
                break
        if chosen is None and candidates:
            # 有合规全文来源但尚无摘要：尝试按 M1-05 规则独立生成（模型中断不影响其他来源保留）。
            for candidate_article, candidate_version, candidate_source in candidates:
                outcome = await self.summary_service.get_or_generate_article_summary(
                    int(candidate_article.id),
                    int(candidate_version.id),
                    now=now_value,
                )
                if outcome.summary_id is not None:
                    async with self.session_factory() as session:
                        summary = await session.get(
                            ArticleSummary, int(outcome.summary_id)
                        )
                    if summary is not None:
                        chosen = (
                            candidate_article,
                            candidate_version,
                            candidate_source,
                            summary,
                        )
                        break

        async with self.session_factory() as session:
            async with session.begin():
                await self._lock_event(session, event_id)
                event = await session.get(Event, event_id)
                if event is None:
                    raise ValueError("retraction_graph_missing")
                if chosen is not None:
                    (
                        candidate_article,
                        candidate_version,
                        candidate_source,
                        candidate_summary,
                    ) = chosen
                    # 复用已存在且仍有效的替换版本，避免重跑重复建版。
                    replacement = (
                        await session.execute(
                            select(EventVersion)
                            .where(
                                EventVersion.event_id == event.id,
                                EventVersion.primary_article_version_id
                                == candidate_version.id,
                                EventVersion.news_at == anchor_news_at,
                                EventVersion.primary_summary_id == candidate_summary.id,
                                EventVersion.is_eligible_for_push.is_(True),
                            )
                            .order_by(EventVersion.version_no.desc())
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if replacement is None:
                        max_version_no = await session.scalar(
                            select(func.coalesce(func.max(EventVersion.version_no), 0)).where(
                                EventVersion.event_id == event.id
                            )
                        )
                        search_text = self._search_text(
                            candidate_summary,
                            event,
                            candidate_source,
                            candidate_version,
                            anchor_change_note,
                        )
                        replacement = EventVersion(
                            event_id=event.id,
                            version_no=int(max_version_no or 0) + 1,
                            primary_article_version_id=int(candidate_version.id),
                            primary_summary_id=int(candidate_summary.id),
                            headline_zh=candidate_summary.headline_zh[:120],
                            summary_zh=candidate_summary.summary_zh,
                            change_note=(
                                anchor_change_note[:120] if anchor_change_note else None
                            ),
                            is_major_correction=False,
                            occurred_at=anchor_occurred_at or candidate_article.occurred_at,
                            news_at=(anchor_news_at or candidate_article.published_at).astimezone(UTC),
                            summarized_at=now_value,
                            search_vector=func.to_tsvector("simple", search_text),
                            is_eligible_for_push=True,
                        )
                        session.add(replacement)
                        await session.flush()
                    event.current_version_no = int(replacement.version_no)
                    event.status = "active"
                    event.retraction_notice = None
                    if anchor_news_at is not None and (
                        event.latest_news_at is None
                        or anchor_news_at > event.latest_news_at
                    ):
                        event.latest_news_at = anchor_news_at.astimezone(UTC)
                    event.updated_at = now_value
                    await session.flush()
                    return RetractionOutcome(
                        status="source_retracted_with_alternative",
                        event_id=int(event.id),
                        replacement_event_version_id=int(replacement.id),
                        disabled_event_versions=disabled,
                    )

                if candidates:
                    # 仍有合规全文来源但摘要暂不可用：事件保持非撤回，旧版本已停推。
                    event.status = "active"
                    event.retraction_notice = None
                    event.updated_at = now_value
                    return RetractionOutcome(
                        status="source_retracted_alternative_pending_summary",
                        event_id=int(event.id),
                        disabled_event_versions=disabled,
                        reason="alternative_summary_unavailable",
                    )

                # 最后一个合规全文来源已撤回：事件只保留撤回说明。
                all_event_versions = (
                    await session.execute(
                        select(EventVersion).where(EventVersion.event_id == event.id)
                    )
                ).scalars().all()
                for event_version in all_event_versions:
                    if event_version.is_eligible_for_push:
                        disabled += 1
                    event_version.is_eligible_for_push = False
                    event_version.search_vector = None
                event.status = "retracted"
                event.retraction_notice = (notice or "source_retracted")[:2000]
                event.updated_at = now_value
                await session.flush()
                return RetractionOutcome(
                    status="event_retracted",
                    event_id=int(event.id),
                    replacement_event_version_id=None,
                    disabled_event_versions=disabled,
                )
