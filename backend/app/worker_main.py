"""独立 Worker 进程：M1-01 只写心跳并支持优雅停止。"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from app.config import Settings, get_settings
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


async def run_worker(
    settings: Settings | None = None,
    stop_event: asyncio.Event | None = None,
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

    heartbeat_path = Path(settings.worker_heartbeat_file)
    logger.info(
        "worker started env=%s source_mode=%s llm_mode=%s",
        settings.app_env,
        settings.source_mode,
        settings.llm_mode,
    )
    try:
        while not stop.is_set():
            write_heartbeat(
                heartbeat_path,
                interval_seconds=settings.worker_heartbeat_seconds,
            )
            logger.debug("worker heartbeat written to %s", heartbeat_path)
            try:
                await asyncio.wait_for(
                    stop.wait(),
                    timeout=settings.worker_heartbeat_seconds,
                )
            except asyncio.TimeoutError:
                pass
    finally:
        logger.info("worker stopped")


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    asyncio.run(run_worker(settings))


if __name__ == "__main__":
    main()
