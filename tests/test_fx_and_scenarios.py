from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from ledger_forecaster.forecaster import RecurringRule, project_scenarios
from ledger_forecaster.models import PriceDirective
from ledger_forecaster.parser import parse_ledger
from ledger_forecaster.reports import (
    compute_monthly_pnl,
    compute_net_worth_summary,
    convert_amount,
    get_exchange_rate,
)
from ledger_forecaster.server import LedgerAppState, analyze_ledger_text, create_handler
from ledger_forecaster.validator import validate_ledger


def test_parse_and_validate_price_directives():
    src = """
2025-01-01 price EUR 1.05 USD ; opening FX quote
2025-06-01 price EUR 1.09 USD
"""
    doc = parse_ledger(src)
    assert doc.errors == []
    assert len(doc.prices) == 2

    first, second = doc.prices
    assert isinstance(first, PriceDirective)
    assert first.date == date(2025, 1, 1)
    assert first.currency == "EUR"
    assert first.amount == Decimal("1.05")
    assert first.quote_currency == "USD"

    assert second.date == date(2025, 6, 1)
    assert second.amount == Decimal("1.09")

    res = validate_ledger(doc)
    assert res.is_valid


def test_invalid_price_syntax_and_nonpositive_rate():
    bad_syntax = "2025-06-01 price EUR\n"
    doc_bad = parse_ledger(bad_syntax)
    assert len(doc_bad.errors) == 1

    non_pos = "2025-06-01 price EUR -1.09 USD\n"
    doc_neg = parse_ledger(non_pos)
    assert doc_neg.errors == []
    res = validate_ledger(doc_neg)
    assert not res.is_valid
    assert any(i.code == "INVALID_PRICE" for i in res.issues)


def test_fx_rate_lookup_as_of_inverse_and_transitive():
    src = """
2025-01-01 price EUR 1.05 USD
2025-05-01 price GBP 1.20 EUR
2025-06-01 price EUR 1.09 USD
"""
    doc = parse_ledger(src)
    assert get_exchange_rate(doc, "USD", "USD") == Decimal("1")
    assert get_exchange_rate(doc, "EUR", "USD", as_of=date(2025, 3, 15)) == Decimal("1.05")
    assert get_exchange_rate(doc, "EUR", "USD", as_of=date(2025, 6, 1)) == Decimal("1.09")
    assert get_exchange_rate(doc, "EUR", "USD", as_of=date(2024, 12, 31)) is None
    assert (
        get_exchange_rate(doc, "EUR", "USD", as_of=date(2024, 12, 31), allow_fallback=True)
        == Decimal("1.05")
    )

    assert convert_amount(doc, Decimal("109.00"), "USD", "EUR", as_of=date(2025, 6, 1)) == Decimal("100.00")
    assert convert_amount(doc, Decimal("100.00"), "GBP", "USD", as_of=date(2025, 6, 1)) == Decimal("130.80")
    assert get_exchange_rate(doc, "JPY", "USD") is None


