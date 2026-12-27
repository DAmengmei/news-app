"""GOV.UK Content API：按路径读取内容条目，并识别第三方版权例外。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin

from app.ingestion.adapters.base import AdapterError, BaseAdapter
from app.ingestion.models import ListItem
from app.ingestion.safe_http import HttpResponse


def _parse_iso(value: Any) -> tuple[datetime | None, str | None]:
    if not value:
        return None, None
    text = str(value)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None, text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc), text


def _has_third_party_exception(entry: dict[str, Any]) -> bool:
    if entry.get("third_party_exception") is True:
        return True
    details = entry.get("details")
    if isinstance(details, dict) and details.get("third_party_exception") is True:
        return True
    licence = entry.get("licence")
    if isinstance(licence, dict) and licence.get("third_party_exception") is True:
        return True
    return False


class GovUkAdapter(BaseAdapter):
    origin_name = "GOV.UK"

    def parse_list(self, response: HttpResponse, source) -> list[ListItem]:
        try:
            data = response.json()
        except Exception as exc:  # noqa: BLE001
            raise AdapterError("govuk_invalid_json") from exc
        if isinstance(data, list):
            entries = data
        elif isinstance(data, dict) and isinstance(data.get("results"), list):
            entries = data["results"]
        elif isinstance(data, dict) and isinstance(data.get("items"), list):
            entries = data["items"]
        elif isinstance(data, dict) and (data.get("base_path") or data.get("title")):
            entries = [data]
        else:
            raise AdapterError("govuk_invalid_payload")
        origin = f"https://{getattr(source, 'base_domain', 'www.gov.uk')}/"
        items: list[ListItem] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            base_path = entry.get("base_path")
            url = entry.get("url")
            if not url and base_path:
                url = urljoin(origin, str(base_path).lstrip("/"))
            if not url:
                continue
            url = urljoin(response.url, str(url))
            published_at, raw_time = _parse_iso(
                entry.get("first_published_at")
                or entry.get("public_updated_at")
                or entry.get("updated_at")
            )
            third_party = _has_third_party_exception(entry)
            items.append(
                ListItem(
                    url=url,
                    canonical_url=url,
                    title=str(entry.get("title") or "").strip(),
                    source_item_id=str(entry.get("content_id")) if entry.get("content_id") else None,
                    raw_published_str=raw_time,
                    published_at=published_at,
                    origin_name=self.origin_name,
                    metadata={
                        "provenance": "GOV.UK Content API",
                        "document_type": entry.get("document_type"),
                        "base_path": base_path,
                        "third_party_exception": third_party,
                        "description": entry.get("description"),
                    },
                )
            )
        return items
