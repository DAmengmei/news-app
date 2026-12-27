"""通用 RSS/Atom 适配器（feedparser），只把标题/链接/时间等元数据作为列表结果。"""

from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import urljoin

import feedparser

from app.ingestion.adapters.base import AdapterError, BaseAdapter
from app.ingestion.models import ListItem
from app.ingestion.safe_http import HttpResponse


def parse_feed_datetime(entry) -> tuple[datetime | None, str | None]:
    raw = entry.get("published") or entry.get("updated") or entry.get("pubDate")
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None, str(raw) if raw else None
    try:
        value = datetime(*parsed[:6], tzinfo=timezone.utc)
    except (TypeError, ValueError):
        value = None
    return value, str(raw) if raw else None


class RssGenericAdapter(BaseAdapter):
    origin_name: str | None = None

    def parse_list(self, response: HttpResponse, source) -> list[ListItem]:
        parsed = feedparser.parse(response.content)
        if parsed.bozo and not parsed.entries:
            raise AdapterError(f"rss_parse_error:{parsed.bozo_exception}")
        items: list[ListItem] = []
        feed_title = None
        try:
            feed_title = parsed.feed.get("title")
        except AttributeError:
            feed_title = None
        for entry in parsed.entries:
            link = entry.get("link") or ""
            if not link:
                for candidate in entry.get("links", []) or []:
                    if candidate.get("href") and candidate.get("rel", "alternate") == "alternate":
                        link = candidate["href"]
                        break
            if not link:
                continue
            url = urljoin(response.url, link)
            published_at, raw_published = parse_feed_datetime(entry)
            categories = [
                str(tag.get("term") or tag.get("label") or "").strip()
                for tag in (entry.get("tags") or [])
                if isinstance(tag, dict) and (tag.get("term") or tag.get("label"))
            ]
            guid = entry.get("id") or entry.get("guid")
            item = ListItem(
                url=url,
                canonical_url=url,
                title=str(entry.get("title") or "").strip(),
                source_item_id=str(guid) if guid else None,
                raw_published_str=raw_published,
                published_at=published_at,
                origin_name=self.origin_name or getattr(source, "name", None),
                metadata={
                    "categories": categories,
                    "feed_title": feed_title,
                },
            )
            self.enrich_item(item, entry, source, response)
            items.append(item)
        return items

    def enrich_item(self, item: ListItem, entry, source, response: HttpResponse) -> None:
        """子类可覆盖以补充 statement_kind / external_event_key 等元数据。"""
