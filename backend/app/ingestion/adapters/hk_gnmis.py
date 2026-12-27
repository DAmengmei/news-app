"""香港政府新闻公报 GNMIS RSS：保留发布方、出处链接与时间。"""

from __future__ import annotations

from app.ingestion.adapters.rss_generic import RssGenericAdapter
from app.ingestion.models import ListItem


class HkGnmisAdapter(RssGenericAdapter):
    origin_name = "香港政府新闻公报"

    def enrich_item(self, item: ListItem, entry, source, response) -> None:
        item.origin_name = self.origin_name
        item.metadata.update(
            {
                "publisher": "香港政府新闻公报",
                "provenance": "Hong Kong Government Press Releases (GNMIS RSS)",
                "canonical_link": item.canonical_url or item.url,
            }
        )
