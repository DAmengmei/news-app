"""月度全口径预算：固定折月成本、模型/邮件等变动成本、120 元预警与 150 元熔断。

- 固定费用按账期幂等入账一次；
- 调用前在同一账期咨询锁下检查余额并写入预占行（``model_name='reserved'``）；
- 调用后按真实 Token 结算预占行，失败则释放预占；
- 账本行即预算事实来源，可用总额对账。
"""

from __future__ import annotations

import calendar
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models.ops import OpsCostLedger

logger = logging.getLogger("jw.budget")

UTC = timezone.utc
_MONEY_QUANT = Decimal("0.0001")
MILLION = Decimal("1000000")


class BudgetLedgerError(RuntimeError):
    """预算账本操作错误。"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def billing_month_for(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y-%m")


def _money(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(_MONEY_QUANT, rounding=ROUND_HALF_UP)


def _money_ceil(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(_MONEY_QUANT, rounding=ROUND_CEILING)


@dataclass(slots=True)
class BudgetStatus:
    billing_month: str
    actual_total_cny: Decimal
    fixed_cost_cny: Decimal
    variable_actual_cny: Decimal
    projected_total_cny: Decimal
    warn_threshold_cny: Decimal
    cap_threshold_cny: Decimal
    warning_triggered: bool
    cap_reached: bool
    elapsed_days: int
    days_in_month: int
    by_category: dict[str, Decimal] = field(default_factory=dict)


@dataclass(slots=True)
class BudgetReservation:
    allowed: bool
    reason: str | None
    reservation_id: int | None
    estimated_cost_cny: Decimal
    budget_status: BudgetStatus


class MonthlyBudgetController:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        settings,
        clock=utcnow,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.clock = clock

    # ── 计价 ───────────────────────────────────────────────────────────
    @property
    def input_price_per_mtok(self) -> Decimal:
        return Decimal(str(self.settings.llm_input_price_cny_per_mtok))

    @property
    def output_price_per_mtok(self) -> Decimal:
        return Decimal(str(self.settings.llm_output_price_cny_per_mtok))

    def raw_llm_cost(self, input_tokens: int, output_tokens: int) -> Decimal:
        return (
            Decimal(int(input_tokens)) * self.input_price_per_mtok
            + Decimal(int(output_tokens)) * self.output_price_per_mtok
        ) / MILLION

    def actual_llm_cost(self, input_tokens: int, output_tokens: int) -> Decimal:
        return _money(self.raw_llm_cost(input_tokens, output_tokens))

    def summary_cost_estimate(self, input_tokens: int, output_max_tokens: int) -> Decimal:
        # 预占向上取整到 0.0001 元，宁保守不高估可用额度。
        value = _money_ceil(self.raw_llm_cost(input_tokens, output_max_tokens))
        return value if value > 0 else Decimal("0.0000")

    # ── 查询与固定成本 ─────────────────────────────────────────────────
    async def _lock_month(self, session: AsyncSession, billing_month: str) -> None:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:name))"),
            {"name": f"jw:budget:{billing_month}"},
        )

    async def _ensure_fixed_cost(
        self, session: AsyncSession, billing_month: str, now: datetime
    ) -> Decimal:
        fixed = _money(self.settings.fixed_monthly_cny)
        existing = await session.scalar(
            select(OpsCostLedger.id)
            .where(
                OpsCostLedger.billing_month == billing_month,
                OpsCostLedger.cost_category == "infra_fixed",
            )
            .limit(1)
        )
        if existing is None:
            session.add(
                OpsCostLedger(
                    billing_month=billing_month,
                    cost_category="infra_fixed",
                    ref_id=f"fixed:{billing_month}",
                    model_name=None,
                    input_tokens=None,
                    output_tokens=None,
                    quantity=1,
                    estimated_cost_cny=fixed,
                    created_at=now,
                )
            )
            await session.flush()
        return fixed

    async def _category_totals(
        self, session: AsyncSession, billing_month: str
    ) -> dict[str, Decimal]:
        rows = (
            await session.execute(
                select(
                    OpsCostLedger.cost_category,
                    func.coalesce(func.sum(OpsCostLedger.estimated_cost_cny), 0),
                )
                .where(OpsCostLedger.billing_month == billing_month)
                .group_by(OpsCostLedger.cost_category)
            )
        ).all()
        return {category: Decimal(str(total)) for category, total in rows}

    def _status(
        self,
        billing_month: str,
        totals: dict[str, Decimal],
        now: datetime,
    ) -> BudgetStatus:
        year, month = (int(part) for part in billing_month.split("-"))
        days_in_month = calendar.monthrange(year, month)[1]
        current = now.astimezone(UTC)
        if (current.year, current.month) == (year, month):
            elapsed_days = max(1, current.day)
        elif (current.year, current.month) > (year, month):
            elapsed_days = days_in_month
        else:
            elapsed_days = 1
        fixed = _money(totals.get("infra_fixed", Decimal("0")))
        total = _money(sum(totals.values(), Decimal("0")))
        variable = _money(total - fixed)
        projected = _money(
            fixed + variable * Decimal(days_in_month) / Decimal(elapsed_days)
        )
        warn = Decimal(str(self.settings.budget_warn_cny))
        cap = Decimal(str(self.settings.budget_cap_cny))
        warning = total > warn or projected > warn
        cap_reached = total >= cap
        if warning:
            logger.warning(
                "monthly budget warning month=%s actual=%s projected=%s warn=%s",
                billing_month,
                total,
                projected,
                warn,
            )
        if cap_reached:
            logger.error(
                "monthly budget cap reached month=%s actual=%s cap=%s",
                billing_month,
                total,
                cap,
            )
        return BudgetStatus(
            billing_month=billing_month,
            actual_total_cny=total,
            fixed_cost_cny=fixed,
            variable_actual_cny=variable,
            projected_total_cny=projected,
            warn_threshold_cny=warn,
            cap_threshold_cny=cap,
            warning_triggered=warning,
            cap_reached=cap_reached,
            elapsed_days=elapsed_days,
            days_in_month=days_in_month,
            by_category={key: _money(value) for key, value in totals.items()},
        )

    async def evaluate_monthly_budget(
        self,
        billing_month: str | None = None,
        *,
        now: datetime | None = None,
    ) -> BudgetStatus:
        current = (now or self.clock()).astimezone(UTC)
        month = billing_month or billing_month_for(current)
        async with self.session_factory() as session:
            async with session.begin():
                await self._lock_month(session, month)
                now_value = current
                # 账期与 now 不一致时以 now 作时间标记，不改变已选账期。
                await self._ensure_fixed_cost(session, month, now_value)
                totals = await self._category_totals(session, month)
        return self._status(month, totals, current)

    # ── 预占 / 结算 / 释放 ─────────────────────────────────────────────
    async def reserve_cost(
        self,
        *,
        estimated_cost_cny: Decimal | int | float | str,
        ref_id: str,
        cost_category: str = "llm_summary",
        now: datetime | None = None,
        model_name: str = "reserved",
    ) -> BudgetReservation:
        current = (now or self.clock()).astimezone(UTC)
        month = billing_month_for(current)
        estimate = _money_ceil(max(Decimal(str(estimated_cost_cny)), Decimal("0")))
        cap = Decimal(str(self.settings.budget_cap_cny))
        async with self.session_factory() as session:
            async with session.begin():
                await self._lock_month(session, month)
                await self._ensure_fixed_cost(session, month, current)
                totals = await self._category_totals(session, month)
                status = self._status(month, totals, current)
                if status.actual_total_cny >= cap:
                    return BudgetReservation(
                        allowed=False,
                        reason="cap_reached",
                        reservation_id=None,
                        estimated_cost_cny=estimate,
                        budget_status=status,
                    )
                if status.actual_total_cny + estimate >= cap:
                    return BudgetReservation(
                        allowed=False,
                        reason="would_reach_cap",
                        reservation_id=None,
                        estimated_cost_cny=estimate,
                        budget_status=status,
                    )
                ledger = OpsCostLedger(
                    billing_month=month,
                    cost_category=cost_category,
                    ref_id=ref_id[:160],
                    model_name=model_name[:64],
                    input_tokens=0,
                    output_tokens=0,
                    quantity=1,
                    estimated_cost_cny=estimate,
                    created_at=current,
                )
                session.add(ledger)
                await session.flush()
                reservation_id = int(ledger.id)
        return BudgetReservation(
            allowed=True,
            reason=None,
            reservation_id=reservation_id,
            estimated_cost_cny=estimate,
            budget_status=status,
        )

    async def settle_cost(
        self,
        reservation_id: int,
        *,
        input_tokens: int,
        output_tokens: int,
        actual_cost_cny: Decimal | int | float | str,
        model_name: str,
        ref_id: str | None = None,
        quantity: int = 1,
        now: datetime | None = None,
    ) -> None:
        async with self.session_factory() as session:
            async with session.begin():
                ledger = await session.get(OpsCostLedger, reservation_id)
                if ledger is None:
                    raise BudgetLedgerError("reservation_not_found")
                if ledger.model_name != "reserved":
                    raise BudgetLedgerError("ledger_row_is_not_a_reservation")
                ledger.input_tokens = int(input_tokens)
                ledger.output_tokens = int(output_tokens)
                ledger.estimated_cost_cny = _money(actual_cost_cny)
                ledger.model_name = model_name[:64]
                ledger.quantity = max(1, int(quantity))
                if ref_id is not None:
                    ledger.ref_id = ref_id[:160]
                if now is not None:
                    ledger.created_at = now.astimezone(UTC)

    async def release_cost_reservation(self, reservation_id: int) -> None:
        async with self.session_factory() as session:
            async with session.begin():
                ledger = await session.get(OpsCostLedger, reservation_id)
                if ledger is not None and ledger.model_name == "reserved":
                    await session.delete(ledger)
