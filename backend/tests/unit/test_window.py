"""M1-04 统一 24 小时窗口谓词单元测试。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.services.eligibility import (
    WINDOW_SECONDS,
    in_news_window,
    is_window_candidate,
    window_bounds,
)

UTC = timezone.utc
CUTOFF = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)


def test_window_includes_t_and_excludes_t_minus_86400s() -> None:
    assert WINDOW_SECONDS == 86_400
    assert in_news_window(CUTOFF, CUTOFF) is True
    assert in_news_window(CUTOFF - timedelta(seconds=86_400), CUTOFF) is False
    assert in_news_window(CUTOFF - timedelta(seconds=86_399), CUTOFF) is True
    assert in_news_window(CUTOFF + timedelta(microseconds=1), CUTOFF) is False
    assert in_news_window(CUTOFF - timedelta(seconds=86_400, microseconds=-1), CUTOFF) is True


def test_window_bounds_are_left_open_right_closed() -> None:
    lower, upper = window_bounds(CUTOFF)
    assert lower == CUTOFF - timedelta(seconds=86_400)
    assert upper == CUTOFF


def test_summary_after_cutoff_is_excluded_even_if_news_is_in_window() -> None:
    news_at = CUTOFF - timedelta(hours=1)
    assert is_window_candidate(news_at, CUTOFF, CUTOFF) is True
    assert is_window_candidate(news_at, CUTOFF - timedelta(seconds=1), CUTOFF) is True
    assert is_window_candidate(news_at, CUTOFF + timedelta(seconds=1), CUTOFF) is False
    assert is_window_candidate(news_at, None, CUTOFF) is False


def test_window_uses_fixed_seconds_across_timezone_offsets() -> None:
    cutoff_plus8 = CUTOFF.astimezone(timezone(timedelta(hours=8)))
    inside = CUTOFF - timedelta(seconds=86_399)
    boundary = CUTOFF - timedelta(seconds=86_400)
    assert in_news_window(inside, cutoff_plus8) is True
    assert in_news_window(boundary, cutoff_plus8) is False


def test_naive_datetimes_are_rejected() -> None:
    with pytest.raises(ValueError):
        in_news_window(datetime(2026, 12, 27, 10, 0), CUTOFF)
    with pytest.raises(ValueError):
        in_news_window(CUTOFF, datetime(2026, 12, 27, 12, 0))
    with pytest.raises(ValueError):
        is_window_candidate(CUTOFF, datetime(2026, 12, 27, 11, 0), CUTOFF)
