"""NASA 新闻 RSS：保留外部条目编号（guid/id）与出处。"""

from __future__ import annotations

from app.ingestion.adapters.rss_generic import RssGenericAdapter
from app.ingestion.models import ListItem


class NasaAdapter(RssGenericAdapter):
    origin_name = "NASA"

    def enrich_item(self, item: ListItem, entry, source, response) -> None:
        item.origin_name = self.origin_name
        external_id = entry.get("guid") or entry.get("id")
        if external_id:
            external_key = str(external_id)
            item.source_item_id = item.source_item_id or external_key
            item.metadata["external_event_key"] = external_key
        item.metadata.update(
            {
                "publisher": "NASA",
                "provenance": "NASA News RSS",
                "canonical_link": item.canonical_url or item.url,
            }
        )
