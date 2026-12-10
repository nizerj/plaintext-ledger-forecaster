# Plaintext Ledger Forecaster

A plain-text Beancount-style double-entry accounting engine, validator, and cash-flow forecaster with a local Chrome web interface.

## Implemented Baseline (v0.1)

- **Plain-text Ledger Parser** (`ledger_forecaster.parser`): Parses dated directives (`open`, `close`, `balance`, and `*`/`!`/`txn` transactions), indented multi-currency postings, optional single-posting amount elision per currency, and comments.
- **Double-Entry Validator** (`ledger_forecaster.validator`): Enforces per-currency zero-sum balancing on every transaction, validates account lifecycle (`open`/`close`), and checks `balance` assertions against running account balances.
- **Trial Balance & Net Worth Rollup** (`ledger_forecaster.reports`): Aggregates balances across `Assets`, `Liabilities`, `Equity`, `Income`, and `Expenses`, computing multi-currency trial balances and net worth summaries.
- **Linear 12-Month Cash-Flow Projection v0** (`ledger_forecaster.forecaster`): Derives baseline monthly income and expense rates from parsed history and projects 12 months of net cash flow and net worth.
- **Local Chrome Web UI** (`ledger_forecaster.server`): Zero-dependency `http.server` app displaying parsed transactions, trial balance, net worth, live ledger validation/editing, and a 12-month cash-flow projection chart.
- **Synthetic Fixture** (`fixtures/household_2025.beancount`): Six-month household ledger with checking, savings, credit card, salary, recurring bills, EUR travel postings, and monthly balance assertions.

## Quickstart

Run the unit test suite:

```bash
pytest
```

Launch the local web UI (defaults to `http://127.0.0.1:8000`):

```bash
PYTHONPATH=src python3 -m ledger_forecaster.server --port 8000
```

## Remaining 8+ Hour C2 Roadmap

1. **Cost-Basis Lot Tracker**: Full FIFO, LIFO, and average-cost lot matching for investment accounts (`{cost}` / `@ price` syntax), realized vs. unrealized capital gains, and wash-sale or split adjustments.
2. **SQL-Like Ledger Query Engine**: Lexer, parser, and evaluator supporting `SELECT ... FROM ... WHERE ... GROUP BY ... ORDER BY` over postings and transactions (e.g., `BQL`-style aggregations and date windows).
3. **Stochastic 10-Year Cash-Flow & Monte Carlo Engine**: Recurring rule scheduler (inflation indexing, tax brackets, seasonal events) paired with correlated return/inflation Monte Carlo simulation over 10-year horizons.

### Done-When Benchmarks

- Lot tracker matches reference FIFO/LIFO/average-cost capital gains tables across multi-split synthetic portfolios with zero rounding drift.
- Ledger query engine parses and executes aggregate queries across **100,000 synthetic transactions** in under **200 ms**.
- Monte Carlo 10-year cash-flow engine runs 1,000+ simulation paths across recurring rules in under **200 ms** and renders percentile fan charts in the Chrome UI.
