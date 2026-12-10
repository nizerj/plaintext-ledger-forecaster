"""CSV and JSON exporters for P&L, balance sheet, and multi-scenario forecasts."""

from __future__ import annotations

import csv
import io
import json
from typing import Any

from .forecaster import MultiScenarioForecastReport
from .reports import MonthlyPnLReport, NetWorthSummary, TrialBalanceReport

BALANCE_SHEET_ROOTS = ("Assets", "Liabilities", "Equity")


def export_pnl_csv(pnl_report: MonthlyPnLReport) -> str:
    """Serialize a MonthlyPnLReport to CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "month",
            "base_currency",
            "income",
            "expenses",
            "net_savings",
            "savings_rate_pct",
            "unconverted_currencies",
        ]
    )
    for m in pnl_report.months:
        writer.writerow(
            [
                m.month,
                pnl_report.base_currency,
                str(m.income),
                str(m.expenses),
                str(m.net_savings),
                str(m.savings_rate_pct),
                ";".join(m.unconverted_currencies),
            ]
        )
    writer.writerow(
        [
            "TOTAL",
            pnl_report.base_currency,
            str(pnl_report.total_income),
            str(pnl_report.total_expenses),
            str(pnl_report.total_net_savings),
            str(pnl_report.average_savings_rate_pct),
            ";".join(pnl_report.missing_fx_currencies),
        ]
    )
    return buf.getvalue()


def export_pnl_json(pnl_report: MonthlyPnLReport) -> str:
    """Serialize a MonthlyPnLReport to formatted JSON."""
    payload: dict[str, Any] = {
        "report": "pnl",
        "base_currency": pnl_report.base_currency,
        "total_income": str(pnl_report.total_income),
        "total_expenses": str(pnl_report.total_expenses),
        "total_net_savings": str(pnl_report.total_net_savings),
        "average_savings_rate_pct": str(pnl_report.average_savings_rate_pct),
        "missing_fx_currencies": list(pnl_report.missing_fx_currencies),
        "months": [
            {
                "month": m.month,
                "income": str(m.income),
                "expenses": str(m.expenses),
                "net_savings": str(m.net_savings),
                "savings_rate_pct": str(m.savings_rate_pct),
                "income_by_currency": {c: str(v) for c, v in m.income_by_currency.items()},
                "expenses_by_currency": {c: str(v) for c, v in m.expenses_by_currency.items()},
                "unconverted_currencies": list(m.unconverted_currencies),
            }
            for m in pnl_report.months
        ],
    }
    return json.dumps(payload, indent=2) + "\n"


def _balance_sheet_rows(
    tb: TrialBalanceReport,
    nw: NetWorthSummary,
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for account, ccy_map in sorted(tb.account_balances.items()):
        root = account.split(":", 1)[0]
        if root not in BALANCE_SHEET_ROOTS:
            continue
        base_amt = nw.account_balances_base.get(account)
        for ccy, amt in sorted(ccy_map.items()):
            rate = nw.fx_rates.get(ccy)
            if base_amt is not None and len(ccy_map) == 1:
                converted_str = str(base_amt)
            elif rate is not None:
                converted_str = f"{(amt * rate):.2f}"
            else:
                converted_str = ""
            rows.append(
                {
                    "section": root,
                    "account": account,
                    "currency": ccy,
                    "native_balance": str(amt),
                    "base_currency": nw.base_currency,
                    "base_balance": converted_str,
                }
            )
    return rows


def export_balance_sheet_csv(
    tb: TrialBalanceReport,
    nw: NetWorthSummary,
) -> str:
    """Serialize Assets, Liabilities, and Equity balances plus net worth summary to CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "section",
            "account",
            "currency",
            "native_balance",
            "base_currency",
            "base_balance",
        ]
    )
    for row in _balance_sheet_rows(tb, nw):
        writer.writerow(
            [
                row["section"],
                row["account"],
                row["currency"],
                row["native_balance"],
                row["base_currency"],
                row["base_balance"],
            ]
        )
    writer.writerow(["SUMMARY", "Total Assets", nw.base_currency, str(nw.total_assets), nw.base_currency, str(nw.total_assets)])
    writer.writerow(["SUMMARY", "Total Liabilities", nw.base_currency, str(nw.total_liabilities), nw.base_currency, str(nw.total_liabilities)])
    writer.writerow(["SUMMARY", "Net Worth", nw.base_currency, str(nw.net_worth), nw.base_currency, str(nw.net_worth)])
    return buf.getvalue()


