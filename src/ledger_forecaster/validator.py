"""Double-entry zero-sum validator, account lifecycle, and balance assertion checker."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from .models import (
    AccountClose,
    AccountOpen,
    BalanceAssertion,
    Directive,
    LedgerDocument,
    Posting,
    PriceDirective,
    Transaction,
    ValidationIssue,
    ValidationResult,
)

ZERO_SUM_TOLERANCE = Decimal("0.0001")


def resolve_transaction_postings(
    txn: Transaction,
) -> tuple[list[Posting], list[ValidationIssue]]:
    """Resolve at most one elided posting amount when all currencies balance cleanly."""
    issues: list[ValidationIssue] = []
    if len(txn.postings) < 2:
        issues.append(
            ValidationIssue(
                line_number=txn.line_number,
                severity="error",
                code="TOO_FEW_POSTINGS",
                message=f"Transaction has {len(txn.postings)} posting(s); at least 2 are required.",
            )
        )
        return list(txn.postings), issues

    elided = [p for p in txn.postings if p.amount is None]
    if len(elided) > 1:
        issues.append(
            ValidationIssue(
                line_number=txn.line_number,
                severity="error",
                code="MULTIPLE_ELIDED_POSTINGS",
                message="At most one posting amount may be omitted in a transaction.",
            )
        )
        return list(txn.postings), issues

    currency_sums: dict[str, Decimal] = defaultdict(Decimal)
    for posting in txn.postings:
        if posting.amount is not None and posting.currency is not None:
            currency_sums[posting.currency] += posting.amount

    resolved: list[Posting] = []
    if len(elided) == 1:
        nonzero = {ccy: total for ccy, total in currency_sums.items() if abs(total) > ZERO_SUM_TOLERANCE}
        if len(nonzero) == 1:
            inferred_ccy, residual = next(iter(nonzero.items()))
            inferred_amt = -residual
            for posting in txn.postings:
                if posting.amount is None:
                    resolved.append(
                        Posting(
                            account=posting.account,
                            amount=inferred_amt,
                            currency=inferred_ccy,
                            line_number=posting.line_number,
                        )
                    )
                else:
                    resolved.append(posting)
            currency_sums[inferred_ccy] += inferred_amt
        elif len(nonzero) == 0:
            issues.append(
                ValidationIssue(
                    line_number=elided[0].line_number,
                    severity="error",
                    code="AMBIGUOUS_ELIDED_POSTING",
                    message="Elided posting has zero residual across all currencies.",
                )
            )
            return list(txn.postings), issues
        else:
            issues.append(
                ValidationIssue(
                    line_number=elided[0].line_number,
                    severity="error",
                    code="MULTI_CURRENCY_ELISION",
                    message="Cannot elide a posting when multiple currencies are imbalanced.",
                )
            )
            return list(txn.postings), issues
    else:
        resolved = list(txn.postings)

    for ccy, total in sorted(currency_sums.items()):
        if abs(total) > ZERO_SUM_TOLERANCE:
            issues.append(
                ValidationIssue(
                    line_number=txn.line_number,
                    severity="error",
                    code="UNBALANCED_TRANSACTION",
                    message=f"Transaction does not sum to zero in {ccy}: residual {total}.",
                )
            )

    return resolved, issues


def _directive_sort_key(directive: Directive) -> tuple:
    # Within the same date: open -> price -> balance assertions -> transactions -> close
    order = {
        AccountOpen: 0,
        PriceDirective: 1,
        BalanceAssertion: 2,
        Transaction: 3,
        AccountClose: 4,
    }[type(directive)]
    return (directive.date, order, directive.line_number)


def validate_ledger(doc: LedgerDocument) -> ValidationResult:
    """Validate syntax, account lifecycles, zero-sum transactions, and balance assertions."""
    result = ValidationResult()

    for err in doc.errors:
        result.issues.append(
            ValidationIssue(
                line_number=err.line_number,
                severity="error",
                code="PARSE_ERROR",
                message=err.message,
            )
        )

    opened_accounts: dict[str, AccountOpen] = {}
    closed_accounts: dict[str, AccountClose] = {}
    running_balances: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))

    for directive in sorted(doc.directives, key=_directive_sort_key):
        if isinstance(directive, AccountOpen):
            if directive.account in opened_accounts:
                result.issues.append(
                    ValidationIssue(
                        line_number=directive.line_number,
                        severity="warning",
                        code="DUPLICATE_OPEN",
                        message=f"Account {directive.account} was already opened.",
                    )
                )
            opened_accounts[directive.account] = directive

        elif isinstance(directive, AccountClose):
            if directive.account not in opened_accounts:
                result.issues.append(
                    ValidationIssue(
                        line_number=directive.line_number,
                        severity="error",
                        code="CLOSE_UNOPENED_ACCOUNT",
                        message=f"Cannot close account {directive.account} before it is opened.",
                    )
                )
            closed_accounts[directive.account] = directive

        elif isinstance(directive, PriceDirective):
            if directive.amount <= 0:
                result.issues.append(
                    ValidationIssue(
                        line_number=directive.line_number,
                        severity="error",
                        code="INVALID_PRICE",
                        message=(
                            f"Price directive for {directive.currency}/"
                            f"{directive.quote_currency} must be positive."
                        ),
                    )
                )
            elif directive.currency == directive.quote_currency:
                result.issues.append(
                    ValidationIssue(
                        line_number=directive.line_number,
                        severity="warning",
                        code="SELF_REFERENTIAL_PRICE",
                        message=f"Price directive converts {directive.currency} to itself.",
                    )
                )

        elif isinstance(directive, BalanceAssertion):
            result.checked_assertions += 1
            actual = running_balances[directive.account][directive.currency]
            if abs(actual - directive.amount) > ZERO_SUM_TOLERANCE:
                result.issues.append(
                    ValidationIssue(
                        line_number=directive.line_number,
                        severity="error",
                        code="BALANCE_ASSERTION_FAILED",
                        message=(
                            f"Balance assertion failed for {directive.account} on "
                            f"{directive.date.isoformat()}: expected {directive.amount} "
                            f"{directive.currency}, actual {actual} {directive.currency}."
                        ),
                    )
                )

        elif isinstance(directive, Transaction):
            result.checked_transactions += 1
            resolved_postings, txn_issues = resolve_transaction_postings(directive)
            result.issues.extend(txn_issues)
            txn_has_error = any(i.severity == "error" for i in txn_issues)

            for posting in resolved_postings:
                open_dir = opened_accounts.get(posting.account)
                if open_dir is None:
                    result.issues.append(
                        ValidationIssue(
                            line_number=posting.line_number,
                            severity="error",
                            code="UNOPENED_ACCOUNT",
                            message=f"Account {posting.account} used before open directive.",
                        )
                    )
                elif open_dir.currencies and posting.currency and posting.currency not in open_dir.currencies:
                    result.issues.append(
                        ValidationIssue(
                            line_number=posting.line_number,
                            severity="error",
                            code="DISALLOWED_CURRENCY",
                            message=(
                                f"Currency {posting.currency} is not permitted for "
                                f"{posting.account} (allowed: {', '.join(open_dir.currencies)})."
                            ),
                        )
                    )

                close_dir = closed_accounts.get(posting.account)
                if close_dir is not None and directive.date >= close_dir.date:
                    result.issues.append(
                        ValidationIssue(
                            line_number=posting.line_number,
                            severity="error",
                            code="CLOSED_ACCOUNT",
                            message=f"Account {posting.account} was closed on {close_dir.date.isoformat()}.",
                        )
                    )

                if not txn_has_error and posting.amount is not None and posting.currency is not None:
                    running_balances[posting.account][posting.currency] += posting.amount

    return result
