"""来源采集服务：调度、配额、robots/SSRF、适配器、正文抽取、审计与健康日志。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import case, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.delivery.job_runner import enqueue_job
from app.db.models.content import Article, ArticleVersion, RawItem, Source
from app.db.models.user import Bookmark
from app.ingestion.adapters import build_adapter
from app.ingestion.adapters.base import BaseAdapter
from app.ingestion.adapters.web_extractor import ContentExtractor
from app.ingestion.dedup_cluster import (
    DedupClusterService,
    ExtractedArticle,
    body_text_hash,
    compute_simhash,
    infer_original_lang,
)
from app.ingestion.models import (
    FetchResult,
    IngestedItem,
    ListItem,
    RecheckOutcome,
    RecheckResult,
)
from app.ingestion.retraction_sync import (
    RetractionSyncService,
    detect_correction_markers,
    detect_retraction_notice,
)
from app.ingestion.robots_guard import RobotsGuard
from app.ingestion.safe_http import (
    BlockedRequestError,
    HttpResponse,
    RobotsDisallowedError,
    SafeHttpClient,
    SafeHttpError,
)
from app.ingestion.source_policy import (
    QuotaExhaustedError,
    SourceNotFetchableError,
    consume_source_quota,
    record_body_request_ledger,
    record_source_health,
    resolve_content_permission,
    utcnow,
)
from app.ingestion.timestamp_resolver import (
    TimestampResolver,
    build_raw_metadata,
    extract_page_metadata,
)

logger = logging.getLogger("jw.ingestion")


def normalize_raw_url(raw_url: str) -> str:
    """最小的 URL 归一化：用于 raw_items.url_hash；完整规范化在 M1-04 继续加强。"""
    text = (raw_url or "").strip()
    parts = urlsplit(text)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        netloc = f"{netloc}:{port}"
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, parts.query, ""))


def hash_raw_url(raw_url: str) -> str:
    return hashlib.sha256(normalize_raw_url(raw_url).encode("utf-8")).hexdigest()


def _next_utc_midnight(now: datetime) -> datetime:
    next_day = now.astimezone(timezone.utc) + timedelta(days=1)
    return next_day.replace(hour=0, minute=0, second=0, microsecond=0)


class IngestionService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        http_client: SafeHttpClient | None = None,
        robots_guard: RobotsGuard | None = None,
        adapters: Mapping[str, BaseAdapter] | None = None,
        clock=utcnow,
        timeout_s: float = 15.0,
        enqueue_summary_jobs: bool = True,
        retraction_sync: RetractionSyncService | None = None,
    ) -> None:
        self.session_factory = session_factory
        self._owns_http = http_client is None
        self.http = http_client or SafeHttpClient(timeout_s=timeout_s)
        self.robots = robots_guard or RobotsGuard(self.http)
        self.adapters = dict(adapters or {})
        self.extractor = ContentExtractor()
        self.timestamps = TimestampResolver()
        self.dedup = DedupClusterService(session_factory)
        self.clock = clock
        self.timeout_s = timeout_s
        # M1-05：待摘要进展进入 job_queue，由 Worker 的 summary.progress 处理器消化。
        # 受控真实联调 CLI 会显式关闭，避免未经批准触发真实摘要流程。
        self.enqueue_summary_jobs = enqueue_summary_jobs
        self._retraction_sync = retraction_sync
        self._last_request_at: dict[str, float] = {}

    @property
    def retraction_sync(self) -> RetractionSyncService:
        if self._retraction_sync is None:
            from app.config import get_settings

            self._retraction_sync = RetractionSyncService(
                self.session_factory, settings=get_settings()
            )
        return self._retraction_sync

    async def aclose(self) -> None:
        if self._owns_http:
            await self.http.aclose()

    async def run_due_sources(
        self,
        *,
        now: datetime | None = None,
        max_items: int | None = None,
    ) -> list[FetchResult]:
        """处理所有到期且启用采集的来源；单个来源失败不影响其他来源。"""
        moment = now or self.clock()
        async with self.session_factory() as session:
            rows = (
                await session.execute(
                    select(Source.id)
                    .where(
                        Source.status == "active",
                        Source.allow_fetch.is_(True),
                        Source.next_fetch_at <= moment,
                    )
                    .order_by(
                        case(
                            (Source.source_type == "api", 0),
                            (Source.source_type == "rss", 1),
                            else_=2,
                        ),
                        Source.id.asc(),
                    )
                )
            ).all()
        source_ids = [int(row[0]) for row in rows]
        results: list[FetchResult] = []
        for source_id in source_ids:
            try:
                result = await self.run_source_fetch(
                    source_id,
                    now=moment,
                    max_items=max_items,
                )
            except Exception as exc:  # noqa: BLE001 - 隔离单来源故障
                logger.warning("source %s fetch crashed: %s", source_id, type(exc).__name__)
                result = FetchResult(
                    source_id=source_id,
                    source_code="",
                    status="failed",
                    error=f"unexpected:{type(exc).__name__}",
                )
            results.append(result)
        return results

    async def run_source_fetch(
        self,
        source_id: int,
        *,
        now: datetime | None = None,
        max_items: int | None = None,
    ) -> FetchResult:
        moment = now or self.clock()
        async with self.session_factory() as session:
            async with session.begin():
                source = await session.get(Source, source_id)
            if source is None:
                return FetchResult(source_id, "", status="skipped", error="source_not_found")
            source_code = source.code
            if source.status != "active" or not source.allow_fetch:
                return FetchResult(
                    source_id,
                    source_code,
                    status="skipped",
                    error=f"source_not_fetchable:status={source.status}:allow_fetch={source.allow_fetch}",
                )
            adapter = self.adapters.get(source_code) or build_adapter(source)
            if adapter is None:
                return FetchResult(
                    source_id,
                    source_code,
                    status="failed",
                    error="unsupported_adapter",
                )
            interval_min = source.fetch_interval_min or 30
            base_domain = source.base_domain
            allowed_paths = list(source.allowed_paths or [])
            try:
                async with session.begin():
                    await consume_source_quota(session, source_id, now=moment)
            except QuotaExhaustedError as exc:
                await self._pause_source_for_quota(
                    source_id,
                    moment,
                    detail=str(exc),
                )
                return FetchResult(
                    source_id,
                    source_code,
                    status="quota_exhausted",
                    error=str(exc),
                )
            except SourceNotFetchableError as exc:
                return FetchResult(source_id, source_code, status="skipped", error=str(exc))
            list_url, list_headers, list_params = adapter.list_request(source)

        started = time.perf_counter()
        try:
            await self._wait_for_crawl_delay(list_url)
            response = await self.http.safe_get(
                list_url,
                [base_domain],
                allowed_paths=allowed_paths or None,
                robots_guard=self.robots,
                headers=list_headers,
                params=list_params or None,
                timeout_s=self.timeout_s,
            )
        except RobotsDisallowedError as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            await self._pause_source_for_policy(
                source_id,
                moment,
                detail=str(exc),
                latency_ms=latency_ms,
            )
            return FetchResult(
                source_id,
                source_code,
                status="policy_paused",
                error=str(exc),
            )
        except SafeHttpError as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            await self._record_list_failure(
                source_id,
                moment,
                detail=str(exc),
                latency_ms=latency_ms,
            )
            return FetchResult(
                source_id,
                source_code,
                status="failed",
                error=str(exc),
            )

        latency_ms = int((time.perf_counter() - started) * 1000)
        if response.status_code == 429:
            await self._pause_source_for_quota(
                source_id,
                moment,
                detail="rate_limited",
                http_status=429,
                latency_ms=latency_ms,
                rate_limited=True,
            )
            return FetchResult(
                source_id,
                source_code,
                status="rate_limited",
                list_http_status=429,
                error="rate_limited",
            )
        if not (200 <= response.status_code < 300):
            await self._record_list_failure(
                source_id,
                moment,
                detail=f"http_{response.status_code}",
                http_status=response.status_code,
                latency_ms=latency_ms,
            )
            return FetchResult(
                source_id,
                source_code,
                status="failed",
                list_http_status=response.status_code,
                error=f"http_{response.status_code}",
            )
        try:
            parsed_items = adapter.parse_list(response, source)
        except Exception as exc:  # noqa: BLE001 - 适配器解析失败要落日志而不是崩溃
            await self._record_list_failure(
                source_id,
                moment,
                detail=f"parse_error:{type(exc).__name__}:{exc}"[:500],
                http_status=response.status_code,
                latency_ms=latency_ms,
            )
            return FetchResult(
                source_id,
                source_code,
                status="failed",
                list_http_status=response.status_code,
                error=f"parse_error:{exc}",
            )
        discovered = len(parsed_items)
        items = (
            parsed_items
            if max_items is None
            else parsed_items[: max(0, max_items)]
        )

        await self._record_list_success(
            source_id,
            moment,
            latency_ms=latency_ms,
            http_status=response.status_code,
            discovered=discovered,
            interval_min=interval_min,
        )
        result = FetchResult(
            source_id=source_id,
            source_code=source_code,
            status="ok",
            discovered=discovered,
            list_http_status=response.status_code,
        )
        stop_reason: str | None = None
        stop_status: str | None = None
        for item in items:
            if stop_reason is not None:
                ingested = await self._record_unprocessed_item(
                    source,
                    item,
                    moment,
                    skip_reason=stop_reason,
                )
                result.items.append(ingested)
                result.failed += 1
                continue
            ingested, item_stop_reason, item_stop_status = await self._process_item(
                source,
                adapter,
                item,
                moment,
            )
            result.items.append(ingested)
            if ingested.ingest_status == "processed":
                result.processed += 1
            elif ingested.ingest_status == "dedup_merged":
                result.merged += 1
            elif ingested.ingest_status in {
                "skipped_license",
                "skipped_timestamp",
                "skipped_region",
            }:
                result.skipped += 1
            else:
                result.failed += 1
            if item_stop_reason is not None:
                stop_reason = item_stop_reason
                stop_status = item_stop_status
                if stop_status:
                    result.status = stop_status
                    result.error = item_stop_reason
        return result

    async def _wait_for_crawl_delay(self, url: str) -> None:
        """在每次内容请求前按 robots.txt 的 Crawl-delay 控制同主机请求节奏。

        RobotsGuard 首次拉取 robots.txt 时暂以此刻作为请求起点，随后等待完整
        Crawl-delay 再发出首个内容请求；之后每次请求都从上一次请求起点计时。
        """
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
        if not host:
            return
        path = parts.path or "/"
        policy_before = self.robots.get_policy(host)
        allowed = await self.robots.can_fetch(host, path, self.http.user_agent)
        if not allowed:
            raise RobotsDisallowedError(f"robots_disallowed:{host}{path}", url=url)
        if policy_before is None:
            self._last_request_at[host] = time.monotonic()
        delay = await self.robots.crawl_delay(host, self.http.user_agent)
        if delay and delay > 0:
            previous = self._last_request_at.get(host)
            if previous is not None:
                remaining = delay - (time.monotonic() - previous)
                if remaining > 0:
                    await asyncio.sleep(remaining)
        self._last_request_at[host] = time.monotonic()

    async def _process_item(
        self,
        source: Source,
        adapter: BaseAdapter,
        item: ListItem,
        now: datetime,
    ) -> tuple[IngestedItem, str | None, str | None]:
        if item.clue_only or item.metadata.get("clue_only"):
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status="skipped_license",
                skip_reason="clue_only: original publisher permission required",
                now=now,
            )
            ingested = self._make_ingested(
                raw_id,
                item,
                ingest_status="skipped_license",
                skip_reason="clue_only: original publisher permission required",
                blocks=[],
                display_status="restricted",
            )
            return ingested, None, None

        if not adapter.requires_body_fetch(item, source):
            third_party = bool(item.metadata.get("third_party_exception"))
            permission = resolve_content_permission(
                source,
                third_party_exception=third_party,
            )
            blocks = adapter.direct_content(item, source) or []
            if third_party:
                status, reason, blocks_out = (
                    "skipped_license",
                    "third_party_exception",
                    [],
                )
            elif permission.can_store_full_text and blocks:
                return (
                    await self._finalize_processed(
                        source,
                        item,
                        self._index_blocks(blocks),
                        now,
                        page=None,
                    ),
                    None,
                    None,
                )
            elif blocks:
                status, reason, blocks_out = (
                    "skipped_license",
                    f"display_mode_{permission.display_status}_not_full_text",
                    [],
                )
            else:
                status, reason, blocks_out = "failed", "empty_content", []
            result_display_status = (
                "unavailable" if status == "failed" else permission.display_status
            )
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status=status,
                skip_reason=reason,
                now=now,
            )
            return (
                self._make_ingested(
                    raw_id,
                    item,
                    ingest_status=status,
                    skip_reason=reason,
                    blocks=blocks_out,
                    display_status=result_display_status,
                    third_party_exception=third_party,
                ),
                None,
                None,
            )

        if not (
            source.display_mode in {"full", "excerpt"} or source.allow_summary
        ):
            reason = "no_body_fetch_permission"
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status="skipped_license",
                skip_reason=reason,
                now=now,
            )
            return (
                self._make_ingested(
                    raw_id,
                    item,
                    ingest_status="skipped_license",
                    skip_reason=reason,
                    blocks=[],
                    display_status=resolve_content_permission(source).display_status,
                ),
                None,
                None,
            )

        try:
            async with self.session_factory() as session:
                async with session.begin():
                    await consume_source_quota(session, source.id, now=now)
        except QuotaExhaustedError as exc:
            await self._pause_source_for_quota(source.id, now, detail=str(exc))
            reason = "quota_exhausted_before_body"
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status="failed",
                skip_reason=reason,
                now=now,
            )
            return (
                self._make_ingested(
                    raw_id,
                    item,
                    ingest_status="failed",
                    skip_reason=reason,
                    blocks=[],
                    display_status="unavailable",
                ),
                "quota_exhausted",
                "quota_exhausted",
            )
        except SourceNotFetchableError as exc:
            reason = f"source_not_fetchable:{exc}"
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status="failed",
                skip_reason=reason[:160],
                now=now,
            )
            return (
                self._make_ingested(
                    raw_id,
                    item,
                    ingest_status="failed",
                    skip_reason=reason[:160],
                    blocks=[],
                    display_status="unavailable",
                ),
                "source_not_fetchable",
                "failed",
            )

        raw_url_hash = hash_raw_url(item.resolved_url)
        started = time.perf_counter()
        try:
            await self._wait_for_crawl_delay(item.url)
            body_response = await self.http.safe_get(
                item.url,
                [source.base_domain],
                allowed_paths=list(source.allowed_paths or []) or None,
                robots_guard=self.robots,
                headers=adapter.body_request_headers(item, source),
                timeout_s=self.timeout_s,
            )
        except RobotsDisallowedError as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            await self._pause_source_for_policy(
                source.id,
                now,
                detail=str(exc),
                latency_ms=latency_ms,
            )
            reason = "robots_disallowed"
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status="skipped_license",
                skip_reason=reason,
                now=now,
            )
            return (
                self._make_ingested(
                    raw_id,
                    item,
                    ingest_status="skipped_license",
                    skip_reason=reason,
                    blocks=[],
                    display_status="restricted",
                ),
                "policy_paused",
                "policy_paused",
            )
        except SafeHttpError as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            charge = not isinstance(exc, BlockedRequestError)
            await self._record_body_attempt(
                source.id,
                now,
                event_type="fetch_fail",
                latency_ms=latency_ms,
                http_status=None,
                detail=str(exc),
                ref_id=raw_url_hash,
                charge=charge,
            )
            reason = str(exc)[:160]
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status="failed",
                skip_reason=reason,
                now=now,
            )
            return (
                self._make_ingested(
                    raw_id,
                    item,
                    ingest_status="failed",
                    skip_reason=reason,
                    blocks=[],
                    display_status="unavailable",
                ),
                None,
                None,
            )
        latency_ms = int((time.perf_counter() - started) * 1000)
        if body_response.status_code == 429:
            await self._pause_source_for_quota(
                source.id,
                now,
                detail="rate_limited_body",
                http_status=429,
                latency_ms=latency_ms,
                rate_limited=True,
                ref_id=raw_url_hash,
                charge=True,
            )
            reason = "rate_limited_body"
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status="failed",
                skip_reason=reason,
                now=now,
            )
            return (
                self._make_ingested(
                    raw_id,
                    item,
                    ingest_status="failed",
                    skip_reason=reason,
                    blocks=[],
                    display_status="unavailable",
                ),
                "rate_limited",
                "rate_limited",
            )
        if body_response.status_code >= 400:
            event_type = "article_load_fail" if body_response.status_code in {404, 410} else "fetch_fail"
            await self._record_body_attempt(
                source.id,
                now,
                event_type=event_type,
                latency_ms=latency_ms,
                http_status=body_response.status_code,
                detail=f"http_{body_response.status_code}",
                ref_id=raw_url_hash,
                charge=True,
            )
            reason = f"http_{body_response.status_code}"
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status="failed",
                skip_reason=reason,
                now=now,
            )
            return (
                self._make_ingested(
                    raw_id,
                    item,
                    ingest_status="failed",
                    skip_reason=reason,
                    blocks=[],
                    display_status="unavailable",
                ),
                None,
                None,
            )

        extraction = self.extractor.analyse_html(
            body_response.text,
            allow_images=bool(source.allow_images),
            base_url=body_response.url,
        )
        third_party = bool(
            extraction.third_party_exception
            or item.metadata.get("third_party_exception")
        )
        if extraction.access_barrier:
            await self._record_body_attempt(
                source.id,
                now,
                event_type="article_load_fail",
                latency_ms=latency_ms,
                http_status=body_response.status_code,
                detail=f"access_barrier:{extraction.access_barrier}",
                ref_id=raw_url_hash,
                charge=True,
            )
            reason = f"access_barrier:{extraction.access_barrier}"
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status="failed",
                skip_reason=reason,
                now=now,
            )
            return (
                self._make_ingested(
                    raw_id,
                    item,
                    ingest_status="failed",
                    skip_reason=reason,
                    blocks=[],
                    display_status="unavailable",
                    access_barrier=extraction.access_barrier,
                    third_party_exception=third_party,
                ),
                None,
                None,
            )
        permission = resolve_content_permission(
            source,
            third_party_exception=third_party,
        )
        if third_party:
            await self._record_body_attempt(
                source.id,
                now,
                event_type="fetch_body_ok",
                latency_ms=latency_ms,
                http_status=body_response.status_code,
                detail="third_party_exception:full_text_withheld",
                ref_id=raw_url_hash,
                charge=True,
            )
            reason = "third_party_exception"
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status="skipped_license",
                skip_reason=reason,
                now=now,
            )
            return (
                self._make_ingested(
                    raw_id,
                    item,
                    ingest_status="skipped_license",
                    skip_reason=reason,
                    blocks=[],
                    display_status="restricted",
                    third_party_exception=True,
                ),
                None,
                None,
            )
        if not extraction.blocks:
            await self._record_body_attempt(
                source.id,
                now,
                event_type="article_load_fail",
                latency_ms=latency_ms,
                http_status=body_response.status_code,
                detail="empty_content",
                ref_id=raw_url_hash,
                charge=True,
            )
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status="failed",
                skip_reason="empty_content",
                now=now,
            )
            return (
                self._make_ingested(
                    raw_id,
                    item,
                    ingest_status="failed",
                    skip_reason="empty_content",
                    blocks=[],
                    display_status="unavailable",
                ),
                None,
                None,
            )
        if not permission.can_store_full_text:
            reason = f"display_mode_{permission.display_status}_not_full_text"
            await self._record_body_attempt(
                source.id,
                now,
                event_type="fetch_body_ok",
                latency_ms=latency_ms,
                http_status=body_response.status_code,
                detail=f"withheld:{reason}",
                ref_id=raw_url_hash,
                charge=True,
            )
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status="skipped_license",
                skip_reason=reason,
                now=now,
            )
            return (
                self._make_ingested(
                    raw_id,
                    item,
                    ingest_status="skipped_license",
                    skip_reason=reason,
                    blocks=[],
                    display_status=permission.display_status,
                ),
                None,
                None,
            )

        blocks = self._index_blocks(extraction.blocks)
        await self._record_body_attempt(
            source.id,
            now,
            event_type="fetch_body_ok",
            latency_ms=latency_ms,
            http_status=body_response.status_code,
            detail=f"blocks={len(blocks)}",
            ref_id=raw_url_hash,
            charge=True,
        )
        ingested = await self._finalize_processed(
            source,
            item,
            blocks,
            now,
            page=extract_page_metadata(body_response.text),
            http_etag=body_response.headers.get("etag"),
            http_last_modified=body_response.headers.get("last-modified"),
        )
        return ingested, None, None

    async def _finalize_processed(
        self,
        source: Source,
        item: ListItem,
        blocks: list[dict],
        now: datetime,
        *,
        page,
        http_etag: str | None = None,
        http_last_modified: str | None = None,
    ) -> IngestedItem:
        """解析四时间戳、筛选地域并持久化事件/报道/正文版本（M1-04）。"""
        raw_meta = build_raw_metadata(
            feed_published_at=item.published_at,
            feed_raw=item.raw_published_str,
            source_default_timezone=source.default_timezone,
            page=page,
            metadata=item.metadata,
        )
        resolution = await self.timestamps.resolve(raw_meta, source, now)
        if not resolution.ok:
            reason = f"timestamp:{resolution.reason}"[:160]
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status="skipped_timestamp",
                skip_reason=reason,
                now=now,
            )
            return self._make_ingested(
                raw_id,
                item,
                ingest_status="skipped_timestamp",
                skip_reason=reason,
                blocks=[],
                display_status="unavailable",
            )
        heading = next(
            (
                str(block.get("text") or "").strip()
                for block in blocks
                if block.get("type") == "heading" and block.get("text")
            ),
            "",
        )
        title = (item.title or raw_meta.headline or heading or "(untitled)").strip()
        license_snapshot = {
            "source_code": source.code,
            "source_name": source.name,
            "display_mode": source.display_mode,
            "allow_fetch": bool(source.allow_fetch),
            "allow_summary": bool(source.allow_summary),
            "allow_distribution": bool(source.allow_distribution),
            "allow_images": bool(source.allow_images),
            "allow_offline_cache": bool(source.allow_offline_cache),
            "allow_public_url_share": bool(source.allow_public_url_share),
            "allow_summary_share": bool(source.allow_summary_share),
            "cache_ttl_hours": int(source.cache_ttl_hours or 24),
            "captured_at": now.astimezone(timezone.utc).isoformat(),
            "third_party_exception": False,
        }
        extracted = ExtractedArticle(
            source_id=int(source.id),
            source_name=source.name,
            source_code=source.code,
            canonical_url=item.resolved_url,
            title=title,
            blocks=blocks,
            original_lang=infer_original_lang(title, item.metadata),
            published_at=resolution.published_at,
            fetched_at=now,
            occurred_at=resolution.occurred_at,
            published_precision=resolution.published_precision or "second",
            published_tz_offset=resolution.published_tz_offset,
            source_modified_at=resolution.source_modified_at,
            source_item_id=item.source_item_id,
            author=raw_meta.author,
            display_status="full",
            statement_kind=item.metadata.get("statement_kind") or None,
            external_event_key=item.metadata.get("external_event_key"),
            competition_year=(
                item.metadata.get("competition_year")
                if isinstance(item.metadata.get("competition_year"), int)
                else None
            ),
            origin_name=item.origin_name,
            metadata=dict(item.metadata),
            license_snapshot=license_snapshot,
            page_location=page.location if page is not None else None,
            page_impact_locations=(
                list(page.impact_locations) if page is not None else []
            ),
            http_etag=http_etag,
            http_last_modified=http_last_modified,
        )
        outcome = await self.dedup.ingest_article(extracted)
        if outcome.raw_status == "skipped_region":
            reason = (outcome.skip_reason or "region:no_target_location")[:160]
            raw_id = await self._save_raw_item(
                source.id,
                item,
                ingest_status="skipped_region",
                skip_reason=reason,
                now=now,
            )
            return self._make_ingested(
                raw_id,
                item,
                ingest_status="skipped_region",
                skip_reason=reason,
                blocks=[],
                display_status="unavailable",
            )
        raw_id = await self._save_raw_item(
            source.id,
            item,
            ingest_status=outcome.raw_status,
            skip_reason=None,
            now=now,
            article_id=outcome.article_id,
        )
        if outcome.pending_progress is not None and self.enqueue_summary_jobs:
            try:
                await self._enqueue_summary_progress(outcome.pending_progress)
            except Exception as exc:  # noqa: BLE001 - 采集已成功，摘要任务入队失败需记录
                logger.warning(
                    "summary job enqueue failed event=%s version=%s: %s",
                    outcome.event_id,
                    outcome.version_id,
                    type(exc).__name__,
                )
        return self._make_ingested(
            raw_id,
            item,
            ingest_status=outcome.raw_status,
            skip_reason=None,
            blocks=blocks,
            display_status="full",
            article_id=outcome.article_id,
            event_id=outcome.event_id,
            pending_progress=outcome.pending_progress,
            region=outcome.region,
        )

    async def _enqueue_summary_progress(self, pending) -> None:
        dedup_key = (
            f"summary.progress:{pending.event_id}:{pending.article_version_id}:"
            f"{pending.news_at.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}:"
            f"{pending.stage}"
        )
        payload = {
            "event_id": pending.event_id,
            "article_id": pending.article_id,
            "article_version_id": pending.article_version_id,
            "news_at": pending.news_at.astimezone(timezone.utc).isoformat(),
            "occurred_at": (
                pending.occurred_at.astimezone(timezone.utc).isoformat()
                if pending.occurred_at is not None
                else None
            ),
            "action": pending.action,
            "action_family": pending.action_family,
            "stage": pending.stage,
            "change_note": pending.change_note,
            "is_initial": pending.is_initial,
            "region": pending.region,
            "location_label": pending.location_label,
        }
        async with self.session_factory() as session:
            async with session.begin():
                await enqueue_job(
                    session,
                    job_type="summary.progress",
                    dedup_key=dedup_key[:128],
                    payload=payload,
                    max_attempts=3,
                )

    @staticmethod
    def _index_blocks(blocks: list[dict]) -> list[dict]:
        indexed: list[dict] = []
        for index, block in enumerate(blocks):
            normalized = dict(block)
            normalized["index"] = index
            indexed.append(normalized)
        return indexed

    def _make_ingested(
        self,
        raw_id: int,
        item: ListItem,
        *,
        ingest_status: str,
        skip_reason: str | None,
        blocks: list[dict],
        display_status: str | None,
        third_party_exception: bool = False,
        access_barrier: str | None = None,
        article_id: int | None = None,
        event_id: int | None = None,
        pending_progress=None,
        region: str | None = None,
    ) -> IngestedItem:
        return IngestedItem(
            raw_item_id=raw_id,
            url=item.resolved_url,
            raw_url=item.url,
            title=item.title,
            source_item_id=item.source_item_id,
            raw_published_str=item.raw_published_str,
            published_at=item.published_at,
            origin_name=item.origin_name,
            external_event_key=item.metadata.get("external_event_key"),
            statement_kind=item.metadata.get("statement_kind"),
            metadata=dict(item.metadata),
            ingest_status=ingest_status,
            skip_reason=skip_reason,
            blocks=blocks,
            display_status=display_status,
            third_party_exception=third_party_exception,
            access_barrier=access_barrier,
            article_id=article_id,
            event_id=event_id,
            pending_progress=pending_progress,
            region=region,
        )

    async def _save_raw_item(
        self,
        source_id: int,
        item: ListItem,
        *,
        ingest_status: str,
        skip_reason: str | None,
        now: datetime,
        article_id: int | None = None,
    ) -> int:
        raw_url = item.url
        url_hash = hash_raw_url(item.resolved_url)
        async with self.session_factory() as session:
            async with session.begin():
                raw = RawItem(
                    source_id=source_id,
                    raw_url=raw_url,
                    url_hash=url_hash,
                    source_item_id=(item.source_item_id[:128] if item.source_item_id else None),
                    raw_title=item.title or None,
                    raw_published_str=(
                        item.raw_published_str[:64] if item.raw_published_str else None
                    ),
                    fetched_at=now,
                    ingest_status=ingest_status,
                    article_id=article_id,
                    skip_reason=(skip_reason[:160] if skip_reason else None),
                )
                session.add(raw)
                await session.flush()
                return int(raw.id)

    async def _record_unprocessed_item(
        self,
        source: Source,
        item: ListItem,
        now: datetime,
        *,
        skip_reason: str,
    ) -> IngestedItem:
        raw_id = await self._save_raw_item(
            source.id,
            item,
            ingest_status="failed",
            skip_reason=skip_reason,
            now=now,
        )
        return self._make_ingested(
            raw_id,
            item,
            ingest_status="failed",
            skip_reason=skip_reason,
            blocks=[],
            display_status="unavailable",
        )

    async def _record_list_success(
        self,
        source_id: int,
        now: datetime,
        *,
        latency_ms: int,
        http_status: int,
        discovered: int,
        interval_min: int,
    ) -> None:
        async with self.session_factory() as session:
            async with session.begin():
                await record_source_health(
                    session,
                    source_id,
                    "fetch_list_ok",
                    latency_ms=latency_ms,
                    http_status=http_status,
                    detail=f"items={discovered}",
                    now=now,
                )
                await session.execute(
                    update(Source)
                    .where(Source.id == source_id)
                    .values(
                        consecutive_failures=0,
                        last_success_at=now,
                        next_fetch_at=now + timedelta(minutes=interval_min),
                        updated_at=now,
                    )
                )

    async def _record_list_failure(
        self,
        source_id: int,
        now: datetime,
        *,
        detail: str,
        latency_ms: int,
        http_status: int | None = None,
    ) -> None:
        async with self.session_factory() as session:
            async with session.begin():
                source = await session.get(Source, source_id)
                if source is not None:
                    failures = (source.consecutive_failures or 0) + 1
                    source.consecutive_failures = failures
                    interval_min = source.fetch_interval_min or 30
                    backoff_min = interval_min * (2 ** min(failures - 1, 4))
                    source.next_fetch_at = now + timedelta(minutes=backoff_min)
                    if failures >= 3:
                        source.status = "paused_error"
                    source.updated_at = now
                await record_source_health(
                    session,
                    source_id,
                    "fetch_fail",
                    latency_ms=latency_ms,
                    http_status=http_status,
                    detail=detail,
                    now=now,
                )

    async def _pause_source_for_quota(
        self,
        source_id: int,
        now: datetime,
        *,
        detail: str,
        http_status: int | None = None,
        latency_ms: int | None = None,
        rate_limited: bool = False,
        ref_id: str | None = None,
        charge: bool = False,
    ) -> None:
        async with self.session_factory() as session:
            async with session.begin():
                source = await session.get(Source, source_id)
                if source is not None:
                    source.status = "paused_quota"
                    interval_min = source.fetch_interval_min or 30
                    source.next_fetch_at = (
                        now + timedelta(minutes=interval_min)
                        if rate_limited
                        else _next_utc_midnight(now)
                    )
                    source.updated_at = now
                await record_source_health(
                    session,
                    source_id,
                    "quota_hit",
                    latency_ms=latency_ms,
                    http_status=http_status,
                    detail=detail,
                    now=now,
                )
                if charge and ref_id:
                    await record_body_request_ledger(
                        session,
                        ref_id=ref_id,
                        now=now,
                    )

    async def _pause_source_for_policy(
        self,
        source_id: int,
        now: datetime,
        *,
        detail: str,
        latency_ms: int | None = None,
        http_status: int | None = None,
    ) -> None:
        async with self.session_factory() as session:
            async with session.begin():
                source = await session.get(Source, source_id)
                if source is not None:
                    source.status = "paused_policy"
                    source.next_fetch_at = now + timedelta(
                        minutes=source.fetch_interval_min or 30
                    )
                    source.updated_at = now
                await record_source_health(
                    session,
                    source_id,
                    "policy_changed",
                    latency_ms=latency_ms,
                    http_status=http_status,
                    detail=detail,
                    now=now,
                )

    async def _record_body_attempt(
        self,
        source_id: int,
        now: datetime,
        *,
        event_type: str,
        latency_ms: int,
        http_status: int | None,
        detail: str,
        ref_id: str,
        charge: bool,
    ) -> None:
        async with self.session_factory() as session:
            async with session.begin():
                await record_source_health(
                    session,
                    source_id,
                    event_type,
                    latency_ms=latency_ms,
                    http_status=http_status,
                    detail=detail,
                    now=now,
                )
                if charge:
                    await record_body_request_ledger(
                        session,
                        ref_id=ref_id,
                        now=now,
                    )

    # ── M1-06 同址复查、更正与撤回 ──────────────────────────────────────
    async def _mark_rechecked(
        self,
        article_id: int,
        now: datetime,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        extend_recheck: bool = False,
    ) -> None:
        async with self.session_factory() as session:
            async with session.begin():
                article = await session.get(Article, article_id)
                if article is None:
                    return
                article.last_rechecked_at = now
                if etag:
                    article.http_etag = etag[:128]
                if last_modified:
                    article.http_last_modified = last_modified[:64]
                if extend_recheck:
                    target = now + timedelta(hours=72)
                    if article.recheck_until is None or article.recheck_until < target:
                        article.recheck_until = target

    async def recheck_article(
        self, article_id: int, *, now: datetime | None = None
    ) -> RecheckOutcome:
        moment = (now or self.clock()).astimezone(timezone.utc)
        async with self.session_factory() as session:
            async with session.begin():
                article = await session.get(Article, article_id)
                if article is None:
                    return RecheckOutcome(article_id, "not_found", detail="article_not_found")
                source = await session.get(Source, int(article.source_id))
                version = (
                    await session.execute(
                        select(ArticleVersion).where(
                            ArticleVersion.article_id == article.id,
                            ArticleVersion.version_no == article.current_version_no,
                        )
                    )
                ).scalar_one_or_none()
                if version is None:
                    return RecheckOutcome(
                        article_id, "failed", detail="current_version_missing"
                    )
                if (
                    article.display_status != "full"
                    or source is None
                    or source.status != "active"
                    or not source.allow_fetch
                ):
                    return RecheckOutcome(
                        article_id, "skipped", detail="source_or_article_not_active"
                    )
                bookmarked = (
                    await session.scalar(
                        select(Bookmark.id)
                        .where(Bookmark.event_id == article.event_id)
                        .limit(1)
                    )
                ) is not None
                canonical_url = article.canonical_url
                base_domain = source.base_domain
                allowed_paths = list(source.allowed_paths or [])
                conditional: dict[str, str] = {}
                if article.http_etag:
                    conditional["If-None-Match"] = article.http_etag
                if article.http_last_modified:
                    conditional["If-Modified-Since"] = article.http_last_modified
        try:
            async with self.session_factory() as quota_session:
                async with quota_session.begin():
                    await consume_source_quota(
                        quota_session, int(source.id), now=moment
                    )
        except QuotaExhaustedError as exc:
            await self._pause_source_for_quota(int(source.id), moment, detail=str(exc))
            return RecheckOutcome(article_id, "skipped", detail="quota_exhausted")
        except SourceNotFetchableError as exc:
            return RecheckOutcome(article_id, "skipped", detail=str(exc))

        started = time.perf_counter()
        try:
            await self._wait_for_crawl_delay(canonical_url)
            response = await self.http.safe_get(
                canonical_url,
                [base_domain],
                allowed_paths=allowed_paths or None,
                robots_guard=self.robots,
                headers=conditional or None,
                timeout_s=self.timeout_s,
            )
        except RobotsDisallowedError as exc:
            await self._pause_source_for_policy(
                int(source.id),
                moment,
                detail=str(exc),
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
            return RecheckOutcome(article_id, "failed", detail=str(exc))
        except SafeHttpError as exc:
            await self._record_body_attempt(
                int(source.id),
                moment,
                event_type="fetch_fail",
                latency_ms=int((time.perf_counter() - started) * 1000),
                http_status=None,
                detail=str(exc)[:200],
                ref_id=hash_raw_url(canonical_url),
                charge=not isinstance(exc, BlockedRequestError),
            )
            return RecheckOutcome(article_id, "failed", detail=str(exc))
        latency_ms = int((time.perf_counter() - started) * 1000)
        new_etag = response.headers.get("etag")
        new_last_modified = response.headers.get("last-modified")
        ref_id = hash_raw_url(canonical_url)

        if response.status_code == 304:
            await self._record_body_attempt(
                int(source.id),
                moment,
                event_type="fetch_body_ok",
                latency_ms=latency_ms,
                http_status=304,
                detail="not_modified_304",
                ref_id=ref_id,
                charge=True,
            )
            await self._mark_rechecked(
                article_id,
                moment,
                etag=new_etag,
                last_modified=new_last_modified,
                extend_recheck=bookmarked,
            )
            return RecheckOutcome(
                article_id,
                "not_modified",
                http_status=304,
                old_version_no=int(version.version_no),
                new_version_no=int(version.version_no),
            )
        if response.status_code in {404, 410}:
            await self._record_body_attempt(
                int(source.id),
                moment,
                event_type="article_load_fail",
                latency_ms=latency_ms,
                http_status=response.status_code,
                detail=f"retracted_http_{response.status_code}",
                ref_id=ref_id,
                charge=True,
            )
            outcome = await self.retraction_sync.mark_retracted(
                article_id, f"http_{response.status_code}", now=moment
            )
            return RecheckOutcome(
                article_id,
                "retracted",
                http_status=response.status_code,
                old_version_no=int(version.version_no),
                detail=outcome.status,
            )
        if response.status_code >= 400:
            await self._record_body_attempt(
                int(source.id),
                moment,
                event_type="fetch_fail",
                latency_ms=latency_ms,
                http_status=response.status_code,
                detail=f"http_{response.status_code}",
                ref_id=ref_id,
                charge=True,
            )
            return RecheckOutcome(
                article_id,
                "failed",
                http_status=response.status_code,
                detail=f"http_{response.status_code}",
            )

        extraction = self.extractor.analyse_html(
            response.text,
            allow_images=bool(source.allow_images),
            base_url=response.url,
        )
        page_meta = extract_page_metadata(response.text)
        blocks = self._index_blocks(extraction.blocks)
        blocks_text = "\n".join(
            str(block.get("text") or "") for block in blocks if block.get("text")
        )
        detection_text = "\n".join(
            part for part in (page_meta.headline or "", blocks_text) if part
        )
        if not detection_text:
            detection_text = response.text[:4000]
        retraction_notice = detect_retraction_notice(detection_text)
        if retraction_notice:
            await self._record_body_attempt(
                int(source.id),
                moment,
                event_type="fetch_body_ok",
                latency_ms=latency_ms,
                http_status=response.status_code,
                detail=f"retraction_notice:{retraction_notice}"[:200],
                ref_id=ref_id,
                charge=True,
            )
            outcome = await self.retraction_sync.mark_retracted(
                article_id, retraction_notice, now=moment
            )
            return RecheckOutcome(
                article_id,
                "retracted",
                http_status=response.status_code,
                old_version_no=int(version.version_no),
                detail=outcome.status,
            )
        if (
            extraction.access_barrier
            or extraction.third_party_exception
            or not extraction.blocks
        ):
            detail = (
                f"access_barrier:{extraction.access_barrier}"
                if extraction.access_barrier
                else "third_party_exception" if extraction.third_party_exception else "empty_content"
            )
            await self._record_body_attempt(
                int(source.id),
                moment,
                event_type="article_load_fail",
                latency_ms=latency_ms,
                http_status=response.status_code,
                detail=detail[:200],
                ref_id=ref_id,
                charge=True,
            )
            await self._mark_rechecked(
                article_id, moment, etag=new_etag, last_modified=new_last_modified
            )
            return RecheckOutcome(
                article_id,
                "failed",
                http_status=response.status_code,
                detail=detail,
            )

        new_hash = body_text_hash(blocks)
        correction_flag, is_major, note = detect_correction_markers(detection_text)
        if new_hash is None:
            await self._mark_rechecked(article_id, moment)
            return RecheckOutcome(
                article_id,
                "failed",
                http_status=response.status_code,
                detail="empty_extracted_body",
            )
        if new_hash == version.body_text_hash and not correction_flag:
            await self._record_body_attempt(
                int(source.id),
                moment,
                event_type="fetch_body_ok",
                latency_ms=latency_ms,
                http_status=response.status_code,
                detail="recheck_unchanged",
                ref_id=ref_id,
                charge=True,
            )
            await self._mark_rechecked(
                article_id,
                moment,
                etag=new_etag,
                last_modified=new_last_modified,
                extend_recheck=bookmarked,
            )
            return RecheckOutcome(
                article_id,
                "unchanged",
                http_status=response.status_code,
                old_version_no=int(version.version_no),
                new_version_no=int(version.version_no),
            )

        from app.ingestion.timestamp_resolver import parse_time_field

        modified_field = parse_time_field(
            page_meta.modified_raw, default_tz=source.default_timezone
        )
        correction_note = "重大更正" if is_major else (note or "发布方更正")
        async with self.session_factory() as session:
            async with session.begin():
                article = await session.get(Article, article_id)
                if article is None or article.display_status != "full":
                    return RecheckOutcome(article_id, "failed", detail="article_changed_during_recheck")
                previous_version = (
                    await session.execute(
                        select(ArticleVersion).where(
                            ArticleVersion.article_id == article.id,
                            ArticleVersion.version_no == article.current_version_no,
                        )
                    )
                ).scalar_one_or_none()
                if previous_version is None:
                    return RecheckOutcome(article_id, "failed", detail="current_version_missing")
                old_version_no = int(previous_version.version_no)
                new_version_no = old_version_no + 1
                new_version = ArticleVersion(
                    article_id=article.id,
                    version_no=new_version_no,
                    title_original=(
                        (page_meta.headline or previous_version.title_original or "(untitled)")[:2000]
                    ),
                    author=previous_version.author,
                    body_blocks_json=blocks,
                    body_text_hash=new_hash,
                    source_modified_at=modified_field.value,
                    license_snapshot=dict(previous_version.license_snapshot or {}),
                    is_correction=True,
                    corrected_at=moment,
                    correction_note=correction_note,
                    created_at=moment,
                )
                session.add(new_version)
                await session.flush()
                new_version_id = int(new_version.id)
                article.current_version_no = new_version_no
                article.content_simhash = compute_simhash(blocks)
                article.last_rechecked_at = moment
                if new_etag:
                    article.http_etag = new_etag[:128]
                if new_last_modified:
                    article.http_last_modified = new_last_modified[:64]
                target_recheck = moment + timedelta(hours=72)
                if article.recheck_until is None or article.recheck_until < target_recheck:
                    article.recheck_until = target_recheck
        await self._record_body_attempt(
            int(source.id),
            moment,
            event_type="fetch_body_ok",
            latency_ms=latency_ms,
            http_status=response.status_code,
            detail=f"body_changed:v{old_version_no}->v{new_version_no}",
            ref_id=ref_id,
            charge=True,
        )
        correction_outcome = await self.retraction_sync.handle_correction(
            article_id,
            new_version_id,
            bool(is_major),
            now=moment,
            correction_note=correction_note,
        )
        return RecheckOutcome(
            article_id,
            "corrected" if correction_outcome.status == "corrected" else "correction_summary_failed",
            http_status=response.status_code,
            old_version_no=old_version_no,
            new_version_no=new_version_no,
            event_version_id=correction_outcome.event_version_id,
            detail=correction_outcome.reason,
        )

    async def recheck_existing_articles(
        self,
        *,
        now: datetime | None = None,
        batch_size: int = 50,
        article_ids: list[int] | None = None,
    ) -> RecheckResult:
        moment = (now or self.clock()).astimezone(timezone.utc)
        async with self.session_factory() as session:
            statement = (
                select(Article.id)
                .join(Source, Source.id == Article.source_id)
                .where(
                    Article.display_status == "full",
                    Source.status == "active",
                    Source.allow_fetch.is_(True),
                )
            )
            if article_ids is not None:
                statement = statement.where(Article.id.in_(article_ids))
            else:
                statement = statement.where(
                    or_(
                        Article.recheck_until >= moment,
                        exists().where(Bookmark.event_id == Article.event_id),
                    ),
                    or_(
                        Article.last_rechecked_at.is_(None),
                        Article.last_rechecked_at < moment - timedelta(minutes=30),
                    ),
                )
            ids = (
                await session.execute(
                    statement.order_by(Article.recheck_until.asc(), Article.id.asc())
                    .limit(max(1, int(batch_size)))
                )
            ).scalars().all()
        result = RecheckResult()
        for article_id in ids:
            outcome = await self.recheck_article(int(article_id), now=moment)
            result.items.append(outcome)
            result.checked += 1
            if outcome.status in {"not_modified", "unchanged"}:
                result.not_modified += 1
            elif outcome.status in {"corrected", "correction_summary_failed"}:
                result.updated += 1
            elif outcome.status == "retracted":
                result.retracted += 1
            elif outcome.status in {"skipped", "not_found"}:
                result.skipped += 1
            else:
                result.failed += 1
        return result
