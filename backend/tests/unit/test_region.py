"""M1-04 地域筛选单元测试：发生地/主要影响地，而非国籍或来源覆盖地域。"""

from __future__ import annotations

from app.services.eligibility import (
    classify_event_region,
    skip_reason_for_region,
)
from app.services.entity_normalizer import (
    extract_event_locations,
    find_location_matches,
    has_nationality_hint,
    normalize_entity_name,
)


def test_extracts_asia_north_america_and_europe_locations() -> None:
    assert find_location_matches("日本东京")[0].info.region == "asia"
    assert find_location_matches("Tokyo")[0].info.region == "asia"
    assert find_location_matches("New York")[0].info.region == "north_america"
    assert find_location_matches("Mexico City")[0].info.region == "north_america"
    assert find_location_matches("Berlin")[0].info.region == "europe"
    assert find_location_matches("巴黎")[0].info.region == "europe"


def test_occurrence_takes_priority_and_impact_is_fallback() -> None:
    occurrence, impacts = extract_event_locations(
        "东京议会拟议交通法案",
        "合成正文。",
        {"impact_locations": ["New York"]},
    )
    assert occurrence is not None and occurrence.info.region == "asia"
    region, basis = classify_event_region(occurrence, impacts)
    assert (region, basis) == ("asia", "occurrence")

    occurrence2, impacts2 = extract_event_locations(
        "合成国际会议",
        "合成正文。",
        {"location": "Rio de Janeiro", "impact_locations": ["迈阿密"]},
    )
    assert occurrence2 is None
    region2, basis2 = classify_event_region(occurrence2, impacts2)
    assert (region2, basis2) == ("north_america", "impact")


def test_only_nationality_is_excluded_but_real_location_still_counts() -> None:
    occurrence, impacts = extract_event_locations(
        "美国公民被捕", "一名美国公民因涉嫌盗窃被捕。", {"nationality": "US"}
    )
    assert occurrence is None and impacts == []
    assert classify_event_region(occurrence, impacts)[0] is None
    assert has_nationality_hint("美国公民被捕", {"nationality": "US"}) is True
    assert (
        skip_reason_for_region(occurrence, impacts, "美国公民被捕", "一名美国公民被捕。", {"nationality": "US"})
        == "region:nationality_only"
    )

    # 同一个人在美国境外被捕：事件地点是东京，而不是其国籍。
    occurrence2, impacts2 = extract_event_locations(
        "美国公民在东京被捕", "一名美国公民在东京被警方逮捕。", {"nationality": "US"}
    )
    assert occurrence2 is not None
    assert occurrence2.info.label == "东京"
    assert classify_event_region(occurrence2, impacts2)[0] == "asia"


def test_source_region_scope_does_not_count_as_event_location() -> None:
    metadata = {
        "source_country": "US",
        "region_scope": ["north_america"],
        "publisher": "Synthetic American Outlet",
    }
    occurrence, impacts = extract_event_locations(
        "A synthetic market update", "No place names are mentioned here.", metadata
    )
    assert occurrence is None and impacts == []
    assert skip_reason_for_region(
        occurrence, impacts, "A synthetic market update", "No place names.", metadata
    ) == "region:nationality_only"


def test_cross_continent_uses_specific_city_not_person_nationality() -> None:
    occurrence, impacts = extract_event_locations(
        "日本籍选手在巴黎参赛", "日本籍选手抵达巴黎参加合成赛事。", {"nationality": "JP"}
    )
    assert occurrence is not None
    assert occurrence.info.region == "europe"
    assert classify_event_region(occurrence, impacts)[0] == "europe"


def test_entity_name_normalization_is_nfkc_casefold_and_punctuation_free() -> None:
    assert normalize_entity_name("  Jeffrey Hinton！") == "jeffreyhinton"
    assert normalize_entity_name("杰弗里·辛顿") == "杰弗里辛顿"
