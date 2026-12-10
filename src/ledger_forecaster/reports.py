"""Trial balance, FX conversion, monthly P&L, budget vs actual, and net-worth reporting."""

from __future__ import annotations

import calendar
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from .models import ACCOUNT_ROOTS, LedgerDocument, PriceDirective
from .validator import resolve_transaction_postings


def _quantize_money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _round_default_budget(value: Decimal) -> Decimal:
    if value <= Decimal("0"):
        return Decimal("0.00")
    if value >= Decimal("10"):
        step = Decimal("5")
        return _quantize_money((value / step).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * step)
    return _quantize_money(value)


@dataclass
class TrialBalanceReport:
    """Account balances, category totals, and net worth grouped by currency."""

    account_balances: dict[str, dict[str, Decimal]] = field(default_factory=dict)
    root_totals: dict[str, dict[str, Decimal]] = field(default_factory=dict)
    net_worth: dict[str, Decimal] = field(default_factory=dict)
    net_income: dict[str, Decimal] = field(default_factory=dict)
    currencies: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class MonthlyPnLEntry:
    """Monthly Profit & Loss summary converted into base currency."""

    month: str
    income: Decimal
    expenses: Decimal
    net_savings: Decimal
    savings_rate_pct: Decimal
    income_by_currency: dict[str, Decimal] = field(default_factory=dict)
    expenses_by_currency: dict[str, Decimal] = field(default_factory=dict)
    unconverted_currencies: tuple[str, ...] = ()


@dataclass
class MonthlyPnLReport:
    """Multi-month Profit & Loss summary converted into a single base currency."""

    base_currency: str
    months: list[MonthlyPnLEntry] = field(default_factory=list)
    total_income: Decimal = Decimal("0.00")
    total_expenses: Decimal = Decimal("0.00")
    total_net_savings: Decimal = Decimal("0.00")
    average_savings_rate_pct: Decimal = Decimal("0.00")
    missing_fx_currencies: list[str] = field(default_factory=list)


@dataclass
class NetWorthSummary:
    """Base-currency FX-converted net worth summary across Assets and Liabilities."""

    base_currency: str
    as_of: date | None
    total_assets: Decimal
    total_liabilities: Decimal
    net_worth: Decimal
    net_worth_by_currency: dict[str, Decimal] = field(default_factory=dict)
    account_balances_base: dict[str, Decimal] = field(default_factory=dict)
    fx_rates: dict[str, Decimal] = field(default_factory=dict)
    missing_fx_currencies: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class BudgetCategoryEntry:
    """Single expense category budget vs actual comparison for one month."""

    account: str
    budget: Decimal
    actual: Decimal
    variance: Decimal
    variance_pct: Decimal
    status: str  # "over" | "under" | "on_track"


@dataclass(frozen=True)
class MonthlyBudgetRow:
    """Monthly budget vs actual rollup across expense categories."""

    month: str
    total_budget: Decimal
    total_actual: Decimal
    total_variance: Decimal
    variance_pct: Decimal
    status: str  # "over" | "under" | "on_track"
    categories: tuple[BudgetCategoryEntry, ...] = ()


@dataclass
class BudgetVsActualReport:
    """Monthly budget vs actual report converted into base currency."""

    base_currency: str
    budgets: dict[str, Decimal] = field(default_factory=dict)
    months: list[MonthlyBudgetRow] = field(default_factory=list)
    total_budget: Decimal = Decimal("0.00")
    total_actual: Decimal = Decimal("0.00")
    total_variance: Decimal = Decimal("0.00")
    over_budget_months: int = 0
    under_budget_months: int = 0
    missing_fx_currencies: list[str] = field(default_factory=list)


def _select_latest_edges(
    prices: list[PriceDirective],
) -> dict[tuple[str, str], tuple[tuple[date, int], Decimal]]:
    """Build directed FX edges selecting the latest quote per currency pair."""
    edges: dict[tuple[str, str], tuple[tuple[date, int], Decimal]] = {}
    for price in prices:
        if price.amount <= 0 or price.currency == price.quote_currency:
            continue
        stamp = (price.date, price.line_number)
        fwd_key = (price.currency, price.quote_currency)
        if fwd_key not in edges or stamp > edges[fwd_key][0]:
            edges[fwd_key] = (stamp, price.amount)

        rev_key = (price.quote_currency, price.currency)
        if rev_key not in edges or stamp > edges[rev_key][0]:
            edges[rev_key] = (stamp, Decimal("1") / price.amount)
    return edges


