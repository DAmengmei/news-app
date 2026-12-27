"""M1-05 摘要绑定、许可、缓存键与摘要校验单元测试（纯合成对象/文本）。"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.config import get_settings
from app.ingestion.dedup_cluster import body_text_hash
from app.ingestion.llm_client import (
    LLMConfigurationError,
    StubSummaryClient,
    SummaryDraft,
    SummaryRequest,
    build_llm_client,
    summary_char_count,
)
from app.ingestion.summary_service import (
    PROMPT_TEMPLATE_VERSION,
    load_prompt_template,
    summary_cache_key,
    validate_summary_draft,
    verify_article_binding_reason,
    verify_license_reason,
)

UTC = timezone.utc
BASE = datetime(2026, 12, 27, 10, 15, tzinfo=UTC)
URL = "https://fixtures.example.test/articles/summary-sample"


def _blocks(*paragraphs: str) -> list[dict]:
    return [
        {"index": index, "type": "paragraph", "text": text}
        for index, text in enumerate(paragraphs)
    ]


def _article(**overrides):
    values = {
        "id": 1,
        "canonical_url": URL,
        "url_hash": hashlib.sha256(URL.encode("utf-8")).hexdigest(),
        "origin_group_key": "og_synthetic",
        "current_version_no": 1,
        "display_status": "full",
        "source_id": 1,
        "event_id": 1,
        "published_at": BASE,
        "occurred_at": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _version(**overrides):
    blocks = _blocks("合成正文第一段，包含3项与20%的合成数据。", "合成正文第二段。")
    values = {
        "id": 11,
        "article_id": 1,
        "version_no": 1,
        "title_original": "合成标题",
        "body_blocks_json": blocks,
        "body_text_hash": body_text_hash(blocks),
        "license_snapshot": {
            "allow_fetch": True,
            "allow_summary": True,
            "allow_distribution": True,
            "display_mode": "full",
            "third_party_exception": False,
        },
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _source(**overrides):
    values = {
        "name": "Synthetic Wire",
        "allow_fetch": True,
        "allow_summary": True,
        "allow_distribution": True,
        "display_mode": "full",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_article_binding_requires_current_version_url_and_body_hash() -> None:
    article = _article()
    version = _version()
    assert verify_article_binding_reason(article, version) == (True, None)

    assert verify_article_binding_reason(article, _version(version_no=2))[1] == "stale_version"
    assert verify_article_binding_reason(article, _version(article_id=99))[1] == "article_version_mismatch"
    assert (
        verify_article_binding_reason(_article(url_hash="0" * 64), version)[1]
        == "canonical_url_hash_mismatch"
    )
    assert verify_article_binding_reason(_article(canonical_url=""), version)[1] == "canonical_url_missing"
    assert verify_article_binding_reason(article, _version(body_text_hash=None))[1] == "body_hash_missing"
    assert verify_article_binding_reason(article, _version(body_text_hash="0" * 64))[1] == "body_hash_mismatch"
    empty = _version(body_blocks_json=[], body_text_hash=None)
    assert verify_article_binding_reason(article, empty)[1] == "body_hash_missing"
    assert verify_article_binding_reason(None, version)[1] == "missing_article_or_version"


def test_license_requires_fetch_summary_distribution_and_full_display() -> None:
    article = _article()
    version = _version()
    source = _source()
    assert verify_license_reason(source, article, version) == (True, None)
    assert verify_license_reason(_source(allow_fetch=False), article, version)[1] == "allow_fetch_false"
    assert verify_license_reason(_source(allow_summary=False), article, version)[1] == "allow_summary_false"
    assert verify_license_reason(_source(allow_distribution=False), article, version)[1] == "allow_distribution_false"
    assert verify_license_reason(_source(display_mode="excerpt"), article, version)[1] == "display_mode_not_full"
    assert verify_license_reason(source, _article(display_status="restricted"), version)[1] == "display_status_not_full"
    snapshot_false = _version(
        license_snapshot={"allow_summary": False, "allow_distribution": True, "display_mode": "full"}
    )
    assert verify_license_reason(source, article, snapshot_false)[1] == "license_snapshot_allow_summary_false"
    third_party = _version(license_snapshot={"third_party_exception": True})
    assert verify_license_reason(source, article, third_party)[1] == "third_party_exception"


def test_summary_cache_key_matches_origin_group_body_hash_and_template_version() -> None:
    body_hash = _version().body_text_hash
    expected = hashlib.sha256(
        f"og_synthetic{body_hash}{PROMPT_TEMPLATE_VERSION}".encode("utf-8")
    ).hexdigest()
    assert summary_cache_key("og_synthetic", body_hash) == expected
    assert summary_cache_key("og_synthetic", body_hash, "v2") != expected


def test_prompt_template_is_versioned_and_contains_rules() -> None:
    template = load_prompt_template()
    assert PROMPT_TEMPLATE_VERSION == "summary_v1"
    assert "60～120" in template
    assert "disputed_claims" in template
    assert "不得编造" in template


def test_llm_client_defaults_to_stub_and_live_mode_requires_credentials() -> None:
    stub_settings = get_settings().model_copy(update={"llm_mode": "stub"})
    client = build_llm_client(stub_settings)
    assert isinstance(client, StubSummaryClient)
    live_without_credentials = stub_settings.model_copy(
        update={
            "llm_mode": "live",
            "llm_base_url": "",
            "llm_model": "",
            "llm_api_key": "",
        }
    )
    with pytest.raises(LLMConfigurationError):
        build_llm_client(live_without_credentials)


def _request(
    *,
    title: str,
    body: str,
    content_type: str = "report",
    category_id: int = 5,
    location: str = "东京",
    published_at: datetime = BASE,
) -> SummaryRequest:
    return SummaryRequest(
        source_name="Synthetic Wire",
        title=title,
        body_text=body,
        published_at=published_at,
        occurred_at=None,
        location_label=location,
        content_type=content_type,
        category_id=category_id,
        prompt_template=load_prompt_template(),
    )


async def _draft(request: SummaryRequest) -> SummaryDraft:
    return await StubSummaryClient().generate_summary(request)


def _replace_summary(draft: SummaryDraft, **changes) -> SummaryDraft:
    return SummaryDraft(
        headline_zh=changes.get("headline_zh", draft.headline_zh),
        summary_zh=changes.get("summary_zh", draft.summary_zh),
        disputed_claims_json=changes.get(
            "disputed_claims_json", draft.disputed_claims_json
        ),
        input_tokens=draft.input_tokens,
        output_tokens=draft.output_tokens,
        model_name=draft.model_name,
    )


@pytest.mark.asyncio
async def test_stub_general_summary_passes_and_validator_rejects_wrong_facts() -> None:
    request = _request(
        title="东京议会拟议交通法案",
        body="东京议会拟议一项交通法案，涉及3项合成调整与20%的票务变化。第二段仅用于测试。",
    )
    draft = await _draft(request)
    assert 60 <= summary_char_count(draft.summary_zh) <= 120
    assert "Synthetic Wire" in draft.summary_zh
    assert "12月27日" in draft.summary_zh
    assert "东京" in draft.summary_zh
    result = validate_summary_draft(draft, request)
    assert result.ok is True, result.reasons

    wrong_unit = _replace_summary(draft, summary_zh=draft.summary_zh.replace("3项", "7项"))
    result = validate_summary_draft(wrong_unit, request)
    assert result.ok is False
    assert any(reason.startswith("unsupported_number_unit") for reason in result.reasons)

    wrong_date = _replace_summary(draft, summary_zh=draft.summary_zh.replace("12月27日", "12月28日"))
    result = validate_summary_draft(wrong_date, request)
    assert result.ok is False
    assert any(reason.startswith("unsupported_date") for reason in result.reasons)

    escalated = _replace_summary(draft, summary_zh=draft.summary_zh.replace("拟议", "已生效"))
    result = validate_summary_draft(escalated, request)
    assert result.ok is False
    assert any(reason.startswith("unsupported_certainty") for reason in result.reasons)

    no_publisher = _replace_summary(
        draft, summary_zh=draft.summary_zh.replace("Synthetic Wire", "某机构")
    )
    result = validate_summary_draft(no_publisher, request)
    assert "missing_publisher" in result.reasons

    too_short = _replace_summary(draft, summary_zh="合成摘要太短。")
    result = validate_summary_draft(too_short, request)
    assert any(reason.startswith("invalid_length") for reason in result.reasons)


@pytest.mark.asyncio
async def test_interview_requires_speaker_attribution() -> None:
    request = _request(
        title="合成专家访谈",
        body="合成专家甲表示，合成交通计划仍需完善，目前仅处于拟议阶段。第二段合成正文。",
        content_type="interview",
    )
    draft = await _draft(request)
    result = validate_summary_draft(draft, request)
    assert result.ok is True, result.reasons
    assert "合成专家甲表示" in draft.summary_zh

    missing_speaker = _replace_summary(
        draft, summary_zh=draft.summary_zh.replace("合成专家甲表示", "有关方面称")
    )
    result = validate_summary_draft(missing_speaker, request)
    assert "missing_speaker_attribution" in result.reasons


@pytest.mark.asyncio
async def test_paper_requires_limitation_from_source() -> None:
    request = _request(
        title="合成研究论文",
        body="合成研究发现某项指标变化，但研究局限在于样本有限，结论尚需进一步验证。第二段合成正文。",
        content_type="paper",
    )
    draft = await _draft(request)
    result = validate_summary_draft(draft, request)
    assert result.ok is True, result.reasons
    assert "局限" in draft.summary_zh

    missing_limitation = _replace_summary(
        draft, summary_zh=draft.summary_zh.replace("局限", "特点")
    )
    result = validate_summary_draft(missing_limitation, request)
    assert "missing_limitation" in result.reasons


@pytest.mark.asyncio
async def test_sports_distinguishes_single_match_and_series() -> None:
    request = _request(
        title="合成足球赛",
        body="合成联赛系列赛首场比赛结束，主队以3比2战胜客队。第二段合成正文。",
        category_id=2,
    )
    draft = await _draft(request)
    result = validate_summary_draft(draft, request)
    assert result.ok is True, result.reasons
    assert "系列赛" in draft.summary_zh

    mismatch = _replace_summary(
        draft, summary_zh=draft.summary_zh.replace("系列赛", "单场")
    )
    result = validate_summary_draft(mismatch, request)
    assert "competition_scope_mismatch" in result.reasons

    missing_scope = _replace_summary(
        draft, summary_zh=draft.summary_zh.replace("系列赛", "该项")
    )
    result = validate_summary_draft(missing_scope, request)
    assert "missing_competition_scope" in result.reasons


@pytest.mark.asyncio
async def test_disputed_source_requires_attributed_claims() -> None:
    request = _request(
        title="合成政策争议",
        body="甲方代表称，合成补贴政策应暂缓实施。乙方代表称，该政策应立即实施，双方说法存在争议。",
    )
    draft = await _draft(request)
    result = validate_summary_draft(draft, request)
    assert result.ok is True, result.reasons
    assert draft.disputed_claims_json
    assert {item["speaker"] for item in draft.disputed_claims_json} == {"甲方代表", "乙方代表"}
    assert "甲方代表" in draft.summary_zh and "乙方代表" in draft.summary_zh

    missing_json = _replace_summary(draft, disputed_claims_json=None)
    result = validate_summary_draft(missing_json, request)
    assert "missing_disputed_claims" in result.reasons

    missing_speaker = _replace_summary(
        draft,
        summary_zh=draft.summary_zh.replace("甲方代表", "一方"),
    )
    result = validate_summary_draft(missing_speaker, request)
    assert any(reason.startswith("disputed_speaker_not_in_summary") for reason in result.reasons)
