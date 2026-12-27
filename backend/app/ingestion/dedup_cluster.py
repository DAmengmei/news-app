"""同稿去重、转载链溯源、事件聚类与实质进展判定（M1-04）。

设计要点：
- URL / 原稿编号 / 64-bit SimHash（汉明距离 ≤ 3）/ 转载署名多信号识别同稿；
- 同稿（转载）共享 origin_group_key，保留 earliest_source_article_id 与转载链；
- 外部事件编号不同的同城事件强制分开；仅标题相似不合并；
- 按地点、实体（由标题对象词与元数据近似）、动作、对象、时间段聚类；
- 只有新的实质动作阶段（如“拟议”→“表决通过”）才输出 PendingProgress；
- M1-04 只持久化 Event/Article/ArticleVersion，不写占位摘要或 EventVersion；
  待摘要的进展通过 PendingProgress 返回，供 M1-05 生成摘要后原子发布正式进展。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any, Sequence
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import and_, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.content import (
    Article,
    ArticleVersion,
    Event,
    EventCategory,
    EventEntity,
    Source,
)
from app.services.eligibility import classify_event_region, skip_reason_for_region
from app.services.entity_normalizer import (
    LocationMatch,
    extract_event_locations,
    find_location_matches,
    normalize_entity_list,
    normalize_text,
)

UTC = timezone.utc

TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "dclid",
    "msclkid",
    "mc_cid",
    "mc_eid",
    "igshid",
    "spm",
    "ref",
    "ref_src",
    "ref_url",
    "sourceid",
    "yclid",
}
EVENT_CLUSTER_WINDOW = timedelta(hours=72)
EXTERNAL_KEY_WINDOW = timedelta(days=14)
DUPLICATE_LOOKBACK = timedelta(days=30)
SIMHASH_MAX_HAMMING = 3
OBJECT_SIMILARITY_THRESHOLD = 0.6

_CJK_RE = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]+")
_LATIN_WORD_RE = re.compile(r"[a-z0-9]+")
_WHITESPACE_RE = re.compile(r"\s+")


# ── URL 规范化 ─────────────────────────────────────────────────────────────
def canonicalize_url(url: str) -> str:
    """移除跟踪参数、归一化协议/主机/尾斜杠与参数顺序。"""
    text = (url or "").strip()
    if not text:
        return ""
    parts = urlsplit(text)
    scheme = "https" if parts.scheme.lower() in {"http", "https"} else parts.scheme.lower()
    host = (parts.hostname or "").lower().rstrip(".")
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and not (
        (scheme == "https" and port == 443) or (parts.scheme.lower() == "http" and port == 80)
    ):
        netloc = f"{netloc}:{port}"
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if path != "/":
        path = path.rstrip("/")
    query_pairs: list[tuple[str, str]] = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        lowered = key.lower()
        if lowered.startswith("utm_") or lowered in TRACKING_QUERY_KEYS:
            continue
        query_pairs.append((key, value))
    query_pairs.sort()
    return urlunsplit((scheme, netloc, path, urlencode(query_pairs), ""))


def hash_canonical_url(canonical_url: str) -> str:
    return hashlib.sha256(canonical_url.encode("utf-8")).hexdigest()


# ── 正文指纹 ───────────────────────────────────────────────────────────────
def _clean_block_text(text: str | None) -> str:
    if not text:
        return ""
    return _WHITESPACE_RE.sub(" ", str(text)).strip()


def body_text(blocks: Sequence[dict[str, Any]] | None) -> str:
    parts: list[str] = []
    for block in blocks or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") in {"paragraph", "heading", "quote"}:
            text = _clean_block_text(block.get("text"))
            if text:
                parts.append(text)
    return "\n".join(parts)


def body_text_hash(blocks: Sequence[dict[str, Any]] | None) -> str | None:
    parts: list[str] = []
    for block in blocks or []:
        if not isinstance(block, dict):
            continue
        block_type = str(block.get("type") or "")
        if block_type not in {"paragraph", "heading", "quote"}:
            continue
        # 一级标题是报道标题（另有 title_original 字段），不计入正文哈希，
        # 这样仅改标题的同稿转载可以复用同源同文摘要缓存。
        if block_type == "heading" and str(block.get("level")) == "1":
            continue
        text = _clean_block_text(block.get("text"))
        if not text:
            continue
        level = block.get("level") if block_type == "heading" else ""
        parts.append(f"{block_type}|{level}|{text}")
    if not parts:
        return None
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def _fingerprint_tokens(blocks: Sequence[dict[str, Any]] | None) -> list[str]:
    paragraphs = [
        _clean_block_text(block.get("text"))
        for block in blocks or []
        if isinstance(block, dict) and block.get("type") == "paragraph"
    ]
    text = " ".join(part for part in paragraphs if part)
    if not text:
        text = body_text(blocks)
    tokens: list[str] = []
    for chunk in _CJK_RE.findall(text):
        if len(chunk) == 1:
            tokens.append(chunk)
        else:
            tokens.extend(chunk[index : index + 2] for index in range(len(chunk) - 1))
    tokens.extend(_LATIN_WORD_RE.findall(text.casefold()))
    return tokens


def compute_simhash(blocks: Sequence[dict[str, Any]] | None) -> int | None:
    """64-bit SimHash（段落文本特征；忽略标题/图片变化），存储为有符号 BIGINT。"""
    tokens = _fingerprint_tokens(blocks)
    if not tokens:
        return None
    vector = [0] * 64
    for token, weight in Counter(tokens).items():
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        hashed = int.from_bytes(digest[:8], "big")
        for bit in range(64):
            vector[bit] += weight if (hashed >> bit) & 1 else -weight
    unsigned = 0
    for bit in range(64):
        if vector[bit] > 0:
            unsigned |= 1 << bit
    if unsigned >= 1 << 63:
        unsigned -= 1 << 64
    return unsigned


def hamming_distance(left: int | None, right: int | None) -> int:
    if left is None or right is None:
        return 64
    left_u = left & ((1 << 64) - 1)
    right_u = right & ((1 << 64) - 1)
    return bin(left_u ^ right_u).count("1")


# ── 动作/实质进展词表 ─────────────────────────────────────────────────────
@dataclass(frozen=True, slots=True)
class ActionRule:
    family: str
    action: str
    stage: int
    label: str
    patterns: tuple[str, ...]
    order: int

    def compiled(self) -> tuple[re.Pattern[str], ...]:
        return tuple(re.compile(pattern, re.IGNORECASE) for pattern in self.patterns)


_ACTION_RULES: tuple[ActionRule, ...] = (
    ActionRule(
        "legislation",
        "sign",
        4,
        "签署生效",
        (
            r"签署(?:成为法律|生效)?",
            r"signed\s+into\s+law",
            r"signs?\s+(?:the\s+)?(?:bill|law|act)",
            r"\benacts?\b",
        ),
        0,
    ),
    ActionRule(
        "legislation",
        "approve",
        3,
        "表决通过",
        (
            r"表决通过|投票通过|审议通过|正式通过|获得通过",
            r"(?:parliament|congress|assembly|senate|house|lawmakers|legislature)\s+(?:has\s+)?(?:passed|approved|adopted)",
            r"(?:passes|passed|approves|approved|adopts|adopted)\s+(?:the\s+)?(?:bill|law|resolution|measure|act)",
            r"\bbill\s+(?:passes|passed|approved)",
        ),
        1,
    ),
    ActionRule(
        "legislation",
        "veto",
        3,
        "否决",
        (r"否决", r"\bvetoed?\b", r"\bvetoes\b"),
        2,
    ),
    ActionRule(
        "legislation",
        "propose",
        1,
        "拟议/提出",
        (
            r"拟议|提议|提出(?:了)?(?:一项|一项新的|新的)?(?:法案|议案|草案|计划)",
            r"公布(?:了)?(?:一份)?(?:法案|议案|草案|计划)",
            r"\bproposes?\b",
            r"\bproposed\b",
            r"\bintroduces?\s+(?:a\s+|the\s+)?(?:bill|law|plan|measure|act)",
            r"\bunveils?\s+(?:a\s+|the\s+)?(?:bill|law|plan|measure|act)",
            r"\bdraft\s+(?:bill|law|act|measure)\b",
        ),
        3,
    ),
    ActionRule(
        "sports",
        "final",
        3,
        "公布终场比分",
        (
            r"终场|最终比分|全场比分|终场比分",
            r"\bfinal\s+score\b",
            r"\bfull[-\s]?time\b",
            r"\bdefeats?\b",
            r"\bdefeated\b",
            r"\bbeats?\s+[A-Za-z0-9]",
            r"\bwins?\s+\d",
            r"\bwon\s+\d",
        ),
        4,
    ),
    ActionRule(
        "sports",
        "postpone",
        1,
        "延期",
        (
            r"(?:比赛|赛事|match|game)\s*(?:延期|推迟|取消)",
            r"(?:比赛|赛事)延期|赛事推迟",
            r"\bpostponed?\s+(?:match|game|fixture)\b",
            r"\b(?:match|game|fixture)\s+postponed\b",
        ),
        5,
    ),
    ActionRule(
        "sports",
        "result_update",
        2,
        "赛果更新",
        (
            r"复赛|半决赛|决赛|晋级|淘汰",
            r"\bsemi[-\s]?final\b",
            r"\bquarter[-\s]?final\b",
            r"\badvances?\s+to\b",
        ),
        6,
    ),
    ActionRule(
        "disaster",
        "quake",
        1,
        "地震事件",
        (r"地震|余震", r"\bearthquake\b", r"\baftershock\b", r"\bquake\b"),
        7,
    ),
    ActionRule(
        "disaster",
        "incident",
        1,
        "灾害/突发事件",
        (
            r"爆炸|山火|洪水|台风|飓风|风暴|海啸|枪击|袭击",
            r"\bexplosion\b",
            r"\bwildfire\b",
            r"\bflood\b",
            r"\btyphoon\b",
            r"\bhurricane\b",
            r"\bstorm\b",
            r"\btsunami\b",
            r"\bshooting\b",
            r"\battack\b",
        ),
        8,
    ),
    ActionRule(
        "legal",
        "arrest",
        1,
        "逮捕",
        (r"逮捕", r"\barrest(?:ed|s)?\b"),
        9,
    ),
    ActionRule(
        "legal",
        "charge",
        2,
        "起诉/指控",
        (r"起诉|指控|被控", r"\bindicted\b", r"\bcharged\b"),
        10,
    ),
    ActionRule(
        "legal",
        "verdict",
        3,
        "判决",
        (r"判决|判刑|定罪", r"\bverdict\b", r"\bsentenced\b", r"\bconvicted\b"),
        11,
    ),
    ActionRule(
        "politics",
        "resign",
        2,
        "辞职",
        (r"辞职|引咎辞职", r"\bresigns?\b", r"\bresigned\b"),
        12,
    ),
    ActionRule(
        "politics",
        "appoint",
        2,
        "任命",
        (r"任命", r"\bappoints?\b", r"\bappointed\b"),
        13,
    ),
    ActionRule(
        "science",
        "launch",
        2,
        "发射",
        (r"发射|升空", r"\blaunch(?:es|ed)?\b", r"\blift[-\s]?off\b"),
        14,
    ),
)

_ACTION_RULE_COMPILED: tuple[tuple[ActionRule, tuple[re.Pattern[str], ...]], ...] = tuple(
    (rule, rule.compiled()) for rule in _ACTION_RULES
)
_ACTION_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    pattern for _rule, patterns in _ACTION_RULE_COMPILED for pattern in patterns
)

_STOPWORDS = {
    "the",
    "a",
    "an",
    "of",
    "to",
    "in",
    "on",
    "for",
    "and",
    "at",
    "by",
    "with",
    "from",
    "is",
    "are",
    "was",
    "were",
    "has",
    "have",
    "had",
    "will",
    "be",
    "as",
    "that",
    "this",
    "its",
    "after",
    "over",
    "amid",
    "into",
    "new",
    "的",
    "了",
    "在",
    "与",
    "和",
    "及",
    "将",
    "已",
    "被",
    "对",
    "为",
    "于",
    "中",
}


@dataclass(frozen=True, slots=True)
class ActionSignature:
    family: str
    action: str
    stage: int
    change_label: str | None = None
    matched: bool = False


def extract_action(title: str | None, lead_text: str | None = None) -> ActionSignature:
    """从标题（优先）或正文开头匹配动作阶段；识别不到时返回 general/report。"""
    for text in (title or "", (lead_text or "")[:1200]):
        if not text.strip():
            continue
        matched: list[ActionRule] = []
        for rule, patterns in _ACTION_RULE_COMPILED:
            if any(pattern.search(text) for pattern in patterns):
                matched.append(rule)
        if matched:
            best = sorted(matched, key=lambda rule: (-rule.stage, rule.order))[0]
            return ActionSignature(
                family=best.family,
                action=best.action,
                stage=best.stage,
                change_label=best.label,
                matched=True,
            )
    return ActionSignature(family="general", action="report", stage=0, change_label=None, matched=False)


@dataclass(frozen=True, slots=True)
class ObjectSignature:
    tokens: frozenset[str]
    key: str


def _title_tokens(text: str) -> frozenset[str]:
    tokens: set[str] = set()
    for chunk in _CJK_RE.findall(text):
        if len(chunk) == 1:
            tokens.add(chunk)
        else:
            tokens.update(chunk[index : index + 2] for index in range(len(chunk) - 1))
    for word in _LATIN_WORD_RE.findall(text.casefold()):
        if word not in _STOPWORDS and len(word) > 1:
            tokens.add(word)
    return frozenset(tokens)


def object_signature(title: str | None, *, metadata: dict[str, Any] | None = None) -> ObjectSignature:
    raw_title = (title or "").strip()
    normalized = normalize_text(raw_title)
    if metadata and metadata.get("event_object"):
        normalized = normalize_text(str(metadata["event_object"]))
    without_location = normalized
    for match in find_location_matches(raw_title):
        alias_norm = normalize_text(match.matched_alias)
        if alias_norm:
            without_location = without_location.replace(alias_norm, " ")
    stripped = without_location
    for pattern in _ACTION_PATTERNS:
        stripped = pattern.sub(" ", stripped)
    tokens = _title_tokens(stripped)
    if not tokens:
        tokens = _title_tokens(without_location)
    key = "|".join(sorted(tokens))
    return ObjectSignature(tokens=tokens, key=key)


def object_similarity(left: ObjectSignature, right: ObjectSignature) -> float:
    if not left.tokens or not right.tokens:
        return 0.0
    if left.tokens == right.tokens:
        return 1.0
    intersection = len(left.tokens & right.tokens)
    union = len(left.tokens | right.tokens)
    jaccard = intersection / union if union else 0.0
    sequence = SequenceMatcher(None, left.key, right.key).ratio()
    return max(jaccard, sequence * 0.75)


@dataclass(frozen=True, slots=True)
class EventSignature:
    region: str
    location_label: str
    action: ActionSignature
    obj: ObjectSignature
    content_type: str
    external_event_key: str | None
    entities: tuple[str, ...]


def build_event_signature(
    *,
    region: str,
    location_label: str,
    title: str,
    lead_text: str | None = None,
    content_type: str,
    external_event_key: str | None,
    metadata: dict[str, Any] | None = None,
) -> EventSignature:
    metadata = metadata or {}
    return EventSignature(
        region=region,
        location_label=location_label,
        action=extract_action(title, lead_text),
        obj=object_signature(title, metadata=metadata),
        content_type=content_type,
        external_event_key=external_event_key,
        entities=normalize_entity_list(metadata.get("event_entities") or metadata.get("entities")),
    )


# ── 数据类 ─────────────────────────────────────────────────────────────────
@dataclass(slots=True)
class PendingProgress:
    """待摘要的实质进展（M1-05 生成摘要后再原子发布为 EventVersion）。"""

    event_id: int
    article_id: int
    article_version_id: int
    news_at: datetime
    occurred_at: datetime | None
    action: str
    action_family: str
    stage: int
    change_note: str | None
    is_initial: bool
    region: str
    location_label: str


@dataclass(slots=True)
class ExtractedArticle:
    source_id: int
    source_name: str
    source_code: str
    canonical_url: str
    title: str
    blocks: list[dict[str, Any]]
    original_lang: str
    published_at: datetime
    fetched_at: datetime
    occurred_at: datetime | None = None
    published_precision: str = "second"
    published_tz_offset: str | None = None
    source_modified_at: datetime | None = None
    source_item_id: str | None = None
    author: str | None = None
    display_status: str = "full"
    statement_kind: str | None = None
    external_event_key: str | None = None
    content_type: str = "report"
    competition_year: int | None = None
    origin_name: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    license_snapshot: dict[str, Any] = field(default_factory=dict)
    page_location: str | None = None
    page_impact_locations: list[str] = field(default_factory=list)
    http_etag: str | None = None
    http_last_modified: str | None = None


@dataclass(slots=True)
class IngestOutcome:
    raw_status: str
    article_id: int | None = None
    version_id: int | None = None
    event_id: int | None = None
    skip_reason: str | None = None
    pending_progress: PendingProgress | None = None
    created_event: bool = False
    created_article: bool = False
    created_version: bool = False
    merge_kind: str | None = None
    region: str | None = None
    location_label: str | None = None


@dataclass(slots=True)
class SplitPayload:
    article_ids: tuple[int, ...]
    external_event_key: str
    region: str | None = None
    location_label: str | None = None
    primary_category_id: int | None = None


# ── 元数据辅助 ─────────────────────────────────────────────────────────────
def infer_original_lang(title: str, metadata: dict[str, Any] | None = None) -> str:
    metadata = metadata or {}
    explicit = metadata.get("original_lang") or metadata.get("language")
    if explicit:
        text = str(explicit).strip()
        mapping = {
            "zh": "zh-CN",
            "zh-cn": "zh-CN",
            "zh-hans": "zh-CN",
            "zh-cantonese": "zh-HK",
            "en": "en",
            "ja": "ja",
            "ko": "ko",
        }
        return mapping.get(text.casefold(), text[:16])
    if re.search(r"[\u3040-\u30ff]", title or ""):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", title or ""):
        return "ko"
    if re.search(r"[\u3400-\u9fff]", title or ""):
        return "zh-CN"
    return "en"


def infer_content_type(title: str, metadata: dict[str, Any] | None = None) -> str:
    metadata = metadata or {}
    explicit = metadata.get("content_type")
    if explicit in {"report", "interview", "press_briefing", "paper", "official_notice"}:
        return explicit
    text = (title or "").casefold()
    if any(term in text for term in ("访谈", "专访", "interview")):
        return "interview"
    if any(term in text for term in ("记者会", "新闻发布会", "press briefing", "press conference")):
        return "press_briefing"
    if any(term in text for term in ("论文", "研究", "paper", "study")):
        return "paper"
    if any(term in text for term in ("官方公告", "公告", "official notice", "notice")):
        return "official_notice"
    return "report"


_CATEGORY_RULES: tuple[tuple[int, tuple[str, ...]], ...] = (
    (14, ("地震", "余震", "洪水", "台风", "飓风", "山火", "风暴", "海啸", "灾害", "救援", "earthquake", "quake", "flood", "typhoon", "hurricane", "wildfire", "tsunami", "disaster")),
    (13, ("交通", "铁路", "地铁", "公交", "航班", "机场", "道路", "桥梁", "港口", "transport", "railway", "subway", "transit", "flight", "airport", "road", "bridge", "port", "traffic")),
    (12, ("能源", "电力", "石油", "天然气", "电网", "矿产", "水资源", "energy", "power", "oil", "gas", "grid", "mining", "water")),
    (11, ("教育", "学校", "大学", "就业", "招聘", "劳动", "education", "school", "university", "employment", "jobs", "labour", "labor")),
    (10, ("法院", "判决", "诉讼", "法律", "司法", "起诉", "court", "verdict", "lawsuit", "legislation", "bill")),
    (9, ("外交", "制裁", "冲突", "条约", "峰会", "军事", "diplomacy", "sanction", "conflict", "treaty", "summit", "military")),
    (8, ("气候", "环境", "污染", "温室", "climate", "environment", "pollution", "emissions")),
    (7, ("文化", "娱乐", "电影", "音乐", "艺术", "culture", "entertainment", "film", "music", "art")),
    (6, ("健康", "医院", "疫情", "疾病", "医疗", "health", "hospital", "outbreak", "disease", "medical")),
    (4, ("财经", "经济", "市场", "股市", "汇率", "利率", "通胀", "银行", "finance", "economy", "market", "stocks", "inflation", "bank")),
    (1, ("科技", "人工智能", "芯片", "网络", "软件", "tech", "chip", "software", "internet", "artificial intelligence")),
    (2, ("体育", "比赛", "球队", "足球", "篮球", "奥运", "sports", "match", "team", "football", "basketball", "olympic")),
    (3, ("学术", "研究", "论文", "科学", "research", "study", "paper", "science")),
)


def classify_category(title: str, text: str | None = None, metadata: dict[str, Any] | None = None) -> int:
    metadata = metadata or {}
    explicit = metadata.get("primary_category_id")
    if isinstance(explicit, int) and 1 <= explicit <= 14:
        return explicit
    haystack = f"{title or ''} {((text or '')[:800])}".casefold()
    for category_id, terms in _CATEGORY_RULES:
        if any(term.casefold() in haystack for term in terms):
            return category_id
    return 5  # 公共事务


def _chain_entry(article: Article, source_name: str, *, relation: str) -> dict[str, Any]:
    return {
        "source_name": source_name,
        "canonical_url": article.canonical_url,
        "published_at": article.published_at.astimezone(UTC).isoformat(),
        "relation": relation,
    }


def _parse_chain_datetime(entry: dict[str, Any]) -> datetime | None:
    value = entry.get("published_at")
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


# ── 服务 ───────────────────────────────────────────────────────────────────
class DedupClusterService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory

    # -- 公共入口 ---------------------------------------------------------
    async def ingest_article(self, extracted: ExtractedArticle) -> IngestOutcome:
        async with self.session_factory() as session:
            async with session.begin():
                return await self._ingest_article(session, extracted)

    async def split_event(self, event_id: int, payload: SplitPayload) -> int:
        async with self.session_factory() as session:
            async with session.begin():
                new_event = await self._split_event(session, event_id, payload)
                return int(new_event.id)

    async def resolve_event_target(self, event_id: int) -> int | None:
        """旧链接解析：若事件被拆分则跟随到新的活动事件 ID。"""
        async with self.session_factory() as session:
            current_id: int | None = event_id
            seen: set[int] = set()
            while current_id is not None and current_id not in seen:
                seen.add(current_id)
                event = await session.get(Event, current_id)
                if event is None:
                    return None
                if event.status == "split" and event.split_into_event_ids:
                    current_id = int(event.split_into_event_ids[0])
                    continue
                return int(event.id)
            return None

    # -- 地域 -------------------------------------------------------------
    def _location_metadata(self, extracted: ExtractedArticle) -> dict[str, Any]:
        metadata = dict(extracted.metadata or {})
        if extracted.page_location and not any(
            metadata.get(key)
            for key in (
                "occurrence_location",
                "event_location",
                "location",
                "place",
                "geo_placename",
                "city",
                "country",
                "primary_location",
            )
        ):
            metadata["location"] = extracted.page_location
        if extracted.page_impact_locations:
            existing = metadata.get("impact_locations")
            if isinstance(existing, (list, tuple)):
                metadata["impact_locations"] = [*existing, *extracted.page_impact_locations]
            else:
                metadata["impact_locations"] = list(extracted.page_impact_locations)
        return metadata

    def _region_info(self, extracted: ExtractedArticle) -> tuple[str | None, str | None, LocationMatch | None, list[LocationMatch], dict[str, Any]]:
        metadata = self._location_metadata(extracted)
        text = body_text(extracted.blocks)
        occurrence, impacts = extract_event_locations(extracted.title, text, metadata)
        region, basis = classify_event_region(occurrence, impacts)
        location_label: str | None = None
        if region is not None:
            if basis == "occurrence" and occurrence is not None:
                location_label = occurrence.info.label
            else:
                match = next(m for m in impacts if m.info.region == region)
                location_label = match.info.label
        return region, location_label, occurrence, impacts, metadata

    # -- 主流程 -----------------------------------------------------------
    async def _ingest_article(self, session: AsyncSession, extracted: ExtractedArticle) -> IngestOutcome:
        canonical = canonicalize_url(extracted.canonical_url)
        url_hash = hash_canonical_url(canonical)
        blocks = [dict(block) for block in extracted.blocks]
        content_hash = body_text_hash(blocks)
        simhash = compute_simhash(blocks)
        text = body_text(blocks)
        title = (extracted.title or "").strip()
        lead = text[:1200]

        region, location_label, occurrence, impacts, location_metadata = self._region_info(extracted)

        existing_row = (
            await session.execute(
                select(Article, ArticleVersion)
                .join(
                    ArticleVersion,
                    and_(
                        ArticleVersion.article_id == Article.id,
                        ArticleVersion.version_no == Article.current_version_no,
                    ),
                )
                .where(or_(Article.canonical_url == canonical, Article.url_hash == url_hash))
            )
        ).first()
        if existing_row is not None:
            article, current_version = existing_row
            event = await session.get(Event, article.event_id)
            if (
                event is not None
                and extracted.external_event_key
                and event.external_event_key
                and extracted.external_event_key != event.external_event_key
            ):
                group_ids = [
                    int(row[0])
                    for row in (
                        await session.execute(
                            select(Article.id).where(
                                Article.event_id == event.id,
                                Article.origin_group_key == article.origin_group_key,
                            )
                        )
                    ).all()
                ]
                split_event = await self._split_event(
                    session,
                    event.id,
                    SplitPayload(
                        article_ids=tuple(group_ids or [article.id]),
                        external_event_key=extracted.external_event_key,
                        region=region,
                        location_label=location_label,
                    ),
                )
                event = await session.get(Event, int(split_event.id))
            new_version: ArticleVersion | None = None
            if content_hash and content_hash != current_version.body_text_hash:
                next_version_no = article.current_version_no + 1
                new_version = self._build_version(
                    article.id,
                    version_no=next_version_no,
                    extracted=extracted,
                    blocks=blocks,
                    content_hash=content_hash,
                )
                session.add(new_version)
                await session.flush()
                article.current_version_no = next_version_no
                article.content_simhash = simhash
                article.display_status = extracted.display_status
                article.source_item_id = article.source_item_id or extracted.source_item_id
                if event is not None:
                    event.updated_at = extracted.fetched_at
            return IngestOutcome(
                raw_status="dedup_merged",
                article_id=int(article.id),
                version_id=int(
                    new_version.id if new_version is not None else current_version.id
                ),
                event_id=int(event.id) if event is not None else int(article.event_id),
                created_version=new_version is not None,
                merge_kind="same_url",
                region=event.region if event is not None else region,
                location_label=event.location_label if event is not None else location_label,
            )

        if region is None or location_label is None:
            reason = skip_reason_for_region(
                occurrence, impacts, title, text, location_metadata
            )
            return IngestOutcome(
                raw_status="skipped_region",
                skip_reason=reason or "region:no_target_location",
                region=None,
            )

        external_key = (extracted.external_event_key or "").strip() or None
        content_type = infer_content_type(title, extracted.metadata)
        incoming_action = extract_action(title, lead)
        incoming_object = object_signature(title, metadata=location_metadata)
        incoming_entities = normalize_entity_list(
            location_metadata.get("event_entities") or location_metadata.get("entities")
        )

        duplicate = await self._find_duplicate(
            session,
            extracted=extracted,
            canonical=canonical,
            region=region,
            location_label=location_label,
            action=incoming_action,
            content_type=content_type,
            external_key=external_key,
            incoming_simhash=simhash,
            lead=lead,
        )
        if duplicate is not None:
            matched_article, matched_version, matched_source_name, matched_event = duplicate
            origin_group_key = matched_article.origin_group_key
            previous_earliest_id = matched_article.earliest_source_article_id or matched_article.id
            chain = [dict(entry) for entry in (matched_article.repost_chain_json or [])]
            chain.append(
                _chain_entry(
                    matched_article,
                    matched_source_name,
                    relation=(
                        "original"
                        if matched_article.earliest_source_article_id is None
                        else "repost"
                    ),
                )
            )
            article = await self._create_article(
                session,
                extracted=extracted,
                canonical=canonical,
                url_hash=url_hash,
                event_id=int(matched_event.id),
                origin_group_key=origin_group_key,
                earliest_source_article_id=int(previous_earliest_id),
                chain=chain,
                simhash=simhash,
            )
            version = self._build_version(
                article.id,
                version_no=1,
                extracted=extracted,
                blocks=blocks,
                content_hash=content_hash,
            )
            session.add(version)
            await session.flush()
            earliest = await self._refresh_group_earliest(session, origin_group_key)
            article.earliest_source_article_id = (
                None if earliest is not None and earliest.id == article.id else (int(earliest.id) if earliest is not None else None)
            )
            await self._refresh_event_groups(session, matched_event)
            self._update_event_on_join(matched_event, extracted, external_key)
            pending = await self._pending_progress_for(
                session,
                event=matched_event,
                article=article,
                version=version,
                extracted=extracted,
                action=incoming_action,
                region=region,
                location_label=location_label,
                exclude_article_id=article.id,
                extra_news_at_candidates=[
                    parsed
                    for parsed in (_parse_chain_datetime(entry) for entry in chain)
                    if parsed is not None
                ],
            )
            return IngestOutcome(
                raw_status="dedup_merged",
                article_id=int(article.id),
                version_id=int(version.id),
                event_id=int(matched_event.id),
                pending_progress=pending,
                created_article=True,
                created_version=True,
                merge_kind="repost",
                region=region,
                location_label=location_label,
            )

        # 不是同稿：尝试按事件签名加入已有事件
        matched_event_id, existing_signatures = await self._match_event(
            session,
            extracted=extracted,
            region=region,
            location_label=location_label,
            action=incoming_action,
            obj=incoming_object,
            content_type=content_type,
            external_key=external_key,
        )
        if matched_event_id is not None:
            event = await session.get(Event, matched_event_id)
            assert event is not None
            origin_group_key = self._new_origin_group_key(
                extracted.source_code or str(extracted.source_id), canonical
            )
            article = await self._create_article(
                session,
                extracted=extracted,
                canonical=canonical,
                url_hash=url_hash,
                event_id=int(event.id),
                origin_group_key=origin_group_key,
                earliest_source_article_id=None,
                chain=[],
                simhash=simhash,
            )
            version = self._build_version(
                article.id,
                version_no=1,
                extracted=extracted,
                blocks=blocks,
                content_hash=content_hash,
            )
            session.add(version)
            await session.flush()
            await self._refresh_event_groups(session, event)
            self._update_event_on_join(event, extracted, external_key)
            pending = await self._pending_progress_for(
                session,
                event=event,
                article=article,
                version=version,
                extracted=extracted,
                action=incoming_action,
                region=region,
                location_label=location_label,
                exclude_article_id=article.id,
                existing_signatures=existing_signatures,
            )
            return IngestOutcome(
                raw_status="processed",
                article_id=int(article.id),
                version_id=int(version.id),
                event_id=int(event.id),
                pending_progress=pending,
                created_article=True,
                created_version=True,
                merge_kind="joined_event",
                region=region,
                location_label=location_label,
            )

        # 新事件
        metadata = location_metadata
        category_id = classify_category(title, text, metadata)
        event = Event(
            region=region,
            location_label=location_label,
            primary_category_id=category_id,
            content_type=content_type,
            external_event_key=external_key,
            competition_year=metadata.get("competition_year") if isinstance(metadata.get("competition_year"), int) else None,
            current_version_no=0,
            independent_source_groups=1,
            occurred_at=extracted.occurred_at,
            first_published_at=extracted.published_at.astimezone(UTC),
            latest_news_at=extracted.published_at.astimezone(UTC),
            status="active",
        )
        session.add(event)
        await session.flush()
        session.add(EventCategory(event_id=event.id, category_id=category_id, is_primary=True))
        origin_group_key = self._new_origin_group_key(
            extracted.source_code or str(extracted.source_id), canonical
        )
        article = await self._create_article(
            session,
            extracted=extracted,
            canonical=canonical,
            url_hash=url_hash,
            event_id=int(event.id),
            origin_group_key=origin_group_key,
            earliest_source_article_id=None,
            chain=[],
            simhash=simhash,
        )
        version = self._build_version(
            article.id,
            version_no=1,
            extracted=extracted,
            blocks=blocks,
            content_hash=content_hash,
        )
        session.add(version)
        await session.flush()
        pending = PendingProgress(
            event_id=int(event.id),
            article_id=int(article.id),
            article_version_id=int(version.id),
            news_at=extracted.published_at.astimezone(UTC),
            occurred_at=extracted.occurred_at,
            action=incoming_action.action,
            action_family=incoming_action.family,
            stage=incoming_action.stage,
            change_note=None,
            is_initial=True,
            region=region,
            location_label=location_label,
        )
        return IngestOutcome(
            raw_status="processed",
            article_id=int(article.id),
            version_id=int(version.id),
            event_id=int(event.id),
            pending_progress=pending,
            created_event=True,
            created_article=True,
            created_version=True,
            merge_kind="new_event",
            region=region,
            location_label=location_label,
        )

    @staticmethod
    def _new_origin_group_key(source_key: str, canonical: str) -> str:
        digest = hashlib.sha256(f"{source_key}:{canonical}".encode("utf-8")).hexdigest()
        return f"og_{digest[:30]}"

    def _build_version(
        self,
        article_id: int,
        *,
        version_no: int,
        extracted: ExtractedArticle,
        blocks: list[dict[str, Any]],
        content_hash: str | None,
    ) -> ArticleVersion:
        license_snapshot = dict(extracted.license_snapshot or {})
        license_snapshot.setdefault("source_code", extracted.source_code)
        license_snapshot.setdefault("display_mode", extracted.display_status)
        return ArticleVersion(
            article_id=article_id,
            version_no=version_no,
            title_original=(extracted.title or "").strip()[:2000] or "(untitled)",
            author=(extracted.author[:160] if extracted.author else None),
            body_blocks_json=blocks,
            body_text_hash=content_hash,
            source_modified_at=extracted.source_modified_at,
            license_snapshot=license_snapshot,
            is_correction=False,
            corrected_at=None,
            correction_note=None,
            created_at=extracted.fetched_at,
        )

    async def _create_article(
        self,
        session: AsyncSession,
        *,
        extracted: ExtractedArticle,
        canonical: str,
        url_hash: str,
        event_id: int,
        origin_group_key: str,
        earliest_source_article_id: int | None,
        chain: list[dict[str, Any]],
        simhash: int | None,
    ) -> Article:
        article = Article(
            event_id=event_id,
            source_id=extracted.source_id,
            origin_group_key=origin_group_key,
            earliest_source_article_id=earliest_source_article_id,
            repost_chain_json=chain,
            statement_kind=extracted.statement_kind,
            canonical_url=canonical,
            url_hash=url_hash,
            source_item_id=(extracted.source_item_id[:128] if extracted.source_item_id else None),
            content_simhash=simhash,
            original_lang=extracted.original_lang[:16],
            occurred_at=extracted.occurred_at,
            published_at=extracted.published_at.astimezone(UTC),
            published_tz_offset=extracted.published_tz_offset,
            published_precision=extracted.published_precision,
            fetched_at=extracted.fetched_at.astimezone(UTC),
            recheck_until=extracted.published_at.astimezone(UTC) + timedelta(hours=72),
            http_etag=(extracted.http_etag[:128] if extracted.http_etag else None),
            http_last_modified=(
                extracted.http_last_modified[:64]
                if extracted.http_last_modified
                else None
            ),
            current_version_no=1,
            display_status=extracted.display_status,
        )
        session.add(article)
        await session.flush()
        return article

    def _update_event_on_join(
        self, event: Event, extracted: ExtractedArticle, external_key: str | None
    ) -> None:
        published = extracted.published_at.astimezone(UTC)
        if published < event.first_published_at:
            event.first_published_at = published
        if event.occurred_at is None and extracted.occurred_at is not None:
            event.occurred_at = extracted.occurred_at
        if event.external_event_key is None and external_key:
            event.external_event_key = external_key
        event.updated_at = extracted.fetched_at

    async def _refresh_event_groups(self, session: AsyncSession, event: Event) -> None:
        count = await session.scalar(
            select(func.count(distinct(Article.origin_group_key))).where(
                Article.event_id == event.id
            )
        )
        event.independent_source_groups = max(1, int(count or 1))
        await session.flush()

    async def _refresh_group_earliest(
        self, session: AsyncSession, origin_group_key: str
    ) -> Article | None:
        rows = (
            await session.execute(
                select(Article, Source.name)
                .join(Source, Source.id == Article.source_id)
                .where(Article.origin_group_key == origin_group_key)
                .order_by(Article.published_at.asc(), Article.id.asc())
            )
        ).all()
        if not rows:
            return None
        earliest: Article = rows[0][0]
        source_names = {int(article.id): name for article, name in rows}
        earliest_name = source_names[int(earliest.id)]
        for article, _name in rows:
            if int(article.id) == int(earliest.id):
                article.earliest_source_article_id = None
                article.repost_chain_json = []
                continue
            chain = [
                dict(entry)
                for entry in (article.repost_chain_json or [])
                if isinstance(entry, dict)
                and entry.get("canonical_url") != article.canonical_url
            ]
            if not any(
                entry.get("canonical_url") == earliest.canonical_url for entry in chain
            ):
                chain.insert(
                    0,
                    _chain_entry(earliest, earliest_name, relation="original"),
                )
            for entry in chain:
                entry["relation"] = (
                    "original"
                    if entry.get("canonical_url") == earliest.canonical_url
                    else "repost"
                )
            article.earliest_source_article_id = int(earliest.id)
            article.repost_chain_json = chain
        await session.flush()
        return earliest

    async def _find_duplicate(
        self,
        session: AsyncSession,
        *,
        extracted: ExtractedArticle,
        canonical: str,
        region: str,
        location_label: str,
        action: ActionSignature,
        content_type: str,
        external_key: str | None,
        incoming_simhash: int | None,
        lead: str,
    ) -> tuple[Article, ArticleVersion, str, Event] | None:
        attribution = self._extract_attribution(extracted, lead)
        published = extracted.published_at.astimezone(UTC)
        rows = (
            await session.execute(
                select(Article, ArticleVersion, Source.name, Event)
                .join(
                    ArticleVersion,
                    and_(
                        ArticleVersion.article_id == Article.id,
                        ArticleVersion.version_no == Article.current_version_no,
                    ),
                )
                .join(Source, Source.id == Article.source_id)
                .join(Event, Event.id == Article.event_id)
                .where(
                    Article.published_at >= published - DUPLICATE_LOOKBACK,
                    Article.published_at <= published + DUPLICATE_LOOKBACK,
                )
                .order_by(Article.id.asc())
            )
        ).all()
        best: tuple[int, tuple[Article, ArticleVersion, str, Event]] | None = None
        for article, version, source_name, event in rows:
            if external_key and event.external_event_key and external_key != event.external_event_key:
                continue
            score: int | None = None
            if canonical == article.canonical_url or (
                extracted.source_item_id and article.source_item_id == extracted.source_item_id
            ):
                score = 0
            elif (
                attribution
                and attribution[0] == "url"
                and canonicalize_url(attribution[1]) == article.canonical_url
            ):
                score = 1
            else:
                distance = hamming_distance(article.content_simhash, incoming_simhash)
                if distance <= SIMHASH_MAX_HAMMING:
                    score = 10 + distance
                elif attribution and attribution[0] == "name":
                    normalized_attr = normalize_text(attribution[1])
                    candidate_names = {normalize_text(source_name)}
                    if normalized_attr and normalized_attr in candidate_names:
                        same_location = normalize_text(event.location_label) == normalize_text(location_label)
                        existing_action = extract_action(version.title_original)
                        family_ok = (
                            action.family == "general"
                            or existing_action.family == "general"
                            or action.family == existing_action.family
                        )
                        if same_location and family_ok:
                            score = 20
                elif extracted.author and version.author and extracted.author.strip().casefold() == version.author.strip().casefold():
                    if normalize_text(event.location_label) == normalize_text(location_label):
                        title_ratio = SequenceMatcher(
                            None,
                            normalize_text(extracted.title),
                            normalize_text(version.title_original),
                        ).ratio()
                        if title_ratio >= 0.8:
                            score = 30
            if score is None:
                continue
            if best is None or score < best[0]:
                best = (score, (article, version, source_name, event))
        return best[1] if best is not None else None

    @staticmethod
    def _extract_attribution(
        extracted: ExtractedArticle, lead: str
    ) -> tuple[str, str] | None:
        metadata = extracted.metadata or {}
        for key in ("original_url", "repost_of", "source_url"):
            value = metadata.get(key)
            if isinstance(value, str) and value.strip():
                return ("url", value.strip())
        for key in ("repost_source", "attribution", "source_name"):
            value = metadata.get(key)
            if isinstance(value, str) and value.strip():
                return ("name", value.strip())
        paragraphs = [
            str(block.get("text") or "")
            for block in extracted.blocks or []
            if isinstance(block, dict) and block.get("type") == "paragraph"
        ]
        sample = "\n".join([*paragraphs[:2], *paragraphs[-2:], lead[:300]])
        patterns = (
            (r"(?:本文)?(?:转载自|转自|来源|稿源)\s*[：:]?\s*([^，。；;|\n]{2,40})", "name"),
            (r"(?:Reposted from|Originally published (?:by|on)|Source)\s*[:：]?\s*([A-Za-z0-9 .,'\-]{2,60})", "name"),
            (r"(?:原文链接|原文地址)\s*[：:]?\s*(https?://[^\s]+)", "url"),
        )
        for pattern, kind in patterns:
            match = re.search(pattern, sample, re.IGNORECASE)
            if match:
                return (kind, match.group(1).strip())
        return None

    async def _match_event(
        self,
        session: AsyncSession,
        *,
        extracted: ExtractedArticle,
        region: str,
        location_label: str,
        action: ActionSignature,
        obj: ObjectSignature,
        content_type: str,
        external_key: str | None,
    ) -> tuple[int | None, list[ActionSignature]]:
        published = extracted.published_at.astimezone(UTC)
        candidates = (
            await session.execute(
                select(Event)
                .where(
                    Event.region == region,
                    Event.status.in_(("active", "corrected")),
                    Event.first_published_at >= published - DUPLICATE_LOOKBACK,
                    Event.first_published_at <= published + DUPLICATE_LOOKBACK,
                )
                .order_by(Event.id.asc())
            )
        ).scalars().all()
        for event in candidates:
            existing_titles = (
                await session.execute(
                    select(Article.id, ArticleVersion.title_original)
                    .join(
                        ArticleVersion,
                        and_(
                            ArticleVersion.article_id == Article.id,
                            ArticleVersion.version_no == Article.current_version_no,
                        ),
                    )
                    .where(Article.event_id == event.id)
                )
            ).all()
            existing_signatures = [extract_action(title) for _id, title in existing_titles]
            if content_type != event.content_type:
                continue
            external_equal = bool(
                external_key and event.external_event_key and external_key == event.external_event_key
            )
            if external_key and event.external_event_key and external_key != event.external_event_key:
                continue
            if not external_equal:
                if normalize_text(location_label) != normalize_text(event.location_label):
                    continue
                anchor_times = [event.first_published_at, event.latest_news_at]
                if not any(abs(published - anchor) <= EVENT_CLUSTER_WINDOW for anchor in anchor_times):
                    continue
                if event.external_event_key and external_key and event.external_event_key != external_key:
                    continue
                families = {sig.family for sig in existing_signatures if sig.family != "general"}
                if action.family != "general" and families and action.family not in families:
                    continue
                object_ok = False
                for _article_id, title in existing_titles:
                    existing_obj = object_signature(title)
                    if object_similarity(obj, existing_obj) >= OBJECT_SIMILARITY_THRESHOLD:
                        object_ok = True
                        break
                if not object_ok:
                    continue
            else:
                # 同外部编号：即使标题/动作变化也归同一事件（同城不同编号已在上面强制分开）。
                if abs(published - event.latest_news_at) > EXTERNAL_KEY_WINDOW and abs(
                    published - event.first_published_at
                ) > EXTERNAL_KEY_WINDOW:
                    continue
            return int(event.id), existing_signatures
        return None, []

    async def _pending_progress_for(
        self,
        session: AsyncSession,
        *,
        event: Event,
        article: Article,
        version: ArticleVersion,
        extracted: ExtractedArticle,
        action: ActionSignature,
        region: str,
        location_label: str,
        exclude_article_id: int | None = None,
        existing_signatures: list[ActionSignature] | None = None,
        extra_news_at_candidates: Sequence[datetime] = (),
    ) -> PendingProgress | None:
        if existing_signatures is None:
            rows = (
                await session.execute(
                    select(Article.id, ArticleVersion.title_original)
                    .join(
                        ArticleVersion,
                        and_(
                            ArticleVersion.article_id == Article.id,
                            ArticleVersion.version_no == Article.current_version_no,
                        ),
                    )
                    .where(Article.event_id == event.id)
                )
            ).all()
            existing_signatures = [
                extract_action(title)
                for article_id, title in rows
                if exclude_article_id is None or int(article_id) != int(exclude_article_id)
            ]
        is_initial = not existing_signatures
        if is_initial:
            should_create = True
        elif action.family == "general" and action.stage == 0:
            should_create = False
        else:
            max_stage = max(
                (
                    sig.stage
                    for sig in existing_signatures
                    if sig.family == action.family
                ),
                default=None,
            )
            if max_stage is None:
                should_create = action.stage > 0
            else:
                should_create = action.stage > max_stage
        if not should_create:
            return None
        news_candidates = [extracted.published_at.astimezone(UTC), *extra_news_at_candidates]
        news_at = min(news_candidates)
        return PendingProgress(
            event_id=int(event.id),
            article_id=int(article.id),
            article_version_id=int(version.id),
            news_at=news_at,
            occurred_at=extracted.occurred_at,
            action=action.action,
            action_family=action.family,
            stage=action.stage,
            change_note=None if is_initial else action.change_label,
            is_initial=is_initial,
            region=region,
            location_label=location_label,
        )

    # -- 事件拆分 ---------------------------------------------------------
    async def _split_event(
        self, session: AsyncSession, event_id: int, payload: SplitPayload
    ) -> Event:
        original = await session.get(Event, event_id)
        if original is None:
            raise ValueError("event_not_found")
        ids = tuple(dict.fromkeys(int(item) for item in payload.article_ids))
        if not ids:
            raise ValueError("split_requires_article_ids")
        moved = (
            await session.execute(
                select(Article).where(Article.id.in_(ids), Article.event_id == original.id)
            )
        ).scalars().all()
        if len(moved) != len(ids):
            raise ValueError("split_articles_not_in_event")
        moved_by_id = {int(article.id): article for article in moved}
        published_times = [article.published_at.astimezone(UTC) for article in moved]
        group_count = len({article.origin_group_key for article in moved})
        new_event = Event(
            region=payload.region or original.region,
            location_label=payload.location_label or original.location_label,
            primary_category_id=payload.primary_category_id or original.primary_category_id,
            content_type=original.content_type,
            external_event_key=payload.external_event_key,
            competition_year=original.competition_year,
            current_version_no=0,
            independent_source_groups=max(1, group_count),
            occurred_at=original.occurred_at,
            first_published_at=min(published_times),
            latest_news_at=max(published_times),
            status="active",
        )
        session.add(new_event)
        await session.flush()
        category_rows = (
            await session.execute(
                select(EventCategory).where(EventCategory.event_id == original.id)
            )
        ).scalars().all()
        for category in category_rows:
            session.add(
                EventCategory(
                    event_id=new_event.id,
                    category_id=category.category_id,
                    is_primary=category.is_primary,
                )
            )
        entity_rows = (
            await session.execute(
                select(EventEntity).where(EventEntity.event_id == original.id)
            )
        ).scalars().all()
        for entity in entity_rows:
            session.add(
                EventEntity(
                    event_id=new_event.id,
                    entity_id=entity.entity_id,
                    role=entity.role,
                )
            )
        for article_id, article in moved_by_id.items():
            article.event_id = int(new_event.id)
        original.status = "split"
        existing_targets = list(original.split_into_event_ids or [])
        existing_targets.append(int(new_event.id))
        original.split_into_event_ids = existing_targets
        await session.flush()
        remaining = await session.scalar(
            select(func.count(distinct(Article.origin_group_key))).where(
                Article.event_id == original.id
            )
        )
        original.independent_source_groups = max(1, int(remaining or 1))
        await session.flush()
        return new_event