def _find_rate_in_prices(
    prices: list[PriceDirective],
    source_currency: str,
    target_currency: str,
) -> Decimal | None:
    if not prices:
        return None
    edges = _select_latest_edges(prices)
    direct = edges.get((source_currency, target_currency))
    if direct is not None:
        return direct[1]

    adj: dict[str, list[tuple[str, Decimal]]] = defaultdict(list)
    for (src, dst), (_, rate) in edges.items():
        adj[src].append((dst, rate))

    queue: deque[tuple[str, Decimal]] = deque([(source_currency, Decimal("1"))])
    visited: set[str] = {source_currency}
    while queue:
        curr, acc_rate = queue.popleft()
        for nxt, edge_rate in sorted(adj.get(curr, ()), key=lambda item: item[0]):
            if nxt in visited:
                continue
            next_rate = acc_rate * edge_rate
            if nxt == target_currency:
                return next_rate
            visited.add(nxt)
            queue.append((nxt, next_rate))
    return None


def get_exchange_rate(
    doc: LedgerDocument,
    source_currency: str,
    target_currency: str,
    as_of: date | None = None,
    *,
    allow_fallback: bool = False,
) -> Decimal | None:
    """Look up the FX rate converting 1 unit of source_currency into target_currency."""
    if source_currency == target_currency:
        return Decimal("1")

    valid_prices = [p for p in doc.prices if p.amount > 0]
    if not valid_prices:
        return None

    candidate_prices = (
        [p for p in valid_prices if p.date <= as_of]
        if as_of is not None
        else valid_prices
    )

    rate = _find_rate_in_prices(candidate_prices, source_currency, target_currency)
    if rate is not None:
        return rate

    if as_of is not None and allow_fallback:
        future_prices = sorted(
            (p for p in valid_prices if p.date > as_of),
            key=lambda p: (p.date, p.line_number),
        )
        for p in future_prices:
            subset = [fp for fp in future_prices if fp.date <= p.date]
            fallback_rate = _find_rate_in_prices(subset, source_currency, target_currency)
            if fallback_rate is not None:
                return fallback_rate

    return None


def convert_amount(
    doc: LedgerDocument,
    amount: Decimal,
    source_currency: str,
    target_currency: str,
    as_of: date | None = None,
    *,
    allow_fallback: bool = False,
) -> Decimal | None:
    """Convert an amount from source_currency into target_currency rounded to 0.01."""
    rate = get_exchange_rate(
        doc,
        source_currency,
        target_currency,
        as_of=as_of,
        allow_fallback=allow_fallback,
    )
    if rate is None:
        return None
    return _quantize_money(amount * rate)


def compute_trial_balance(doc: LedgerDocument) -> TrialBalanceReport:
    """Compute per-account trial balance, category rollups, and net worth."""
    account_balances: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    currencies_seen: set[str] = set()

    for txn in sorted(doc.transactions, key=lambda t: (t.date, t.line_number)):
        resolved, issues = resolve_transaction_postings(txn)
        if any(i.severity == "error" for i in issues):
            continue
        for posting in resolved:
            if posting.amount is None or posting.currency is None:
                continue
            account_balances[posting.account][posting.currency] += posting.amount
            currencies_seen.add(posting.currency)

    root_totals: dict[str, dict[str, Decimal]] = {
        root: defaultdict(Decimal) for root in ACCOUNT_ROOTS
    }
    for account, ccy_map in account_balances.items():
        root = account.split(":", 1)[0]
        if root in root_totals:
            for ccy, amt in ccy_map.items():
                root_totals[root][ccy] += amt

    sorted_currencies = sorted(currencies_seen)
    net_worth: dict[str, Decimal] = {}
    net_income: dict[str, Decimal] = {}

    for ccy in sorted_currencies:
        assets = root_totals["Assets"][ccy]
        liabilities = root_totals["Liabilities"][ccy]
        income = root_totals["Income"][ccy]
        expenses = root_totals["Expenses"][ccy]
        net_worth[ccy] = assets + liabilities
        net_income[ccy] = -(income + expenses)

    return TrialBalanceReport(
        account_balances={acct: dict(sorted(ccy_map.items())) for acct, ccy_map in sorted(account_balances.items())},
        root_totals={root: dict(sorted(ccy_map.items())) for root, ccy_map in root_totals.items()},
        net_worth=net_worth,
        net_income=net_income,
        currencies=sorted_currencies,
    )


