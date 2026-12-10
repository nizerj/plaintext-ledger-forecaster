from decimal import Decimal
from pathlib import Path

from ledger_forecaster.parser import parse_ledger
from ledger_forecaster.reports import compute_trial_balance
from ledger_forecaster.validator import validate_ledger


def test_fixture_ledger_is_valid_and_balanced():
    fixture_path = Path(__file__).resolve().parents[1] / "fixtures" / "household_2025.beancount"
    doc = parse_ledger(fixture_path.read_text(encoding="utf-8"))
    assert doc.errors == []

    res = validate_ledger(doc)
    assert res.is_valid, f"Unexpected issues: {res.issues}"
    assert res.checked_assertions == 3
    assert res.checked_transactions > 20

    tb = compute_trial_balance(doc)
    assert tb.currencies == ["EUR", "USD"]
    assert tb.net_worth["EUR"] == Decimal("551.50")
    assert tb.account_balances["Assets:Cash:Travel"]["EUR"] == Decimal("551.50")
    # Every currency in double-entry trial balance must sum to zero across all accounts
    for ccy in tb.currencies:
        total = sum(
            ccy_map.get(ccy, Decimal("0"))
            for ccy_map in tb.account_balances.values()
        )
        assert total == Decimal("0")


def test_unbalanced_transaction_fails_validation():
    src = """
2025-01-01 open Assets:Bank:Checking USD
2025-01-01 open Expenses:Food USD
2025-01-02 * "Grocer" "Unbalanced entry"
  Expenses:Food         50.00 USD
  Assets:Bank:Checking -45.00 USD
"""
    doc = parse_ledger(src)
    res = validate_ledger(doc)
    assert not res.is_valid
    assert any(i.code == "UNBALANCED_TRANSACTION" for i in res.issues)


def test_balance_assertion_failure_is_detected():
    src = """
2025-01-01 open Assets:Bank:Checking USD
2025-01-01 open Equity:Opening-Balances USD
2025-01-01 * "Opening"
  Assets:Bank:Checking      100.00 USD
  Equity:Opening-Balances  -100.00 USD
2025-01-02 balance Assets:Bank:Checking 150.00 USD
"""
    doc = parse_ledger(src)
    res = validate_ledger(doc)
    assert not res.is_valid
    assert any(i.code == "BALANCE_ASSERTION_FAILED" for i in res.issues)


def test_elided_posting_and_multi_currency_transaction():
    src = """
2025-01-01 open Assets:Bank:Checking USD
2025-01-01 open Assets:Cash:Travel EUR
2025-01-01 open Equity:Opening-Balances USD,EUR
2025-01-01 * "Multi" "Initial"
  Assets:Bank:Checking     1000.00 USD
  Equity:Opening-Balances -1000.00 USD
2025-01-02 * "Travel cash" "Elided EUR offset"
  Assets:Cash:Travel        200.00 EUR
  Equity:Opening-Balances
"""
    doc = parse_ledger(src)
    res = validate_ledger(doc)
    assert res.is_valid
    tb = compute_trial_balance(doc)
    assert tb.net_worth["USD"] == Decimal("1000.00")
    assert tb.net_worth["EUR"] == Decimal("200.00")
