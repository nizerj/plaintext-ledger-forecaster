from decimal import Decimal
import json
from pathlib import Path
import threading
import urllib.request

from ledger_forecaster.forecaster import project_cash_flow_linear
from ledger_forecaster.parser import parse_ledger
from ledger_forecaster.server import create_server


def test_linear_12_month_cash_flow_projection():
    src = """
2025-01-01 open Assets:Bank:Checking USD
2025-01-01 open Equity:Opening USD
2025-01-01 open Income:Salary USD
2025-01-01 open Expenses:Rent USD

2025-01-01 * "Opening"
  Assets:Bank:Checking  10000.00 USD
  Equity:Opening

2025-01-15 * "Salary"
  Assets:Bank:Checking   5000.00 USD
  Income:Salary

2025-01-20 * "Rent"
  Expenses:Rent          2000.00 USD
  Assets:Bank:Checking

2025-02-15 * "Salary"
  Assets:Bank:Checking   5000.00 USD
  Income:Salary

2025-02-20 * "Rent"
  Expenses:Rent          2000.00 USD
  Assets:Bank:Checking
"""
    doc = parse_ledger(src)
    proj = project_cash_flow_linear(doc, currency="USD", months=12)
    assert len(proj) == 12
    assert proj[0].month_label == "2025-03"
    assert proj[0].projected_income == Decimal("5000.00")
    assert proj[0].projected_expenses == Decimal("2000.00")
    assert proj[0].net_cash_flow == Decimal("3000.00")
    # Starting net worth = 10000 + 2*(5000 - 2000) = 16000
    assert proj[0].projected_net_worth == Decimal("19000.00")
    assert proj[-1].month_label == "2026-02"
    assert proj[-1].projected_net_worth == Decimal("52000.00")


def test_http_server_serves_ui_and_api():
    fixture_path = Path(__file__).resolve().parents[1] / "fixtures" / "household_2025.beancount"
    server = create_server(host="127.0.0.1", port=0, ledger_path=fixture_path)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "Plaintext Ledger Forecaster" in html

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ledger?currency=USD&months=12") as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert data["validation"]["is_valid"] is True
            assert len(data["projection"]) == 12
            assert "USD" in data["trial_balance"]["net_worth"]
    finally:
        server.shutdown()
        server.server_close()
