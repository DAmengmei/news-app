"""适配器基类与错误类型。"""

from __future__ import annotations

from typing import Any

from app.ingestion.models import ListItem
from app.ingestion.safe_http import HttpResponse


class AdapterError(ValueError):
    """适配器解析失败。"""


class BaseAdapter:
    def list_request(self, source) -> tuple[str, dict[str, str], dict[str, Any]]:
        return source.entry_url, {}, {}

    def parse_list(self, response: HttpResponse, source) -> list[ListItem]:
        raise NotImplementedError

    def requires_body_fetch(self, item: ListItem, source) -> bool:
        return True

    def direct_content(self, item: ListItem, source) -> list[dict[str, Any]] | None:
        return None

    def body_request_headers(self, item: ListItem, source) -> dict[str, str]:
        return {}
