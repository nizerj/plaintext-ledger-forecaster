"""Linear 12-month cash-flow projection v0."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from .models import LedgerDocument
from .reports import compute_trial_balance
from .validator import resolve_transaction_postings


@dataclass(frozen=True)
class LinearProjectionMonth:
    """Projected monthly cash flow and ending net worth for a single month."""

    month_index: int
    month_label: str
    projected_income: Decimal
    projected_expenses: Decimal
    net_cash_flow: Decimal
    projected_net_worth: Decimal


def _add_months(year: int, month: int, offset: int) -> tuple[int, int]:
    total_months = (year * 12 + (month - 1)) + offset
    return total_months // 12, (total_months % 12) + 1


def _quantize_money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def project_cash_flow_linear(
    doc: LedgerDocument,
    currency: str = "USD",
    months: int = 12,
) -> list[LinearProjectionMonth]:
    """Compute a linear N-month cash-flow forecast from historical monthly averages."""
    if months <= 0:
        raise ValueError("months must be positive")

    monthly_income: dict[tuple[int, int], Decimal] = defaultdict(Decimal)
    monthly_expenses: dict[tuple[int, int], Decimal] = defaultdict(Decimal)
    observed_months: set[tuple[int, int]] = set()
    latest_date: date | None = None

    for txn in doc.transactions:
        resolved, issues = resolve_transaction_postings(txn)
        if any(i.severity == "error" for i in issues):
            continue
        ym = (txn.date.year, txn.date.month)
        for posting in resolved:
            if posting.currency != currency or posting.amount is None:
                continue
            observed_months.add(ym)
            if latest_date is None or txn.date > latest_date:
                latest_date = txn.date
            root = posting.account.split(":", 1)[0]
            if root == "Income":
                # Income postings are credit-negative; invert to positive cash inflow
                monthly_income[ym] += -posting.amount
            elif root == "Expenses":
                monthly_expenses[ym] += posting.amount

    report = compute_trial_balance(doc)
    starting_net_worth = report.net_worth.get(currency, Decimal("0.00"))

    if not observed_months or latest_date is None:
        base_year, base_month = date.today().year, date.today().month
        avg_income = Decimal("0.00")
        avg_expenses = Decimal("0.00")
    else:
        num_months = Decimal(len(observed_months))
        avg_income = _quantize_money(sum(monthly_income.values(), Decimal("0.00")) / num_months)
        avg_expenses = _quantize_money(sum(monthly_expenses.values(), Decimal("0.00")) / num_months)
        base_year, base_month = latest_date.year, latest_date.month

    net_monthly = _quantize_money(avg_income - avg_expenses)
    running_nw = starting_net_worth
    projections: list[LinearProjectionMonth] = []

    for step in range(1, months + 1):
        proj_year, proj_month = _add_months(base_year, base_month, step)
        running_nw = _quantize_money(running_nw + net_monthly)
        projections.append(
            LinearProjectionMonth(
                month_index=step,
                month_label=f"{proj_year:04d}-{proj_month:02d}",
                projected_income=avg_income,
                projected_expenses=avg_expenses,
                net_cash_flow=net_monthly,
                projected_net_worth=running_nw,
            )
        )

    return projections
