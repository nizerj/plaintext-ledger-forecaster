"""Plain-text Beancount-style ledger parser."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
import re

from .models import (
    ACCOUNT_ROOTS,
    AccountClose,
    AccountOpen,
    BalanceAssertion,
    LedgerDocument,
    ParseError,
    Posting,
    PriceDirective,
    Transaction,
)

_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+(.+)$")
_ACCOUNT_RE = re.compile(
    r"^(?:" + "|".join(ACCOUNT_ROOTS) + r")(?:-[A-Za-z0-9]+)*(?::[A-Za-z0-9][A-Za-z0-9-]*)+$"
)
_POSTING_WITH_AMOUNT_RE = re.compile(
    r"^([A-Za-z][A-Za-z0-9:-]*)\s+([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s+([A-Z][A-Z0-9._-]{0,11})$"
)
_POSTING_ELIDED_RE = re.compile(r"^([A-Za-z][A-Za-z0-9:-]*)$")
_BALANCE_RE = re.compile(
    r"^balance\s+([A-Za-z][A-Za-z0-9:-]*)\s+([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s+([A-Z][A-Z0-9._-]{0,11})$"
)
_PRICE_RE = re.compile(
    r"^price\s+([A-Z][A-Z0-9._-]{0,11})\s+([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s+([A-Z][A-Z0-9._-]{0,11})$"
)
_OPEN_RE = re.compile(r"^open\s+([A-Za-z][A-Za-z0-9:-]*)(?:\s+([A-Z0-9,._-]+))?$")
_CLOSE_RE = re.compile(r"^close\s+([A-Za-z][A-Za-z0-9:-]*)$")
_TXN_HEADER_RE = re.compile(r"^(\*|!|txn)(?:\s+(.*))?$")
_QUOTED_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')


def _strip_comment(line: str) -> str:
    """Strip `;` or `#` comments outside double-quoted strings."""
    in_quotes = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_quotes:
            escaped = True
            continue
        if ch == '"':
            in_quotes = not in_quotes
            continue
        if not in_quotes and ch in (";", "#"):
            return line[:idx]
    return line


def _parse_decimal(raw: str) -> Decimal:
    return Decimal(raw.replace(",", ""))


def _parse_txn_metadata(rest: str | None) -> tuple[str, str]:
    if not rest:
        return "", ""
    rest = rest.strip()
    if not rest:
        return "", ""
    quoted = [m.group(1).replace('\\"', '"') for m in _QUOTED_RE.finditer(rest)]
    if len(quoted) >= 2:
        return quoted[0], quoted[1]
    if len(quoted) == 1:
        return "", quoted[0]
    return "", rest


def _is_valid_account(account: str) -> bool:
    return bool(_ACCOUNT_RE.match(account))


def parse_ledger(text: str) -> LedgerDocument:
    """Parse a plain-text double-entry ledger string into a LedgerDocument."""
    doc = LedgerDocument()
    lines = text.splitlines()
    idx = 0

    while idx < len(lines):
        line_number = idx + 1
        raw_line = lines[idx]
        cleaned = _strip_comment(raw_line).rstrip()

        if not cleaned.strip():
            idx += 1
            continue

        if raw_line[0].isspace():
            doc.errors.append(
                ParseError(
                    line_number=line_number,
                    message="Unexpected indented line outside transaction",
                    line_text=raw_line,
                )
            )
            idx += 1
            continue

        date_match = _DATE_RE.match(cleaned)
        if not date_match:
            doc.errors.append(
                ParseError(
                    line_number=line_number,
                    message="Expected directive starting with YYYY-MM-DD",
                    line_text=raw_line,
                )
            )
            idx += 1
            continue

        date_str, body = date_match.group(1), date_match.group(2).strip()
        try:
            directive_date = date.fromisoformat(date_str)
        except ValueError:
            doc.errors.append(
                ParseError(
                    line_number=line_number,
                    message=f"Invalid calendar date: {date_str}",
                    line_text=raw_line,
                )
            )
            idx += 1
            continue

        open_match = _OPEN_RE.match(body)
        if open_match:
            account = open_match.group(1)
            if not _is_valid_account(account):
                doc.errors.append(
                    ParseError(line_number, f"Invalid account name: {account}", raw_line)
                )
            else:
                currencies_raw = open_match.group(2)
                currencies = (
                    tuple(c.strip() for c in currencies_raw.split(",") if c.strip())
                    if currencies_raw
                    else ()
                )
                doc.directives.append(
                    AccountOpen(
                        date=directive_date,
                        account=account,
                        currencies=currencies,
                        line_number=line_number,
                    )
                )
            idx += 1
            continue

        close_match = _CLOSE_RE.match(body)
        if close_match:
            account = close_match.group(1)
            if not _is_valid_account(account):
                doc.errors.append(
                    ParseError(line_number, f"Invalid account name: {account}", raw_line)
                )
            else:
                doc.directives.append(
                    AccountClose(
                        date=directive_date,
                        account=account,
                        line_number=line_number,
                    )
                )
            idx += 1
            continue

        bal_match = _BALANCE_RE.match(body)
        if bal_match:
            account, amt_str, currency = bal_match.groups()
            if not _is_valid_account(account):
                doc.errors.append(
                    ParseError(line_number, f"Invalid account name: {account}", raw_line)
                )
            else:
                try:
                    amount = _parse_decimal(amt_str)
                except InvalidOperation:
                    doc.errors.append(
                        ParseError(line_number, f"Invalid amount: {amt_str}", raw_line)
                    )
                else:
                    doc.directives.append(
                        BalanceAssertion(
                            date=directive_date,
                            account=account,
                            amount=amount,
                            currency=currency,
                            line_number=line_number,
                        )
                    )
            idx += 1
            continue

        price_match = _PRICE_RE.match(body)
        if price_match:
            base_ccy, rate_str, quote_ccy = price_match.groups()
            try:
                rate = _parse_decimal(rate_str)
            except InvalidOperation:
                doc.errors.append(
                    ParseError(line_number, f"Invalid price rate: {rate_str}", raw_line)
                )
            else:
                doc.directives.append(
                    PriceDirective(
                        date=directive_date,
                        currency=base_ccy,
                        amount=rate,
                        quote_currency=quote_ccy,
                        line_number=line_number,
                    )
                )
            idx += 1
            continue

        txn_match = _TXN_HEADER_RE.match(body)
        if txn_match:
            flag = txn_match.group(1)
            payee, narration = _parse_txn_metadata(txn_match.group(2))
            postings: list[Posting] = []
            idx += 1
            while idx < len(lines):
                sub_line_num = idx + 1
                sub_raw = lines[idx]
                sub_cleaned = _strip_comment(sub_raw).rstrip()
                if not sub_cleaned.strip():
                    # Blank lines terminate a transaction block cleanly if no indented lines follow
                    if not sub_raw.strip():
                        break
                    idx += 1
                    continue
                if not sub_raw[0].isspace():
                    break

                posting_text = sub_cleaned.strip()
                amt_match = _POSTING_WITH_AMOUNT_RE.match(posting_text)
                if amt_match:
                    acct, amt_str, ccy = amt_match.groups()
                    if not _is_valid_account(acct):
                        doc.errors.append(
                            ParseError(sub_line_num, f"Invalid account name: {acct}", sub_raw)
                        )
                    else:
                        try:
                            amount = _parse_decimal(amt_str)
                        except InvalidOperation:
                            doc.errors.append(
                                ParseError(sub_line_num, f"Invalid amount: {amt_str}", sub_raw)
                            )
                        else:
                            postings.append(
                                Posting(
                                    account=acct,
                                    amount=amount,
                                    currency=ccy,
                                    line_number=sub_line_num,
                                )
                            )
                else:
                    elided_match = _POSTING_ELIDED_RE.match(posting_text)
                    if elided_match:
                        acct = elided_match.group(1)
                        if not _is_valid_account(acct):
                            doc.errors.append(
                                ParseError(sub_line_num, f"Invalid account name: {acct}", sub_raw)
                            )
                        else:
                            postings.append(
                                Posting(
                                    account=acct,
                                    amount=None,
                                    currency=None,
                                    line_number=sub_line_num,
                                )
                            )
                    else:
                        doc.errors.append(
                            ParseError(sub_line_num, "Malformed posting line", sub_raw)
                        )
                idx += 1

            doc.directives.append(
                Transaction(
                    date=directive_date,
                    flag=flag,
                    payee=payee,
                    narration=narration,
                    postings=tuple(postings),
                    line_number=line_number,
                )
            )
            continue

        doc.errors.append(
            ParseError(line_number, f"Unrecognized directive syntax: {body}", raw_line)
        )
        idx += 1

    return doc
