"""PostgreSQL 租约任务队列：抢占、续租、完成、重试与过期接管。

设计要点：
- 使用 ``FOR UPDATE SKIP LOCKED`` 让并发 Worker 抢占同一任务时至多一个成功；
- 每次抢占生成新的 ``lease_owner``，作为围栏令牌；旧租约持有者无法覆盖新持有者的结果；
- 任务按 ``dedup_key`` 幂等入队；失败达到 ``max_attempts`` 后进入最终 ``failed``；
- 所有时间统一为 UTC。
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models.ops import JobQueue

logger = logging.getLogger("jw.jobs")


class LeaseLostError(RuntimeError):
    """当前任务租约已被接管或状态已变化，旧持有者不得写入结果。"""


class PermanentJobError(RuntimeError):
    """不可重试的任务错误。"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True, slots=True)
class JobLease:
    id: int
    job_type: str
    dedup_key: str
    user_id: int | None
    payload: dict[str, Any]
    attempts: int
    max_attempts: int
    run_at: datetime
    lease_owner: str
    lease_expires_at: datetime


@dataclass(slots=True)
class JobContext:
    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    worker_id: str


JobHandler = Callable[[JobLease, JobContext], Awaitable[None]]


def _lease_from_row(job: JobQueue) -> JobLease:
    if job.lease_owner is None or job.lease_expires_at is None:
        raise LeaseLostError(f"job {job.id} has no active lease")
    return JobLease(
        id=job.id,
        job_type=job.job_type,
        dedup_key=job.dedup_key,
        user_id=job.user_id,
        payload=dict(job.payload or {}),
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        run_at=job.run_at,
        lease_owner=job.lease_owner,
        lease_expires_at=job.lease_expires_at,
    )


async def enqueue_job(
    session: AsyncSession,
    *,
    job_type: str,
    dedup_key: str,
    payload: dict[str, Any] | None = None,
    user_id: int | None = None,
    run_at: datetime | None = None,
    max_attempts: int = 3,
) -> tuple[JobQueue, bool]:
    """幂等入队。返回 (job, created)；相同 dedup_key 已存在时返回现有任务。"""
    now = utcnow()
    statement = (
        pg_insert(JobQueue)
        .values(
            job_type=job_type,
            dedup_key=dedup_key,
            user_id=user_id,
            payload=payload or {},
            status="pending",
            run_at=run_at or now,
            attempts=0,
            max_attempts=max_attempts,
        )
        .on_conflict_do_nothing(index_elements=["dedup_key"])
        .returning(JobQueue.id)
    )
    result = await session.execute(statement)
    created_id = result.scalar_one_or_none()
    if created_id is None:
        existing = (
            await session.execute(
                select(JobQueue).where(JobQueue.dedup_key == dedup_key)
            )
        ).scalar_one()
        return existing, False
    await session.flush()
    created = await session.get(JobQueue, created_id)
    if created is None:  # pragma: no cover - 同一事务内刚插入，不应发生
        raise RuntimeError("enqueued job disappeared")
    return created, True


