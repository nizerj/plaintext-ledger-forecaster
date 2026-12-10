"""Domain data models for the double-entry plain-text ledger."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Union


ACCOUNT_ROOTS = ("Assets", "Liabilities", "Equity", "Income", "Expenses")


@dataclass(frozen=True)
class Posting:
    """A single account posting within a transaction."""

    account: str
    amount: Decimal | None
    currency: str | None
    line_number: int


@dataclass(frozen=True)
class Transaction:
    """A dated double-entry transaction with two or more postings."""

    date: date
    flag: str
    payee: str
    narration: str
    postings: tuple[Posting, ...]
    line_number: int


@dataclass(frozen=True)
class AccountOpen:
    """Account opening directive."""

    date: date
    account: str
    currencies: tuple[str, ...]
    line_number: int


@dataclass(frozen=True)
class AccountClose:
    """Account closing directive."""

    date: date
    account: str
    line_number: int


@dataclass(frozen=True)
class BalanceAssertion:
    """Balance assertion verified at the start of the given date."""

    date: date
    account: str
    amount: Decimal
    currency: str
    line_number: int


@dataclass(frozen=True)
class PriceDirective:
    """Historical FX price directive converting currency into quote_currency."""

    date: date
    currency: str
    amount: Decimal
    quote_currency: str
    line_number: int


Directive = Union[Transaction, AccountOpen, AccountClose, BalanceAssertion, PriceDirective]


@dataclass(frozen=True)
class ParseError:
    """Syntax error encountered while parsing a ledger document."""

    line_number: int
    message: str
    line_text: str = ""


@dataclass
class LedgerDocument:
    """Parsed ledger AST containing directives and any parse errors."""

    directives: list[Directive] = field(default_factory=list)
    errors: list[ParseError] = field(default_factory=list)

    @property
    def transactions(self) -> list[Transaction]:
        return [d for d in self.directives if isinstance(d, Transaction)]

    @property
    def balance_assertions(self) -> list[BalanceAssertion]:
        return [d for d in self.directives if isinstance(d, BalanceAssertion)]

    @property
    def prices(self) -> list[PriceDirective]:
        return [d for d in self.directives if isinstance(d, PriceDirective)]


@dataclass(frozen=True)
class ValidationIssue:
    """Semantic validation error or warning for a ledger directive."""

    line_number: int
    severity: str
    code: str
    message: str


@dataclass
class ValidationResult:
    """Aggregated validation outcome for a parsed ledger."""

    issues: list[ValidationIssue] = field(default_factory=list)
    checked_transactions: int = 0
    checked_assertions: int = 0

    @property
    def is_valid(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)
