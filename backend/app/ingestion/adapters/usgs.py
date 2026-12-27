"""USGS 地震 GeoJSON：保留外部事件编号、出处与更新时间，供 M1-04 复查与地域筛选。"""

from __future__ import annotations

from datetime import datetime, timezone

from app.ingestion.adapters.base import AdapterError, BaseAdapter
from app.ingestion.models import ListItem
from app.ingestion.safe_http import HttpResponse


def _from_ms(value) -> datetime | None:
    try:
        return datetime.fromtimestamp(float(value) / 1000.0, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


class UsgsAdapter(BaseAdapter):
    def parse_list(self, response: HttpResponse, source) -> list[ListItem]:
        try:
            data = response.json()
        except Exception as exc:  # noqa: BLE001
            raise AdapterError("usgs_invalid_json") from exc
        if not isinstance(data, dict) or not isinstance(data.get("features"), list):
            raise AdapterError("usgs_invalid_payload")
        items: list[ListItem] = []
        for feature in data["features"]:
            if not isinstance(feature, dict):
                continue
            props = feature.get("properties") or {}
            event_id = feature.get("id") or props.get("code") or props.get("ids")
            if not event_id:
                continue
            event_key = str(event_id)
            url = props.get("url") or (
                f"https://earthquake.usgs.gov/earthquakes/eventpage/{event_key}"
            )
            published_at = _from_ms(props.get("time"))
            updated_raw = props.get("updated")
            title = str(
                props.get("title") or props.get("place") or f"USGS event {event_key}"
            ).strip()
            items.append(
                ListItem(
                    url=str(url),
                    canonical_url=str(url),
                    title=title,
                    source_item_id=event_key,
                    raw_published_str=str(updated_raw) if updated_raw is not None else None,
                    published_at=published_at,
                    origin_name="USGS",
                    metadata={
                        "external_event_key": event_key,
                        "provenance": "USGS Earthquake Hazards Program",
                        "magnitude": props.get("mag"),
                        "place": props.get("place"),
                        "status": props.get("status"),
                        "tsunami": props.get("tsunami"),
                        "updated_ms": updated_raw,
                        "detail_url": props.get("detail"),
                        "source_catalog": props.get("net") or props.get("sources"),
                    },
                )
            )
        return items

    def requires_body_fetch(self, item: ListItem, source) -> bool:
        return False

    def direct_content(self, item: ListItem, source) -> list[dict]:
        meta = item.metadata
        lines: list[str] = []
        if meta.get("magnitude") is not None:
            lines.append(f"Magnitude {meta['magnitude']}")
        if meta.get("place"):
            lines.append(f"Location: {meta['place']}")
        if item.published_at is not None:
            lines.append(
                "Event time: "
                + item.published_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
            )
        lines.append(f"External event key: {meta.get('external_event_key')}")
        lines.append(f"Provenance: {meta.get('provenance')}")
        return [
            {"index": index, "type": "paragraph", "text": text}
            for index, text in enumerate(lines)
        ]
