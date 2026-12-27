"""四个时间戳的严格解析与回源补齐。

- 区分 occurred_at / published_at / fetched_at / news_at（news_at 由事件进展层计算，
  首次进展等于最早可追溯的 published_at；本模块不把 fetched_at 当作发布时间）。
- 保存原时区偏移与发布时间精度，统一存 UTC。
- 仅日期、缺时区且无法用来源默认时区补齐、未来时间：必须尝试回源（原页面/元数据）
  补齐；仍无效则返回失败原因，由采集服务记为 ``skipped_timestamp``。
- dateModified 仅作复查时间，绝不替代 datePublished。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.services.entity_normalizer import location_info_for_country_code

UTC = timezone.utc

PRECISION_DAY = "day"
PRECISION_HOUR = "hour"
PRECISION_MINUTE = "minute"
PRECISION_SECOND = "second"
PRECISION_UNKNOWN = "unknown"


@dataclass(slots=True)
class TimeField:
    raw: str | None = None
    value: datetime | None = None  # 已转成 UTC 的 aware datetime；无法确定时为 None
    precision: str | None = None
    tz_offset: str | None = None
    problem: str | None = None


@dataclass(slots=True)
class RawMetadata:
    published: TimeField | None = None
    page_published: TimeField | None = None
    modified: TimeField | None = None
    occurred: TimeField | None = None
    author: str | None = None
    headline: str | None = None
    location: str | None = None
    impact_locations: list[str] = field(default_factory=list)
    page: "PageMetadata | None" = None


@dataclass(slots=True)
class PageMetadata:
    published_raw: str | None = None
    modified_raw: str | None = None
    occurred_raw: str | None = None
    author: str | None = None
    headline: str | None = None
    location: str | None = None
    impact_locations: list[str] = field(default_factory=list)
    timezone: str | None = None


@dataclass(slots=True)
class TimestampResolution:
    ok: bool
    published_at: datetime | None = None
    occurred_at: datetime | None = None
    published_precision: str | None = None
    published_tz_offset: str | None = None
    source_modified_at: datetime | None = None
    used_refetch: bool = False
    reason: str | None = None
    detail: str | None = None


def _format_offset(delta) -> str | None:
    if delta is None:
        return None
    total_minutes = int(delta.total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    total_minutes = abs(total_minutes)
    return f"{sign}{total_minutes // 60:02d}:{total_minutes % 60:02d}"


def infer_precision(raw: str | None) -> str | None:
    if not raw:
        return None
    text = str(raw).strip()
    if re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", text):
        return PRECISION_DAY
    if re.fullmatch(r"\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}", text):
        return PRECISION_DAY
    if re.search(r"\d{1,2}:\d{2}:\d{2}", text):
        return PRECISION_SECOND
    if re.search(r"\d{1,2}:\d{2}", text):
        return PRECISION_MINUTE
    if re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}(?:Z|[+-]\d{2}:?\d{2})?$", text):
        return PRECISION_HOUR
    return None


def _parse_raw_datetime(raw: str) -> datetime | None:
    text = raw.strip()
    if not text:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            year, month, day = (int(part) for part in text.split("-"))
            return datetime(year, month, day)
        except ValueError:
            return None
    if "T" in text or re.match(r"^\d{4}-\d{2}-\d{2} \d", text):
        normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        try:
            return datetime.fromisoformat(normalized)
        except ValueError:
            pass
    try:
        return parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return None


def parse_time_field(
    raw: str | None,
    *,
    value: datetime | None = None,
    default_tz: str | None = None,
    declared_precision: str | None = None,
) -> TimeField:
    """解析单个时间字段，保留精度与原时区偏移；无法确定时区时 value 为 None。"""
    raw_str = str(raw).strip() if raw is not None else None
    if raw_str == "":
        raw_str = None
    precision = declared_precision or infer_precision(raw_str)
    parsed = _parse_raw_datetime(raw_str) if raw_str else None
    if parsed is None and value is not None:
        parsed = value
        if precision is None:
            precision = PRECISION_SECOND
    if parsed is None:
        return TimeField(
            raw=raw_str,
            value=None,
            precision=precision or PRECISION_UNKNOWN,
            problem="missing_published_at" if raw_str is None and value is None else "invalid_datetime",
        )
    if precision is None:
        precision = PRECISION_SECOND
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        if not default_tz:
            return TimeField(
                raw=raw_str,
                value=None,
                precision=precision,
                tz_offset=None,
                problem="timezone_unknown",
            )
        try:
            zone = ZoneInfo(default_tz)
        except (ZoneInfoNotFoundError, ValueError):
            return TimeField(
                raw=raw_str,
                value=None,
                precision=precision,
                tz_offset=None,
                problem="invalid_default_timezone",
            )
        aware = parsed.replace(tzinfo=zone)
        return TimeField(
            raw=raw_str,
            value=aware.astimezone(UTC),
            precision=precision,
            tz_offset=_format_offset(aware.utcoffset()),
        )
    return TimeField(
        raw=raw_str,
        value=parsed.astimezone(UTC),
        precision=precision,
        tz_offset=_format_offset(parsed.utcoffset()),
    )


def _meta_first(meta: dict[str, str], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = meta.get(key)
        if value:
            return value
    return None


def _walk_json(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_json(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_json(child)


def _jsonld_author(node: dict[str, Any]) -> str | None:
    author = node.get("author")
    if isinstance(author, str):
        return author.strip() or None
    if isinstance(author, dict):
        name = author.get("name")
        return str(name).strip() if name else None
    if isinstance(author, list):
        for item in author:
            name = _jsonld_author({"author": item})
            if name:
                return name
    return None


def _jsonld_locations(node: dict[str, Any]) -> list[str]:
    values: list[str] = []
    for key in ("contentLocation", "location", "spatialCoverage"):
        item = node.get(key)
        if isinstance(item, str):
            values.append(item)
        elif isinstance(item, dict):
            for sub in ("name", "address"):
                sub_value = item.get(sub)
                if isinstance(sub_value, str):
                    values.append(sub_value)
                elif isinstance(sub_value, dict) and sub_value.get("addressLocality"):
                    values.append(str(sub_value["addressLocality"]))
        elif isinstance(item, list):
            for entry in item:
                if isinstance(entry, str):
                    values.append(entry)
                elif isinstance(entry, dict) and entry.get("name"):
                    values.append(str(entry["name"]))
    return values


def extract_page_metadata(html: str | None) -> PageMetadata:
    """从原页面 meta / JSON-LD / time 元素提取时间、署名和地点线索。"""
    result = PageMetadata()
    if not html:
        return result
    try:
        import lxml.html as lxml_html

        tree = lxml_html.fromstring(html)
    except Exception:  # noqa: BLE001 - 元数据缺失不应中断采集
        return result

    meta: dict[str, str] = {}
    for element in tree.xpath("//meta"):
        key = (
            element.get("property")
            or element.get("name")
            or element.get("itemprop")
            or ""
        ).strip().lower()
        content = (element.get("content") or "").strip()
        if key and content and key not in meta:
            meta[key] = content

    result.published_raw = _meta_first(
        meta,
        (
            "article:published_time",
            "og:published_time",
            "datepublished",
            "citation_publication_date",
            "article.published",
            "publish-date",
            "pubdate",
            "date",
        ),
    )
    result.modified_raw = _meta_first(
        meta,
        (
            "article:modified_time",
            "og:updated_time",
            "datemodified",
            "last-modified",
            "lastmod",
        ),
    )
    result.occurred_raw = _meta_first(
        meta,
        ("event:start_time", "occurred_at", "date_recorded", "recording_date"),
    )
    result.author = _meta_first(
        meta, ("author", "article:author", "citation_author", "parsely-author")
    )
    result.headline = _meta_first(meta, ("og:title", "twitter:title", "headline"))
    result.location = _meta_first(
        meta, ("geo.placename", "geo:placename", "placename", "article:location")
    )
    geo_region = _meta_first(meta, ("geo.region", "geo:region"))
    if not result.location and geo_region:
        info = location_info_for_country_code(geo_region.split("-")[0])
        if info is not None:
            result.location = info.label

    for script in tree.xpath(
        "//script[contains(translate(@type, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'ld+json')]"
    ):
        raw_json = (script.text_content() or "").strip()
        if not raw_json:
            continue
        try:
            data = json.loads(raw_json)
        except (ValueError, TypeError):
            continue
        for node in _walk_json(data):
            if not isinstance(node, dict):
                continue
            if not result.published_raw and isinstance(node.get("datePublished"), str):
                result.published_raw = node["datePublished"].strip() or None
            if not result.modified_raw and isinstance(node.get("dateModified"), str):
                result.modified_raw = node["dateModified"].strip() or None
            if not result.headline and isinstance(node.get("headline"), str):
                result.headline = node["headline"].strip() or None
            if not result.author:
                result.author = _jsonld_author(node)
            if not result.location:
                locations = _jsonld_locations(node)
                if locations:
                    result.location = locations[0]
            result.impact_locations.extend(
                loc for loc in _jsonld_locations(node) if loc and loc != result.location
            )

    if not result.published_raw:
        for time_node in tree.xpath("//time[@datetime]"):
            prop = (
                time_node.get("itemprop")
                or time_node.get("pubdate")
                or time_node.get("class")
                or ""
            ).lower()
            if "published" in prop or time_node.get("pubdate") is not None:
                result.published_raw = (time_node.get("datetime") or "").strip() or None
                break
    if not result.author:
        for element in tree.xpath("//*[@rel='author' or @itemprop='author']"):
            text = (element.text_content() or "").strip()
            if text:
                result.author = text[:160]
                break
    return result


def _assess(field: TimeField | None, fetched_at: datetime) -> tuple[bool, str | None]:
    if field is None:
        return False, "missing_published_at"
    if field.precision == PRECISION_DAY:
        return False, "day_precision"
    if field.problem == "missing_published_at":
        return False, "missing_published_at"
    if field.problem == "invalid_datetime":
        return False, "invalid_datetime"
    if field.problem == "invalid_default_timezone":
        return False, "invalid_default_timezone"
    if field.value is None or field.value.tzinfo is None:
        return False, field.problem or "timezone_unknown"
    if field.precision in (None, PRECISION_UNKNOWN):
        return False, "unknown_precision"
    published = field.value.astimezone(UTC)
    if published > fetched_at.astimezone(UTC):
        return False, "published_in_future"
    return True, None


def build_raw_metadata(
    *,
    feed_published_at: datetime | None,
    feed_raw: str | None,
    source_default_timezone: str | None,
    page: PageMetadata | None = None,
    metadata: dict[str, Any] | None = None,
) -> RawMetadata:
    metadata = metadata or {}
    page = page or PageMetadata()
    published = parse_time_field(
        feed_raw,
        value=feed_published_at,
        default_tz=source_default_timezone,
        declared_precision=metadata.get("published_precision"),
    )
    page_default_tz = source_default_timezone or page.timezone
    page_published = (
        parse_time_field(page.published_raw, default_tz=page_default_tz)
        if page.published_raw
        else None
    )
    modified = (
        parse_time_field(page.modified_raw, default_tz=page_default_tz)
        if page.modified_raw
        else None
    )

    occurred: TimeField | None = None
    occurred_source = metadata.get("occurred_at") or metadata.get("recorded_at")
    if isinstance(occurred_source, datetime):
        occurred = parse_time_field(None, value=occurred_source, default_tz=source_default_timezone)
    elif isinstance(occurred_source, str) and occurred_source.strip():
        occurred = parse_time_field(occurred_source, default_tz=source_default_timezone)
    elif page.occurred_raw:
        occurred = parse_time_field(page.occurred_raw, default_tz=page_default_tz)

    return RawMetadata(
        published=published,
        page_published=page_published,
        modified=modified,
        occurred=occurred,
        author=page.author or metadata.get("author"),
        headline=page.headline or metadata.get("headline"),
        location=page.location,
        impact_locations=list(page.impact_locations),
        page=page,
    )


class TimestampResolver:
    """解析发布时间；首次解析失败时按需回源并再次校验。"""

    async def resolve(
        self,
        raw_meta: RawMetadata,
        source,
        fetched_at: datetime,
        refetch: Callable[[], Awaitable[PageMetadata]] | None = None,
    ) -> TimestampResolution:
        if fetched_at.tzinfo is None:
            raise ValueError("fetched_at_must_be_timezone_aware")
        fetched = fetched_at.astimezone(UTC)
        default_tz = getattr(source, "default_timezone", None)

        field = raw_meta.published
        ok, reason = _assess(field, fetched)
        used_refetch = False
        detail: str | None = None
        if not ok:
            first_reason = reason
            # 采集服务已获取的原页面元数据视为第一次回源补齐。
            page_field = raw_meta.page_published
            if page_field is not None:
                used_refetch = True
                ok_page, page_reason = _assess(page_field, fetched)
                if ok_page:
                    field = page_field
                    ok = True
                    reason = None
                else:
                    detail = f"initial={first_reason};page={page_reason}"
            if not ok and refetch is not None:
                used_refetch = True
                try:
                    page = await refetch()
                except Exception as exc:  # noqa: BLE001 - 回源失败按原原因跳过
                    page = None
                    detail = f"{detail or ''};refetch_error={type(exc).__name__}".strip(";")
                if page is not None and page.published_raw:
                    page_field = parse_time_field(
                        page.published_raw,
                        default_tz=default_tz or page.timezone,
                    )
                    raw_meta.page_published = page_field
                    ok_page, page_reason = _assess(page_field, fetched)
                    if ok_page:
                        field = page_field
                        ok = True
                        reason = None
                    else:
                        detail = f"initial={first_reason};refetch={page_reason}"
                elif page is not None:
                    detail = f"initial={first_reason};refetch=missing_published_at"
            if not ok:
                reason = first_reason if first_reason else reason
                return TimestampResolution(
                    ok=False,
                    used_refetch=used_refetch,
                    reason=reason,
                    detail=detail,
                    source_modified_at=raw_meta.modified.value if raw_meta.modified else None,
                )

        published_at = field.value.astimezone(UTC)
        occurred_at = None
        if raw_meta.occurred is not None and raw_meta.occurred.value is not None:
            candidate = raw_meta.occurred.value.astimezone(UTC)
            if candidate <= fetched:
                occurred_at = candidate
        return TimestampResolution(
            ok=True,
            published_at=published_at,
            occurred_at=occurred_at,
            published_precision=field.precision,
            published_tz_offset=field.tz_offset,
            source_modified_at=raw_meta.modified.value if raw_meta.modified else None,
            used_refetch=used_refetch,
            reason=None,
        )
