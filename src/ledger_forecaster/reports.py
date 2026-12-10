"""Trial balance, FX conversion, monthly P&L, and net-worth reporting."""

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

    # In double-entry sign convention:
    # Assets & Expenses are normally positive (debit), Liabilities/Equity/Income are negative (credit).
    # Net Worth = Assets + Liabilities (since Liabilities are negative).
    # Net Income = -(Income + Expenses) = (-Income) - Expenses.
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