def test_monthly_pnl_and_fx_net_worth_summary():
    src = """
2025-01-01 open Assets:Checking USD
2025-01-01 open Assets:EuroCash EUR
2025-01-01 open Liabilities:Card USD
2025-01-01 open Equity:Opening USD,EUR
2025-01-01 open Income:Salary USD
2025-01-01 open Expenses:Rent USD
2025-01-01 open Expenses:Travel EUR

2025-01-01 price EUR 1.10 USD
2025-02-01 price EUR 1.20 USD

2025-01-01 * "Opening" "Start"
  Assets:Checking   5000.00 USD
  Liabilities:Card  -500.00 USD
  Equity:Opening   -4500.00 USD

2025-01-01 * "Opening EUR" "Start EUR"
  Assets:EuroCash   1000.00 EUR
  Equity:Opening   -1000.00 EUR

2025-01-15 * "Employer" "Jan Salary"
  Assets:Checking   4000.00 USD
  Income:Salary

2025-01-20 * "Landlord" "Jan Rent"
  Expenses:Rent     1500.00 USD
  Assets:Checking

2025-02-10 * "Employer" "Feb Salary"
  Assets:Checking   4000.00 USD
  Income:Salary

2025-02-15 * "Landlord" "Feb Rent"
  Expenses:Rent     1500.00 USD
  Assets:Checking

2025-02-18 * "Paris Hotel" "Work trip"
  Expenses:Travel    500.00 EUR
  Assets:EuroCash
"""
    doc = parse_ledger(src)
    assert validate_ledger(doc).is_valid

    pnl = compute_monthly_pnl(doc, base_currency="USD")
    assert pnl.base_currency == "USD"
    assert pnl.missing_fx_currencies == []
    assert len(pnl.months) == 2

    jan, feb = pnl.months
    assert jan.month == "2025-01"
    assert jan.income == Decimal("4000.00")
    assert jan.expenses == Decimal("1500.00")
    assert jan.net_savings == Decimal("2500.00")
    assert jan.savings_rate_pct == Decimal("62.50")

    assert feb.month == "2025-02"
    assert feb.income == Decimal("4000.00")
    assert feb.expenses == Decimal("2100.00")
    assert feb.net_savings == Decimal("1900.00")
    assert feb.savings_rate_pct == Decimal("47.50")

    assert pnl.total_income == Decimal("8000.00")
    assert pnl.total_expenses == Decimal("3600.00")
    assert pnl.total_net_savings == Decimal("4400.00")
    assert pnl.average_savings_rate_pct == Decimal("55.00")

    nw = compute_net_worth_summary(doc, base_currency="USD")
    assert nw.base_currency == "USD"
    assert nw.missing_fx_currencies == []
    assert nw.total_assets == Decimal("10600.00")
    assert nw.total_liabilities == Decimal("-500.00")
    assert nw.net_worth == Decimal("10100.00")
    assert nw.account_balances_base["Assets:EuroCash"] == Decimal("600.00")
    assert nw.fx_rates["EUR"] == Decimal("1.20")


def test_household_fixture_fx_and_monthly_pnl():
    fixture_path = Path(__file__).resolve().parents[1] / "fixtures" / "household_2025.beancount"
    doc = parse_ledger(fixture_path.read_text(encoding="utf-8"))
    assert doc.errors == []
    assert len(doc.prices) == 3

    pnl = compute_monthly_pnl(doc, base_currency="USD")
    assert pnl.missing_fx_currencies == []
    assert [m.month for m in pnl.months] == [
        "2025-01",
        "2025-02",
        "2025-03",
        "2025-04",
        "2025-05",
        "2025-06",
    ]
    april = pnl.months[3]
    assert april.income == Decimal("6800.00")
    assert april.expenses == Decimal("2301.18")
    assert april.net_savings == Decimal("4498.82")
    assert april.savings_rate_pct == Decimal("66.16")

    nw = compute_net_worth_summary(doc, base_currency="USD")
    assert nw.missing_fx_currencies == []
    assert nw.account_balances_base["Assets:Cash:Travel"] == Decimal("601.14")


