from datetime import date
from decimal import Decimal

from ledger_forecaster.models import AccountClose, AccountOpen, BalanceAssertion, Transaction
from ledger_forecaster.parser import parse_ledger


def test_parse_open_close_balance_and_transaction():
    src = """
; Comment line
2025-01-01 open Assets:Bank:Checking USD,EUR
2025-01-01 open Income:Salary USD
2025-01-15 * "Employer" "January payroll" ; inline comment
  Assets:Bank:Checking  2,500.50 USD
  Income:Salary
2025-02-01 balance Assets:Bank:Checking 2500.50 USD
2025-12-31 close Assets:Bank:Checking
"""
    doc = parse_ledger(src)
    assert doc.errors == []
    assert len(doc.directives) == 5

    open_dir, income_open, txn, bal, close_dir = doc.directives
    assert isinstance(open_dir, AccountOpen)
    assert open_dir.currencies == ("USD", "EUR")
    assert isinstance(income_open, AccountOpen)

    assert isinstance(txn, Transaction)
    assert txn.date == date(2025, 1, 15)
    assert txn.payee == "Employer"
    assert txn.narration == "January payroll"
    assert txn.postings[0].amount == Decimal("2500.50")
    assert txn.postings[1].amount is None

    assert isinstance(bal, BalanceAssertion)
    assert bal.amount == Decimal("2500.50")
    assert bal.currency == "USD"

    assert isinstance(close_dir, AccountClose)
    assert close_dir.date == date(2025, 12, 31)


def test_parse_preserves_semicolon_inside_quotes():
    src = """
2025-03-01 * "Cafe; Bistro" "Dinner; team"
  Expenses:Food:Dining  42.00 USD
  Assets:Bank:Checking -42.00 USD
"""
    doc = parse_ledger(src)
    assert doc.errors == []
    txn = doc.transactions[0]
    assert txn.payee == "Cafe; Bistro"
    assert txn.narration == "Dinner; team"


def test_parse_reports_invalid_syntax():
    src = """
  Assets:Bank:Checking 10.00 USD
2025-02-30 open Assets:Bank:Checking USD
2025-01-01 unknown directive
"""
    doc = parse_ledger(src)
    assert len(doc.errors) == 3
    assert [e.line_number for e in doc.errors] == [2, 3, 4]
