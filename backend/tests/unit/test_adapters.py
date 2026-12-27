"""来源适配器单测：全部使用合成 API/RSS 样本。"""

from __future__ import annotations

import json
from datetime import timezone
from pathlib import Path
from types import SimpleNamespace

from app.ingestion.adapters.ecb import EcbAdapter, infer_statement_kind
from app.ingestion.adapters.gdelt import GdeltAdapter
from app.ingestion.adapters.govuk import GovUkAdapter
from app.ingestion.adapters.hk_gnmis import HkGnmisAdapter
from app.ingestion.adapters.nasa import NasaAdapter
from app.ingestion.adapters.usgs import UsgsAdapter
from app.ingestion.safe_http import HttpResponse
from app.ingestion.source_policy import resolve_content_permission

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sources"


def _response(name: str, url: str) -> HttpResponse:
    content = (FIXTURES / name).read_bytes()
    content_type = (
        "application/json"
        if name.endswith((".json", ".geojson"))
        else "application/rss+xml"
    )
    return HttpResponse(
        url=url,
        status_code=200,
        headers={"content-type": content_type},
        content=content,
        elapsed_ms=1,
    )


def _source(**overrides):
    defaults = dict(
        name="合成测试来源",
        code="fixture",
        source_type="rss",
        base_domain="fixtures.example.test",
        entry_url="https://fixtures.example.test/feed.xml",
        allowed_paths=["/feed.xml", "/articles/"],
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _permitted_source():
    return SimpleNamespace(
        status="active",
        allow_fetch=True,
        allow_summary=True,
        allow_distribution=True,
        display_mode="full",
        allow_images=True,
        allow_offline_cache=True,
        allow_public_url_share=True,
        allow_summary_share=True,
    )


def test_gdelt_items_are_clue_only_and_keep_original_publisher_url() -> None:
    adapter = GdeltAdapter()
    items = adapter.parse_list(
        _response("gdelt_api.json", "https://api.gdeltproject.org/api/v2/doc/doc"),
        _source(),
    )
    assert len(items) == 1
    item = items[0]
    assert item.clue_only is True
    assert item.url == "https://publisher.example.test/story/synthetic-quake-1"
    assert item.origin_name == "publisher.example.test"
    assert item.published_at is not None
    assert item.published_at.tzinfo is not None
    assert item.metadata["requires_original_publisher_recheck"] is True
    assert "Synthetic GDELT aggregate snippet" in (item.snippet or "")
    assert adapter.requires_body_fetch(item, _source()) is False


def test_hk_gnmis_keeps_publisher_canonical_link_and_source_id() -> None:
    items = HkGnmisAdapter().parse_list(
        _response(
            "hk_gnmis_rss.xml",
            "https://www.info.gov.hk/gia/rss/general_zh.xml",
        ),
        _source(code="hk_gnmis_rss"),
    )
    assert len(items) == 1
    item = items[0]
    assert item.origin_name == "香港政府新闻公报"
    assert item.source_item_id == "SYN-HK-0001"
    assert item.canonical_url == (
        "https://www.info.gov.hk/gia/general/20261227/synthetic-1.htm"
    )
    assert item.published_at is not None
    assert item.published_at.tzinfo == timezone.utc
    assert "摘要" not in item.title


def test_govuk_marks_third_party_exception_and_keeps_content_id() -> None:
    items = GovUkAdapter().parse_list(
        _response("govuk_api.json", "https://www.gov.uk/api/content"),
        _source(code="gov_uk_api", base_domain="www.gov.uk"),
    )
    assert len(items) == 2
    normal, third_party = items
    assert normal.source_item_id == "govuk-syn-0001"
    assert normal.metadata["third_party_exception"] is False
    assert normal.canonical_url == "https://www.gov.uk/government/news/synthetic-notice"
    assert third_party.metadata["third_party_exception"] is True
    permission = resolve_content_permission(
        _permitted_source(),
        third_party_exception=third_party.metadata["third_party_exception"],
    )
    assert permission.can_store_full_text is False
    assert permission.display_status == "restricted"
    assert permission.allow_summary is False
    assert permission.allow_distribution is False


def test_ecb_separates_formal_decision_from_speech_opinion() -> None:
    items = EcbAdapter().parse_list(
        _response("ecb_rss.xml", "https://www.ecb.europa.eu/rss/press.html"),
        _source(code="ecb_press_rss"),
    )
    assert len(items) == 2
    kinds = {item.title: item.metadata.get("statement_kind") for item in items}
    assert kinds["ECB Governing Council monetary policy decisions"] == "formal_decision"
    assert (
        kinds["Speech by a synthetic official on the economic outlook"]
        == "speech_opinion"
    )
    assert infer_statement_kind("Press release: synthetic announcement") == "formal_decision"
    assert infer_statement_kind("Synthetic note without classification") is None


def test_usgs_keeps_external_event_id_provenance_and_direct_content() -> None:
    adapter = UsgsAdapter()
    source = _source(code="usgs_quake")
    items = adapter.parse_list(
        _response(
            "usgs_quake.geojson",
            "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson",
        ),
        source,
    )
    assert [item.metadata["external_event_key"] for item in items] == [
        "syn-usgs-0001",
        "syn-usgs-0002",
    ]
    first = items[0]
    assert first.source_item_id == "syn-usgs-0001"
    assert first.origin_name == "USGS"
    assert first.metadata["provenance"] == "USGS Earthquake Hazards Program"
    assert adapter.requires_body_fetch(first, source) is False
    blocks = adapter.direct_content(first, source)
    assert blocks is not None
    assert all(block["type"] == "paragraph" for block in blocks)
    text = " ".join(block["text"] for block in blocks)
    assert "Magnitude 4.2" in text
    assert "syn-usgs-0001" in text
    assert "USGS" in text


def test_nasa_keeps_external_guid_and_provenance() -> None:
    items = NasaAdapter().parse_list(
        _response("nasa_rss.xml", "https://www.nasa.gov/news-release/feed/"),
        _source(code="nasa_news_rss"),
    )
    assert len(items) == 1
    item = items[0]
    assert item.origin_name == "NASA"
    assert item.metadata["external_event_key"] == "nasa-syn-0001"
    assert item.source_item_id == "nasa-syn-0001"
    assert item.metadata["provenance"] == "NASA News RSS"


def test_usgs_same_external_event_id_survives_updates() -> None:
    adapter = UsgsAdapter()
    source = _source(code="usgs_quake")
    first = adapter.parse_list(
        _response(
            "usgs_quake.geojson",
            "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson",
        ),
        source,
    )[0]
    payload = json.loads((FIXTURES / "usgs_quake.geojson").read_text(encoding="utf-8"))
    payload["features"][0]["properties"]["updated"] = 1798369999000
    payload["features"][0]["properties"]["mag"] = 4.3
    updated_response = HttpResponse(
        url="https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson",
        status_code=200,
        headers={"content-type": "application/geo+json"},
        content=json.dumps(payload).encode("utf-8"),
        elapsed_ms=1,
    )
    second = adapter.parse_list(updated_response, source)[0]
    assert first.metadata["external_event_key"] == second.metadata["external_event_key"] == "syn-usgs-0001"
    assert first.source_item_id == second.source_item_id == "syn-usgs-0001"
    assert first.metadata["updated_ms"] != second.metadata["updated_ms"]
    assert second.metadata["magnitude"] == 4.3
    assert second.metadata["provenance"] == first.metadata["provenance"]
