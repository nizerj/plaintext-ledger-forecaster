import csv
from datetime import date
from decimal import Decimal
import io
import json
from pathlib import Path
import threading
from urllib.request import Request, urlopen

from ledger_forecaster.exports import (
    export_balance_sheet_csv,
    export_balance_sheet_json,
    export_forecast_csv,
    export_forecast_json,
    export_pnl_csv,
    export_pnl_json,
)
from ledger_forecaster.forecaster import RecurringRule, project_scenarios
from ledger_forecaster.parser import parse_ledger
from ledger_forecaster.reports import (
    compute_budget_vs_actual,
    compute_monthly_pnl,
    compute_net_worth_summary,
    compute_trial_balance,
    convert_amount,
    get_exchange_rate,
)
from ledger_forecaster.server import create_server
from ledger_forecaster.validator import validate_ledger

FIXTURE_18M = Path(__file__).resolve().parents[1] / "fixtures" / "household_18m.beancount"


def test_18_month_fixture_balances_and_structure():
    doc = parse_ledger(FIXTURE_18M.read_text(encoding="utf-8"))
    assert doc.errors == []

    validation = validate_ledger(doc)
    assert validation.is_valid, f"Unexpected issues: {validation.issues}"
    assert validation.checked_assertions == 2
    assert validation.checked_transactions >= 180

    tb = compute_trial_balance(doc)
    assert tb.currencies == ["EUR", "USD"]
    for required_acct in (
        "Assets:Bank:Checking",
        "Assets:Brokerage:IndexFund",
        "Assets:Cash:EuroAccount",
        "Liabilities:Card:MainCard",
        "Income:Salary",
        "Expenses:Housing:Rent",
        "Expenses:Food:Groceries",
    ):
        assert required_acct in tb.account_balances

    for ccy in tb.currencies:
        total = sum(
            ccy_map.get(ccy, Decimal("0"))
            for ccy_map in tb.account_balances.values()
        )
        assert total == Decimal("0")

    pnl = compute_monthly_pnl(doc, base_currency="USD")
    assert len(pnl.months) == 18
    assert pnl.months[0].month == "2025-01"
    assert pnl.months[-1].month == "2026-06"
    assert pnl.missing_fx_currencies == []


def test_eur_to_usd_conversion_uses_latest_price():
    doc = parse_ledger(FIXTURE_18M.read_text(encoding="utf-8"))
    assert len(doc.prices) == 5

    latest_rate = get_exchange_rate(doc, "EUR", "USD")
    assert latest_rate == Decimal("1.14")
    assert get_exchange_rate(doc, "EUR", "USD", as_of=date(2025, 10, 1)) == Decimal("1.10")
    assert get_exchange_rate(doc, "EUR", "USD", as_of=date(2026, 3, 15)) == Decimal("1.12")
    assert convert_amount(doc, Decimal("100.00"), "EUR", "USD") == Decimal("114.00")

    tb = compute_trial_balance(doc)
    nw = compute_net_worth_summary(doc, base_currency="USD")
    euro_bal = tb.account_balances["Assets:Cash:EuroAccount"]["EUR"]
    expected_usd = (euro_bal * Decimal("1.14")).quantize(Decimal("0.01"))
    assert nw.fx_rates["EUR"] == Decimal("1.14")
    assert nw.account_balances_base["Assets:Cash:EuroAccount"] == expected_usd


