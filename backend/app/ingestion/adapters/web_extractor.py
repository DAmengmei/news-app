"""受控网页正文抽取与网页索引列表适配器。

- lxml 负责移除脚本/导航/广告等非正文节点并识别登录墙、付费墙和第三方例外标记；
- 输出严格为纯文本块结构（标题/段落/可选获准图片），绝不保留 HTML；
- 无正文节点时使用 trafilatura 做保守的纯文本回退。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit

import lxml.html as lxml_html
import trafilatura

from app.ingestion.adapters.base import AdapterError, BaseAdapter
from app.ingestion.models import ListItem
from app.ingestion.safe_http import HttpResponse, host_allowed, path_allowed

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")

DROP_TAGS = (
    "script",
    "style",
    "noscript",
    "template",
    "iframe",
    "object",
    "embed",
    "form",
    "nav",
    "aside",
    "footer",
    "svg",
    "canvas",
    "button",
    "select",
    "textarea",
    "input",
)
PAYWALL_PHRASES = (
    "subscribe to continue reading",
    "subscribe to continue",
    "subscribe to read",
    "already a subscriber",
    "subscription required",
    "for subscribers only",
    "become a member to read",
    "付费后继续阅读",
    "订阅后继续阅读",
    "付费阅读",
    "会员专享",
    "仅限付费会员",
    "订阅会员",
)
LOGIN_PHRASES = (
    "sign in to continue reading",
    "sign in to continue",
    "sign in to read",
    "log in to continue",
    "login to continue",
    "login required",
    "please sign in",
    "登录后继续阅读",
    "登录后查看全文",
    "请先登录",
    "登录以继续",
)
THIRD_PARTY_PHRASES = (
    "third-party copyright",
    "third party copyright",
    "third-party material",
    "third-party content",
    "contains third party material",
    "第三方版权",
    "第三方著作权",
)


def clean_text(value: str | None) -> str:
    if not value:
        return ""
    return _WHITESPACE_RE.sub(" ", _CONTROL_RE.sub("", value)).strip()


@dataclass(slots=True)
class ExtractionResult:
    blocks: list[dict[str, Any]] = field(default_factory=list)
    access_barrier: str | None = None
    third_party_exception: bool = False
    title: str | None = None


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"true", "1", "yes", "on"}


def _detect_markers(tree) -> tuple[bool, bool, bool]:
    """返回 (paywall, login_wall, third_party_exception) 标记。"""
    paywall = False
    login = False
    third_party = False
    for meta in tree.xpath("//meta"):
        name = (meta.get("name") or meta.get("property") or "").strip().lower()
        content = (meta.get("content") or "").strip().lower()
        if name in {"paywall", "is_paywalled"} and content in {"true", "1", "yes"}:
            paywall = True
        if name in {"article:content_tier", "content-tier", "access", "access-level"} and content in {
            "locked",
            "paid",
            "subscriber",
            "subscribers",
            "premium",
            "members",
            "member",
        }:
            paywall = True
        if name in {"third-party-exception", "third_party_exception", "copyright-exception"} and _truthy(content):
            third_party = True
    for element in tree.iter():
        if not isinstance(element.tag, str):
            continue
        attrs = element.attrib
        if _truthy(attrs.get("data-paywall")):
            paywall = True
        if _truthy(attrs.get("data-login-required")) or _truthy(attrs.get("data-requires-login")):
            login = True
        if _truthy(attrs.get("data-third-party-exception")) or _truthy(
            attrs.get("data-copyright-exception")
        ):
            third_party = True
        tokens = " ".join(
            [
                attrs.get("class", ""),
                attrs.get("id", ""),
                attrs.get("data-access", ""),
                attrs.get("data-role", ""),
            ]
        ).lower()
        if re.search(
            r"(?:^|[\s_-])(paywall|subscriber[-_ ]?only|premium[-_ ]?gate|regwall)(?:$|[\s_-])",
            tokens,
        ):
            paywall = True
        if re.search(r"(?:^|[\s_-])(login[-_ ]?wall|loginwall|signin[-_ ]?wall|auth[-_ ]?wall)(?:$|[\s_-])", tokens):
            login = True
    return paywall, login, third_party


def _contains_any(text: str, phrases: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(phrase in lowered for phrase in phrases)


def _inside_figure(element) -> bool:
    parent = element.getparent()
    while parent is not None:
        if isinstance(parent.tag, str) and parent.tag.lower() == "figure":
            return True
        parent = parent.getparent()
    return False


def _append_text_block(blocks: list[dict[str, Any]], block_type: str, text: str, **extra: Any) -> None:
    cleaned = clean_text(text)
    if not cleaned:
        return
    block = {"index": len(blocks), "type": block_type, "text": cleaned}
    block.update(extra)
    blocks.append(block)


def _append_image_block(
    blocks: list[dict[str, Any]],
    image,
    *,
    allow_images: bool,
    base_url: str | None,
) -> None:
    if not allow_images:
        return
    src = (image.get("src") or image.get("data-src") or "").strip()
    if not src:
        return
    url = urljoin(base_url, src) if base_url else src
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return
    caption = ""
    credit = image.get("data-credit") or ""
    parent = image.getparent()
    figure = None
    while parent is not None:
        if isinstance(parent.tag, str) and parent.tag.lower() == "figure":
            figure = parent
            break
        parent = parent.getparent()
    if figure is not None:
        caption_el = figure.find(".//figcaption")
        if caption_el is not None:
            caption = clean_text(caption_el.text_content())
        credit = credit or figure.get("data-credit") or ""
    if not caption:
        caption = clean_text(image.get("alt"))
    blocks.append(
        {
            "index": len(blocks),
            "type": "image",
            "url": url,
            "caption": caption,
            "credit": clean_text(credit),
            "allowed": True,
        }
    )


class ContentExtractor:
    def analyse_html(
        self,
        html: str,
        *,
        allow_images: bool = False,
        base_url: str | None = None,
    ) -> ExtractionResult:
        try:
            tree = lxml_html.fromstring(html)
        except Exception:  # noqa: BLE001 - 无法解析时不提取任何正文
            return ExtractionResult(blocks=[], access_barrier=None, third_party_exception=False)
        title = None
        title_nodes = tree.xpath("//title/text()")
        if title_nodes:
            title = clean_text(title_nodes[0])
        raw_text = clean_text(tree.text_content())
        paywall_marker, login_marker, third_party_marker = _detect_markers(tree)
        paywall_phrase = _contains_any(raw_text, PAYWALL_PHRASES)
        login_phrase = _contains_any(raw_text, LOGIN_PHRASES)
        third_party_phrase = _contains_any(raw_text, THIRD_PARTY_PHRASES)
        if paywall_marker or paywall_phrase:
            return ExtractionResult(
                blocks=[],
                access_barrier="paywall",
                third_party_exception=third_party_marker or third_party_phrase,
                title=title,
            )
        if login_marker or login_phrase:
            return ExtractionResult(
                blocks=[],
                access_barrier="login_wall",
                third_party_exception=third_party_marker or third_party_phrase,
                title=title,
            )
        if third_party_marker or third_party_phrase:
            # 第三方版权例外不产出任何可展示/可摘要正文块。
            return ExtractionResult(
                blocks=[],
                access_barrier=None,
                third_party_exception=True,
                title=title,
            )

        for tag in DROP_TAGS:
            for element in tree.xpath(f"//{tag}"):
                element.drop_tree()

        candidates = []
        for xpath in ("//article", "//main", "//*[@itemprop='articleBody']", "//*[@role='main']"):
            candidates.extend(tree.xpath(xpath))
        root = tree.body if tree.body is not None else tree
        if candidates:
            best = max(candidates, key=lambda node: len(clean_text(node.text_content())))
            if len(clean_text(best.text_content())) >= 40:
                root = best

        blocks: list[dict[str, Any]] = []
        for element in root.iter():
            if not isinstance(element.tag, str):
                continue
            tag = element.tag.lower()
            if _inside_figure(element):
                continue
            if tag in {"h1", "h2", "h3"}:
                _append_text_block(
                    blocks,
                    "heading",
                    element.text_content(),
                    level=int(tag[1]),
                )
            elif tag == "p":
                _append_text_block(blocks, "paragraph", element.text_content())
            elif tag == "li":
                _append_text_block(blocks, "paragraph", element.text_content())
            elif tag == "blockquote":
                if not element.xpath(".//p"):
                    _append_text_block(blocks, "paragraph", element.text_content())
            elif tag == "figure":
                for image in element.xpath(".//img"):
                    _append_image_block(
                        blocks,
                        image,
                        allow_images=allow_images,
                        base_url=base_url,
                    )
            elif tag == "img":
                _append_image_block(
                    blocks,
                    element,
                    allow_images=allow_images,
                    base_url=base_url,
                )

        if not blocks:
            try:
                extracted = trafilatura.extract(
                    html,
                    include_comments=False,
                    include_tables=False,
                    favor_precision=True,
                    output_format="txt",
                )
            except Exception:  # noqa: BLE001
                extracted = None
            if extracted:
                for part in re.split(r"\n\s*\n+|\n", extracted):
                    _append_text_block(blocks, "paragraph", part)
        return ExtractionResult(
            blocks=blocks,
            access_barrier=None,
            third_party_exception=False,
            title=title,
        )

    def extract_clean_blocks(
        self,
        html: str,
        allow_images: bool = False,
        base_url: str | None = None,
    ) -> list[dict[str, Any]]:
        return self.analyse_html(
            html,
            allow_images=allow_images,
            base_url=base_url,
        ).blocks


def extract_clean_blocks(
    html: str,
    allow_images: bool = False,
    base_url: str | None = None,
) -> list[dict[str, Any]]:
    return ContentExtractor().extract_clean_blocks(
        html,
        allow_images=allow_images,
        base_url=base_url,
    )


class WebIndexAdapter(BaseAdapter):
    """受控网页索引适配器：只提取同域、允许路径内的链接作为列表线索。"""

    def parse_list(self, response: HttpResponse, source) -> list[ListItem]:
        try:
            tree = lxml_html.fromstring(response.text)
        except Exception as exc:  # noqa: BLE001
            raise AdapterError("web_index_parse_error") from exc
        items: list[ListItem] = []
        seen: set[str] = set()
        allowed_domains = [source.base_domain]
        allowed_paths = list(source.allowed_paths or [])
        for anchor in tree.xpath("//a[@href]"):
            href = (anchor.get("href") or "").strip()
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
                continue
            url = urljoin(response.url, href)
            parts = urlsplit(url)
            if parts.scheme not in {"http", "https"} or not parts.hostname:
                continue
            if not host_allowed(parts.hostname, allowed_domains):
                continue
            if not path_allowed(parts.path or "/", allowed_paths):
                continue
            # 去掉 fragment，保留原始 query。
            canonical = url.split("#", 1)[0]
            if canonical in seen:
                continue
            seen.add(canonical)
            title = clean_text(anchor.text_content()) or canonical
            items.append(
                ListItem(
                    url=canonical,
                    canonical_url=canonical,
                    title=title,
                    origin_name=getattr(source, "name", None),
                    metadata={"provenance": "web_index"},
                )
            )
        return items
