"""Stdlib HTTP server exposing the ledger API and Chrome web UI."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import parse_qs, urlparse

from .exports import (
    export_balance_sheet_csv,
    export_balance_sheet_json,
    export_forecast_csv,
    export_forecast_json,
    export_pnl_csv,
    export_pnl_json,
)
from .forecaster import (
    MultiScenarioForecastReport,
    RecurringRule,
    project_cash_flow_linear,
    project_scenarios,
)
from .models import LedgerDocument
from .parser import parse_ledger
from .reports import (
    BudgetVsActualReport,
    MonthlyPnLReport,
    NetWorthSummary,
    compute_budget_vs_actual,
    compute_monthly_pnl,
    compute_net_worth_summary,
    compute_trial_balance,
)
from .validator import resolve_transaction_postings, validate_ledger

WEB_DIR = Path(__file__).resolve().parent / "web"
DEFAULT_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "household_18m.beancount"

_EXPORT_REPORT_ALIASES = {
    "pnl": "pnl",
    "balance_sheet": "balance_sheet",
    "balance-sheet": "balance_sheet",
    "balancesheet": "balance_sheet",
    "forecast": "forecast",
}


def _serialize(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return float(obj)
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: _serialize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_serialize(v) for v in obj]
    return obj


def _parse_int_param(raw: Any, default: int, name: str) -> int:
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid integer for '{name}': {raw}") from exc


def _parse_decimal_param(raw: Any, default: Decimal, name: str) -> Decimal:
    if raw is None or raw == "":
        return default
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid decimal for '{name}': {raw}") from exc


def _parse_budgets_param(raw_budgets: Any) -> dict[str, Decimal] | None:
    if raw_budgets is None:
        return None
    if not isinstance(raw_budgets, dict):
        raise ValueError("'budgets' must be an object mapping account names to amounts")
    parsed: dict[str, Decimal] = {}
    for acct, val in raw_budgets.items():
        if val is None or val == "":
            continue
        try:
            parsed[str(acct)] = Decimal(str(val))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"Invalid budget amount for '{acct}': {val}") from exc
    return parsed


def _parse_recurring_rules(raw_rules: Any) -> list[RecurringRule]:
    if raw_rules is None:
        return []
    if not isinstance(raw_rules, (list, tuple)):
        raise ValueError("'recurring_rules' must be a list")

    rules: list[RecurringRule] = []
    for idx, item in enumerate(raw_rules):
        if isinstance(item, RecurringRule):
            rules.append(item)
            continue
        if not isinstance(item, dict):
            raise ValueError(f"Recurring rule at index {idx} must be an object")
        if "amount" not in item:
            raise ValueError(f"Recurring rule at index {idx} requires 'amount'")

        account = str(item.get("account", "") or "").strip()
        raw_kind = item.get("kind")
        if raw_kind is None or str(raw_kind).strip() == "":
            if account:
                root = account.split(":", 1)[0]
                kind = "income" if root == "Income" else "expense"
            else:
                raise ValueError(f"Recurring rule at index {idx} requires 'kind' or 'account'")
        else:
            kind = str(raw_kind).strip().lower()

        try:
            amount = Decimal(str(item["amount"]))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"Invalid amount in recurring rule {idx}: {item['amount']}") from exc

        start_raw = item.get("start_month", item.get("start"))
        start_month = _parse_int_param(start_raw, 1, f"recurring_rules[{idx}].start_month")
        end_raw = item.get("end_month", item.get("end"))
        end_month = (
            _parse_int_param(end_raw, 0, f"recurring_rules[{idx}].end_month")
            if end_raw is not None and end_raw != ""
            else None
        )
        agr_raw = item.get("annual_growth_rate")
        annual_growth_rate = (
            _parse_decimal_param(agr_raw, Decimal("0"), f"recurring_rules[{idx}].annual_growth_rate")
            if agr_raw is not None and agr_raw != ""
            else None
        )
        ccy_raw = item.get("currency")
        frequency = str(item.get("frequency", "monthly") or "monthly").strip().lower()
        default_name = account or f"Rule {idx + 1}"
        rules.append(
            RecurringRule(
                name=str(item.get("name") or default_name),
                amount=amount,
                kind=kind,
                start_month=start_month,
                end_month=end_month,
                inflation_adjusted=bool(item.get("inflation_adjusted", True)),
                annual_growth_rate=annual_growth_rate,
                currency=str(ccy_raw) if ccy_raw is not None and ccy_raw != "" else None,
                account=account,
                frequency=frequency,
            )
        )
    return rules


def _resolve_target_currency(
    doc: LedgerDocument,
    currencies_in_tb: list[str],
    requested: str,
) -> str:
    known = set(currencies_in_tb)
    for price in doc.prices:
        known.add(price.currency)
        known.add(price.quote_currency)
    if requested in known:
        return requested
    return currencies_in_tb[0] if currencies_in_tb else requested


def _serialize_fx_net_worth(summary: NetWorthSummary) -> dict[str, Any]:
    return {
        "base_currency": summary.base_currency,
        "as_of": summary.as_of.isoformat() if summary.as_of is not None else None,
        "total_assets": str(summary.total_assets),
        "total_liabilities": str(summary.total_liabilities),
        "net_worth": str(summary.net_worth),
        "net_worth_by_currency": {c: str(v) for c, v in summary.net_worth_by_currency.items()},
        "account_balances_base": {a: str(v) for a, v in summary.account_balances_base.items()},
        "fx_rates": {c: str(v) for c, v in summary.fx_rates.items()},
        "missing_fx_currencies": list(summary.missing_fx_currencies),
    }


def _serialize_monthly_pnl(pnl_report: MonthlyPnLReport) -> dict[str, Any]:
    return {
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


def _serialize_budget_vs_actual(report: BudgetVsActualReport) -> dict[str, Any]:
    return {
        "base_currency": report.base_currency,
        "budgets": {acct: str(val) for acct, val in report.budgets.items()},
        "total_budget": str(report.total_budget),
        "total_actual": str(report.total_actual),
        "total_variance": str(report.total_variance),
        "over_budget_months": report.over_budget_months,
        "under_budget_months": report.under_budget_months,
        "missing_fx_currencies": list(report.missing_fx_currencies),
        "months": [
            {
                "month": row.month,
                "total_budget": str(row.total_budget),
                "total_actual": str(row.total_actual),
                "total_variance": str(row.total_variance),
                "variance_pct": str(row.variance_pct),
                "status": row.status,
                "categories": [
                    {
                        "account": cat.account,
                        "budget": str(cat.budget),
                        "actual": str(cat.actual),
                        "variance": str(cat.variance),
                        "variance_pct": str(cat.variance_pct),
                        "status": cat.status,
                    }
                    for cat in row.categories
                ],
            }
            for row in report.months
        ],
    }


def _serialize_scenario_forecast(forecast: MultiScenarioForecastReport) -> dict[str, Any]:
    return {
        "base_currency": forecast.base_currency,
        "years": forecast.years,
        "total_months": forecast.total_months,
        "annual_inflation_rate": str(forecast.annual_inflation_rate),
        "baseline_monthly_income": str(forecast.baseline_monthly_income),
        "baseline_monthly_expenses": str(forecast.baseline_monthly_expenses),
        "starting_net_worth": str(forecast.starting_net_worth),
        "missing_fx_currencies": list(forecast.missing_fx_currencies),
        "yearly_summary": [
            {
                "year": row["year"],
                "month_label": row["month_label"],
                "scenarios": {
                    sc_name: {
                        "projected_net_worth": str(vals["projected_net_worth"]),
                        "real_net_worth": str(vals["real_net_worth"]),
                    }
                    for sc_name, vals in row["scenarios"].items()
                },
            }
            for row in forecast.yearly_summary
        ],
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


def _generate_export_payload(
    text: str,
    report_name: str,
    fmt: str,
    currency: str = "USD",
    years: int = 5,
    annual_inflation_rate: Decimal = Decimal("0.025"),
    recurring_rules: Sequence[RecurringRule] = (),
) -> tuple[str, str, str]:
    """Return (content_type, filename, body_text) for the requested export."""
    canonical_report = _EXPORT_REPORT_ALIASES.get(report_name.strip().lower())
    if canonical_report is None:
        raise ValueError(f"Unsupported export report '{report_name}'. Use pnl, balance-sheet, or forecast.")
    canonical_fmt = fmt.strip().lower()
    if canonical_fmt not in ("csv", "json"):
        raise ValueError(f"Unsupported export format '{fmt}'. Use csv or json.")

    doc = parse_ledger(text)
    tb = compute_trial_balance(doc)
    target_ccy = _resolve_target_currency(doc, tb.currencies, currency)

    if canonical_report == "pnl":
        pnl_report = compute_monthly_pnl(doc, base_currency=target_ccy)
        body = export_pnl_csv(pnl_report) if canonical_fmt == "csv" else export_pnl_json(pnl_report)
        file_stem = "ledger-pnl"
    elif canonical_report == "balance_sheet":
        nw_summary = compute_net_worth_summary(doc, base_currency=target_ccy)
        body = (
            export_balance_sheet_csv(tb, nw_summary)
            if canonical_fmt == "csv"
            else export_balance_sheet_json(tb, nw_summary)
        )
        file_stem = "ledger-balance-sheet"
    else:
        forecast = project_scenarios(
            doc,
            base_currency=target_ccy,
            years=years,
            annual_inflation_rate=annual_inflation_rate,
            recurring_rules=recurring_rules,
        )
        body = (
            export_forecast_csv(forecast)
            if canonical_fmt == "csv"
            else export_forecast_json(forecast)
        )
        file_stem = "ledger-forecast"

    content_type = "text/csv; charset=utf-8" if canonical_fmt == "csv" else "application/json; charset=utf-8"
    return content_type, f"{file_stem}.{canonical_fmt}", body


def analyze_ledger_text(
    text: str,
    projection_currency: str = "USD",
    months: int = 12,
    years: int = 5,
    annual_inflation_rate: Decimal | float | str = Decimal("0.025"),
    recurring_rules: Sequence[RecurringRule | dict[str, Any]] = (),
    budgets: dict[str, Decimal | float | str] | None = None,
) -> dict[str, Any]:
    """Parse, validate, summarize, and forecast a plain-text ledger."""
    doc = parse_ledger(text)
    validation = validate_ledger(doc)
    report = compute_trial_balance(doc)
    target_ccy = _resolve_target_currency(doc, report.currencies, projection_currency)
    projection = project_cash_flow_linear(doc, currency=target_ccy, months=months)

    inflation = _parse_decimal_param(annual_inflation_rate, Decimal("0.025"), "annual_inflation_rate")
    parsed_rules = _parse_recurring_rules(list(recurring_rules))
    parsed_budgets = _parse_budgets_param(budgets)
    nw_summary = compute_net_worth_summary(doc, base_currency=target_ccy)
    pnl_report = compute_monthly_pnl(doc, base_currency=target_ccy)
    budget_report = compute_budget_vs_actual(doc, base_currency=target_ccy, budgets=parsed_budgets)
    scenario_forecast = project_scenarios(
        doc,
        base_currency=target_ccy,
        years=years,
        annual_inflation_rate=inflation,
        recurring_rules=parsed_rules,
    )

    txns_payload = []
    for txn in doc.transactions:
        resolved, _ = resolve_transaction_postings(txn)
        txns_payload.append(
            {
                "date": txn.date.isoformat(),
                "flag": txn.flag,
                "payee": txn.payee,
                "narration": txn.narration,
                "line_number": txn.line_number,
                "postings": [
                    {
                        "account": p.account,
                        "amount": str(p.amount) if p.amount is not None else None,
                        "currency": p.currency,
                        "line_number": p.line_number,
                    }
                    for p in resolved
                ],
            }
        )

    prices_payload = [
        {
            "date": p.date.isoformat(),
            "currency": p.currency,
            "amount": str(p.amount),
            "quote_currency": p.quote_currency,
            "line_number": p.line_number,
        }
        for p in doc.prices
    ]

    return _serialize(
        {
            "validation": {
                "is_valid": validation.is_valid,
                "checked_transactions": validation.checked_transactions,
                "checked_assertions": validation.checked_assertions,
                "issues": [asdict(issue) for issue in validation.issues],
            },
            "trial_balance": {
                "currencies": report.currencies,
                "account_balances": {
                    acct: {c: str(v) for c, v in c_map.items()}
                    for acct, c_map in report.account_balances.items()
                },
                "root_totals": {
                    root: {c: str(v) for c, v in c_map.items()}
                    for root, c_map in report.root_totals.items()
                },
                "net_worth": {c: str(v) for c, v in report.net_worth.items()},
                "net_income": {c: str(v) for c, v in report.net_income.items()},
            },
            "prices": prices_payload,
            "fx_net_worth": _serialize_fx_net_worth(nw_summary),
            "monthly_pnl": _serialize_monthly_pnl(pnl_report),
            "budget_vs_actual": _serialize_budget_vs_actual(budget_report),
            "transactions": txns_payload,
            "projection_currency": target_ccy,
            "projection": [
                {
                    "month_index": m.month_index,
                    "month_label": m.month_label,
                    "projected_income": str(m.projected_income),
                    "projected_expenses": str(m.projected_expenses),
                    "net_cash_flow": str(m.net_cash_flow),
                    "projected_net_worth": str(m.projected_net_worth),
                }
                for m in projection
            ],
            "scenario_forecast": _serialize_scenario_forecast(scenario_forecast),
        }
    )


class LedgerAppState:
    """In-memory state holding the current ledger source text."""

    def __init__(self, initial_text: str) -> None:
        self.ledger_text = initial_text


def create_handler(state: LedgerAppState):
    """Create an HTTP request handler bound to the shared LedgerAppState."""

    class LedgerHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_export(self, content_type: str, filename: str, text: str) -> None:
            body = text.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_static(self, file_path: Path, content_type: str) -> None:
            if not file_path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "File not found")
                return
            data = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> dict[str, Any] | None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON: {exc}"})
                return None
            if not isinstance(payload, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "JSON payload must be an object"})
                return None
            return payload

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)

            if path == "/" or path == "/index.html":
                self._send_static(WEB_DIR / "index.html", "text/html; charset=utf-8")
                return
            if path == "/app.js":
                self._send_static(WEB_DIR / "app.js", "application/javascript; charset=utf-8")
                return
            if path == "/styles.css":
                self._send_static(WEB_DIR / "styles.css", "text/css; charset=utf-8")
                return
            if path == "/api/ledger":
                try:
                    ccy = query.get("currency", ["USD"])[0]
                    months = _parse_int_param(query.get("months", [None])[0], 12, "months")
                    years = _parse_int_param(query.get("years", [None])[0], 5, "years")
                    inflation = _parse_decimal_param(
                        query.get("inflation", [None])[0], Decimal("0.025"), "inflation"
                    )
                    analysis = analyze_ledger_text(
                        state.ledger_text,
                        projection_currency=ccy,
                        months=months,
                        years=years,
                        annual_inflation_rate=inflation,
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                analysis["source"] = state.ledger_text
                self._send_json(HTTPStatus.OK, analysis)
                return

            if path == "/api/pnl":
                ccy = query.get("currency", ["USD"])[0]
                doc = parse_ledger(state.ledger_text)
                tb = compute_trial_balance(doc)
                target_ccy = _resolve_target_currency(doc, tb.currencies, ccy)
                nw_summary = compute_net_worth_summary(doc, base_currency=target_ccy)
                pnl_report = compute_monthly_pnl(doc, base_currency=target_ccy)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "base_currency": target_ccy,
                        "fx_net_worth": _serialize_fx_net_worth(nw_summary),
                        "monthly_pnl": _serialize_monthly_pnl(pnl_report),
                    },
                )
                return

            if path == "/api/budget":
                ccy = query.get("currency", ["USD"])[0]
                doc = parse_ledger(state.ledger_text)
                tb = compute_trial_balance(doc)
                target_ccy = _resolve_target_currency(doc, tb.currencies, ccy)
                budget_report = compute_budget_vs_actual(doc, base_currency=target_ccy)
                self._send_json(HTTPStatus.OK, _serialize_budget_vs_actual(budget_report))
                return

            if path == "/api/forecast":
                try:
                    ccy = query.get("currency", ["USD"])[0]
                    years = _parse_int_param(query.get("years", [None])[0], 5, "years")
                    inflation = _parse_decimal_param(
                        query.get("inflation", [None])[0], Decimal("0.025"), "inflation"
                    )
                    doc = parse_ledger(state.ledger_text)
                    tb = compute_trial_balance(doc)
                    target_ccy = _resolve_target_currency(doc, tb.currencies, ccy)
                    forecast = project_scenarios(
                        doc,
                        base_currency=target_ccy,
                        years=years,
                        annual_inflation_rate=inflation,
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, _serialize_scenario_forecast(forecast))
                return

            if path == "/api/export" or path.startswith("/api/export/"):
                try:
                    if path == "/api/export":
                        report_name = query.get("report", ["pnl"])[0]
                        fmt = query.get("format", ["csv"])[0]
                    else:
                        suffix = path[len("/api/export/") :]
                        if "." not in suffix:
                            raise ValueError("Export path must be /api/export/<report>.<csv|json>")
                        report_name, fmt = suffix.rsplit(".", 1)
                    ccy = query.get("currency", ["USD"])[0]
                    years = _parse_int_param(query.get("years", [None])[0], 5, "years")
                    inflation = _parse_decimal_param(
                        query.get("inflation", [None])[0], Decimal("0.025"), "inflation"
                    )
                    content_type, filename, body = _generate_export_payload(
                        state.ledger_text,
                        report_name=report_name,
                        fmt=fmt,
                        currency=ccy,
                        years=years,
                        annual_inflation_rate=inflation,
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_export(content_type, filename, body)
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Not found")

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path not in ("/api/analyze", "/api/forecast", "/api/budget", "/api/export"):
                self.send_error(HTTPStatus.NOT_FOUND, "Not found")
                return

            payload = self._read_json_body()
            if payload is None:
                return

            if parsed.path == "/api/export":
                text = payload.get("source", state.ledger_text)
                if not isinstance(text, str):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "'source' must be a string"})
                    return
                try:
                    report_name = str(payload.get("report", "pnl"))
                    fmt = str(payload.get("format", "csv"))
                    ccy = str(payload.get("currency", "USD"))
                    years = _parse_int_param(payload.get("years"), 5, "years")
                    inflation = _parse_decimal_param(
                        payload.get("inflation"), Decimal("0.025"), "inflation"
                    )
                    rules = _parse_recurring_rules(payload.get("recurring_rules"))
                    content_type, filename, body = _generate_export_payload(
                        text,
                        report_name=report_name,
                        fmt=fmt,
                        currency=ccy,
                        years=years,
                        annual_inflation_rate=inflation,
                        recurring_rules=rules,
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_export(content_type, filename, body)
                return

            if parsed.path == "/api/budget":
                text = payload.get("source", state.ledger_text)
                if not isinstance(text, str):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "'source' must be a string"})
                    return
                try:
                    ccy = str(payload.get("currency", "USD"))
                    budgets = _parse_budgets_param(payload.get("budgets"))
                    doc = parse_ledger(text)
                    tb = compute_trial_balance(doc)
                    target_ccy = _resolve_target_currency(doc, tb.currencies, ccy)
                    budget_report = compute_budget_vs_actual(
                        doc, base_currency=target_ccy, budgets=budgets
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, _serialize_budget_vs_actual(budget_report))
                return

            if parsed.path == "/api/forecast":
                text = payload.get("source", state.ledger_text)
                if not isinstance(text, str):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "'source' must be a string"})
                    return
                try:
                    ccy = str(payload.get("currency", "USD"))
                    years = _parse_int_param(payload.get("years"), 5, "years")
                    inflation = _parse_decimal_param(
                        payload.get("inflation"), Decimal("0.025"), "inflation"
                    )
                    rules = _parse_recurring_rules(payload.get("recurring_rules"))
                    doc = parse_ledger(text)
                    tb = compute_trial_balance(doc)
                    target_ccy = _resolve_target_currency(doc, tb.currencies, ccy)
                    forecast = project_scenarios(
                        doc,
                        base_currency=target_ccy,
                        years=years,
                        annual_inflation_rate=inflation,
                        recurring_rules=rules,
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, _serialize_scenario_forecast(forecast))
                return

            text = payload.get("source")
            if not isinstance(text, str):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing 'source' string"})
                return

            try:
                ccy = str(payload.get("currency", "USD"))
                months = _parse_int_param(payload.get("months"), 12, "months")
                years = _parse_int_param(payload.get("years"), 5, "years")
                inflation = _parse_decimal_param(
                    payload.get("inflation"), Decimal("0.025"), "inflation"
                )
                rules = _parse_recurring_rules(payload.get("recurring_rules"))
                budgets = _parse_budgets_param(payload.get("budgets"))
                analysis = analyze_ledger_text(
                    text,
                    projection_currency=ccy,
                    months=months,
                    years=years,
                    annual_inflation_rate=inflation,
                    recurring_rules=rules,
                    budgets=budgets,
                )
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            if payload.get("save"):
                state.ledger_text = text

            self._send_json(HTTPStatus.OK, analysis)

    return LedgerHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    ledger_path: Path | None = None,
) -> ThreadingHTTPServer:
    """Create a configured ThreadingHTTPServer instance."""
    path = ledger_path or DEFAULT_FIXTURE
    initial_text = path.read_text(encoding="utf-8") if path.is_file() else ""
    state = LedgerAppState(initial_text)
    return ThreadingHTTPServer((host, port), create_handler(state))


def main() -> None:
    parser = argparse.ArgumentParser(description="Plaintext Ledger Forecaster web server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port to listen on (default: 8000)")
    parser.add_argument("--ledger", type=Path, default=DEFAULT_FIXTURE, help="Path to .beancount ledger file")
    args = parser.parse_args()

    server = create_server(host=args.host, port=args.port, ledger_path=args.ledger)
    print(f"Plaintext Ledger Forecaster listening on http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