def compute_monthly_pnl(
    doc: LedgerDocument,
    base_currency: str = "USD",
) -> MonthlyPnLReport:
    """Compute monthly income, expenses, net savings, and savings rate % in base_currency."""
    monthly_income_ccy: dict[tuple[int, int], dict[str, Decimal]] = defaultdict(
        lambda: defaultdict(Decimal)
    )
    monthly_expenses_ccy: dict[tuple[int, int], dict[str, Decimal]] = defaultdict(
        lambda: defaultdict(Decimal)
    )
    pnl_months: set[tuple[int, int]] = set()

    for txn in sorted(doc.transactions, key=lambda t: (t.date, t.line_number)):
        resolved, issues = resolve_transaction_postings(txn)
        if any(i.severity == "error" for i in issues):
            continue
        ym = (txn.date.year, txn.date.month)
        for posting in resolved:
            if posting.amount is None or posting.currency is None:
                continue
            root = posting.account.split(":", 1)[0]
            if root == "Income":
                pnl_months.add(ym)
                monthly_income_ccy[ym][posting.currency] += -posting.amount
            elif root == "Expenses":
                pnl_months.add(ym)
                monthly_expenses_ccy[ym][posting.currency] += posting.amount

    entries: list[MonthlyPnLEntry] = []
    all_missing: set[str] = set()
    total_inc_sum = Decimal("0.00")
    total_exp_sum = Decimal("0.00")

    for year, month in sorted(pnl_months):
        month_end = date(year, month, calendar.monthrange(year, month)[1])
        inc_map = dict(sorted(monthly_income_ccy[(year, month)].items()))
        exp_map = dict(sorted(monthly_expenses_ccy[(year, month)].items()))

        month_inc_raw = Decimal("0")
        month_exp_raw = Decimal("0")
        unconverted: set[str] = set()

        for ccy, amt in inc_map.items():
            rate = get_exchange_rate(doc, ccy, base_currency, as_of=month_end, allow_fallback=True)
            if rate is None:
                unconverted.add(ccy)
                all_missing.add(ccy)
            else:
                month_inc_raw += amt * rate

        for ccy, amt in exp_map.items():
            rate = get_exchange_rate(doc, ccy, base_currency, as_of=month_end, allow_fallback=True)
            if rate is None:
                unconverted.add(ccy)
                all_missing.add(ccy)
            else:
                month_exp_raw += amt * rate

        inc_q = _quantize_money(month_inc_raw)
        exp_q = _quantize_money(month_exp_raw)
        net_savings = _quantize_money(inc_q - exp_q)
        if inc_q > Decimal("0"):
            savings_rate_pct = _quantize_money((net_savings / inc_q) * Decimal("100"))
        else:
            savings_rate_pct = Decimal("0.00")

        total_inc_sum += inc_q
        total_exp_sum += exp_q

        entries.append(
            MonthlyPnLEntry(
                month=f"{year:04d}-{month:02d}",
                income=inc_q,
                expenses=exp_q,
                net_savings=net_savings,
                savings_rate_pct=savings_rate_pct,
                income_by_currency=inc_map,
                expenses_by_currency=exp_map,
                unconverted_currencies=tuple(sorted(unconverted)),
            )
        )

    total_inc = _quantize_money(total_inc_sum)
    total_exp = _quantize_money(total_exp_sum)
    total_net = _quantize_money(total_inc - total_exp)
    avg_rate = (
        _quantize_money((total_net / total_inc) * Decimal("100"))
        if total_inc > Decimal("0")
        else Decimal("0.00")
    )

    return MonthlyPnLReport(
        base_currency=base_currency,
        months=entries,
        total_income=total_inc,
        total_expenses=total_exp,
        total_net_savings=total_net,
        average_savings_rate_pct=avg_rate,
        missing_fx_currencies=sorted(all_missing),
    )


