"""事件地域资格与严格 24 小时窗口谓词。

- 地域只按事件发生地或主要影响地判定；仅国籍/报道机构国籍/来源覆盖地域命中不入选。
- 窗口固定 86,400 秒，采用左开右闭区间 ``(T - 86400s, T]``，并额外要求摘要
  在截止时刻前已经生成入库（``summarized_at <= T``）。该谓词供实时流与后续编排共用。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

from app.services.entity_normalizer import (
    TARGET_REGIONS,
    LocationMatch,
    has_nationality_hint,
)

WINDOW_SECONDS = 86_400


def _require_aware(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name}_must_be_timezone_aware")
    return value.astimezone(timezone.utc)


def window_bounds(cutoff_utc: datetime) -> tuple[datetime, datetime]:
    """返回 (排他的下界, 包含的上界)。"""
    cutoff = _require_aware(cutoff_utc, "cutoff")
    return cutoff - timedelta(seconds=WINDOW_SECONDS), cutoff


def in_news_window(news_at: datetime, cutoff_utc: datetime) -> bool:
    """``cutoff - 86400s < news_at <= cutoff``（包含 T，排除 T-86400s）。"""
    news = _require_aware(news_at, "news_at")
    cutoff = _require_aware(cutoff_utc, "cutoff")
    return cutoff - timedelta(seconds=WINDOW_SECONDS) < news <= cutoff


def is_window_candidate(
    news_at: datetime,
    summarized_at: datetime | None,
    cutoff_utc: datetime,
) -> bool:
    """进展进入 T 时刻简报的完整时间条件：窗口内且摘要已于 T 前入库。"""
    if summarized_at is None:
        return False
    summarized = _require_aware(summarized_at, "summarized_at")
    cutoff = _require_aware(cutoff_utc, "cutoff")
    return in_news_window(news_at, cutoff) and summarized <= cutoff


def classify_event_region(
    occurrence: LocationMatch | None,
    impacts: Sequence[LocationMatch] = (),
) -> tuple[str | None, str]:
    """按发生地优先、主要影响地其次返回目标地域；不读取国籍或来源覆盖地域。"""
    if occurrence is not None and occurrence.info.region in TARGET_REGIONS:
        return occurrence.info.region, "occurrence"
    for impact in impacts:
        if impact.info.region in TARGET_REGIONS:
            return impact.info.region, "impact"
    return None, "no_target_location"


def skip_reason_for_region(
    occurrence: LocationMatch | None,
    impacts: Sequence[LocationMatch],
    title: str | None = None,
    body_text: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> str | None:
    """合地域则返回 None；否则返回可审计的跳过原因。"""
    region, _basis = classify_event_region(occurrence, impacts)
    if region is not None:
        return None
    if has_nationality_hint(title, metadata) or has_nationality_hint(body_text, metadata):
        return "region:nationality_only"
    return "region:no_target_location"


def is_article_content_available(display_status: str | None) -> bool:
    """报道是否允许向成员展示正文；撤回/不可用/受限均不再展示。"""
    return display_status in {"full", "excerpt"}


def is_event_publicly_visible(
    event_status: str | None, has_eligible_event_version: bool
) -> bool:
    """事件在更正/撤回后的可见性：已撤回事件仅保留说明，不再作为新闻条目展示。"""
    return event_status != "retracted" and bool(has_eligible_event_version)
