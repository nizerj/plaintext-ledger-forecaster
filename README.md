# Plaintext Ledger Forecaster

A plain-text Beancount-style double-entry accounting engine, validator, and cash-flow forecaster with a local Chrome web interface.

## Implemented

- **Plain-text Ledger Parser** (`ledger_forecaster.parser`): Parses dated directives (`open`, `close`, `balance`, `price`, and `*`/`!`/`txn` transactions), indented multi-currency postings, optional single-posting amount elision per currency, and comments.
- **Double-Entry Validator** (`ledger_forecaster.validator`): Enforces per-currency zero-sum balancing on every transaction, validates account lifecycle (`open`/`close`), checks `price` directives, and verifies `balance` assertions against running account balances.
- **Trial Balance, FX Conversion & Monthly P&L** (`ledger_forecaster.reports`): Aggregates balances across `Assets`, `Liabilities`, `Equity`, `Income`, and `Expenses`, converts multi-currency accounts using latest/as-of `price` directives, and computes monthly income, expenses, surplus, and savings rates.
- **Budget vs. Actual Reporting** (`ledger_forecaster.reports`, `/api/budget`): Computes monthly expense budgets vs. actuals per category with editable targets and over/under variance highlights.
- **Multi-Scenario Cash-Flow Forecaster & Recurring Rules** (`ledger_forecaster.forecaster`, `/api/forecast`): Computes linear baselines and 1–10 year 3-scenario (Conservative, Base, Growth) compounding trajectories with inflation adjustment and recurring rules (account, amount, frequency, start/end window) editable directly in the UI.
- **CSV & JSON Report Exports** (`ledger_forecaster.exports`, `/api/export`): Exports Monthly P&L, Balance Sheet, and Multi-Scenario Forecast reports in both CSV and JSON formats from the API and web interface.
- **Local Chrome Web UI** (`ledger_forecaster.server`): Zero-dependency `http.server` app displaying KPI cards, interactive 3-scenario forecast chart, monthly P&L chart/table, recurring rules editor, budget vs. actual table, hierarchical account tree, transaction filter, and live Beancount editor with inline error badges.
- **Synthetic Fixtures** (`fixtures/household_18m.beancount`, `fixtures/household_2025.beancount`): Includes an expanded 18-month USD + EUR household ledger (salary, rent, groceries, brokerage account, credit card, 5 FX price directives, and 2 balance assertions) alongside the original 6-month fixture.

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
