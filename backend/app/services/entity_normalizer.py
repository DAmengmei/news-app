"""跨语种实体与地点归一化。

M1-04 只实现规则与别名表驱动的最小可用版本：
- 地点按“事件发生地或主要影响地”归类到 asia / north_america / europe；
- 国籍、报道机构国籍或来源覆盖地域不作为入选依据；
- 实体名称做 NFKC + 小写 + 去空白/标点归一化，供后续聚类与检索复用。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

TARGET_REGIONS = ("asia", "north_america", "europe")

_WHITESPACE_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[\W_]+", re.UNICODE)


def normalize_text(value: str | None) -> str:
    """NFKC + 小写 + 压缩空白，保留 CJK 字符与词间空格。"""
    if not value:
        return ""
    normalized = unicodedata.normalize("NFKC", str(value)).casefold()
    return _WHITESPACE_RE.sub(" ", normalized).strip()


def normalize_entity_name(value: str | None) -> str:
    """实体/别名的比较键：NFKC、小写、去空白与标点（设计：NFKC + 小写去符号）。"""
    if not value:
        return ""
    normalized = unicodedata.normalize("NFKC", str(value)).casefold()
    return _PUNCT_RE.sub("", normalized)


@dataclass(frozen=True, slots=True)
class LocationInfo:
    label: str
    region: str
    country_code: str | None = None


@dataclass(frozen=True, slots=True)
class LocationMatch:
    info: LocationInfo
    matched_alias: str
    evidence: str = "text"


# (中文展示名, 地域, 国家代码, 别名列表)。别名匹配时会做 NFKC/casefold。
_LOCATION_DEFS: tuple[tuple[str, str, str | None, tuple[str, ...]], ...] = (
    # ── 亚洲国家与地区 ────────────────────────────────────────────────
    ("中国", "asia", "CN", ("中国", "china", "中华人民共和国", "prc", "中国大陆")),
    ("日本", "asia", "JP", ("日本", "japan")),
    ("韩国", "asia", "KR", ("韩国", "south korea", "republic of korea")),
    ("朝鲜", "asia", "KP", ("朝鲜", "north korea")),
    ("印度", "asia", "IN", ("印度", "india")),
    ("印度尼西亚", "asia", "ID", ("印度尼西亚", "印尼", "indonesia")),
    ("马来西亚", "asia", "MY", ("马来西亚", "malaysia")),
    ("新加坡", "asia", "SG", ("新加坡", "singapore")),
    ("泰国", "asia", "TH", ("泰国", "thailand")),
    ("越南", "asia", "VN", ("越南", "vietnam", "viet nam")),
    ("菲律宾", "asia", "PH", ("菲律宾", "philippines")),
    ("缅甸", "asia", "MM", ("缅甸", "myanmar", "burma")),
    ("巴基斯坦", "asia", "PK", ("巴基斯坦", "pakistan")),
    ("孟加拉国", "asia", "BD", ("孟加拉国", "孟加拉", "bangladesh")),
    ("斯里兰卡", "asia", "LK", ("斯里兰卡", "sri lanka")),
    ("蒙古", "asia", "MN", ("蒙古", "mongolia")),
    ("哈萨克斯坦", "asia", "KZ", ("哈萨克斯坦", "kazakhstan")),
    ("以色列", "asia", "IL", ("以色列", "israel")),
    ("沙特阿拉伯", "asia", "SA", ("沙特阿拉伯", "沙特", "saudi arabia")),
    ("阿联酋", "asia", "AE", ("阿联酋", "阿拉伯联合酋长国", "united arab emirates", "uae")),
    ("伊朗", "asia", "IR", ("伊朗", "iran")),
    ("伊拉克", "asia", "IQ", ("伊拉克", "iraq")),
    ("卡塔尔", "asia", "QA", ("卡塔尔", "qatar")),
    ("土耳其", "asia", "TR", ("土耳其", "turkey", "türkiye", "turkiye")),
    ("约旦", "asia", "JO", ("约旦", "jordan")),
    ("黎巴嫩", "asia", "LB", ("黎巴嫩", "lebanon")),
    ("叙利亚", "asia", "SY", ("叙利亚", "syria")),
    ("阿富汗", "asia", "AF", ("阿富汗", "afghanistan")),
    ("乌兹别克斯坦", "asia", "UZ", ("乌兹别克斯坦", "uzbekistan")),
    ("柬埔寨", "asia", "KH", ("柬埔寨", "cambodia")),
    ("老挝", "asia", "LA", ("老挝", "laos")),
    ("尼泊尔", "asia", "NP", ("尼泊尔", "nepal")),
    # ── 北美（美/加/墨） ─────────────────────────────────────────────
    ("美国", "north_america", "US", ("美国", "united states", "united states of america", "u.s.", "u.s.a.", "usa")),
    ("加拿大", "north_america", "CA", ("加拿大", "canada")),
    ("墨西哥", "north_america", "MX", ("墨西哥", "mexico")),
    # ── 欧洲 ────────────────────────────────────────────────────────
    ("英国", "europe", "GB", ("英国", "united kingdom", "britain", "great britain", "uk")),
    ("法国", "europe", "FR", ("法国", "france")),
    ("德国", "europe", "DE", ("德国", "germany")),
    ("意大利", "europe", "IT", ("意大利", "italy")),
    ("西班牙", "europe", "ES", ("西班牙", "spain")),
    ("葡萄牙", "europe", "PT", ("葡萄牙", "portugal")),
    ("荷兰", "europe", "NL", ("荷兰", "netherlands", "the netherlands")),
    ("比利时", "europe", "BE", ("比利时", "belgium")),
    ("瑞士", "europe", "CH", ("瑞士", "switzerland")),
    ("奥地利", "europe", "AT", ("奥地利", "austria")),
    ("瑞典", "europe", "SE", ("瑞典", "sweden")),
    ("挪威", "europe", "NO", ("挪威", "norway")),
    ("丹麦", "europe", "DK", ("丹麦", "denmark")),
    ("芬兰", "europe", "FI", ("芬兰", "finland")),
    ("冰岛", "europe", "IS", ("冰岛", "iceland")),
    ("爱尔兰", "europe", "IE", ("爱尔兰", "ireland")),
    ("波兰", "europe", "PL", ("波兰", "poland")),
    ("捷克", "europe", "CZ", ("捷克", "czechia", "czech republic")),
    ("希腊", "europe", "GR", ("希腊", "greece")),
    ("匈牙利", "europe", "HU", ("匈牙利", "hungary")),
    ("罗马尼亚", "europe", "RO", ("罗马尼亚", "romania")),
    ("保加利亚", "europe", "BG", ("保加利亚", "bulgaria")),
    ("乌克兰", "europe", "UA", ("乌克兰", "ukraine")),
    ("俄罗斯", "europe", "RU", ("俄罗斯", "russia")),
    ("白俄罗斯", "europe", "BY", ("白俄罗斯", "belarus")),
    ("塞尔维亚", "europe", "RS", ("塞尔维亚", "serbia")),
    ("克罗地亚", "europe", "HR", ("克罗地亚", "croatia")),
    ("斯洛伐克", "europe", "SK", ("斯洛伐克", "slovakia")),
    ("斯洛文尼亚", "europe", "SI", ("斯洛文尼亚", "slovenia")),
    ("爱沙尼亚", "europe", "EE", ("爱沙尼亚", "estonia")),
    ("拉脱维亚", "europe", "LV", ("拉脱维亚", "latvia")),
    ("立陶宛", "europe", "LT", ("立陶宛", "lithuania")),
    ("卢森堡", "europe", "LU", ("卢森堡", "luxembourg")),
    ("马耳他", "europe", "MT", ("马耳他", "malta")),
    ("塞浦路斯", "europe", "CY", ("塞浦路斯", "cyprus")),
    # ── 亚洲城市 ─────────────────────────────────────────────────────
    ("东京", "asia", "JP", ("东京", "东京都", "tokyo")),
    ("大阪", "asia", "JP", ("大阪", "osaka")),
    ("京都", "asia", "JP", ("京都", "kyoto")),
    ("横滨", "asia", "JP", ("横滨", "yokohama")),
    ("名古屋", "asia", "JP", ("名古屋", "nagoya")),
    ("札幌", "asia", "JP", ("札幌", "sapporo")),
    ("福冈", "asia", "JP", ("福冈", "fukuoka")),
    ("北京", "asia", "CN", ("北京", "beijing")),
    ("上海", "asia", "CN", ("上海", "shanghai")),
    ("广州", "asia", "CN", ("广州", "guangzhou")),
    ("深圳", "asia", "CN", ("深圳", "shenzhen")),
    ("香港", "asia", "HK", ("香港", "hong kong")),
    ("澳门", "asia", "MO", ("澳门", "macau", "macao")),
    ("台北", "asia", "TW", ("台北", "taipei")),
    ("武汉", "asia", "CN", ("武汉", "wuhan")),
    ("成都", "asia", "CN", ("成都", "chengdu")),
    ("重庆", "asia", "CN", ("重庆", "chongqing")),
    ("天津", "asia", "CN", ("天津", "tianjin")),
    ("南京", "asia", "CN", ("南京", "nanjing")),
    ("杭州", "asia", "CN", ("杭州", "hangzhou")),
    ("首尔", "asia", "KR", ("首尔", "seoul")),
    ("釜山", "asia", "KR", ("釜山", "busan")),
    ("曼谷", "asia", "TH", ("曼谷", "bangkok")),
    ("清迈", "asia", "TH", ("清迈", "chiang mai")),
    ("雅加达", "asia", "ID", ("雅加达", "jakarta")),
    ("马尼拉", "asia", "PH", ("马尼拉", "manila")),
    ("河内", "asia", "VN", ("河内", "hanoi")),
    ("胡志明市", "asia", "VN", ("胡志明市", "ho chi minh")),
    ("吉隆坡", "asia", "MY", ("吉隆坡", "kuala lumpur")),
    ("新德里", "asia", "IN", ("新德里", "new delhi")),
    ("孟买", "asia", "IN", ("孟买", "mumbai")),
    ("班加罗尔", "asia", "IN", ("班加罗尔", "bengaluru", "bangalore")),
    ("卡拉奇", "asia", "PK", ("卡拉奇", "karachi")),
    ("伊斯兰堡", "asia", "PK", ("伊斯兰堡", "islamabad")),
    ("达卡", "asia", "BD", ("达卡", "dhaka")),
    ("迪拜", "asia", "AE", ("迪拜", "dubai")),
    ("阿布扎比", "asia", "AE", ("阿布扎比", "abu dhabi")),
    ("利雅得", "asia", "SA", ("利雅得", "riyadh")),
    ("多哈", "asia", "QA", ("多哈", "doha")),
    ("德黑兰", "asia", "IR", ("德黑兰", "tehran")),
    ("巴格达", "asia", "IQ", ("巴格达", "baghdad")),
    ("耶路撒冷", "asia", "IL", ("耶路撒冷", "jerusalem")),
    ("特拉维夫", "asia", "IL", ("特拉维夫", "tel aviv")),
    ("安卡拉", "asia", "TR", ("安卡拉", "ankara")),
    ("伊斯坦布尔", "asia", "TR", ("伊斯坦布尔", "istanbul")),
    # ── 北美城市/州 ──────────────────────────────────────────────────
    ("纽约", "north_america", "US", ("纽约", "new york")),
    ("华盛顿", "north_america", "US", ("华盛顿", "washington")),
    ("洛杉矶", "north_america", "US", ("洛杉矶", "los angeles")),
    ("芝加哥", "north_america", "US", ("芝加哥", "chicago")),
    ("旧金山", "north_america", "US", ("旧金山", "san francisco")),
    ("波士顿", "north_america", "US", ("波士顿", "boston")),
    ("西雅图", "north_america", "US", ("西雅图", "seattle")),
    ("休斯敦", "north_america", "US", ("休斯敦", "休斯顿", "houston")),
    ("迈阿密", "north_america", "US", ("迈阿密", "miami")),
    ("亚特兰大", "north_america", "US", ("亚特兰大", "atlanta")),
    ("拉斯维加斯", "north_america", "US", ("拉斯维加斯", "las vegas")),
    ("檀香山", "north_america", "US", ("檀香山", "火奴鲁鲁", "honolulu")),
    ("加利福尼亚", "north_america", "US", ("加利福尼亚", "加州", "california")),
    ("德克萨斯", "north_america", "US", ("德克萨斯", "得克萨斯", "得州", "texas")),
    ("佛罗里达", "north_america", "US", ("佛罗里达", "florida")),
    ("华盛顿特区", "north_america", "US", ("华盛顿特区", "washington, d.c.", "washington dc")),
    ("多伦多", "north_america", "CA", ("多伦多", "toronto")),
    ("温哥华", "north_america", "CA", ("温哥华", "vancouver")),
    ("蒙特利尔", "north_america", "CA", ("蒙特利尔", "montreal")),
    ("渥太华", "north_america", "CA", ("渥太华", "ottawa")),
    ("卡尔加里", "north_america", "CA", ("卡尔加里", "calgary")),
    ("墨西哥城", "north_america", "MX", ("墨西哥城", "mexico city")),
    ("瓜达拉哈拉", "north_america", "MX", ("瓜达拉哈拉", "guadalajara")),
    ("蒙特雷", "north_america", "MX", ("蒙特雷", "monterrey")),
    # ── 欧洲城市 ─────────────────────────────────────────────────────
    ("伦敦", "europe", "GB", ("伦敦", "london")),
    ("巴黎", "europe", "FR", ("巴黎", "paris")),
    ("柏林", "europe", "DE", ("柏林", "berlin")),
    ("布鲁塞尔", "europe", "BE", ("布鲁塞尔", "brussels")),
    ("罗马", "europe", "IT", ("罗马", "rome")),
    ("马德里", "europe", "ES", ("马德里", "madrid")),
    ("巴塞罗那", "europe", "ES", ("巴塞罗那", "barcelona")),
    ("阿姆斯特丹", "europe", "NL", ("阿姆斯特丹", "amsterdam")),
    ("鹿特丹", "europe", "NL", ("鹿特丹", "rotterdam")),
    ("日内瓦", "europe", "CH", ("日内瓦", "geneva")),
    ("苏黎世", "europe", "CH", ("苏黎世", "zurich")),
    ("维也纳", "europe", "AT", ("维也纳", "vienna")),
    ("斯德哥尔摩", "europe", "SE", ("斯德哥尔摩", "stockholm")),
    ("奥斯陆", "europe", "NO", ("奥斯陆", "oslo")),
    ("哥本哈根", "europe", "DK", ("哥本哈根", "copenhagen")),
    ("赫尔辛基", "europe", "FI", ("赫尔辛基", "helsinki")),
    ("都柏林", "europe", "IE", ("都柏林", "dublin")),
    ("华沙", "europe", "PL", ("华沙", "warsaw")),
    ("布拉格", "europe", "CZ", ("布拉格", "prague")),
    ("雅典", "europe", "GR", ("雅典", "athens")),
    ("布达佩斯", "europe", "HU", ("布达佩斯", "budapest")),
    ("布加勒斯特", "europe", "RO", ("布加勒斯特", "bucharest")),
    ("基辅", "europe", "UA", ("基辅", "kyiv", "kiev")),
    ("莫斯科", "europe", "RU", ("莫斯科", "moscow")),
    ("圣彼得堡", "europe", "RU", ("圣彼得堡", "st petersburg")),
    ("里斯本", "europe", "PT", ("里斯本", "lisbon")),
    ("慕尼黑", "europe", "DE", ("慕尼黑", "munich")),
    ("法兰克福", "europe", "DE", ("法兰克福", "frankfurt")),
    ("米兰", "europe", "IT", ("米兰", "milan")),
    ("威尼斯", "europe", "IT", ("威尼斯", "venice")),
    ("曼彻斯特", "europe", "GB", ("曼彻斯特", "manchester")),
    ("爱丁堡", "europe", "GB", ("爱丁堡", "edinburgh")),
)


@dataclass(frozen=True, slots=True)
class _CompiledAlias:
    alias_norm: str
    pattern: re.Pattern[str] | None
    info: LocationInfo
    raw_alias: str


def _build_aliases() -> tuple[_CompiledAlias, ...]:
    compiled: list[_CompiledAlias] = []
    seen: set[str] = set()
    for label, region, country_code, aliases in _LOCATION_DEFS:
        info = LocationInfo(label=label, region=region, country_code=country_code)
        for alias in aliases:
            norm = normalize_text(alias)
            if not norm or norm in seen:
                continue
            seen.add(norm)
            pattern: re.Pattern[str] | None = None
            if re.fullmatch(r"[\x00-\x7f]+", norm):
                if len(norm) <= 3:
                    # 两三个字母的缩写（US/UK/UAE 等）必须大写且独立出现，避免普通单词误命中。
                    pattern = re.compile(
                        r"(?<![A-Za-z0-9])" + re.escape(alias) + r"(?![A-Za-z0-9])"
                    )
                else:
                    pattern = re.compile(
                        r"(?<![a-z0-9])" + re.escape(norm) + r"(?![a-z0-9])"
                    )
            compiled.append(
                _CompiledAlias(
                    alias_norm=norm,
                    pattern=pattern,
                    info=info,
                    raw_alias=alias,
                )
            )
    return tuple(compiled)


_ALIASES = _build_aliases()

_COUNTRY_CODE_INFO: dict[str, LocationInfo] = {}
for _label, _region, _code, _aliases in _LOCATION_DEFS:
    if _code and _code not in _COUNTRY_CODE_INFO:
        _COUNTRY_CODE_INFO[_code] = LocationInfo(
            label=_label, region=_region, country_code=_code
        )


def location_info_for_country_code(code: str | None) -> LocationInfo | None:
    """将 ISO 3166-1 alpha-2 国家代码映射为三地内的地名信息。"""
    if not code:
        return None
    return _COUNTRY_CODE_INFO.get(str(code).strip().upper())


def find_location_matches(text: str | None) -> list[LocationMatch]:
    """从文本中找出三地范围内的地点别名（不做国籍匹配）。"""
    if not text:
        return []
    raw = str(text)
    normalized = normalize_text(raw)
    found: list[LocationMatch] = []
    seen: set[tuple[str, str]] = set()
    for alias in _ALIASES:
        matched = False
        if alias.pattern is not None:
            haystack = raw if len(alias.alias_norm) <= 3 and alias.alias_norm.isascii() else normalized
            for candidate in alias.pattern.finditer(haystack):
                if not _is_nationality_usage(haystack, candidate.end()):
                    matched = True
                    break
        else:
            start = 0
            while True:
                index = normalized.find(alias.alias_norm, start)
                if index < 0:
                    break
                end = index + len(alias.alias_norm)
                if not _is_nationality_usage(normalized, end):
                    matched = True
                    break
                start = index + 1
        if not matched:
            continue
        key = (alias.info.label, alias.info.region)
        if key in seen:
            continue
        seen.add(key)
        found.append(
            LocationMatch(info=alias.info, matched_alias=alias.raw_alias, evidence="text")
        )
    return found


_NATIONALITY_SUFFIX_RE = re.compile(
    r"^\s*(?:公民|国民|籍|护照|人|裔|citizens?\b|nationals?\b|passport\s+holders?\b)"
)


def _is_nationality_usage(haystack: str, end: int) -> bool:
    """“美国公民/美国籍/United States citizen”等国籍用法不算事件发生地。"""
    return _NATIONALITY_SUFFIX_RE.match(haystack[end:]) is not None


def _metadata_values(metadata: dict[str, Any], keys: Sequence[str]) -> list[str]:
    values: list[str] = []
    for key in keys:
        value = metadata.get(key)
        if value is None:
            continue
        if isinstance(value, (list, tuple, set)):
            values.extend(str(item) for item in value if item)
        elif isinstance(value, dict):
            # 允许 {"label": "东京", "region": "asia"} 这类结构化地点。
            region = str(value.get("region") or "")
            label = str(value.get("label") or value.get("name") or value.get("city") or "")
            if region in TARGET_REGIONS and label:
                values.append(f"{label}")
            elif label:
                values.append(label)
        else:
            values.append(str(value))
    return values


_OCCURRENCE_METADATA_KEYS = (
    "occurrence_location",
    "event_location",
    "location",
    "place",
    "geo_placename",
    "city",
    "country",
    "primary_location",
)
_IMPACT_METADATA_KEYS = (
    "impact_locations",
    "impact_location",
    "primary_impact_location",
    "affected_locations",
)


def _match_metadata_locations(values: Iterable[str], evidence: str) -> list[LocationMatch]:
    matches: list[LocationMatch] = []
    seen: set[tuple[str, str]] = set()
    for value in values:
        for match in find_location_matches(value):
            key = (match.info.label, match.info.region)
            if key in seen:
                continue
            seen.add(key)
            matches.append(
                LocationMatch(info=match.info, matched_alias=match.matched_alias, evidence=evidence)
            )
    return matches


def extract_event_locations(
    title: str | None,
    body_text: str | None,
    metadata: dict[str, Any] | None = None,
) -> tuple[LocationMatch | None, list[LocationMatch]]:
    """返回 (事件发生地, 主要影响地列表)。

    优先级：结构化元数据中的 occurrence 字段 > 标题中首先出现的地点 > 正文中首先出现
    的地点。其余文本/元数据地点作为影响地候选。国籍或来源覆盖地域不会进入这里。
    """
    metadata = metadata or {}
    explicit_occurrence = _match_metadata_locations(
        _metadata_values(metadata, _OCCURRENCE_METADATA_KEYS), evidence="metadata"
    )
    explicit_impacts = _match_metadata_locations(
        _metadata_values(metadata, _IMPACT_METADATA_KEYS), evidence="metadata:impact"
    )
    title_matches = find_location_matches(title)
    body_matches = find_location_matches(body_text)

    occurrence: LocationMatch | None = explicit_occurrence[0] if explicit_occurrence else None
    if occurrence is None and title_matches:
        occurrence = title_matches[0]
    if occurrence is None and body_matches:
        occurrence = body_matches[0]

    impacts: list[LocationMatch] = []
    seen: set[tuple[str, str]] = set()
    for match in [*explicit_impacts, *title_matches, *body_matches, *explicit_occurrence[1:]]:
        key = (match.info.label, match.info.region)
        if occurrence is not None and key == (occurrence.info.label, occurrence.info.region):
            continue
        if key in seen:
            continue
        seen.add(key)
        impacts.append(match)
    return occurrence, impacts


# 常见国籍/国民称谓：只用于解释为什么某条材料不能仅凭国籍入选，绝不参与地域归类。
_NATIONALITY_WORDS = (
    "美国人",
    "美国公民",
    "日本籍",
    "日本国民",
    "中国公民",
    "中国籍",
    "韩国公民",
    "英国公民",
    "法国公民",
    "德国公民",
    "加拿大公民",
    "墨西哥公民",
    "american",
    "japanese",
    "chinese",
    "canadian",
    "mexican",
    "british",
    "french",
    "german",
)
_NATIONALITY_RE = re.compile(
    "(?<![A-Za-z])(?:" + "|".join(re.escape(word) for word in _NATIONALITY_WORDS) + r")(?![A-Za-z])",
    re.IGNORECASE,
)


def has_nationality_hint(text: str | None, metadata: dict[str, Any] | None = None) -> bool:
    metadata = metadata or {}
    for key in ("nationality", "citizenship", "person_nationality", "source_country"):
        if metadata.get(key):
            return True
    return bool(text and _NATIONALITY_RE.search(text))


def normalize_entity_list(values: Iterable[str] | None) -> tuple[str, ...]:
    normalized = {normalize_entity_name(value) for value in (values or [])}
    normalized.discard("")
    return tuple(sorted(normalized))
