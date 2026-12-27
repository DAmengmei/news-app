"""受控正文抽取单测：全文结构、脚本剥离、登录墙、付费墙与第三方例外。"""

from __future__ import annotations

from pathlib import Path

from app.ingestion.adapters.web_extractor import ContentExtractor, extract_clean_blocks

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sources"


def _html(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_full_page_yields_structured_plain_text_and_allowed_image() -> None:
    extractor = ContentExtractor()
    result = extractor.analyse_html(
        _html("full.html"),
        allow_images=True,
        base_url="https://fixtures.example.test/articles/full.html",
    )
    assert result.access_barrier is None
    assert result.third_party_exception is False
    types = [block["type"] for block in result.blocks]
    assert types == ["heading", "paragraph", "heading", "paragraph", "image", "paragraph"]
    assert [block["index"] for block in result.blocks] == list(range(len(result.blocks)))
    texts = [block.get("text", "") for block in result.blocks if block["type"] != "image"]
    assert "合成交通安排公布" in texts
    assert any("第二段" in text for text in texts)
    all_text = " ".join(texts)
    assert "script text must not enter body" not in all_text
    assert "版权所有 合成样本页脚" not in all_text
    image = next(block for block in result.blocks if block["type"] == "image")
    assert image["url"] == "https://fixtures.example.test/assets/synthetic-bus.jpg"
    assert image["allowed"] is True
    assert "合成公交线路示意" in image["caption"]
    assert image["credit"] == "合成图片社"
    assert all("<" not in str(block.get("text", "")) for block in result.blocks)


def test_image_is_omitted_when_not_allowed() -> None:
    blocks = extract_clean_blocks(
        _html("full.html"),
        allow_images=False,
        base_url="https://fixtures.example.test/articles/full.html",
    )
    assert [block["type"] for block in blocks] == [
        "heading",
        "paragraph",
        "heading",
        "paragraph",
        "paragraph",
    ]
    assert all(block["type"] != "image" for block in blocks)


def test_paywall_login_wall_and_third_party_pages_yield_no_body_blocks() -> None:
    extractor = ContentExtractor()
    restricted = extractor.analyse_html(_html("restricted.html"), allow_images=True)
    assert restricted.access_barrier == "paywall"
    assert restricted.blocks == []
    login_wall = extractor.analyse_html(_html("login_wall.html"), allow_images=True)
    assert login_wall.access_barrier == "login_wall"
    assert login_wall.blocks == []
    third_party = extractor.analyse_html(_html("third_party.html"), allow_images=True)
    assert third_party.third_party_exception is True
    assert third_party.access_barrier is None
    assert third_party.blocks == []
