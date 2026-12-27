"""Worker 心跳与优雅停止单测。"""

from __future__ import annotations

import asyncio
import json

from app.config import get_settings
from app.worker_main import run_worker, write_heartbeat


def test_write_heartbeat_creates_json_file(tmp_path) -> None:
    heartbeat = tmp_path / "heartbeat.json"
    write_heartbeat(heartbeat, interval_seconds=5)
    payload = json.loads(heartbeat.read_text(encoding="utf-8"))
    assert payload["service"] == "worker"
    assert payload["interval_seconds"] == 5
    assert payload["pid"] > 0
    assert payload["written_at"].endswith("Z")


async def test_worker_writes_heartbeat_and_stops_cleanly(tmp_path) -> None:
    heartbeat = tmp_path / "heartbeat.json"
    settings = get_settings().model_copy(
        update={
            "worker_heartbeat_file": str(heartbeat),
            "worker_heartbeat_seconds": 0.05,
        }
    )
    stop = asyncio.Event()
    task = asyncio.create_task(
        run_worker(settings, stop_event=stop, enable_jobs=False)
    )
    try:
        for _ in range(40):
            if heartbeat.exists():
                break
            await asyncio.sleep(0.025)
        assert heartbeat.exists(), "worker did not write a heartbeat"
        assert json.loads(heartbeat.read_text(encoding="utf-8"))["service"] == "worker"
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=1.0)
    assert task.done()
    assert task.exception() is None