def test_recurring_rules_change_forecast_via_engine_and_api():
    doc = parse_ledger(FIXTURE_18M.read_text(encoding="utf-8"))
    baseline = project_scenarios(doc, base_currency="USD", years=3)

    rules = [
        RecurringRule(
            name="Quarterly Bonus",
            account="Income:Bonus",
            amount=Decimal("2400.00"),
            kind="income",
            frequency="quarterly",
            start_month=1,
            end_month=24,
            inflation_adjusted=False,
        ),
        RecurringRule(
            name="Car Lease",
            account="Expenses:Transit",
            amount=Decimal("450.00"),
            kind="expense",
            frequency="monthly",
            start_month=1,
            end_month=36,
            inflation_adjusted=False,
        ),
    ]
    adjusted = project_scenarios(doc, base_currency="USD", years=3, recurring_rules=rules)

    base_no_rules = baseline.scenarios["Base"]
    base_with_rules = adjusted.scenarios["Base"]
    assert base_with_rules.ending_net_worth != base_no_rules.ending_net_worth
    assert base_with_rules.ending_net_worth > base_no_rules.ending_net_worth

    # Month 1 has quarterly bonus (2400) and monthly car lease (450); month 2 has no bonus
    assert base_with_rules.months[0].rule_income == Decimal("2400.00")
    assert base_with_rules.months[0].rule_expenses == Decimal("450.00")
    assert base_with_rules.months[1].rule_income == Decimal("0.00")
    assert base_with_rules.months[1].rule_expenses == Decimal("450.00")
    assert base_with_rules.months[3].rule_income == Decimal("2400.00")

    server = create_server(host="127.0.0.1", port=0, ledger_path=FIXTURE_18M)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        req_base = Request(
            f"http://127.0.0.1:{port}/api/forecast",
            data=json.dumps({"currency": "USD", "years": 3, "recurring_rules": []}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req_base) as resp:
            assert resp.status == 200
            payload_base = json.loads(resp.read().decode("utf-8"))

        req_rules = Request(
            f"http://127.0.0.1:{port}/api/forecast",
            data=json.dumps(
                {
                    "currency": "USD",
                    "years": 3,
                    "recurring_rules": [
                        {
                            "account": "Expenses:Housing:Rent",
                            "amount": "600.00",
                            "frequency": "monthly",
                            "start_month": 1,
                            "end_month": 36,
                            "inflation_adjusted": False,
                        }
                    ],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req_rules) as resp:
            assert resp.status == 200
            payload_rules = json.loads(resp.read().decode("utf-8"))

        end_base = Decimal(payload_base["scenarios"]["Base"]["ending_net_worth"])
        end_rules = Decimal(payload_rules["scenarios"]["Base"]["ending_net_worth"])
        assert end_rules < end_base
    finally:
        server.shutdown()
        server.server_close()


def test_csv_and_json_exports_for_pnl_balance_sheet_and_forecast():
    doc = parse_ledger(FIXTURE_18M.read_text(encoding="utf-8"))
    tb = compute_trial_balance(doc)
    nw = compute_net_worth_summary(doc, base_currency="USD")
    pnl = compute_monthly_pnl(doc, base_currency="USD")
    fc = project_scenarios(doc, base_currency="USD", years=2)

    pnl_csv_rows = list(csv.DictReader(io.StringIO(export_pnl_csv(pnl))))
    assert len(pnl_csv_rows) == 19  # 18 months + TOTAL
    assert pnl_csv_rows[0]["month"] == "2025-01"
    assert pnl_csv_rows[-1]["month"] == "TOTAL"
    assert Decimal(pnl_csv_rows[-1]["income"]) == pnl.total_income
    assert Decimal(pnl_csv_rows[-1]["expenses"]) == pnl.total_expenses

    pnl_json = json.loads(export_pnl_json(pnl))
    assert pnl_json["report"] == "pnl"
    assert len(pnl_json["months"]) == 18

    bs_csv_rows = list(csv.DictReader(io.StringIO(export_balance_sheet_csv(tb, nw))))
    assert any(r["account"] == "Assets:Brokerage:IndexFund" for r in bs_csv_rows)
    net_worth_row = next(r for r in bs_csv_rows if r["account"] == "Net Worth")
    assert Decimal(net_worth_row["base_balance"]) == nw.net_worth

    bs_json = json.loads(export_balance_sheet_json(tb, nw))
    assert bs_json["report"] == "balance_sheet"
    assert Decimal(bs_json["net_worth"]) == nw.net_worth

    fc_csv_rows = list(csv.DictReader(io.StringIO(export_forecast_csv(fc))))
    assert len(fc_csv_rows) == 3 * 24
    assert {r["scenario"] for r in fc_csv_rows} == {"Conservative", "Base", "Growth"}

    fc_json = json.loads(export_forecast_json(fc))
    assert fc_json["report"] == "forecast"
    assert fc_json["total_months"] == 24

    server = create_server(host="127.0.0.1", port=0, ledger_path=FIXTURE_18M)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for path in (
            "/api/export/pnl.csv",
            "/api/export/pnl.json",
            "/api/export/balance-sheet.csv",
            "/api/export/balance-sheet.json",
            "/api/export/forecast.csv?years=2",
            "/api/export/forecast.json?years=2",
        ):
            with urlopen(f"http://127.0.0.1:{port}{path}") as resp:
                assert resp.status == 200
                body = resp.read().decode("utf-8")
                assert len(body) > 50
                if ".csv" in path:
                    assert "text/csv" in resp.headers.get("Content-Type", "")
                    rows = list(csv.DictReader(io.StringIO(body)))
                    assert len(rows) > 0
                else:
                    assert "application/json" in resp.headers.get("Content-Type", "")
                    parsed = json.loads(body)
                    assert "report" in parsed
    finally:
        server.shutdown()
        server.server_close()


def test_budget_vs_actual_monthly_over_under_highlights():
    doc = parse_ledger(FIXTURE_18M.read_text(encoding="utf-8"))
    report = compute_budget_vs_actual(doc, base_currency="USD")
    assert len(report.months) == 18
    assert report.over_budget_months > 0
    assert report.under_budget_months > 0

    custom = compute_budget_vs_actual(
        doc,
        base_currency="USD",
        budgets={"Expenses:Housing:Rent": Decimal("2000.00")},
    )
    jan_2025_rent = next(c for c in custom.months[0].categories if c.account == "Expenses:Housing:Rent")
    jan_2026_rent = next(c for c in custom.months[12].categories if c.account == "Expenses:Housing:Rent")
    assert jan_2025_rent.status == "under"
    assert jan_2025_rent.variance == Decimal("-50.00")
    assert jan_2026_rent.status == "over"
    assert jan_2026_rent.variance == Decimal("50.00")

    server = create_server(host="127.0.0.1", port=0, ledger_path=FIXTURE_18M)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/budget?currency=USD") as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
        assert len(data["months"]) == 18
        assert data["over_budget_months"] > 0
        assert data["under_budget_months"] > 0
    finally:
        server.shutdown()
        server.server_close()