def compute_net_worth_summary(
    doc: LedgerDocument,
    base_currency: str = "USD",
    as_of: date | None = None,
) -> NetWorthSummary:
    """Compute a base-currency FX-converted net worth summary across Assets and Liabilities."""
    account_balances: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    currencies_seen: set[str] = set()

    for txn in sorted(doc.transactions, key=lambda t: (t.date, t.line_number)):
        if as_of is not None and txn.date > as_of:
            continue
        resolved, issues = resolve_transaction_postings(txn)
        if any(i.severity == "error" for i in issues):
            continue
        for posting in resolved:
            if posting.amount is None or posting.currency is None:
                continue
            account_balances[posting.account][posting.currency] += posting.amount
            currencies_seen.add(posting.currency)

    fx_rates: dict[str, Decimal] = {}
    missing: set[str] = set()
    allow_fallback = as_of is None
    for ccy in sorted(currencies_seen):
        rate = get_exchange_rate(doc, ccy, base_currency, as_of=as_of, allow_fallback=allow_fallback)
        if rate is None:
            missing.add(ccy)
        else:
            fx_rates[ccy] = rate

    raw_assets = Decimal("0")
    raw_liabilities = Decimal("0")
    net_worth_by_currency: dict[str, Decimal] = defaultdict(Decimal)
    account_balances_base: dict[str, Decimal] = {}

    for acct in sorted(account_balances):
        root = acct.split(":", 1)[0]
        if root not in ("Assets", "Liabilities"):
            continue
        acct_raw_base = Decimal("0")
        has_convertible = False
        for ccy, amt in account_balances[acct].items():
            net_worth_by_currency[ccy] += amt
            rate = fx_rates.get(ccy)
            if rate is not None:
                converted = amt * rate
                acct_raw_base += converted
                has_convertible = True
                if root == "Assets":
                    raw_assets += converted
                else:
                    raw_liabilities += converted
        if has_convertible:
            account_balances_base[acct] = _quantize_money(acct_raw_base)

    total_assets = _quantize_money(raw_assets)
    total_liabilities = _quantize_money(raw_liabilities)
    net_worth = _quantize_money(total_assets + total_liabilities)

    return NetWorthSummary(
        base_currency=base_currency,
        as_of=as_of,
        total_assets=total_assets,
        total_liabilities=total_liabilities,
        net_worth=net_worth,
        net_worth_by_currency={c: _quantize_money(v) for c, v in sorted(net_worth_by_currency.items())},
        account_balances_base=account_balances_base,
        fx_rates=fx_rates,
        missing_fx_currencies=sorted(missing),
    )


def _variance_status(variance: Decimal) -> str:
    if variance > Decimal("0.00"):
        return "over"
    if variance < Decimal("0.00"):
        return "under"
    return "on_track"


