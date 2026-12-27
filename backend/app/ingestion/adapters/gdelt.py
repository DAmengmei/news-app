"""GDELT DOC API：只产出线索与原发布方地址，绝不把聚合片段当作正文或摘要。"""

from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urlsplit

from app.ingestion.adapters.base import AdapterError, BaseAdapter
from app.ingestion.models import ListItem
from app.ingestion.safe_http import HttpResponse


def _parse_seendate(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    try:
        return datetime.strptime(text, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class GdeltAdapter(BaseAdapter):
    def parse_list(self, response: HttpResponse, source) -> list[ListItem]:
        try:
            data = response.json()
        except Exception as exc:  # noqa: BLE001
            raise AdapterError("gdelt_invalid_json") from exc
        if not isinstance(data, dict):
            raise AdapterError("gdelt_invalid_payload")
        articles = data.get("articles")
        if articles is None:
            if data.get("error"):
                raise AdapterError("gdelt_api_error")
            return []
        if not isinstance(articles, list):
            raise AdapterError("gdelt_invalid_articles")
        items: list[ListItem] = []
        for article in articles:
            if not isinstance(article, dict):
                continue
            url = article.get("url") or article.get("documentidentifier")
            if not url:
                continue
            seen = article.get("seendate") or article.get("seendateiso")
            domain = article.get("domain")
            if not domain:
                try:
                    domain = urlsplit(str(url)).hostname
                except ValueError:
                    domain = None
            items.append(
                ListItem(
                    url=str(url),
                    canonical_url=str(url),
                    title=str(article.get("title") or "").strip(),
                    source_item_id=None,
                    raw_published_str=str(seen) if seen else None,
                    published_at=_parse_seendate(str(seen) if seen else None),
                    clue_only=True,
                    origin_name=str(domain) if domain else None,
                    # snippet 仅保存在内存线索对象中，服务层不得把它写入正文或摘要。
                    snippet=article.get("snippet") or article.get("description"),
                    metadata={
                        "clue_only": True,
                        "domain": domain,
                        "language": article.get("language"),
                        "source_country": article.get("sourcecountry"),
                        "image": article.get("socialimage"),
                        "provenance": "GDELT DOC 2.0 (clue only)",
                        "requires_original_publisher_recheck": True,
                    },
                )
            )
        return items

    def requires_body_fetch(self, item: ListItem, source) -> bool:
        # 聚合片段不得作为全文/摘要；原发布方需以自己的来源许可另行重新核权。
        return False