def test_three_scenario_compounding_with_rules_and_inflation():
    src = """
2025-01-01 open Assets:Checking USD
2025-01-01 open Equity:Opening USD
2025-01-01 open Income:Salary USD
2025-01-01 open Expenses:Living USD

2025-01-01 * "Opening" "Seed"
  Assets:Checking  10000.00 USD
  Equity:Opening  -10000.00 USD

2025-01-15 * "Employer" "Salary"
  Assets:Checking   5000.00 USD
  Income:Salary

2025-01-20 * "Living" "Bills"
  Expenses:Living   3000.00 USD
  Assets:Checking
"""
    doc = parse_ledger(src)
    rules = [
        RecurringRule(
            name="Consulting",
            amount=Decimal("1000.00"),
            kind="income",
            start_month=1,
            end_month=12,
            inflation_adjusted=False,
        ),
        RecurringRule(
            name="Childcare",
            amount=Decimal("500.00"),
            kind="expense",
            start_month=13,
            end_month=36,
            inflation_adjusted=False,
        ),
    ]

    report = project_scenarios(
        doc,
        base_currency="USD",
        years=5,
        annual_inflation_rate=Decimal("0.04"),
        recurring_rules=rules,
    )
    assert report.years == 5
    assert report.total_months == 60
    assert list(report.scenarios.keys()) == ["Conservative", "Base", "Growth"]
    assert len(report.yearly_summary) == 5

    base = report.scenarios["Base"]
    assert len(base.months) == 60

    m1 = base.months[0]
    assert m1.month_label == "2025-02"
    assert m1.projected_income == Decimal("6000.00")
    assert m1.projected_expenses == Decimal("3000.00")
    assert m1.rule_income == Decimal("1000.00")
    assert m1.rule_expenses == Decimal("0.00")
    assert m1.net_cash_flow == Decimal("3000.00")

    m13 = base.months[12]
    assert m13.year_index == 1
    assert m13.projected_income == Decimal("5125.00")
    assert m13.projected_expenses == Decimal("3620.00")
    assert m13.rule_income == Decimal("0.00")
    assert m13.rule_expenses == Decimal("500.00")

    m37 = base.months[36]
    assert m37.rule_expenses == Decimal("0.00")

    cons = report.scenarios["Conservative"]
    growth = report.scenarios["Growth"]
    assert cons.ending_net_worth < base.ending_net_worth < growth.ending_net_worth

    for sc in report.scenarios.values():
        assert (
            sc.starting_net_worth + sc.total_contributions + sc.total_investment_returns
            == sc.ending_net_worth
        )
        assert sc.ending_real_net_worth < sc.ending_net_worth

    no_infl = project_scenarios(
        doc,
        base_currency="USD",
        years=5,
        annual_inflation_rate=Decimal("0.00"),
        recurring_rules=rules,
    )
    assert base.ending_net_worth < no_infl.scenarios["Base"].ending_net_worth

    ten_yr = project_scenarios(doc, base_currency="USD", years=10)
    assert ten_yr.total_months == 120
    one_yr = project_scenarios(doc, base_currency="USD", years=1)
    assert one_yr.total_months == 12

    with pytest.raises(ValueError):
        project_scenarios(doc, years=0)
    with pytest.raises(ValueError):
        project_scenarios(doc, years=11)


def test_server_exposes_pnl_fx_and_scenarios():
    fixture_path = Path(__file__).resolve().parents[1] / "fixtures" / "household_2025.beancount"
    ledger_text = fixture_path.read_text(encoding="utf-8")

    direct = analyze_ledger_text(
        ledger_text,
        projection_currency="USD",
        years=3,
        annual_inflation_rate="0.03",
        recurring_rules=[
            {"name": "Bonus", "amount": "500.00", "kind": "income", "start_month": 1, "end_month": 12}
        ],
    )
    assert len(direct["prices"]) == 3
    assert direct["fx_net_worth"]["base_currency"] == "USD"
    assert len(direct["monthly_pnl"]["months"]) == 6
    assert direct["scenario_forecast"]["total_months"] == 36
    assert set(direct["scenario_forecast"]["scenarios"].keys()) == {"Conservative", "Base", "Growth"}

    state = LedgerAppState(ledger_text)
    from http.server import ThreadingHTTPServer

    server = ThreadingHTTPServer(("127.0.0.1", 0), create_handler(state))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with urlopen(f"http://127.0.0.1:{port}/api/pnl?currency=USD") as resp:
            assert resp.status == 200
            pnl_payload = json.loads(resp.read().decode("utf-8"))
        assert pnl_payload["base_currency"] == "USD"
        assert len(pnl_payload["monthly_pnl"]["months"]) == 6
        assert pnl_payload["fx_net_worth"]["account_balances_base"]["Assets:Cash:Travel"] == "601.14"

        req_body = json.dumps(
            {
                "currency": "USD",
                "years": 10,
                "inflation": "0.025",
                "recurring_rules": [
                    {"name": "SideIncome", "amount": "400.00", "kind": "income", "start_month": 1}
                ],
            }
        ).encode("utf-8")
        req = Request(
            f"http://127.0.0.1:{port}/api/forecast",
            data=req_body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req) as resp:
            assert resp.status == 200
            forecast_payload = json.loads(resp.read().decode("utf-8"))
        assert forecast_payload["years"] == 10
        assert forecast_payload["total_months"] == 120
        assert set(forecast_payload["scenarios"].keys()) == {"Conservative", "Base", "Growth"}

        bad_req = Request(
            f"http://127.0.0.1:{port}/api/forecast",
            data=json.dumps({"years": 15}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as exc_info:
            urlopen(bad_req)
        assert exc_info.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
