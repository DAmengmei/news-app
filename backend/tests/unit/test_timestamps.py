"""M1-04 四时间戳解析单元测试（仅合成字符串与合成 HTML）。"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.ingestion.timestamp_resolver import (
    PageMetadata,
    RawMetadata,
    TimestampResolver,
    build_raw_metadata,
    extract_page_metadata,
    parse_time_field,
)

UTC = timezone.utc


def _source(tz: str | None):
    return SimpleNamespace(default_timezone=tz)


def _fetched(hour: int = 12, minute: int = 0) -> datetime:
    return datetime(2026, 12, 27, hour, minute, tzinfo=UTC)


def test_rfc2822_feed_time_is_utc_with_second_precision() -> None:
    meta = build_raw_metadata(
        feed_published_at=datetime(2026, 12, 27, 10, 15, 0, tzinfo=UTC),
        feed_raw="Sun, 27 Dec 2026 10:15:00 GMT",
        source_default_timezone=None,
    )
    assert meta.published is not None
    assert meta.published.precision == "second"
    assert meta.published.tz_offset == "+00:00"


@pytest.mark.asyncio
async def test_iso_offset_is_preserved_and_converted_to_utc() -> None:
    meta = build_raw_metadata(
        feed_published_at=None,
        feed_raw="2026-12-27T18:15:00+08:00",
        source_default_timezone="UTC",
    )
    resolution = await TimestampResolver().resolve(meta, _source("UTC"), _fetched())
    assert resolution.ok is True
    assert resolution.published_at == datetime(2026, 12, 27, 10, 15, tzinfo=UTC)
    assert resolution.published_tz_offset == "+08:00"
    assert resolution.published_precision == "second"


@pytest.mark.asyncio
async def test_naive_time_uses_source_timezone_and_dst_offset() -> None:
    summer = build_raw_metadata(
        feed_published_at=None,
        feed_raw="2026-07-01T12:00:00",
        source_default_timezone="America/New_York",
    )
    summer_resolution = await TimestampResolver().resolve(
        summer, _source("America/New_York"), datetime(2026, 7, 2, tzinfo=UTC)
    )
    assert summer_resolution.ok is True
    assert summer_resolution.published_at == datetime(2026, 7, 1, 16, 0, tzinfo=UTC)
    assert summer_resolution.published_tz_offset == "-04:00"

    winter = build_raw_metadata(
        feed_published_at=None,
        feed_raw="2026-01-15T12:00:00",
        source_default_timezone="America/New_York",
    )
    winter_resolution = await TimestampResolver().resolve(
        winter, _source("America/New_York"), datetime(2026, 1, 16, tzinfo=UTC)
    )
    assert winter_resolution.ok is True
    assert winter_resolution.published_at == datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
    assert winter_resolution.published_tz_offset == "-05:00"


@pytest.mark.asyncio
async def test_day_only_feed_time_is_skipped_or_filled_from_page_metadata() -> None:
    meta = build_raw_metadata(
        feed_published_at=datetime(2026, 12, 27, 0, 0, tzinfo=UTC),
        feed_raw="2026-12-27",
        source_default_timezone="UTC",
    )
    assert meta.published is not None
    assert meta.published.precision == "day"
    resolution = await TimestampResolver().resolve(meta, _source("UTC"), _fetched())
    assert resolution.ok is False
    assert resolution.reason == "day_precision"
    assert resolution.used_refetch is False

    # 回源得到原页面 datePublished 后补齐到秒级，并采用页面时区偏移。
    page = PageMetadata(published_raw="2026-12-27T10:15:00+08:00")
    filled = build_raw_metadata(
        feed_published_at=datetime(2026, 12, 27, 0, 0, tzinfo=UTC),
        feed_raw="2026-12-27",
        source_default_timezone="UTC",
        page=page,
    )
    filled_resolution = await TimestampResolver().resolve(filled, _source("UTC"), _fetched())
    assert filled_resolution.ok is True
    assert filled_resolution.used_refetch is True
    assert filled_resolution.published_at == datetime(2026, 12, 27, 2, 15, tzinfo=UTC)
    assert filled_resolution.published_tz_offset == "+08:00"


@pytest.mark.asyncio
async def test_unknown_timezone_without_default_is_skipped_until_refetch() -> None:
    meta = build_raw_metadata(
        feed_published_at=None,
        feed_raw="2026-12-27T10:15:00",
        source_default_timezone=None,
    )
    resolution = await TimestampResolver().resolve(meta, _source(None), _fetched())
    assert resolution.ok is False
    assert resolution.reason == "timezone_unknown"

    async def refetch() -> PageMetadata:
        return PageMetadata(published_raw="2026-12-27T10:15:00-05:00")

    filled = await TimestampResolver().resolve(
        meta, _source(None), _fetched(18), refetch=refetch
    )
    assert filled.ok is True
    assert filled.used_refetch is True
    assert filled.published_at == datetime(2026, 12, 27, 15, 15, tzinfo=UTC)
    assert filled.published_tz_offset == "-05:00"


@pytest.mark.asyncio
async def test_future_time_is_rejected_unless_refetch_gives_valid_time() -> None:
    meta = build_raw_metadata(
        feed_published_at=None,
        feed_raw="2026-12-27T14:00:00+00:00",
        source_default_timezone="UTC",
    )
    resolution = await TimestampResolver().resolve(meta, _source("UTC"), _fetched())
    assert resolution.ok is False
    assert resolution.reason == "published_in_future"

    async def future_refetch() -> PageMetadata:
        return PageMetadata(published_raw="2026-12-27T13:00:00Z")

    still_future = await TimestampResolver().resolve(
        meta, _source("UTC"), _fetched(), refetch=future_refetch
    )
    assert still_future.ok is False
    assert still_future.reason == "published_in_future"
    assert still_future.used_refetch is True
    assert "refetch=" in (still_future.detail or "")

    async def valid_refetch() -> PageMetadata:
        return PageMetadata(published_raw="2026-12-27T11:30:00Z")

    fixed = await TimestampResolver().resolve(
        meta, _source("UTC"), _fetched(), refetch=valid_refetch
    )
    assert fixed.ok is True
    assert fixed.used_refetch is True
    assert fixed.published_at == datetime(2026, 12, 27, 11, 30, tzinfo=UTC)


@pytest.mark.asyncio
async def test_modified_time_never_replaces_missing_published_time() -> None:
    page = PageMetadata(modified_raw="2026-12-27T11:00:00Z")
    meta = build_raw_metadata(
        feed_published_at=None,
        feed_raw=None,
        source_default_timezone="UTC",
        page=page,
    )
    resolution = await TimestampResolver().resolve(meta, _source("UTC"), _fetched())
    assert resolution.ok is False
    assert resolution.reason == "missing_published_at"
    assert resolution.source_modified_at == datetime(2026, 12, 27, 11, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_page_metadata_jsonld_and_geo_location() -> None:
    html = """
    <html><head>
      <meta name="geo.placename" content="东京">
      <script type="application/ld+json">
      {
        "@type": "NewsArticle",
        "datePublished": "2026-12-27T10:15:00+09:00",
        "dateModified": "2026-12-27T11:00:00+09:00",
        "headline": "合成页面标题",
        "author": {"@type": "Person", "name": "合成记者"},
        "contentLocation": {"@type": "Place", "name": "东京都千代田区"}
      }
      </script>
    </head><body><article><p>合成正文段落。</p></article></body></html>
    """
    page = extract_page_metadata(html)
    assert page.published_raw == "2026-12-27T10:15:00+09:00"
    assert page.modified_raw == "2026-12-27T11:00:00+09:00"
    assert page.headline == "合成页面标题"
    assert page.author == "合成记者"
    assert page.location == "东京"

    meta = build_raw_metadata(
        feed_published_at=None,
        feed_raw=None,
        source_default_timezone="Asia/Tokyo",
        page=page,
    )
    resolution = await TimestampResolver().resolve(
        meta, _source("Asia/Tokyo"), _fetched()
    )
    assert resolution.ok is True
    assert resolution.used_refetch is True
    assert resolution.published_at == datetime(2026, 12, 27, 1, 15, tzinfo=UTC)
    assert resolution.published_tz_offset == "+09:00"


@pytest.mark.asyncio
async def test_interview_occurred_at_is_kept_separate_from_published_at() -> None:
    meta = build_raw_metadata(
        feed_published_at=datetime(2026, 12, 27, 10, 15, tzinfo=UTC),
        feed_raw="Sun, 27 Dec 2026 10:15:00 GMT",
        source_default_timezone="UTC",
        metadata={"occurred_at": "2026-12-20"},
    )
    resolution = await TimestampResolver().resolve(meta, _source("UTC"), _fetched())
    assert resolution.ok is True
    assert resolution.published_at == datetime(2026, 12, 27, 10, 15, tzinfo=UTC)
    assert resolution.occurred_at == datetime(2026, 12, 20, 0, 0, tzinfo=UTC)
    assert resolution.occurred_at != resolution.published_at


def test_parse_time_field_keeps_minute_precision_and_original_offset() -> None:
    field = parse_time_field("2026-12-27T10:15+08:00")
    assert field.precision == "minute"
    assert field.value == datetime(2026, 12, 27, 2, 15, tzinfo=UTC)
    assert field.tz_offset == "+08:00"


def test_naive_metadata_without_precision_is_unknown_not_assumed_utc() -> None:
    meta = RawMetadata(published=parse_time_field("2026-12-27T10:15:00"))
    assert meta.published is not None
    assert meta.published.value is None
    assert meta.published.problem == "timezone_unknown"
