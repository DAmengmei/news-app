"""独立 Worker 进程：写心跳、抢占租约任务并支持优雅停止。"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import socket
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from app.config import Settings, get_settings
from app.db.session import Database
from app.delivery.job_runner import (
    JobContext,
    JobHandler,
    JobLease,
    PermanentJobError,
    process_due_jobs,
)
from app.logging_setup import configure_logging

logger = logging.getLogger("jw.worker")


def write_heartbeat(path: Path, *, interval_seconds: float) -> None:
    """原子写入心跳文件，供容器健康检查读取。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "service": "worker",
        "pid": os.getpid(),
        "written_at": datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z"),
        "epoch": time.time(),
        "interval_seconds": interval_seconds,
    }
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


async def _handle_system_noop(lease: JobLease, context: JobContext) -> None:
    logger.info("system.noop job %s completed by %s", lease.id, context.worker_id)


async def _handle_summary_progress(lease: JobLease, context: JobContext) -> None:
    """处理待摘要进展：默认 stub；预算/许可/校验失败不重试，模型故障按租约重试。"""
    from app.ingestion.llm_client import LLMConfigurationError
    from app.ingestion.summary_service import build_summary_service

    try:
        service = build_summary_service(context.session_factory, context.settings)
    except LLMConfigurationError as exc:
        raise PermanentJobError(f"llm_configuration_error: {exc}") from exc
    outcome = await service.process_pending_progress(lease.payload)
    if outcome.status in {"published", "existing"}:
        logger.info(
            "summary.progress job %s %s event_version=%s summary=%s",
            lease.id,
            outcome.status,
            outcome.event_version_id,
            outcome.summary_id,
        )
        return
    if outcome.status in {
        "blocked_budget",
        "rejected",
        "no_eligible_candidate",
        "invalid_payload",
    }:
        raise PermanentJobError(
            f"summary_{outcome.status}:{outcome.reason or ''}:"
            f"{','.join(outcome.reasons)}"[:1000]
        )
    if outcome.status == "llm_error" and outcome.reason == "llm_configuration_error":
        raise PermanentJobError(
            f"llm_configuration_error:{outcome.error or ''}"[:1000]
        )
    raise RuntimeError(
        f"summary_{outcome.status}:{outcome.reason or ''}:{outcome.error or ''}"[:1000]
    )


async def _handle_recheck_articles(lease: JobLease, context: JobContext) -> None:
    """同址复查任务：真实网络复查须显式设置 ALLOW_WORKER_RECHECK=1。"""
    if os.environ.get("ALLOW_WORKER_RECHECK") != "1":
        raise PermanentJobError(
            "recheck_requires_explicit_ALLOW_WORKER_RECHECK=1"
        )
    from app.ingestion.retraction_sync import RetractionSyncService
    from app.ingestion.service import IngestionService

    service = IngestionService(
        context.session_factory,
        retraction_sync=RetractionSyncService(
            context.session_factory, settings=context.settings
        ),
    )
    try:
        result = await service.recheck_existing_articles(
            now=datetime.now(timezone.utc),
            batch_size=int(lease.payload.get("batch_size", 50)),
        )
    finally:
        await service.aclose()
    logger.info(
        "recheck.articles job %s checked=%s updated=%s retracted=%s failed=%s",
        lease.id,
        result.checked,
        result.updated,
        result.retracted,
        result.failed,
    )


# 后续任务在此注册真实的采集/编排/投递处理器；未知 job_type 会被安全标记为失败。
JOB_HANDLERS: dict[str, JobHandler] = {
    "system.noop": _handle_system_noop,
    "summary.progress": _handle_summary_progress,
    "recheck.articles": _handle_recheck_articles,
}


async def run_worker(
    settings: Settings | None = None,
    stop_event: asyncio.Event | None = None,
    *,
    database: Database | None = None,
    enable_jobs: bool = True,
) -> None:
    settings = settings or get_settings()
    stop = stop_event or asyncio.Event()

    if stop_event is None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
            except (NotImplementedError, RuntimeError):
                # Windows 事件循环不支持 add_signal_handler
                pass

    owns_database = False
    db = database
    if enable_jobs and db is None:
        db = Database(
            settings.database_url,
            probe_timeout_seconds=settings.db_probe_timeout_seconds,
        )
        owns_database = True

    worker_id = f"worker-{socket.gethostname()}-{os.getpid()}"
    context = (
        JobContext(
            settings=settings,
            session_factory=db.session_factory,
            worker_id=worker_id,
        )
        if db is not None
        else None
    )

    heartbeat_path = Path(settings.worker_heartbeat_file)
    logger.info(
        "worker started env=%s source_mode=%s llm_mode=%s jobs_enabled=%s",
        settings.app_env,
        settings.source_mode,
        settings.llm_mode,
        db is not None,
    )
    try:
        while not stop.is_set():
            write_heartbeat(
                heartbeat_path,
                interval_seconds=settings.worker_heartbeat_seconds,
            )
            logger.debug("worker heartbeat written to %s", heartbeat_path)
            if db is not None and context is not None and not stop.is_set():
                try:
                    await process_due_jobs(
                        db.session_factory,
                        worker_id=worker_id,
                        handlers=JOB_HANDLERS,
                        context=context,
                        max_jobs=settings.worker_jobs_per_poll,
                        lease_seconds=settings.worker_lease_seconds,
                    )
                except Exception as exc:  # noqa: BLE001 - 数据库短暂异常不应杀死 Worker
                    logger.warning("job poll failed: %s", type(exc).__name__)

            wait_seconds = settings.worker_heartbeat_seconds
            if db is not None:
                wait_seconds = min(wait_seconds, settings.worker_poll_seconds)
            try:
                await asyncio.wait_for(
                    stop.wait(),
                    timeout=wait_seconds,
                )
            except asyncio.TimeoutError:
                pass
    finally:
        if owns_database and db is not None:
            await db.dispose()
        logger.info("worker stopped")


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    asyncio.run(run_worker(settings))


if __name__ == "__main__":
    main()
