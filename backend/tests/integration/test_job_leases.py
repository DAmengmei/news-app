"""任务租约集成测试：去重入队、并发抢占、接管围栏、失败重试与进程被杀恢复。"""

from __future__ import annotations

import asyncio
import os
import sys
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.delivery.job_runner import (
    JobContext,
    LeaseLostError,
    claim_next_job,
    complete_job,
    enqueue_job,
    fail_job,
    process_due_jobs,
    renew_job_lease,
    utcnow,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]


@pytest.fixture
async def session_factory(isolated_test_database_url: str):
    engine = create_async_engine(isolated_test_database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        async with session.begin():
            await session.execute(text("DELETE FROM job_queue"))
    try:
        yield factory
    finally:
        await engine.dispose()


async def _enqueue(session_factory, **kwargs):
    params = {
        "job_type": "test.job",
        "dedup_key": f"test:{uuid4().hex}",
        **kwargs,
    }
    async with session_factory() as session:
        async with session.begin():
            job, created = await enqueue_job(session, **params)
            job_id = job.id
    return job_id, params["dedup_key"], created


async def test_enqueue_deduplicates_by_dedup_key(session_factory) -> None:
    key = f"test:{uuid4().hex}"
    async with session_factory() as session:
        async with session.begin():
            first, created = await enqueue_job(
                session, job_type="test.job", dedup_key=key, payload={"n": 1}
            )
            first_id = first.id
    assert created is True
    async with session_factory() as session:
        async with session.begin():
            second, created_again = await enqueue_job(
                session, job_type="test.job", dedup_key=key, payload={"n": 2}
            )
            assert second.id == first_id
            assert second.payload == {"n": 1}
    assert created_again is False
    async with session_factory() as session:
        count = (
            await session.execute(
                text("SELECT count(*) FROM job_queue WHERE dedup_key = :key"),
                {"key": key},
            )
        ).scalar_one()
    assert count == 1


async def test_concurrent_claims_only_one_worker_receives_the_job(session_factory) -> None:
    now = utcnow()
    job_id, _, _ = await _enqueue(
        session_factory, run_at=now - timedelta(seconds=1)
    )
    first_claimed = asyncio.Event()
    release_first = asyncio.Event()

    async def claim_and_hold():
        async with session_factory() as session:
            async with session.begin():
                lease = await claim_next_job(
                    session, "worker-a", lease_seconds=30, now=now
                )
                first_claimed.set()
                await release_first.wait()
                return lease

    task = asyncio.create_task(claim_and_hold())
    try:
        await asyncio.wait_for(first_claimed.wait(), timeout=2)
        # 第一个事务尚未提交、持有行锁；第二个 Worker 必须跳过并得到 None。
        async with session_factory() as session:
            async with session.begin():
                second = await claim_next_job(
                    session, "worker-b", lease_seconds=30, now=now
                )
        assert second is None
    finally:
        release_first.set()
    first = await asyncio.wait_for(task, timeout=2)
    assert first is not None
    assert first.id == job_id
    assert first.lease_owner.startswith("worker-a:")
    assert first.attempts == 1

    async with session_factory() as session:
        row = (
            await session.execute(
                text(
                    "SELECT status, attempts, lease_owner FROM job_queue WHERE id = :id"
                ),
                {"id": job_id},
            )
        ).one()
    assert row.status == "leased"
    assert row.attempts == 1
    assert row.lease_owner == first.lease_owner

    async with session_factory() as session:
        async with session.begin():
            await complete_job(session, first)
    async with session_factory() as session:
        status = (
            await session.execute(
                text("SELECT status FROM job_queue WHERE id = :id"), {"id": job_id}
            )
        ).scalar_one()
    assert status == "done"


async def test_expired_lease_can_be_taken_over_and_old_holder_is_fenced(
    session_factory,
) -> None:
    t0 = utcnow()
    job_id, _, _ = await _enqueue(session_factory, run_at=t0 - timedelta(seconds=1))
    async with session_factory() as session:
        async with session.begin():
            old_lease = await claim_next_job(
                session, "worker-old", lease_seconds=10, now=t0
            )
    assert old_lease is not None
    t1 = t0 + timedelta(seconds=11)
    async with session_factory() as session:
        async with session.begin():
            new_lease = await claim_next_job(
                session, "worker-new", lease_seconds=10, now=t1
            )
    assert new_lease is not None
    assert new_lease.id == job_id
    assert new_lease.lease_owner != old_lease.lease_owner
    assert new_lease.lease_owner.startswith("worker-new:")
    assert new_lease.attempts == 2

    async with session_factory() as session:
        async with session.begin():
            with pytest.raises(LeaseLostError):
                await complete_job(session, old_lease)
            with pytest.raises(LeaseLostError):
                await fail_job(session, old_lease, "stale failure", now=t1)
            with pytest.raises(LeaseLostError):
                await renew_job_lease(session, old_lease, lease_seconds=30, now=t1)
    # 旧持有者的任何尝试都不得覆盖接手者的结果。
    async with session_factory() as session:
        row = (
            await session.execute(
                text(
                    "SELECT status, attempts, lease_owner FROM job_queue WHERE id = :id"
                ),
                {"id": job_id},
            )
        ).one()
    assert row.status == "leased"
    assert row.attempts == 2
    assert row.lease_owner == new_lease.lease_owner

    async with session_factory() as session:
        async with session.begin():
            await complete_job(session, new_lease)
    async with session_factory() as session:
        row = (
            await session.execute(
                text(
                    "SELECT status, attempts, lease_owner FROM job_queue WHERE id = :id"
                ),
                {"id": job_id},
            )
        ).one()
    assert row.status == "done"
    assert row.attempts == 2
    assert row.lease_owner is None


async def test_failed_job_retries_until_final_failure(session_factory) -> None:
    t0 = utcnow()
    job_id, _, _ = await _enqueue(
        session_factory,
        run_at=t0 - timedelta(seconds=1),
        max_attempts=2,
    )
    async with session_factory() as session:
        async with session.begin():
            lease1 = await claim_next_job(session, "worker", lease_seconds=30, now=t0)
    assert lease1 is not None
    async with session_factory() as session:
        async with session.begin():
            status = await fail_job(
                session,
                lease1,
                "temporary failure",
                retryable=True,
                retry_delay_seconds=60,
                now=t0,
            )
    assert status == "pending"

    # 尚未到重试时间，不能被抢占。
    async with session_factory() as session:
        async with session.begin():
            assert (
                await claim_next_job(
                    session,
                    "worker",
                    lease_seconds=30,
                    now=t0 + timedelta(seconds=59),
                )
                is None
            )
    t_retry = t0 + timedelta(seconds=60)
    async with session_factory() as session:
        async with session.begin():
            lease2 = await claim_next_job(
                session, "worker", lease_seconds=30, now=t_retry
            )
    assert lease2 is not None
    assert lease2.id == job_id
    assert lease2.attempts == 2
    async with session_factory() as session:
        async with session.begin():
            status = await fail_job(
                session,
                lease2,
                "second failure",
                retryable=True,
                retry_delay_seconds=60,
                now=t_retry,
            )
    assert status == "failed"
    async with session_factory() as session:
        async with session.begin():
            assert (
                await claim_next_job(
                    session,
                    "worker",
                    lease_seconds=30,
                    now=t_retry + timedelta(hours=1),
                )
                is None
            )
    async with session_factory() as session:
        row = (
            await session.execute(
                text(
                    "SELECT status, attempts, last_error, lease_owner "
                    "FROM job_queue WHERE id = :id"
                ),
                {"id": job_id},
            )
        ).one()
    assert row.status == "failed"
    assert row.attempts == 2
    assert row.last_error == "second failure"
    assert row.lease_owner is None


async def test_killed_lease_holder_can_be_replaced_by_another_worker(
    session_factory,
    isolated_test_database_url: str,
) -> None:
    now = utcnow()
    job_id, _, _ = await _enqueue(session_factory, run_at=now - timedelta(seconds=1))
    child_code = "\n".join(
        [
            "import asyncio",
            "from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker",
            "from app.config import get_settings",
            "from app.delivery.job_runner import claim_next_job, utcnow",
            "async def main():",
            "    engine = create_async_engine(get_settings().database_url)",
            "    factory = async_sessionmaker(engine, expire_on_commit=False)",
            "    async with factory() as session:",
            "        async with session.begin():",
            "            lease = await claim_next_job(session, 'killed-worker', lease_seconds=0.5, now=utcnow())",
            "            print('CLAIMED' if lease else 'NO_JOB', flush=True)",
            "    await asyncio.sleep(60)",
            "    await engine.dispose()",
            "asyncio.run(main())",
        ]
    )
    env = os.environ.copy()
    env["DATABASE_URL"] = isolated_test_database_url
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-u",
        "-c",
        child_code,
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        line = await asyncio.wait_for(process.stdout.readline(), timeout=15)
        if line.strip() != b"CLAIMED":
            stderr = await asyncio.wait_for(process.stderr.read(), timeout=5)
            raise AssertionError(
                f"child did not claim job: stdout={line!r} stderr={stderr!r}"
            )
        async with session_factory() as session:
            claimed = (
                await session.execute(
                    text(
                        "SELECT status, attempts, lease_owner FROM job_queue WHERE id = :id"
                    ),
                    {"id": job_id},
                )
            ).one()
        assert claimed.status == "leased"
        assert claimed.lease_owner.startswith("killed-worker:")

        # 模拟持租约的 Worker 进程被强杀：事务已提交但进程不再完成或续租。
        process.kill()
        await asyncio.wait_for(process.wait(), timeout=5)
        assert process.returncode != 0
        await asyncio.sleep(0.8)

        async with session_factory() as session:
            async with session.begin():
                takeover = await claim_next_job(
                    session, "replacement-worker", lease_seconds=30, now=utcnow()
                )
        assert takeover is not None
        assert takeover.id == job_id
        assert takeover.attempts == 2
        assert takeover.lease_owner.startswith("replacement-worker:")
        async with session_factory() as session:
            async with session.begin():
                await complete_job(session, takeover)
        async with session_factory() as session:
            final = (
                await session.execute(
                    text("SELECT status, attempts FROM job_queue WHERE id = :id"),
                    {"id": job_id},
                )
            ).one()
        assert final.status == "done"
        assert final.attempts == 2
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def test_process_due_jobs_runs_handler_and_completes(
    session_factory,
    isolated_test_database_url: str,
) -> None:
    from app.config import get_settings

    settings = get_settings()
    job_id, _, _ = await _enqueue(
        session_factory, job_type="test.ok", run_at=utcnow() - timedelta(seconds=1)
    )
    handled: list[int] = []

    async def handler(lease, context) -> None:
        assert context.worker_id == "test-worker"
        handled.append(lease.id)

    context = JobContext(
        settings=settings,
        session_factory=session_factory,
        worker_id="test-worker",
    )
    processed = await process_due_jobs(
        session_factory,
        worker_id="test-worker",
        handlers={"test.ok": handler},
        context=context,
        max_jobs=5,
        lease_seconds=30,
    )
    assert processed == 1
    assert handled == [job_id]
    async with session_factory() as session:
        row = (
            await session.execute(
                text("SELECT status, lease_owner FROM job_queue WHERE id = :id"),
                {"id": job_id},
            )
        ).one()
    assert row.status == "done"
    assert row.lease_owner is None
