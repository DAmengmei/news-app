"""同版摘要绑定、许可/版本核验、缓存复用与正式 EventVersion 原子发布（M1-05）。

- 摘要永远绑定到具体的 ``article_version``；同源同文（origin_group + body_hash +
  prompt_version）跨版本/跨成员复用缓存，不按成员重复调用模型；
- 同一缓存键以 PostgreSQL 咨询锁串行化，避免并发成员请求重复生成；
- 调用前预算预占、调用后按真实 Token 结算；失败释放预占；
- 摘要、主引用（EventVersion）与检索向量在同一数据库事务写入；失败不落占位摘要。
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Sequence

from sqlalchemy import and_, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.content import (
    Article,
    ArticleSummary,
    ArticleVersion,
    Event,
    EventVersion,
    Source,
)
from app.ingestion.budget_controller import (
    BudgetLedgerError,
    BudgetStatus,
    MonthlyBudgetController,
    utcnow,
)
from app.ingestion.dedup_cluster import (
    PendingProgress,
    body_text,
    body_text_hash,
    extract_action,
)
from app.ingestion.llm_client import (
    LLMConfigurationError,
    LLMError,
    SummaryDraft,
    SummaryLLMClient,
    SummaryRequest,
    build_llm_client,
    extract_speakers,
    has_dispute_markers,
    infer_competition_scope,
    summary_char_count,
)
from app.services.entity_normalizer import normalize_text

logger = logging.getLogger("jw.summary")

UTC = timezone.utc
PROMPT_TEMPLATE_VERSION = "summary_v1"
_PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "summary_v1.txt"


@lru_cache(maxsize=1)
def load_prompt_template() -> str:
    return _PROMPT_PATH.read_text(encoding="utf-8")


@dataclass(slots=True)
class ValidationResult:
    ok: bool
    reasons: list[str] = field(default_factory=list)


@dataclass(slots=True)
class SummaryOutcome:
    status: str
    reason: str | None = None
    reasons: list[str] = field(default_factory=list)
    summary_id: int | None = None
    event_version_id: int | None = None
    article_id: int | None = None
    article_version_id: int | None = None
    cache_key: str | None = None
    cache_hit: bool = False
    headline_zh: str | None = None
    summary_zh: str | None = None
    model_name: str | None = None
    budget_status: BudgetStatus | None = None
    error: str | None = None


@dataclass(slots=True)
class _GenerationResult:
    draft: SummaryDraft | None = None
    outcome: SummaryOutcome | None = None


# ── 绑定与许可核验 ─────────────────────────────────────────────────────────
def verify_article_binding_reason(
    article: Article | None, version: ArticleVersion | None
) -> tuple[bool, str | None]:
    if article is None or version is None:
        return False, "missing_article_or_version"
    if version.article_id != article.id:
        return False, "article_version_mismatch"
    if version.version_no != article.current_version_no:
        return False, "stale_version"
    canonical = (article.canonical_url or "").strip()
    if not canonical:
        return False, "canonical_url_missing"
    if hashlib.sha256(canonical.encode("utf-8")).hexdigest() != (article.url_hash or ""):
        return False, "canonical_url_hash_mismatch"
    blocks = version.body_blocks_json or []
    computed = body_text_hash(blocks)
    if not version.body_text_hash or not computed:
        return False, "body_hash_missing"
    if computed != version.body_text_hash:
        return False, "body_hash_mismatch"
    if not body_text(blocks).strip():
        return False, "empty_body"
    return True, None


def verify_article_binding(article: Article | None, version: ArticleVersion | None) -> bool:
    return verify_article_binding_reason(article, version)[0]


def verify_license_reason(
    source: Source | None, article: Article | None, version: ArticleVersion | None
) -> tuple[bool, str | None]:
    if source is None or article is None or version is None:
        return False, "missing_article_or_source"
    if not source.allow_fetch:
        return False, "allow_fetch_false"
    if not source.allow_summary:
        return False, "allow_summary_false"
    if not source.allow_distribution:
        return False, "allow_distribution_false"
    if source.display_mode != "full":
        return False, "display_mode_not_full"
    if article.display_status != "full":
        return False, "display_status_not_full"
    snapshot = version.license_snapshot or {}
    if snapshot.get("third_party_exception") is True:
        return False, "third_party_exception"
    for key in ("allow_fetch", "allow_summary", "allow_distribution"):
        if key in snapshot and snapshot.get(key) is False:
            return False, f"license_snapshot_{key}_false"
    if snapshot.get("display_mode") and snapshot.get("display_mode") != "full":
        return False, "license_snapshot_display_mode_not_full"
    return True, None


def summary_cache_key(
    origin_group_key: str, body_hash: str, prompt_version: str = PROMPT_TEMPLATE_VERSION
) -> str:
    payload = f"{origin_group_key}{body_hash}{prompt_version}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _summary_body_text(blocks: Sequence[dict[str, Any]] | None) -> str:
    """摘要输入正文：排除一级标题（报道标题已单独传入），保留段落/引用/小标题。"""
    parts: list[str] = []
    for block in blocks or []:
        if not isinstance(block, dict):
            continue
        block_type = str(block.get("type") or "")
        if block_type in {"paragraph", "quote"} or (
            block_type == "heading" and str(block.get("level")) != "1"
        ):
            text = str(block.get("text") or "").strip()
            if text:
                parts.append(text)
    return "\n".join(parts)


# ── 摘要校验 ───────────────────────────────────────────────────────────────
_FULL_DATE_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_MD_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_UNIT_PATTERN = (
    r"(?:%|％|级|公里|千米|米|人|元|美元|欧元|岁|天|小时|分钟|次|架|辆|吨|万|亿|个|项|场|分|秒)"
)
_PAIR_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(" + _UNIT_PATTERN + r")")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")

_MODAL_TERMS = (
    "可能",
    "预计",
    "预期",
    "计划",
    "拟",
    "若",
    "如果",
    "尚需",
    "有待",
    "取决于",
    "前提",
)
_ESCALATION_TERMS = (
    "已生效",
    "正式生效",
    "已经生效",
    "已通过",
    "已确认",
    "确定实施",
    "必然",
    "肯定",
)


def _parse_dates(text: str) -> tuple[set[tuple[int, int, int]], set[tuple[int, int]]]:
    full: set[tuple[int, int, int]] = set()
    partial: set[tuple[int, int]] = set()
    for match in _FULL_DATE_RE.finditer(text):
        full.add((int(match.group(1)), int(match.group(2)), int(match.group(3))))
    for match in _ISO_DATE_RE.finditer(text):
        full.add((int(match.group(1)), int(match.group(2)), int(match.group(3))))
    for match in _MD_DATE_RE.finditer(text):
        partial.add((int(match.group(1)), int(match.group(2))))
    return full, partial


def _strip_dates(text: str) -> str:
    text = _FULL_DATE_RE.sub(" ", text)
    text = _ISO_DATE_RE.sub(" ", text)
    text = _MD_DATE_RE.sub(" ", text)
    return text


def _normalize_unit(unit: str) -> str:
    return "%" if unit == "％" else unit


def _number_facts(text: str) -> tuple[set[tuple[str, str]], set[str]]:
    pairs = {
        (match.group(1), _normalize_unit(match.group(2)))
        for match in _PAIR_RE.finditer(text)
    }
    stripped = _PAIR_RE.sub(" ", text)
    numbers = set(_NUMBER_RE.findall(stripped))
    return pairs, numbers


def validate_summary_draft(draft: SummaryDraft, request: SummaryRequest) -> ValidationResult:
    reasons: list[str] = []
    summary = (draft.summary_zh or "").strip()
    headline = (draft.headline_zh or "").strip()
    if not headline or len(headline) > 120:
        reasons.append("invalid_headline")
    length = summary_char_count(summary)
    if not (60 <= length <= 120):
        reasons.append(f"invalid_length:{length}")

    summary_norm = normalize_text(summary)
    source_text = request.source_text
    source_norm = normalize_text(source_text)

    if request.source_name and normalize_text(request.source_name) not in summary_norm:
        reasons.append("missing_publisher")
    if request.location_label and normalize_text(request.location_label) not in summary_norm:
        reasons.append("missing_location")

    # 时间：摘要必须含日期，且日期须为发布/发生日期或原文出现过的日期。
    published_date = request.published_at.astimezone(UTC).date()
    allowed_full: set[tuple[int, int, int]] = {
        (published_date.year, published_date.month, published_date.day)
    }
    allowed_partial: set[tuple[int, int]] = {
        (published_date.month, published_date.day)
    }
    if request.occurred_at is not None:
        occurred_date = request.occurred_at.astimezone(UTC).date()
        allowed_full.add((occurred_date.year, occurred_date.month, occurred_date.day))
        allowed_partial.add((occurred_date.month, occurred_date.day))
    source_full, source_partial = _parse_dates(source_text)
    allowed_full |= source_full
    allowed_partial |= source_partial
    allowed_partial |= {(year_month_day[1], year_month_day[2]) for year_month_day in allowed_full}
    summary_full, summary_partial = _parse_dates(summary)
    if not summary_full and not summary_partial:
        reasons.append("missing_time")
    for date_value in summary_full:
        if date_value not in allowed_full:
            reasons.append(f"unsupported_date:{date_value[0]:04d}-{date_value[1]:02d}-{date_value[2]:02d}")
    for month_day in summary_partial:
        if month_day not in allowed_partial:
            reasons.append(f"unsupported_date:{month_day[0]:02d}-{month_day[1]:02d}")

    # 数字与单位：摘要中的数字/单位必须能在原文（或已校验日期）中找到依据。
    summary_for_numbers = _strip_dates(summary)
    source_for_numbers = _strip_dates(source_text)
    source_pairs, source_numbers = _number_facts(source_for_numbers)
    summary_pairs, summary_numbers = _number_facts(summary_for_numbers)
    for pair in summary_pairs:
        if pair not in source_pairs:
            reasons.append(f"unsupported_number_unit:{pair[0]}{pair[1]}")
    for number in summary_numbers:
        if number not in source_numbers:
            reasons.append(f"unsupported_number:{number}")

    # 条件与确定性措辞：不得把原文的“拟/可能/尚需”升级为“已生效/必然”等。
    for term in _MODAL_TERMS:
        if term in summary_norm and term not in source_norm:
            reasons.append(f"unsupported_condition:{term}")
    for term in _ESCALATION_TERMS:
        if term in summary_norm and term not in source_norm:
            reasons.append(f"unsupported_certainty:{term}")

    # 访谈：必须标注发言人归属。
    if request.content_type == "interview":
        speakers = extract_speakers(source_text)
        if speakers and not any(normalize_text(speaker) in summary_norm for speaker in speakers):
            reasons.append("missing_speaker_attribution")
        if not re.search(r"表示|称|指出|认为|说|\bsaid\b|\bstated\b|\btold\b", summary):
            reasons.append("missing_speaker_attribution")

    # 研究论文：必须保留局限，且原文确实提到了局限/尚需。
    if request.content_type == "paper":
        if not re.search(r"局限|limitation", summary, re.IGNORECASE):
            reasons.append("missing_limitation")
        if not re.search(r"局限|limitation", source_text, re.IGNORECASE):
            reasons.append("source_has_no_limitation")

    # 体育：严格区分单场与系列赛；原文给定时不得写反。
    if request.category_id == 2:
        scope = infer_competition_scope(source_text)
        if not ("单场" in summary or "系列赛" in summary):
            reasons.append("missing_competition_scope")
        elif scope is not None and scope not in summary:
            reasons.append("competition_scope_mismatch")

    # 争议说法：必须有归属结构化输出，且发言人须可在原文中找到并出现在摘要中。
    if has_dispute_markers(source_text):
        claims = draft.disputed_claims_json or []
        if not claims:
            reasons.append("missing_disputed_claims")
        for item in claims:
            if not isinstance(item, dict):
                reasons.append("invalid_disputed_claim")
                continue
            speaker = str(item.get("speaker") or "").strip()
            claim = str(item.get("claim") or "").strip()
            if not speaker or not claim:
                reasons.append("invalid_disputed_claim")
                continue
            if normalize_text(speaker) not in source_norm:
                reasons.append(f"unsupported_speaker:{speaker}")
            if normalize_text(speaker) not in summary_norm:
                reasons.append(f"disputed_speaker_not_in_summary:{speaker}")

    return ValidationResult(ok=not reasons, reasons=reasons)


# ── 服务 ───────────────────────────────────────────────────────────────────
class SummaryService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        settings,
        llm_client: SummaryLLMClient | None = None,
        prompt_template: str | None = None,
        clock=utcnow,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.llm_client = llm_client or build_llm_client(settings)
        self.prompt_template = prompt_template or load_prompt_template()
        self.prompt_version = PROMPT_TEMPLATE_VERSION
        self.max_output_tokens = int(getattr(settings, "llm_max_output_tokens", 220))
        self.clock = clock
        self.budget = MonthlyBudgetController(
            session_factory, settings=settings, clock=clock
        )

    # -- 内部工具 ---------------------------------------------------------
    async def _acquire_summary_lock(self, session: AsyncSession, cache_key: str) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:name))"),
            {"name": f"jw:summary:{cache_key}"},
        )

    def _build_request(
        self,
        event: Event,
        article: Article,
        version: ArticleVersion,
        source: Source,
        *,
        change_note: str | None,
    ) -> SummaryRequest:
        return SummaryRequest(
            source_name=source.name,
            title=version.title_original,
            body_text=_summary_body_text(version.body_blocks_json or []),
            published_at=article.published_at,
            occurred_at=article.occurred_at,
            location_label=event.location_label,
            content_type=event.content_type,
            category_id=event.primary_category_id,
            change_note=change_note,
            statement_kind=article.statement_kind,
            prompt_template=self.prompt_template,
            prompt_version=self.prompt_version,
        )

    def _estimate_input_tokens(self, request: SummaryRequest) -> int:
        # 以字符数保守估算输入 Token；stub 的实际输入 Token 不超过该估算。
        return max(
            1,
            len(request.title)
            + len(request.body_text)
            + len(request.source_name)
            + len(request.prompt_template)
            + 128,
        )

    async def _generate_with_budget(
        self,
        request: SummaryRequest,
        cache_key: str,
        now: datetime,
    ) -> _GenerationResult:
        estimate_tokens = self._estimate_input_tokens(request)
        estimate_cost = self.budget.summary_cost_estimate(
            estimate_tokens, self.max_output_tokens
        )
        reservation = await self.budget.reserve_cost(
            estimated_cost_cny=estimate_cost,
            ref_id=cache_key,
            cost_category="llm_summary",
            now=now,
        )
        if not reservation.allowed or reservation.reservation_id is None:
            return _GenerationResult(
                outcome=SummaryOutcome(
                    status="blocked_budget",
                    reason=reservation.reason,
                    budget_status=reservation.budget_status,
                )
            )
        reservation_id = reservation.reservation_id
        try:
            draft = await self.llm_client.generate_summary(request)
        except LLMConfigurationError as exc:
            await self._release_reservation_safely(reservation_id)
            return _GenerationResult(
                outcome=SummaryOutcome(
                    status="llm_error",
                    reason="llm_configuration_error",
                    error=str(exc)[:300],
                )
            )
        except Exception as exc:  # noqa: BLE001 - 模型故障按失败返回以便重试/换源
            await self._release_reservation_safely(reservation_id)
            return _GenerationResult(
                outcome=SummaryOutcome(
                    status="llm_error",
                    reason=f"llm_error:{type(exc).__name__}",
                    error=str(exc)[:300],
                )
            )

        validation = validate_summary_draft(draft, request)
        actual_cost = self.budget.actual_llm_cost(draft.input_tokens, draft.output_tokens)
        try:
            await self.budget.settle_cost(
                reservation_id,
                input_tokens=draft.input_tokens,
                output_tokens=draft.output_tokens,
                actual_cost_cny=actual_cost,
                model_name=draft.model_name,
                ref_id=cache_key,
                now=now,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("failed to settle summary cost: %s", type(exc).__name__)
            return _GenerationResult(
                outcome=SummaryOutcome(
                    status="llm_error",
                    reason="budget_settle_failed",
                    error=str(exc)[:300],
                )
            )
        if not validation.ok:
            return _GenerationResult(
                outcome=SummaryOutcome(
                    status="rejected",
                    reason="summary_validation_failed",
                    reasons=validation.reasons,
                    model_name=draft.model_name,
                )
            )
        return _GenerationResult(draft=draft)

    async def _release_reservation_safely(self, reservation_id: int) -> None:
        try:
            await self.budget.release_cost_reservation(reservation_id)
        except Exception as exc:  # noqa: BLE001
            logger.exception("failed to release budget reservation: %s", type(exc).__name__)

    async def _find_summary_for_version(
        self, session: AsyncSession, version_id: int
    ) -> ArticleSummary | None:
        return (
            await session.execute(
                select(ArticleSummary).where(
                    ArticleSummary.article_version_id == version_id,
                    ArticleSummary.prompt_template_version == self.prompt_version,
                )
            )
        ).scalar_one_or_none()

    async def _find_cached_summary(
        self, session: AsyncSession, cache_key: str
    ) -> ArticleSummary | None:
        return (
            await session.execute(
                select(ArticleSummary)
                .where(
                    ArticleSummary.summary_cache_key == cache_key,
                    ArticleSummary.prompt_template_version == self.prompt_version,
                )
                .order_by(ArticleSummary.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()

    async def _add_summary_from_draft(
        self,
        session: AsyncSession,
        *,
        version_id: int,
        cache_key: str,
        draft: SummaryDraft,
        now: datetime,
    ) -> ArticleSummary:
        summary = ArticleSummary(
            article_version_id=version_id,
            prompt_template_version=self.prompt_version,
            summary_cache_key=cache_key,
            headline_zh=(draft.headline_zh or "")[:120] or "(untitled)",
            summary_zh=draft.summary_zh,
            disputed_claims_json=draft.disputed_claims_json,
            model_name=draft.model_name[:64],
            binding_verified_at=now,
            created_at=now,
        )
        session.add(summary)
        await session.flush()
        return summary

    async def _copy_cached_summary(
        self,
        session: AsyncSession,
        *,
        cached: ArticleSummary,
        version_id: int,
        cache_key: str,
        now: datetime,
    ) -> ArticleSummary:
        summary = ArticleSummary(
            article_version_id=version_id,
            prompt_template_version=self.prompt_version,
            summary_cache_key=cache_key,
            headline_zh=cached.headline_zh,
            summary_zh=cached.summary_zh,
            disputed_claims_json=cached.disputed_claims_json,
            model_name=cached.model_name,
            binding_verified_at=now,
            created_at=now,
        )
        session.add(summary)
        await session.flush()
        return summary

    @staticmethod
    def _outcome_from_summary(
        summary: ArticleSummary,
        *,
        status: str,
        cache_key: str,
        cache_hit: bool,
    ) -> SummaryOutcome:
        return SummaryOutcome(
            status=status,
            summary_id=int(summary.id),
            article_version_id=int(summary.article_version_id),
            cache_key=cache_key,
            cache_hit=cache_hit,
            headline_zh=summary.headline_zh,
            summary_zh=summary.summary_zh,
            model_name=summary.model_name,
        )

    # -- 按版本生成/复用摘要 ---------------------------------------------
    async def get_or_generate_article_summary(
        self,
        article_id: int,
        version_id: int,
        *,
        now: datetime | None = None,
    ) -> SummaryOutcome:
        now_value = (now or self.clock()).astimezone(UTC)
        async with self.session_factory() as session:
            async with session.begin():
                article = await session.get(Article, article_id)
                version = await session.get(ArticleVersion, version_id)
                if version is not None and version.article_id != article_id:
                    version = None
                binding_ok, binding_reason = verify_article_binding_reason(article, version)
                if not binding_ok or article is None or version is None:
                    return SummaryOutcome(
                        status="rejected",
                        reason=binding_reason or "binding_failed",
                        reasons=[binding_reason or "binding_failed"],
                    )
                source = await session.get(Source, article.source_id)
                license_ok, license_reason = verify_license_reason(source, article, version)
                if not license_ok or source is None:
                    return SummaryOutcome(
                        status="rejected",
                        reason=license_reason or "license_failed",
                        reasons=[license_reason or "license_failed"],
                    )
                event = await session.get(Event, article.event_id)
                if event is None:
                    return SummaryOutcome(
                        status="rejected",
                        reason="event_missing",
                        reasons=["event_missing"],
                    )
                cache_key = summary_cache_key(
                    article.origin_group_key or "",
                    version.body_text_hash or "",
                    self.prompt_version,
                )
                await self._acquire_summary_lock(session, cache_key)
                existing = await self._find_summary_for_version(session, int(version.id))
                if existing is not None:
                    return self._outcome_from_summary(
                        existing,
                        status="existing",
                        cache_key=cache_key,
                        cache_hit=True,
                    )
                cached = await self._find_cached_summary(session, cache_key)
                if cached is not None:
                    summary = await self._copy_cached_summary(
                        session,
                        cached=cached,
                        version_id=int(version.id),
                        cache_key=cache_key,
                        now=now_value,
                    )
                    return self._outcome_from_summary(
                        summary,
                        status="cached_binding",
                        cache_key=cache_key,
                        cache_hit=True,
                    )
                request = self._build_request(
                    event, article, version, source, change_note=None
                )
                generation = await self._generate_with_budget(request, cache_key, now_value)
                if generation.outcome is not None:
                    return generation.outcome
                assert generation.draft is not None
                summary = await self._add_summary_from_draft(
                    session,
                    version_id=int(version.id),
                    cache_key=cache_key,
                    draft=generation.draft,
                    now=now_value,
                )
                return self._outcome_from_summary(
                    summary,
                    status="created",
                    cache_key=cache_key,
                    cache_hit=False,
                )

    # -- 待摘要进展 → 同事务发布摘要 + EventVersion + 检索向量 --------------
    @staticmethod
    def _normalize_pending(pending: PendingProgress | Mapping[str, Any]) -> PendingProgress:
        if isinstance(pending, PendingProgress):
            return pending
        if not isinstance(pending, Mapping):
            raise ValueError("pending_progress_payload_invalid")

        def _dt(value: Any) -> datetime | None:
            if value is None or value == "":
                return None
            if isinstance(value, datetime):
                parsed = value
            else:
                parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError("pending_progress_datetime_naive")
            return parsed.astimezone(UTC)

        news_at = _dt(pending.get("news_at"))
        if news_at is None:
            raise ValueError("pending_progress_news_at_missing")
        return PendingProgress(
            event_id=int(pending["event_id"]),
            article_id=int(pending["article_id"]),
            article_version_id=int(pending["article_version_id"]),
            news_at=news_at,
            occurred_at=_dt(pending.get("occurred_at")),
            action=str(pending.get("action") or "report"),
            action_family=str(pending.get("action_family") or "general"),
            stage=int(pending.get("stage") or 0),
            change_note=(str(pending["change_note"]) if pending.get("change_note") else None),
            is_initial=bool(pending.get("is_initial", False)),
            region=str(pending.get("region") or ""),
            location_label=str(pending.get("location_label") or ""),
        )

    async def _find_existing_event_version(
        self,
        session: AsyncSession,
        event_id: int,
        news_at: datetime,
        change_note: str | None,
    ) -> EventVersion | None:
        condition = (
            EventVersion.change_note.is_(None)
            if change_note is None
            else EventVersion.change_note == change_note
        )
        return (
            await session.execute(
                select(EventVersion)
                .where(
                    EventVersion.event_id == event_id,
                    EventVersion.news_at == news_at,
                    condition,
                )
                .order_by(EventVersion.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()

    async def _load_candidates(
        self,
        session: AsyncSession,
        event_id: int,
        preferred_version_id: int | None,
        progress: PendingProgress,
    ) -> list[tuple[Article, ArticleVersion, Source]]:
        rows = (
            await session.execute(
                select(Article, ArticleVersion, Source)
                .join(
                    ArticleVersion,
                    and_(
                        ArticleVersion.article_id == Article.id,
                        ArticleVersion.version_no == Article.current_version_no,
                    ),
                )
                .join(Source, Source.id == Article.source_id)
                .where(Article.event_id == event_id)
                .order_by(Article.published_at.asc(), Article.id.asc())
            )
        ).all()
        candidates: list[tuple[Article, ArticleVersion, Source]] = []
        for article, version, source in rows:
            if progress.action_family and progress.action:
                candidate_action = extract_action(
                    version.title_original,
                    _summary_body_text(version.body_blocks_json or [])[:1200],
                )
                if (
                    candidate_action.family != progress.action_family
                    or candidate_action.action != progress.action
                    or candidate_action.stage != progress.stage
                ):
                    continue
            candidates.append((article, version, source))
        if preferred_version_id is not None:
            candidates.sort(
                key=lambda item: (
                    0 if int(item[1].id) == int(preferred_version_id) else 1,
                    item[0].published_at,
                    int(item[0].id),
                )
            )
        return candidates

    async def process_pending_progress(
        self,
        pending: PendingProgress | Mapping[str, Any],
        *,
        now: datetime | None = None,
    ) -> SummaryOutcome:
        now_value = (now or self.clock()).astimezone(UTC)
        try:
            progress = self._normalize_pending(pending)
        except (ValueError, KeyError, TypeError) as exc:
            return SummaryOutcome(
                status="invalid_payload",
                reason="pending_payload_invalid",
                error=str(exc)[:300],
            )

        async with self.session_factory() as session:
            async with session.begin():
                event = await session.get(Event, progress.event_id)
                if event is None:
                    return SummaryOutcome(
                        status="rejected",
                        reason="event_missing",
                        reasons=["event_missing"],
                    )
                existing_version = await self._find_existing_event_version(
                    session,
                    progress.event_id,
                    progress.news_at,
                    progress.change_note,
                )
                if existing_version is not None:
                    return SummaryOutcome(
                        status="existing",
                        summary_id=int(existing_version.primary_summary_id),
                        event_version_id=int(existing_version.id),
                        article_version_id=int(existing_version.primary_article_version_id),
                        cache_key=None,
                        cache_hit=True,
                        headline_zh=existing_version.headline_zh,
                        summary_zh=existing_version.summary_zh,
                    )

                candidates = await self._load_candidates(
                    session,
                    progress.event_id,
                    progress.article_version_id,
                    progress,
                )
                failures: list[SummaryOutcome] = []
                for article, version, source in candidates:
                    binding_ok, binding_reason = verify_article_binding_reason(
                        article, version
                    )
                    if not binding_ok:
                        failures.append(
                            SummaryOutcome(
                                status="rejected",
                                reason=binding_reason,
                                reasons=[binding_reason or "binding_failed"],
                                article_id=int(article.id),
                                article_version_id=int(version.id),
                            )
                        )
                        continue
                    license_ok, license_reason = verify_license_reason(
                        source, article, version
                    )
                    if not license_ok:
                        failures.append(
                            SummaryOutcome(
                                status="rejected",
                                reason=license_reason,
                                reasons=[license_reason or "license_failed"],
                                article_id=int(article.id),
                                article_version_id=int(version.id),
                            )
                        )
                        continue

                    cache_key = summary_cache_key(
                        article.origin_group_key or "",
                        version.body_text_hash or "",
                        self.prompt_version,
                    )
                    await self._acquire_summary_lock(session, cache_key)
                    summary = await self._find_summary_for_version(session, int(version.id))
                    cache_hit = summary is not None
                    if summary is None:
                        cached = await self._find_cached_summary(session, cache_key)
                        if cached is not None:
                            summary = await self._copy_cached_summary(
                                session,
                                cached=cached,
                                version_id=int(version.id),
                                cache_key=cache_key,
                                now=now_value,
                            )
                            cache_hit = True
                        else:
                            request = self._build_request(
                                event,
                                article,
                                version,
                                source,
                                change_note=progress.change_note,
                            )
                            generation = await self._generate_with_budget(
                                request, cache_key, now_value
                            )
                            if generation.outcome is not None:
                                generation.outcome.article_id = int(article.id)
                                generation.outcome.article_version_id = int(version.id)
                                failures.append(generation.outcome)
                                continue
                            assert generation.draft is not None
                            summary = await self._add_summary_from_draft(
                                session,
                                version_id=int(version.id),
                                cache_key=cache_key,
                                draft=generation.draft,
                                now=now_value,
                            )

                    # 同事务写入 EventVersion、主引用与检索向量，并推进事件当前版本。
                    max_version_no = await session.scalar(
                        select(func.coalesce(func.max(EventVersion.version_no), 0)).where(
                            EventVersion.event_id == event.id
                        )
                    )
                    version_no = max(
                        int(max_version_no or 0),
                        int(event.current_version_no or 0),
                    ) + 1
                    search_text = " ".join(
                        part
                        for part in (
                            summary.headline_zh,
                            summary.summary_zh,
                            event.location_label,
                            event.external_event_key or "",
                            str(event.competition_year or ""),
                            progress.change_note or "",
                            source.name,
                            version.title_original,
                            progress.location_label,
                        )
                        if part
                    )
                    event_version = EventVersion(
                        event_id=event.id,
                        version_no=version_no,
                        primary_article_version_id=int(version.id),
                        primary_summary_id=int(summary.id),
                        headline_zh=summary.headline_zh[:120],
                        summary_zh=summary.summary_zh,
                        change_note=(progress.change_note[:120] if progress.change_note else None),
                        is_major_correction=False,
                        occurred_at=progress.occurred_at or article.occurred_at,
                        news_at=progress.news_at.astimezone(UTC),
                        summarized_at=now_value,
                        search_vector=func.to_tsvector("simple", search_text),
                        is_eligible_for_push=True,
                    )
                    session.add(event_version)
                    await session.flush()
                    event.current_version_no = version_no
                    if event.latest_news_at is None or progress.news_at > event.latest_news_at:
                        event.latest_news_at = progress.news_at.astimezone(UTC)
                    event.updated_at = now_value
                    await session.flush()
                    return SummaryOutcome(
                        status="published",
                        summary_id=int(summary.id),
                        event_version_id=int(event_version.id),
                        article_id=int(article.id),
                        article_version_id=int(version.id),
                        cache_key=cache_key,
                        cache_hit=cache_hit,
                        headline_zh=summary.headline_zh,
                        summary_zh=summary.summary_zh,
                        model_name=summary.model_name,
                    )

                if not candidates:
                    return SummaryOutcome(
                        status="no_eligible_candidate",
                        reason="event_has_no_current_article",
                        reasons=["event_has_no_current_article"],
                    )
                blocked = [item for item in failures if item.status == "blocked_budget"]
                generated = [item for item in failures if item.status == "llm_error"]
                rejected = [item for item in failures if item.status == "rejected"]
                if blocked:
                    return blocked[0]
                if generated:
                    return generated[0]
                chosen = rejected[0] if rejected else None
                return SummaryOutcome(
                    status="no_eligible_candidate",
                    reason=chosen.reason if chosen else "no_eligible_candidate",
                    reasons=[reason for item in failures for reason in item.reasons]
                    or ["no_eligible_candidate"],
                )


def build_summary_service(
    session_factory: async_sessionmaker[AsyncSession],
    settings,
    *,
    llm_client: SummaryLLMClient | None = None,
) -> SummaryService:
    """Worker/集成入口：默认 stub；live 配置缺失时由 build_llm_client 立即拒绝。"""
    return SummaryService(session_factory, settings=settings, llm_client=llm_client)
