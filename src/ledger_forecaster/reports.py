"""Trial balance and net-worth reporting over validated double-entry ledgers."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from .models import ACCOUNT_ROOTS, LedgerDocument
from .validator import resolve_transaction_postings


@dataclass
class TrialBalanceReport:
    """Account balances, category totals, and net worth grouped by currency."""

    account_balances: dict[str, dict[str, Decimal]] = field(default_factory=dict)
    root_totals: dict[str, dict[str, Decimal]] = field(default_factory=dict)
    net_worth: dict[str, Decimal] = field(default_factory=dict)
    net_income: dict[str, Decimal] = field(default_factory=dict)
    currencies: list[str] = field(default_factory=list)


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
