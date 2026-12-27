"""M1-05 月度全口径预算单元测试（真实 PostgreSQL 隔离库 / 合成账本数据）。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.db.models.ops import OpsCostLedger
from app.ingestion.budget_controller import MonthlyBudgetController, billing_month_for

UTC = timezone.utc


@pytest.fixture
async def budget_env(isolated_test_database_url: str):
    engine = create_async_engine(isolated_test_database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        baseline = int(
            await session.scalar(
                select(func.coalesce(func.max(OpsCostLedger.id), 0))
            )
            or 0
        )
    settings = get_settings().model_copy(
        update={
            "llm_input_price_cny_per_mtok": Decimal("10"),
            "llm_output_price_cny_per_mtok": Decimal("40"),
            "fixed_monthly_cny": Decimal("80"),
            "budget_warn_cny": Decimal("120"),
            "budget_cap_cny": Decimal("150"),
        }
    )
    controller = MonthlyBudgetController(factory, settings=settings)
    try:
        yield factory, controller, settings, baseline
    finally:
        async with factory() as session:
            async with session.begin():
                await session.execute(
                    delete(OpsCostLedger).where(OpsCostLedger.id > baseline)
                )
        await engine.dispose()


async def _add_ledger(factory, month: str, category: str, amount: str, now: datetime) -> None:
    async with factory() as session:
        async with session.begin():
            session.add(
                OpsCostLedger(
                    billing_month=month,
                    cost_category=category,
                    ref_id=f"test:{uuid4().hex}",
                    quantity=1,
                    estimated_cost_cny=Decimal(amount),
                    created_at=now,
                )
            )


async def _sum_ledger(factory, month: str) -> Decimal:
    async with factory() as session:
        value = await session.scalar(
            select(func.coalesce(func.sum(OpsCostLedger.estimated_cost_cny), 0)).where(
                OpsCostLedger.billing_month == month
            )
        )
        return Decimal(str(value or 0))


async def test_fixed_cost_recorded_once_per_month_and_all_categories_counted(
    budget_env,
) -> None:
    factory, controller, _settings, _baseline = budget_env
    month = "2031-01"
    now = datetime(2031, 1, 31, 12, 0, tzinfo=UTC)

    first = await controller.evaluate_monthly_budget(month, now=now)
    assert first.fixed_cost_cny == Decimal("80.0000")
    assert first.actual_total_cny == Decimal("80.0000")
    assert first.projected_total_cny == Decimal("80.0000")
    assert first.warning_triggered is False
    assert first.cap_reached is False

    second = await controller.evaluate_monthly_budget(month, now=now)
    assert second.actual_total_cny == Decimal("80.0000")
    async with factory() as session:
        fixed_count = await session.scalar(
            select(func.count())
            .select_from(OpsCostLedger)
            .where(
                OpsCostLedger.billing_month == month,
                OpsCostLedger.cost_category == "infra_fixed",
            )
        )
    assert int(fixed_count or 0) == 1

    await _add_ledger(factory, month, "email_otp", "10.0000", now)
    await _add_ledger(factory, month, "llm_summary", "5.0000", now)
    await _add_ledger(factory, month, "push_test", "2.0000", now)
    third = await controller.evaluate_monthly_budget(month, now=now)
    assert third.actual_total_cny == Decimal("97.0000")
    assert third.fixed_cost_cny == Decimal("80.0000")
    assert third.variable_actual_cny == Decimal("17.0000")
    assert third.projected_total_cny == Decimal("97.0000")
    assert third.by_category["email_otp"] == Decimal("10.0000")
    assert third.by_category["llm_summary"] == Decimal("5.0000")
    assert third.by_category["push_test"] == Decimal("2.0000")
    assert third.warning_triggered is False

    # 另一个账期独立入账一次固定成本。
    other = await controller.evaluate_monthly_budget(
        "2031-02", now=datetime(2031, 2, 28, 12, 0, tzinfo=UTC)
    )
    assert other.fixed_cost_cny == Decimal("80.0000")
    assert other.actual_total_cny == Decimal("80.0000")


async def test_warning_strictly_above_120_actual_or_projected(budget_env) -> None:
    factory, controller, _settings, _baseline = budget_env
    month_equal = "2031-02"
    now_last_day = datetime(2031, 2, 28, 12, 0, tzinfo=UTC)
    await _add_ledger(factory, month_equal, "llm_summary", "40.0000", now_last_day)
    at_limit = await controller.evaluate_monthly_budget(month_equal, now=now_last_day)
    assert at_limit.actual_total_cny == Decimal("120.0000")
    assert at_limit.projected_total_cny == Decimal("120.0000")
    assert at_limit.warning_triggered is False
    assert at_limit.cap_reached is False

    await _add_ledger(factory, month_equal, "llm_summary", "0.0100", now_last_day)
    above = await controller.evaluate_monthly_budget(month_equal, now=now_last_day)
    assert above.actual_total_cny == Decimal("120.0100")
    assert above.warning_triggered is True
    assert above.cap_reached is False

    month_projected = "2031-03"
    mid_month = datetime(2031, 3, 15, 12, 0, tzinfo=UTC)
    await _add_ledger(factory, month_projected, "llm_summary", "20.0100", mid_month)
    projected = await controller.evaluate_monthly_budget(
        month_projected, now=mid_month
    )
    assert projected.actual_total_cny == Decimal("100.0100")
    assert projected.actual_total_cny <= Decimal("120.0000")
    assert projected.projected_total_cny > Decimal("120.0000")
    assert projected.projected_total_cny == Decimal("121.3540")
    assert projected.warning_triggered is True
    assert projected.cap_reached is False


async def test_cap_blocks_at_150_and_when_new_call_would_reach_cap(budget_env) -> None:
    factory, controller, _settings, _baseline = budget_env
    month_cap = "2031-04"
    now_cap = datetime(2031, 4, 30, 12, 0, tzinfo=UTC)
    await _add_ledger(factory, month_cap, "llm_summary", "70.0000", now_cap)
    status = await controller.evaluate_monthly_budget(month_cap, now=now_cap)
    assert status.actual_total_cny == Decimal("150.0000")
    assert status.cap_reached is True
    reservation = await controller.reserve_cost(
        estimated_cost_cny=Decimal("0.0100"),
        ref_id="cap-reached-test",
        now=now_cap,
    )
    assert reservation.allowed is False
    assert reservation.reason == "cap_reached"
    assert reservation.reservation_id is None

    month_near = "2031-05"
    now_near = datetime(2031, 5, 31, 12, 0, tzinfo=UTC)
    await _add_ledger(factory, month_near, "llm_summary", "69.9700", now_near)
    near = await controller.evaluate_monthly_budget(month_near, now=now_near)
    assert near.actual_total_cny == Decimal("149.9700")
    assert near.cap_reached is False
    first = await controller.reserve_cost(
        estimated_cost_cny=Decimal("0.0100"),
        ref_id="near-ok",
        now=now_near,
    )
    assert first.allowed is True and first.reservation_id is not None
    after_first = await controller.evaluate_monthly_budget(month_near, now=now_near)
    assert after_first.actual_total_cny == Decimal("149.9800")
    second = await controller.reserve_cost(
        estimated_cost_cny=Decimal("0.0200"),
        ref_id="near-blocked",
        now=now_near,
    )
    assert second.allowed is False
    assert second.reason == "would_reach_cap"
    assert second.reservation_id is None


async def test_concurrent_reservations_only_one_when_cap_tight(budget_env) -> None:
    factory, controller, _settings, _baseline = budget_env
    month = "2031-06"
    now = datetime(2031, 6, 30, 12, 0, tzinfo=UTC)
    await _add_ledger(factory, month, "llm_summary", "59.9700", now)
    results = await asyncio.gather(
        controller.reserve_cost(
            estimated_cost_cny=Decimal("10.0000"), ref_id="concurrent-a", now=now
        ),
        controller.reserve_cost(
            estimated_cost_cny=Decimal("10.0000"), ref_id="concurrent-b", now=now
        ),
    )
    allowed = [item for item in results if item.allowed]
    denied = [item for item in results if not item.allowed]
    assert len(allowed) == 1 and allowed[0].reservation_id is not None
    assert len(denied) == 1 and denied[0].reason == "would_reach_cap"
    status = await controller.evaluate_monthly_budget(month, now=now)
    assert status.actual_total_cny == Decimal("149.9700")
    assert status.cap_reached is False


async def test_settle_and_release_reconcile_ledger(budget_env) -> None:
    factory, controller, _settings, _baseline = budget_env
    month = "2031-07"
    now = datetime(2031, 7, 31, 12, 0, tzinfo=UTC)
    reservation = await controller.reserve_cost(
        estimated_cost_cny=Decimal("0.5000"),
        ref_id="summary-cache-key-a",
        now=now,
    )
    assert reservation.allowed and reservation.reservation_id is not None
    reserved = await controller.evaluate_monthly_budget(month, now=now)
    assert reserved.actual_total_cny == Decimal("80.5000")

    await controller.settle_cost(
        reservation.reservation_id,
        input_tokens=1000,
        output_tokens=200,
        actual_cost_cny=Decimal("0.1234"),
        model_name="stub-summary-v1",
        ref_id="summary-cache-key-a",
        now=now,
    )
    settled = await controller.evaluate_monthly_budget(month, now=now)
    assert settled.actual_total_cny == Decimal("80.1234")
    assert settled.by_category["llm_summary"] == Decimal("0.1234")
    async with factory() as session:
        rows = (
            await session.execute(
                select(OpsCostLedger)
                .where(OpsCostLedger.billing_month == month)
                .order_by(OpsCostLedger.id)
            )
        ).scalars().all()
        summary_rows = [row for row in rows if row.cost_category == "llm_summary"]
        assert len(summary_rows) == 1
        assert summary_rows[0].model_name == "stub-summary-v1"
        assert summary_rows[0].input_tokens == 1000
        assert summary_rows[0].output_tokens == 200
        assert summary_rows[0].estimated_cost_cny == Decimal("0.1234")
        assert all(row.model_name != "reserved" for row in rows)

    second = await controller.reserve_cost(
        estimated_cost_cny=Decimal("0.5000"),
        ref_id="summary-cache-key-b",
        now=now,
    )
    assert second.allowed and second.reservation_id is not None
    await controller.release_cost_reservation(second.reservation_id)
    released = await controller.evaluate_monthly_budget(month, now=now)
    assert released.actual_total_cny == Decimal("80.1234")
    assert await _sum_ledger(factory, month) == released.actual_total_cny


async def test_llm_cost_helpers_use_configured_prices(budget_env) -> None:
    _factory, controller, _settings, _baseline = budget_env
    assert controller.actual_llm_cost(1_000_000, 0) == Decimal("10.0000")
    assert controller.actual_llm_cost(0, 1_000_000) == Decimal("40.0000")
    assert controller.actual_llm_cost(1000, 200) == Decimal("0.0180")
    assert controller.summary_cost_estimate(1000, 220) == Decimal("0.0188")
    assert billing_month_for(datetime(2031, 1, 1, 0, 30, tzinfo=timezone.utc)) == "2031-01"
