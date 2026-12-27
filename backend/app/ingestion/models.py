"""采集流水线共享的数据结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(slots=True)
class ListItem:
    """列表/线索中解析出的单条候选。"""

    url: str
    title: str = ""
    canonical_url: str | None = None
    source_item_id: str | None = None
    raw_published_str: str | None = None
    published_at: datetime | None = None
    clue_only: bool = False
    origin_name: str | None = None
    snippet: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def resolved_url(self) -> str:
        return self.canonical_url or self.url


@dataclass(slots=True)
class IngestedItem:
    """经处理并写入 raw_items 审计后的条目结果。"""

    raw_item_id: int
    url: str
    title: str
    source_item_id: str | None
    raw_published_str: str | None
    published_at: datetime | None
    origin_name: str | None
    external_event_key: str | None
    statement_kind: str | None
    metadata: dict[str, Any]
    ingest_status: str
    skip_reason: str | None
    blocks: list[dict[str, Any]]
    display_status: str | None
    third_party_exception: bool = False
    access_barrier: str | None = None
    raw_url: str | None = None
    article_id: int | None = None
    event_id: int | None = None
    pending_progress: Any | None = None
    region: str | None = None


@dataclass(slots=True)
class FetchResult:
    """一次来源采集的结果摘要。"""

    source_id: int
    source_code: str
    status: str = "ok"
    discovered: int = 0
    processed: int = 0
    skipped: int = 0
    failed: int = 0
    merged: int = 0
    items: list[IngestedItem] = field(default_factory=list)
    error: str | None = None
    list_http_status: int | None = None


@dataclass(slots=True)
class RecheckOutcome:
    """单篇报道同址复查结果。"""

    article_id: int
    status: str
    http_status: int | None = None
    old_version_no: int | None = None
    new_version_no: int | None = None
    event_version_id: int | None = None
    detail: str | None = None


@dataclass(slots=True)
class RecheckResult:
    """一批同址复查的汇总。"""

    checked: int = 0
    not_modified: int = 0
    updated: int = 0
    retracted: int = 0
    failed: int = 0
    skipped: int = 0
    items: list[RecheckOutcome] = field(default_factory=list)
