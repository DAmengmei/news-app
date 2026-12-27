"""Owner-approved, explicitly gated real-source pilot runner.

This tool is never invoked automatically by the API, Worker, tests or compose.
It refuses to run unless ALLOW_REAL_PILOT=1 is explicitly set, and only accepts
the four source codes approved by the owner on 2026-12-27.

The Docker Desktop egress-proxy exception is an additional opt-in requiring
both --allow-egress-proxy and ALLOW_DOCKER_DESKTOP_EGRESS_PROXY=1, and remains
limited to the four approved source domains. Default SafeHttpClient behaviour
still rejects 198.18.0.0/15 and 2001:2::/48.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import get_settings
from app.db.models.content import Source
from app.ingestion.robots_guard import RobotsGuard
from app.ingestion.safe_http import SafeHttpClient
from app.ingestion.service import IngestionService

APPROVED_CODES = (
    "fed_press_rss",
    "ec_press_rss",
    "cna",
    "china_news_service",
)
APPROVED_EGRESS_DOMAINS = (
    "www.federalreserve.gov",
    "ec.europa.eu",
    "www.channelnewsasia.com",
    "www.chinanews.com.cn",
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the owner-approved real-source pilot (list + limited body fetch)."
    )
    parser.add_argument(
        "--codes",
        nargs="*",
        default=list(APPROVED_CODES),
        help="Subset of the four owner-approved source codes.",
    )
    parser.add_argument(
        "--max-items",
        type=int,
        default=1,
        help="Maximum number of list items to process per source (default: 1).",
    )
    parser.add_argument(
        "--allow-egress-proxy",
        action="store_true",
        help="Opt in to the Docker Desktop egress proxy ranges for the four approved domains only.",
    )
    return parser.parse_args()


async def _run(args: argparse.Namespace) -> int:
    if os.environ.get("ALLOW_REAL_PILOT") != "1":
        print("REFUSED: set ALLOW_REAL_PILOT=1 only after owner approval.")
        return 2
    codes = list(dict.fromkeys(args.codes))
    if not codes or any(code not in APPROVED_CODES for code in codes):
        print("REFUSED: only owner-approved source codes are allowed: " + ", ".join(APPROVED_CODES))
        return 2
    if args.max_items < 0:
        print("REFUSED: --max-items must be >= 0.")
        return 2
    use_egress_proxy = bool(args.allow_egress_proxy)
    if use_egress_proxy and os.environ.get("ALLOW_DOCKER_DESKTOP_EGRESS_PROXY") != "1":
        print(
            "REFUSED: --allow-egress-proxy also requires ALLOW_DOCKER_DESKTOP_EGRESS_PROXY=1 "
            "and owner approval recorded in docs/sources/approvals.md."
        )
        return 2

    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    http_client = SafeHttpClient(
        timeout_s=30.0,
        allow_desktop_egress_proxy=use_egress_proxy,
        egress_proxy_allowed_domains=APPROVED_EGRESS_DOMAINS if use_egress_proxy else (),
    )
    robots = RobotsGuard(http_client)
    service = IngestionService(
        session_factory,
        http_client=http_client,
        robots_guard=robots,
        # 受控真实抓取联调不触发摘要队列；真实摘要仍需负责人单独批准。
        enqueue_summary_jobs=False,
    )
    print(
        json.dumps(
            {
                "pilot_start": datetime.now(timezone.utc).isoformat(),
                "codes": codes,
                "max_items": args.max_items,
                "egress_proxy_exception": use_egress_proxy,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    try:
        for code in codes:
            async with session_factory() as session:
                source = (
                    await session.execute(select(Source).where(Source.code == code))
                ).scalar_one_or_none()
                source_id = int(source.id) if source is not None else None
            if source_id is None:
                print(json.dumps({"code": code, "status": "missing_source"}, ensure_ascii=False))
                continue
            started = time.perf_counter()
            result = await service.run_source_fetch(source_id, max_items=args.max_items)
            elapsed = round(time.perf_counter() - started, 2)
            async with session_factory() as session:
                current = await session.get(Source, source_id)
                db_status = current.status if current is not None else None
                failures = current.consecutive_failures if current is not None else None
                quota_used = current.daily_quota_used if current is not None else None
            payload = {
                "code": code,
                "status": result.status,
                "discovered": result.discovered,
                "processed": result.processed,
                "skipped": result.skipped,
                "failed": result.failed,
                "list_http_status": result.list_http_status,
                "error": (result.error or "")[:200] or None,
                "elapsed_sec": elapsed,
                "db_status": db_status,
                "consecutive_failures": failures,
                "daily_quota_used": quota_used,
                "items": [
                    {
                        "ingest_status": item.ingest_status,
                        "display_status": item.display_status,
                        "blocks": len(item.blocks),
                        "skip_reason": item.skip_reason,
                        "third_party_exception": item.third_party_exception,
                        "access_barrier": item.access_barrier,
                    }
                    for item in result.items
                ],
            }
            print(json.dumps(payload, ensure_ascii=False), flush=True)
    finally:
        await http_client.aclose()
        await service.aclose()
        await engine.dispose()
    return 0


def main() -> int:
    return asyncio.run(_run(_parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