def compute_budget_vs_actual(
    doc: LedgerDocument,
    base_currency: str = "USD",
    budgets: dict[str, Decimal] | None = None,
) -> BudgetVsActualReport:
    """Compute monthly expense budget vs actual table converted to base_currency."""
    monthly_cat_ccy: dict[tuple[int, int], dict[str, dict[str, Decimal]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(Decimal))
    )
    all_months: set[tuple[int, int]] = set()
    expense_accounts: set[str] = set()

    for txn in sorted(doc.transactions, key=lambda t: (t.date, t.line_number)):
        resolved, issues = resolve_transaction_postings(txn)
        if any(i.severity == "error" for i in issues):
            continue
        ym = (txn.date.year, txn.date.month)
        for posting in resolved:
            if posting.amount is None or posting.currency is None:
                continue
            root = posting.account.split(":", 1)[0]
            if root == "Expenses":
                all_months.add(ym)
                expense_accounts.add(posting.account)
                monthly_cat_ccy[ym][posting.account][posting.currency] += posting.amount

    if budgets:
        for acct in budgets:
            expense_accounts.add(acct)

    sorted_months = sorted(all_months)
    sorted_accounts = sorted(expense_accounts)
    missing_fx: set[str] = set()

    # Convert each month's per-account expenses to base_currency
    monthly_actuals: dict[tuple[int, int], dict[str, Decimal]] = {}
    account_totals: dict[str, Decimal] = defaultdict(Decimal)

    for year, month in sorted_months:
        month_end = date(year, month, calendar.monthrange(year, month)[1])
        cat_base: dict[str, Decimal] = {}
        for acct in sorted_accounts:
            raw_sum = Decimal("0")
            for ccy, amt in monthly_cat_ccy[(year, month)].get(acct, {}).items():
                rate = get_exchange_rate(doc, ccy, base_currency, as_of=month_end, allow_fallback=True)
                if rate is None:
                    missing_fx.add(ccy)
                else:
                    raw_sum += amt * rate
            q_val = _quantize_money(raw_sum)
            cat_base[acct] = q_val
            account_totals[acct] += q_val
        monthly_actuals[(year, month)] = cat_base

    # Derive sensible rounded default monthly budgets from history, then apply overrides
    num_months = Decimal(len(sorted_months)) if sorted_months else Decimal("1")
    effective_budgets: dict[str, Decimal] = {}
    for acct in sorted_accounts:
        if budgets is not None and acct in budgets:
            val = budgets[acct]
            if val < Decimal("0"):
                raise ValueError(f"Budget for '{acct}' must be non-negative")
            effective_budgets[acct] = _quantize_money(val)
        else:
            avg = account_totals[acct] / num_months
            effective_budgets[acct] = _round_default_budget(avg)

    rows: list[MonthlyBudgetRow] = []
    grand_budget = Decimal("0.00")
    grand_actual = Decimal("0.00")
    over_count = 0
    under_count = 0

    for year, month in sorted_months:
        cat_entries: list[BudgetCategoryEntry] = []
        month_budget = Decimal("0.00")
        month_actual = Decimal("0.00")

        for acct in sorted_accounts:
            b_amt = effective_budgets[acct]
            a_amt = monthly_actuals[(year, month)][acct]
            var = _quantize_money(a_amt - b_amt)
            var_pct = (
                _quantize_money((var / b_amt) * Decimal("100"))
                if b_amt > Decimal("0")
                else (Decimal("100.00") if a_amt > Decimal("0") else Decimal("0.00"))
            )
            cat_entries.append(
                BudgetCategoryEntry(
                    account=acct,
                    budget=b_amt,
                    actual=a_amt,
                    variance=var,
                    variance_pct=var_pct,
                    status=_variance_status(var),
                )
            )
            month_budget += b_amt
            month_actual += a_amt

        m_budget_q = _quantize_money(month_budget)
        m_actual_q = _quantize_money(month_actual)
        m_var = _quantize_money(m_actual_q - m_budget_q)
        m_var_pct = (
            _quantize_money((m_var / m_budget_q) * Decimal("100"))
            if m_budget_q > Decimal("0")
            else Decimal("0.00")
        )
        m_status = _variance_status(m_var)
        if m_status == "over":
            over_count += 1
        elif m_status == "under":
            under_count += 1

        grand_budget += m_budget_q
        grand_actual += m_actual_q
        rows.append(
            MonthlyBudgetRow(
                month=f"{year:04d}-{month:02d}",
                total_budget=m_budget_q,
                total_actual=m_actual_q,
                total_variance=m_var,
                variance_pct=m_var_pct,
                status=m_status,
                categories=tuple(cat_entries),
            )
        )

    return BudgetVsActualReport(
        base_currency=base_currency,
        budgets=effective_budgets,
        months=rows,
        total_budget=_quantize_money(grand_budget),
        total_actual=_quantize_money(grand_actual),
        total_variance=_quantize_money(grand_actual - grand_budget),
        over_budget_months=over_count,
        under_budget_months=under_count,
        missing_fx_currencies=sorted(missing_fx),
    )
