# Security policy

## Design guarantees
- **Read-only MetaTrader 5 access.** Every MetaTrader5 call goes through an allow-list proxy (`src/scalpkit/adapter/mt5_readonly.py`). Only data-reading functions and the pure calculators `order_calc_margin` / `order_calc_profit` are reachable. `order_send`, `order_check`, `positions_*`, `orders_*`, `history_*` and `login` are explicitly denied. Tests (`tests/test_safety.py`) enforce this, including a source scan for trading calls.
- **No credentials.** MASI attaches to an already-running, logged-in terminal. It never reads, stores or transmits logins, passwords, API keys or tokens.
- **Local outputs.** Snapshots, analyses, plans, charts, account state and clock observations are written to `runs/` and `state/`, which are gitignored. Balance and equity are read only when `account.read_balance` is enabled.

## Keeping your data private
- Never commit `config/*.yaml` (your local overrides), `runs/`, `state/`, `.env*` or any credential file. The provided `.gitignore` excludes them.
- Before sharing logs, reports or charts, check them for account identifiers, balances and broker details.

## Reporting a vulnerability
Please report security issues **privately** using GitHub's *Security → Report a vulnerability* (private vulnerability reporting) on this repository, rather than opening a public issue. Include steps to reproduce and the affected version or commit. Do not include real account credentials in any report.

## Supported versions
Only the latest commit on `main` is supported during the alpha phase.