async def claim_next_job(
    session: AsyncSession,
    worker_id: str,
    *,
    lease_seconds: float = 60.0,
    now: datetime | None = None,
) -> JobLease | None:
    """抢占一个到期任务；若无可用任务返回 None。

    调用方负责提交事务（例如 ``async with session.begin():``）。
    """
    now = now or utcnow()
    if lease_seconds <= 0:
        raise ValueError("lease_seconds must be positive")

    # 过期且已无重试机会的租约直接终结，避免永远停留在 leased。
    await session.execute(
        update(JobQueue)
        .where(
            JobQueue.status == "leased",
            JobQueue.lease_expires_at <= now,
            JobQueue.attempts >= JobQueue.max_attempts,
        )
        .values(
            status="failed",
            lease_owner=None,
            lease_expires_at=None,
            last_error=func.coalesce(
                JobQueue.last_error, "lease expired after maximum attempts"
            ),
        )
    )

    statement = (
        select(JobQueue)
        .where(
            JobQueue.attempts < JobQueue.max_attempts,
            or_(
                and_(JobQueue.status == "pending", JobQueue.run_at <= now),
                and_(
                    JobQueue.status == "leased",
                    JobQueue.lease_expires_at <= now,
                ),
            ),
        )
        .order_by(JobQueue.run_at.asc(), JobQueue.id.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job = (await session.execute(statement)).scalar_one_or_none()
    if job is None:
        return None

    owner = f"{worker_id[:96]}:{uuid4().hex}"
    job.status = "leased"
    job.lease_owner = owner
    job.lease_expires_at = now + timedelta(seconds=lease_seconds)
    job.attempts += 1
    await session.flush()
    return _lease_from_row(job)


async def renew_job_lease(
    session: AsyncSession,
    lease: JobLease,
    *,
    lease_seconds: float = 60.0,
    now: datetime | None = None,
) -> JobLease:
    """为仍是当前持有者的任务续租；被接管后抛出 LeaseLostError。"""
    now = now or utcnow()
    if lease_seconds <= 0:
        raise ValueError("lease_seconds must be positive")
    new_expiry = now + timedelta(seconds=lease_seconds)
    result = await session.execute(
        update(JobQueue)
        .where(
            JobQueue.id == lease.id,
            JobQueue.status == "leased",
            JobQueue.lease_owner == lease.lease_owner,
        )
        .values(lease_expires_at=new_expiry)
    )
    if result.rowcount != 1:
        raise LeaseLostError(f"job {lease.id} lease is no longer owned")
    return replace(lease, lease_expires_at=new_expiry)


async def complete_job(session: AsyncSession, lease: JobLease) -> None:
    """原子标记完成；旧租约持有者无法覆盖已接管的租约。"""
    result = await session.execute(
        update(JobQueue)
        .where(
            JobQueue.id == lease.id,
            JobQueue.status == "leased",
            JobQueue.lease_owner == lease.lease_owner,
        )
        .values(
            status="done",
            lease_owner=None,
            lease_expires_at=None,
            last_error=None,
        )
    )
    if result.rowcount != 1:
        raise LeaseLostError(
            f"job {lease.id} lease was lost before completion"
        )


async def fail_job(
    session: AsyncSession,
    lease: JobLease,
    error: str,
    *,
    retryable: bool = True,
    retry_delay_seconds: float | None = None,
    now: datetime | None = None,
) -> str:
    """记录失败；可重试且未耗尽次数时回到 pending，否则最终 failed。"""
    now = now or utcnow()
    job = (
        await session.execute(
            select(JobQueue).where(JobQueue.id == lease.id).with_for_update()
        )
    ).scalar_one_or_none()
    if (
        job is None
        or job.status != "leased"
        or job.lease_owner != lease.lease_owner
    ):
        raise LeaseLostError(f"job {lease.id} lease was lost before failure")

    job.last_error = (error or "unknown error")[:2000]
    job.lease_owner = None
    job.lease_expires_at = None
    if retryable and job.attempts < job.max_attempts:
        if retry_delay_seconds is None:
            delay = min(3600.0, 30.0 * (2 ** max(job.attempts - 1, 0)))
        else:
            delay = max(0.0, retry_delay_seconds)
        job.status = "pending"
        job.run_at = now + timedelta(seconds=delay)
        return "pending"
    job.status = "failed"
    return "failed"


async def process_due_jobs(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    worker_id: str,
    handlers: Mapping[str, JobHandler],
    context: JobContext,
    max_jobs: int = 20,
    lease_seconds: float = 60.0,
    now_fn: Callable[[], datetime] = utcnow,
) -> int:
    """处理至多 max_jobs 个到期任务，返回本轮处理数量。"""
    processed = 0
    for _ in range(max_jobs):
        async with session_factory() as session:
            async with session.begin():
                lease = await claim_next_job(
                    session,
                    worker_id,
                    lease_seconds=lease_seconds,
                    now=now_fn(),
                )
        if lease is None:
            break

        handler = handlers.get(lease.job_type)
        try:
            if handler is None:
                raise PermanentJobError(f"unknown job_type: {lease.job_type}")
            await handler(lease, context)
        except Exception as exc:  # noqa: BLE001 - 任务失败需落库而不是杀死 Worker
            retryable = not isinstance(exc, PermanentJobError)
            logger.warning(
                "job %s (%s) failed: %s", lease.id, lease.job_type, type(exc).__name__
            )
            async with session_factory() as session:
                async with session.begin():
                    try:
                        await fail_job(
                            session,
                            lease,
                            f"{type(exc).__name__}: {exc}",
                            retryable=retryable,
                            now=now_fn(),
                        )
                    except LeaseLostError:
                        logger.warning("job %s lost its lease before failure was recorded", lease.id)
        else:
            async with session_factory() as session:
                async with session.begin():
                    try:
                        await complete_job(session, lease)
                    except LeaseLostError:
                        logger.warning("job %s lost its lease before completion", lease.id)
        processed += 1
    return processed
