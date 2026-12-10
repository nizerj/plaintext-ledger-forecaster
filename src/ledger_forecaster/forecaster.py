"""Cash-flow projections: linear baseline v0 and 3-scenario compounding engine."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Sequence

from .models import LedgerDocument
from .reports import (
    compute_monthly_pnl,
    compute_net_worth_summary,
    compute_trial_balance,
    get_exchange_rate,
)
from .validator import resolve_transaction_postings

VALID_FREQUENCIES = ("monthly", "quarterly", "annual", "yearly", "biweekly", "weekly", "once")


@dataclass(frozen=True)
class LinearProjectionMonth:
    """Projected monthly cash flow and ending net worth for a single month."""

    month_index: int
    month_label: str
    projected_income: Decimal
    projected_expenses: Decimal
    net_cash_flow: Decimal
    projected_net_worth: Decimal


@dataclass(frozen=True)
class RecurringRule:
    """Recurring income or expense cash-flow rule."""

    name: str
    amount: Decimal
    kind: str  # "income" or "expense"
    start_month: int = 1
    end_month: int | None = None
    inflation_adjusted: bool = True
    annual_growth_rate: Decimal | None = None
    currency: str | None = None
    account: str = ""
    frequency: str = "monthly"


@dataclass(frozen=True)
class ScenarioConfig:
    """Compounding return and growth assumptions for a forecast scenario."""

    name: str
    annual_return_rate: Decimal
    annual_income_growth_rate: Decimal
    annual_inflation_override: Decimal | None = None


DEFAULT_SCENARIOS: tuple[ScenarioConfig, ...] = (
    ScenarioConfig(
        name="Conservative",
        annual_return_rate=Decimal("0.03"),
        annual_income_growth_rate=Decimal("0.01"),
    ),
    ScenarioConfig(
        name="Base",
        annual_return_rate=Decimal("0.06"),
        annual_income_growth_rate=Decimal("0.025"),
    ),
    ScenarioConfig(
        name="Growth",
        annual_return_rate=Decimal("0.09"),
        annual_income_growth_rate=Decimal("0.045"),
    ),
)


@dataclass(frozen=True)
class ScenarioProjectionMonth:
    """Single projected month within a scenario trajectory."""

    month_index: int
    year_index: int
    month_label: str
    projected_income: Decimal
    projected_expenses: Decimal
    rule_income: Decimal
    rule_expenses: Decimal
    investment_return: Decimal
    net_cash_flow: Decimal
    projected_net_worth: Decimal
    real_net_worth: Decimal


@dataclass
class ScenarioForecast:
    """Complete monthly trajectory and summary metrics for one scenario."""

    name: str
    annual_return_rate: Decimal
    annual_income_growth_rate: Decimal
    annual_inflation_rate: Decimal
    starting_net_worth: Decimal
    ending_net_worth: Decimal
    ending_real_net_worth: Decimal
    total_contributions: Decimal
    total_investment_returns: Decimal
    months: list[ScenarioProjectionMonth] = field(default_factory=list)


@dataclass
class MultiScenarioForecastReport:
    """3-scenario (Conservative, Base, Growth) 1-to-10-year compounding forecast."""

    base_currency: str
    years: int
    total_months: int
    annual_inflation_rate: Decimal
    baseline_monthly_income: Decimal
    baseline_monthly_expenses: Decimal
    starting_net_worth: Decimal
    scenarios: dict[str, ScenarioForecast] = field(default_factory=dict)
    yearly_summary: list[dict[str, Any]] = field(default_factory=list)
    missing_fx_currencies: list[str] = field(default_factory=list)


def _add_months(year: int, month: int, offset: int) -> tuple[int, int]:
    total_months = (year * 12 + (month - 1)) + offset
    return total_months // 12, (total_months % 12) + 1


def _quantize_money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _monthly_compound_rate(annual_rate: Decimal) -> Decimal:
    if annual_rate <= Decimal("-1"):
        raise ValueError("Annual rate must be greater than -1")
    if annual_rate == Decimal("0"):
        return Decimal("0")
    return (Decimal("1") + annual_rate) ** (Decimal("1") / Decimal("12")) - Decimal("1")


def _validate_rule(rule: RecurringRule) -> None:
    if rule.kind not in ("income", "expense"):
        raise ValueError(f"RecurringRule '{rule.name}' kind must be 'income' or 'expense', got '{rule.kind}'")
    if rule.amount < Decimal("0"):
        raise ValueError(f"RecurringRule '{rule.name}' amount must be non-negative")
    if rule.start_month < 1:
        raise ValueError(f"RecurringRule '{rule.name}' start_month must be >= 1")
    if rule.end_month is not None and rule.end_month < rule.start_month:
        raise ValueError(f"RecurringRule '{rule.name}' end_month must be >= start_month")
    if rule.annual_growth_rate is not None and rule.annual_growth_rate <= Decimal("-1"):
        raise ValueError(f"RecurringRule '{rule.name}' annual_growth_rate must be > -1")
    freq = (rule.frequency or "monthly").lower()
    if freq not in VALID_FREQUENCIES:
        raise ValueError(
            f"RecurringRule '{rule.name}' frequency must be one of {', '.join(VALID_FREQUENCIES)}, got '{rule.frequency}'"
        )


def _rule_step_multiplier(rule: RecurringRule, step: int) -> Decimal:
    """Return the multiplier for a rule at 1-indexed forecast month `step`."""
    if step < rule.start_month:
        return Decimal("0")
    if rule.end_month is not None and step > rule.end_month:
        return Decimal("0")

    freq = (rule.frequency or "monthly").lower()
    offset = step - rule.start_month
    if freq == "monthly":
        return Decimal("1")
    if freq == "quarterly":
        return Decimal("1") if offset % 3 == 0 else Decimal("0")
    if freq in ("annual", "yearly"):
        return Decimal("1") if offset % 12 == 0 else Decimal("0")
    if freq == "once":
        return Decimal("1") if offset == 0 else Decimal("0")
    if freq == "biweekly":
        return Decimal("26") / Decimal("12")
    if freq == "weekly":
        return Decimal("52") / Decimal("12")
    return Decimal("0")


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


def project_scenarios(
    doc: LedgerDocument,
    base_currency: str = "USD",
    years: int = 5,
    annual_inflation_rate: Decimal = Decimal("0.025"),
    recurring_rules: Sequence[RecurringRule] = (),
    scenarios: Sequence[ScenarioConfig] | None = None,
) -> MultiScenarioForecastReport:
    """Compute a 1-to-10-year 3-scenario compounding forecast with rules and inflation."""
    if not 1 <= years <= 10:
        raise ValueError("years must be between 1 and 10")
    if annual_inflation_rate <= Decimal("-1"):
        raise ValueError("annual_inflation_rate must be greater than -1")

    active_scenarios = tuple(scenarios) if scenarios is not None else DEFAULT_SCENARIOS
    if not active_scenarios:
        raise ValueError("At least one scenario configuration is required")

    pnl_report = compute_monthly_pnl(doc, base_currency=base_currency)
    nw_summary = compute_net_worth_summary(doc, base_currency=base_currency)
    missing_fx: set[str] = set(pnl_report.missing_fx_currencies) | set(nw_summary.missing_fx_currencies)

    if pnl_report.months:
        num_months = Decimal(len(pnl_report.months))
        baseline_income = _quantize_money(pnl_report.total_income / num_months)
        baseline_expenses = _quantize_money(pnl_report.total_expenses / num_months)
        latest_ym = pnl_report.months[-1].month.split("-")
        base_year, base_month = int(latest_ym[0]), int(latest_ym[1])
    else:
        baseline_income = Decimal("0.00")
        baseline_expenses = Decimal("0.00")
        valid_dates = [
            txn.date
            for txn in doc.transactions
            if not any(i.severity == "error" for i in resolve_transaction_postings(txn)[1])
        ]
        ref_date = max(valid_dates) if valid_dates else date.today()
        base_year, base_month = ref_date.year, ref_date.month

    resolved_rules: list[tuple[RecurringRule, Decimal]] = []
    for rule in recurring_rules:
        _validate_rule(rule)
        if rule.currency is None or rule.currency == base_currency:
            resolved_rules.append((rule, rule.amount))
        else:
            rate = get_exchange_rate(doc, rule.currency, base_currency, allow_fallback=True)
            if rate is None:
                missing_fx.add(rule.currency)
            else:
                resolved_rules.append((rule, rule.amount * rate))

    total_months = years * 12
    starting_nw = nw_summary.net_worth
    scenario_results: dict[str, ScenarioForecast] = {}

    for sc in active_scenarios:
        if sc.annual_income_growth_rate <= Decimal("-1"):
            raise ValueError(f"Scenario '{sc.name}' annual_income_growth_rate must be > -1")
        eff_inflation = (
            sc.annual_inflation_override
            if sc.annual_inflation_override is not None
            else annual_inflation_rate
        )
        if eff_inflation <= Decimal("-1"):
            raise ValueError(f"Scenario '{sc.name}' inflation rate must be > -1")

        monthly_return_rate = _monthly_compound_rate(sc.annual_return_rate)
        running_nw = starting_nw
        total_contributions = Decimal("0.00")
        total_returns = Decimal("0.00")
        sc_months: list[ScenarioProjectionMonth] = []

        for step in range(1, total_months + 1):
            year_index = (step - 1) // 12
            proj_year, proj_month = _add_months(base_year, base_month, step)
            month_label = f"{proj_year:04d}-{proj_month:02d}"

            inflation_factor = (Decimal("1") + eff_inflation) ** year_index
            income_growth_factor = (Decimal("1") + sc.annual_income_growth_rate) ** year_index

            base_inc = baseline_income * income_growth_factor
            base_exp = baseline_expenses * inflation_factor

            raw_rule_inc = Decimal("0")
            raw_rule_exp = Decimal("0")
            for rule, rule_base_amt in resolved_rules:
                step_mult = _rule_step_multiplier(rule, step)
                if step_mult == Decimal("0"):
                    continue

                if rule.annual_growth_rate is not None:
                    rule_factor = (Decimal("1") + rule.annual_growth_rate) ** year_index
                elif rule.inflation_adjusted:
                    rule_factor = inflation_factor if rule.kind == "expense" else income_growth_factor
                else:
                    rule_factor = Decimal("1")

                adjusted_amt = rule_base_amt * step_mult * rule_factor
                if rule.kind == "income":
                    raw_rule_inc += adjusted_amt
                else:
                    raw_rule_exp += adjusted_amt

            rule_inc_q = _quantize_money(raw_rule_inc)
            rule_exp_q = _quantize_money(raw_rule_exp)
            proj_inc = _quantize_money(base_inc + raw_rule_inc)
            proj_exp = _quantize_money(base_exp + raw_rule_exp)
            net_cf = _quantize_money(proj_inc - proj_exp)

            inv_ret = (
                _quantize_money(running_nw * monthly_return_rate)
                if running_nw > Decimal("0")
                else Decimal("0.00")
            )
            running_nw = _quantize_money(running_nw + inv_ret + net_cf)
            total_contributions += net_cf
            total_returns += inv_ret

            if eff_inflation == Decimal("0"):
                real_nw = running_nw
            else:
                cum_inflation = (Decimal("1") + eff_inflation) ** (Decimal(step) / Decimal("12"))
                real_nw = _quantize_money(running_nw / cum_inflation)

            sc_months.append(
                ScenarioProjectionMonth(
                    month_index=step,
                    year_index=year_index,
                    month_label=month_label,
                    projected_income=proj_inc,
                    projected_expenses=proj_exp,
                    rule_income=rule_inc_q,
                    rule_expenses=rule_exp_q,
                    investment_return=inv_ret,
                    net_cash_flow=net_cf,
                    projected_net_worth=running_nw,
                    real_net_worth=real_nw,
                )
            )

        scenario_results[sc.name] = ScenarioForecast(
            name=sc.name,
            annual_return_rate=sc.annual_return_rate,
            annual_income_growth_rate=sc.annual_income_growth_rate,
            annual_inflation_rate=eff_inflation,
            starting_net_worth=starting_nw,
            ending_net_worth=sc_months[-1].projected_net_worth,
            ending_real_net_worth=sc_months[-1].real_net_worth,
            total_contributions=_quantize_money(total_contributions),
            total_investment_returns=_quantize_money(total_returns),
            months=sc_months,
        )

    first_scenario = next(iter(scenario_results.values()))
    yearly_summary: list[dict[str, Any]] = []
    for year_num in range(1, years + 1):
        idx = year_num * 12 - 1
        yearly_summary.append(
            {
                "year": year_num,
                "month_label": first_scenario.months[idx].month_label,
                "scenarios": {
                    name: {
                        "projected_net_worth": sc.months[idx].projected_net_worth,
                        "real_net_worth": sc.months[idx].real_net_worth,
                    }
                    for name, sc in scenario_results.items()
                },
            }
        )

    return MultiScenarioForecastReport(
        base_currency=base_currency,
        years=years,
        total_months=total_months,
        annual_inflation_rate=annual_inflation_rate,
        baseline_monthly_income=baseline_income,
        baseline_monthly_expenses=baseline_expenses,
        starting_net_worth=starting_nw,
        scenarios=scenario_results,
        yearly_summary=yearly_summary,
        missing_fx_currencies=sorted(missing_fx),
    )