def export_balance_sheet_json(
    tb: TrialBalanceReport,
    nw: NetWorthSummary,
) -> str:
    """Serialize balance sheet accounts and net worth summary to formatted JSON."""
    payload: dict[str, Any] = {
        "report": "balance_sheet",
        "base_currency": nw.base_currency,
        "as_of": nw.as_of.isoformat() if nw.as_of is not None else None,
        "total_assets": str(nw.total_assets),
        "total_liabilities": str(nw.total_liabilities),
        "net_worth": str(nw.net_worth),
        "fx_rates": {c: str(v) for c, v in nw.fx_rates.items()},
        "missing_fx_currencies": list(nw.missing_fx_currencies),
        "accounts": _balance_sheet_rows(tb, nw),
    }
    return json.dumps(payload, indent=2) + "\n"


def export_forecast_csv(forecast: MultiScenarioForecastReport) -> str:
    """Serialize multi-scenario monthly forecast trajectories to CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "scenario",
            "month_index",
            "year_index",
            "month_label",
            "base_currency",
            "projected_income",
            "projected_expenses",
            "rule_income",
            "rule_expenses",
            "investment_return",
            "net_cash_flow",
            "projected_net_worth",
            "real_net_worth",
        ]
    )
    for sc_name, sc in forecast.scenarios.items():
        for pm in sc.months:
            writer.writerow(
                [
                    sc_name,
                    pm.month_index,
                    pm.year_index,
                    pm.month_label,
                    forecast.base_currency,
                    str(pm.projected_income),
                    str(pm.projected_expenses),
                    str(pm.rule_income),
                    str(pm.rule_expenses),
                    str(pm.investment_return),
                    str(pm.net_cash_flow),
                    str(pm.projected_net_worth),
                    str(pm.real_net_worth),
                ]
            )
    return buf.getvalue()


def export_forecast_json(forecast: MultiScenarioForecastReport) -> str:
    """Serialize a MultiScenarioForecastReport to formatted JSON."""
    payload: dict[str, Any] = {
        "report": "forecast",
        "base_currency": forecast.base_currency,
        "years": forecast.years,
        "total_months": forecast.total_months,
        "annual_inflation_rate": str(forecast.annual_inflation_rate),
        "baseline_monthly_income": str(forecast.baseline_monthly_income),
        "baseline_monthly_expenses": str(forecast.baseline_monthly_expenses),
        "starting_net_worth": str(forecast.starting_net_worth),
        "missing_fx_currencies": list(forecast.missing_fx_currencies),
        "scenarios": {
            name: {
                "name": sc.name,
                "annual_return_rate": str(sc.annual_return_rate),
                "annual_income_growth_rate": str(sc.annual_income_growth_rate),
                "annual_inflation_rate": str(sc.annual_inflation_rate),
                "starting_net_worth": str(sc.starting_net_worth),
                "ending_net_worth": str(sc.ending_net_worth),
                "ending_real_net_worth": str(sc.ending_real_net_worth),
                "total_contributions": str(sc.total_contributions),
                "total_investment_returns": str(sc.total_investment_returns),
                "months": [
                    {
                        "month_index": pm.month_index,
                        "year_index": pm.year_index,
                        "month_label": pm.month_label,
                        "projected_income": str(pm.projected_income),
                        "projected_expenses": str(pm.projected_expenses),
                        "rule_income": str(pm.rule_income),
                        "rule_expenses": str(pm.rule_expenses),
                        "investment_return": str(pm.investment_return),
                        "net_cash_flow": str(pm.net_cash_flow),
                        "projected_net_worth": str(pm.projected_net_worth),
                        "real_net_worth": str(pm.real_net_worth),
                    }
                    for pm in sc.months
                ],
            }
            for name, sc in forecast.scenarios.items()
        },
    }
    return json.dumps(payload, indent=2) + "\n"
