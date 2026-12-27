"""来源许可、每日免费额度原子计量与记账辅助。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import case, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.content import Source
from app.db.models.ops import OpsCostLedger, SourceHealthLog


class SourcePolicyError(RuntimeError):
    """来源策略相关错误的基类。"""


class SourceNotFetchableError(SourcePolicyError):
    """来源不存在、已禁用、不具采集许可或状态非 active。"""


class QuotaExhaustedError(SourcePolicyError):
    """来源今日免费额度已用尽。"""


HEALTH_EVENT_TYPES = {
    "fetch_list_ok",
    "fetch_body_ok",
    "fetch_fail",
    "quota_hit",
    "policy_changed",
    "article_load_fail",
}


@dataclass(frozen=True, slots=True)
class QuotaResult:
    used: int
    limit: int | None
    day: date


@dataclass(frozen=True, slots=True)
class ContentPermission:
    """单个内容在许可与第三方例外约束下的有效权限。"""

    can_fetch: bool
    can_store_full_text: bool
    display_status: str
    allow_summary: bool
    allow_distribution: bool
    allow_images: bool
    allow_offline_cache: bool
    allow_public_url_share: bool
    allow_summary_share: bool
    third_party_exception: bool
    access_barrier: str | None
    reason: str


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def utc_today(now: datetime | None = None) -> date:
    moment = now or utcnow()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).date()


def assert_source_fetchable(source: Source) -> None:
    """代码层双重校验：即使 status=active，没有 allow_fetch 也绝不请求。"""
    if source.status != "active" or not source.allow_fetch:
        raise SourceNotFetchableError(
            f"source_not_fetchable:{source.code}:status={source.status}:allow_fetch={source.allow_fetch}"
        )


async def consume_source_quota(
    session: AsyncSession,
    source_id: int,
    *,
    now: datetime | None = None,
) -> QuotaResult:
    """原子消耗一次免费请求额度；按 UTC 日自动归零。

    依赖 PostgreSQL 行锁：并发请求同一来源时，最后一个额度只会被一个事务拿到。
    """
    moment = now or utcnow()
    today = utc_today(moment)
    statement = (
        update(Source)
        .where(
            Source.id == source_id,
            Source.status == "active",
            Source.allow_fetch.is_(True),
            or_(
                Source.daily_quota_limit.is_(None),
                Source.quota_day < today,
                Source.daily_quota_used < Source.daily_quota_limit,
            ),
        )
        .values(
            daily_quota_used=case(
                (Source.quota_day < today, 1),
                else_=Source.daily_quota_used + 1,
            ),
            quota_day=today,
            updated_at=moment,
        )
        .returning(Source.daily_quota_used, Source.daily_quota_limit, Source.quota_day)
    )
    row = (await session.execute(statement)).first()
    if row is not None:
        return QuotaResult(used=int(row[0]), limit=row[1], day=row[2])

    # populate_existing 强制刷新身份映射中可能已被 UPDATE 过期的属性，
    # 避免在异步会话中触发同步懒加载（MissingGreenlet）。
    source = (
        await session.execute(
            select(Source)
            .where(Source.id == source_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if source is None:
        raise SourceNotFetchableError(f"source_not_found:{source_id}")
    if source.status != "active" or not source.allow_fetch:
        raise SourceNotFetchableError(
            f"source_not_fetchable:{source.code}:status={source.status}:allow_fetch={source.allow_fetch}"
        )
    if (
        source.daily_quota_limit is not None
        and source.quota_day >= today
        and source.daily_quota_used >= source.daily_quota_limit
    ):
        raise QuotaExhaustedError(
            f"quota_exhausted:{source.code}:{source.daily_quota_used}/{source.daily_quota_limit}:{today.isoformat()}"
        )
    raise SourceNotFetchableError(f"source_quota_update_rejected:{source.code}")


def resolve_content_permission(
    source: Source,
    *,
    third_party_exception: bool = False,
    access_barrier: str | None = None,
) -> ContentPermission:
    """按来源许可与页面例外计算有效展示/处理权限（默认全部关闭）。"""
    if access_barrier:
        return ContentPermission(
            can_fetch=False,
            can_store_full_text=False,
            display_status="unavailable",
            allow_summary=False,
            allow_distribution=False,
            allow_images=False,
            allow_offline_cache=False,
            allow_public_url_share=False,
            allow_summary_share=False,
            third_party_exception=False,
            access_barrier=access_barrier,
            reason=f"access_barrier:{access_barrier}",
        )
    if third_party_exception:
        # 第三方版权例外内容绝不按开放全文展示，也不进入摘要/分发/缓存/外发。
        return ContentPermission(
            can_fetch=False,
            can_store_full_text=False,
            display_status="restricted",
            allow_summary=False,
            allow_distribution=False,
            allow_images=False,
            allow_offline_cache=False,
            allow_public_url_share=False,
            allow_summary_share=False,
            third_party_exception=True,
            access_barrier=None,
            reason="third_party_exception",
        )
    can_fetch = bool(source.allow_fetch and source.status == "active")
    display_status = (
        source.display_mode
        if source.display_mode in {"full", "excerpt", "restricted"}
        else "restricted"
    )
    can_store_full = bool(can_fetch and display_status == "full")
    return ContentPermission(
        can_fetch=can_fetch,
        can_store_full_text=can_store_full,
        display_status=display_status,
        allow_summary=bool(can_fetch and source.allow_summary),
        allow_distribution=bool(can_fetch and source.allow_distribution),
        allow_images=bool(can_fetch and source.allow_images),
        allow_offline_cache=bool(can_fetch and source.allow_offline_cache),
        allow_public_url_share=bool(can_fetch and source.allow_public_url_share),
        allow_summary_share=bool(can_fetch and source.allow_summary_share),
        third_party_exception=False,
        access_barrier=None,
        reason="ok" if can_fetch else "source_not_fetchable",
    )


async def record_source_health(
    session: AsyncSession,
    source_id: int,
    event_type: str,
    *,
    latency_ms: int | None = None,
    http_status: int | None = None,
    detail: str | None = None,
    now: datetime | None = None,
) -> None:
    if event_type not in HEALTH_EVENT_TYPES:
        raise ValueError(f"unknown source health event_type: {event_type}")
    session.add(
        SourceHealthLog(
            source_id=source_id,
            event_type=event_type,
            latency_ms=latency_ms,
            http_status=http_status,
            detail=(detail[:2000] if detail else None),
            created_at=now or utcnow(),
        )
    )


async def record_body_request_ledger(
    session: AsyncSession,
    *,
    ref_id: str,
    now: datetime | None = None,
) -> None:
    """每次真正发出的正文请求单独入账（免费请求记为 0 元）。"""
    moment = now or utcnow()
    session.add(
        OpsCostLedger(
            billing_month=moment.astimezone(timezone.utc).strftime("%Y-%m"),
            cost_category="fetch_body_req",
            ref_id=ref_id[:160],
            quantity=1,
            estimated_cost_cny=Decimal("0"),
            created_at=moment,
        )
    )
