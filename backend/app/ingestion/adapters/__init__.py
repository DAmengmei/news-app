"""来源适配器注册表：按 source.code 选择专用适配器，未知 RSS/Web 走通用适配器。"""

from __future__ import annotations

from app.ingestion.adapters.base import AdapterError, BaseAdapter
from app.ingestion.adapters.ecb import EcbAdapter
from app.ingestion.adapters.gdelt import GdeltAdapter
from app.ingestion.adapters.govuk import GovUkAdapter
from app.ingestion.adapters.hk_gnmis import HkGnmisAdapter
from app.ingestion.adapters.nasa import NasaAdapter
from app.ingestion.adapters.rss_generic import RssGenericAdapter
from app.ingestion.adapters.usgs import UsgsAdapter
from app.ingestion.adapters.web_extractor import WebIndexAdapter

ADAPTERS_BY_CODE: dict[str, type[BaseAdapter]] = {
    "gdelt_doc": GdeltAdapter,
    "hk_gnmis_rss": HkGnmisAdapter,
    "gov_uk_api": GovUkAdapter,
    "usgs_quake": UsgsAdapter,
    "nasa_news_rss": NasaAdapter,
    "ecb_press_rss": EcbAdapter,
}


def build_adapter(source) -> BaseAdapter | None:
    adapter_class = ADAPTERS_BY_CODE.get(getattr(source, "code", ""))
    if adapter_class is not None:
        return adapter_class()
    source_type = getattr(source, "source_type", "")
    if source_type == "rss":
        return RssGenericAdapter()
    if source_type == "web":
        return WebIndexAdapter()
    return None


__all__ = [
    "ADAPTERS_BY_CODE",
    "AdapterError",
    "BaseAdapter",
    "EcbAdapter",
    "GdeltAdapter",
    "GovUkAdapter",
    "HkGnmisAdapter",
    "NasaAdapter",
    "RssGenericAdapter",
    "UsgsAdapter",
    "WebIndexAdapter",
    "build_adapter",
]
