"""欧洲央行新闻稿 RSS：区分正式决定与官员讲话观点（statement_kind）。"""

from __future__ import annotations

from collections.abc import Sequence

from app.ingestion.adapters.rss_generic import RssGenericAdapter
from app.ingestion.models import ListItem

SPEECH_TERMS = (
    "speech",
    "interview",
    "remarks",
    "keynote",
    "opinion",
    "statement by",
    "讲话",
    "访谈",
    "发言",
    "观点",
)
DECISION_TERMS = (
    "monetary policy decision",
    "interest rate decision",
    "governing council",
    "formal decision",
    "policy decision",
    "正式决定",
    "货币政策决定",
)


def infer_statement_kind(
    title: str,
    categories: Sequence[str] | None = None,
    description: str = "",
) -> str | None:
    """只对可明确识别的措辞归类，模糊内容返回 None。"""
    text = " ".join([title or "", *(categories or []), description or ""]).lower()
    if any(term in text for term in SPEECH_TERMS):
        return "speech_opinion"
    if any(term in text for term in DECISION_TERMS):
        return "formal_decision"
    if (title or "").strip().lower().startswith("press release"):
        return "formal_decision"
    return None


class EcbAdapter(RssGenericAdapter):
    origin_name = "欧洲央行（ECB）"

    def enrich_item(self, item: ListItem, entry, source, response) -> None:
        categories = list(item.metadata.get("categories") or [])
        description = str(entry.get("summary") or entry.get("description") or "")
        statement_kind = infer_statement_kind(item.title, categories, description)
        item.origin_name = self.origin_name
        item.metadata.update(
            {
                "publisher": "European Central Bank",
                "provenance": "ECB Press RSS",
                "statement_kind": statement_kind,
                "canonical_link": item.canonical_url or item.url,
            }
        )
