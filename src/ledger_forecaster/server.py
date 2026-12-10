"""Stdlib HTTP server exposing the ledger API and Chrome web UI."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from decimal import Decimal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .forecaster import project_cash_flow_linear
from .parser import parse_ledger
from .reports import compute_trial_balance
from .validator import resolve_transaction_postings, validate_ledger

WEB_DIR = Path(__file__).resolve().parent / "web"
DEFAULT_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "household_2025.beancount"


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


def analyze_ledger_text(text: str, projection_currency: str = "USD", months: int = 12) -> dict[str, Any]:
    """Parse, validate, summarize, and forecast a plain-text ledger."""
    doc = parse_ledger(text)
    validation = validate_ledger(doc)
    report = compute_trial_balance(doc)
    target_ccy = projection_currency if projection_currency in report.currencies else (
        report.currencies[0] if report.currencies else projection_currency
    )
    projection = project_cash_flow_linear(doc, currency=target_ccy, months=months)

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
                ccy = query.get("currency", ["USD"])[0]
                months = int(query.get("months", ["12"])[0])
                analysis = analyze_ledger_text(state.ledger_text, projection_currency=ccy, months=months)
                analysis["source"] = state.ledger_text
                self._send_json(HTTPStatus.OK, analysis)
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Not found")

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/api/analyze":
                self.send_error(HTTPStatus.NOT_FOUND, "Not found")
                return

            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON: {exc}"})
                return

            text = payload.get("source")
            if not isinstance(text, str):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing 'source' string"})
                return

            if payload.get("save"):
                state.ledger_text = text

            ccy = str(payload.get("currency", "USD"))
            months = int(payload.get("months", 12))
            analysis = analyze_ledger_text(text, projection_currency=ccy, months=months)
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
