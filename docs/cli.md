# MASI command-line reference

Invoke as `masi <command>` or `python -m scalpkit <command>`. The global option `--config-dir DIR` sets the folder with local configuration overrides (default: env `MASI_CONFIG_DIR`, else `./config`). Runtime output goes under env `MASI_HOME` (default: the current directory).

**All commands are read-only.** None can place, modify or close orders.

## Offline commands

| Command | Description |
|---|---|
| `demo [--out DIR]` | Generates deterministic **synthetic** candles for the fictitious symbol `SYNTH` and runs zones → levels → structure → confluence → plans → charts. Writes `SYNTHETIC_plans.json`, `SYNTHETIC_plans.txt` and `charts4/SYNTHETIC_*.svg/.html`. Default output: `runs/demo` |
| `safety` | Prints the allow-list, the calculation-only functions and the explicit deny-list |
| `init-config [--dir DIR] [--force]` | Copies the packaged `engine/universe/risk.example.yaml` to `./config` (or `DIR`). Overrides go in `<name>.yaml` beside them. A local example copy from an older version (other `config_schema`) is refused with migration steps; `--force` (explicit only) writes fresh copies |
| `verify-snapshot <run_id\|path>` | Recomputes a saved snapshot's SHA-256 (reproducibility check) |

## Live commands (Windows, running and logged-in MT5 terminal)

| Command | Description |
|---|---|
| `market [--symbols A,B] [--json] [--no-write]` | Resolves symbols, reads specs and quotes, verifies the broker clock and fetches D1–M1 candles. Writes `runs/<run_id>/snapshot.json` and `market.json` |
| `clock [--json]` | Broker-clock verification: current offset, DST calendar and historical conversion range, reported separately |
| `symbols [--search TEXT]` | Lists broker symbols |
| `snd [--symbols ...] [--tf H1,M15] [--snapshot latest\|ID] [--chart] [--json]` | Supply & demand zones per timeframe |
| `analyze [--symbols ...] [--snapshot latest\|ID] [--chart] [--json]` | Multi-timeframe analysis: zones, groups, levels, daily/session levels, structure, regimes, spread, confluence setups |
| `scalp [--symbols ...] [--mode intelligence\|account] [--risk-scenario default\|low\|moderate\|wide] [--profile A1\|B\|C] [--entry-types ...] [--snapshot latest\|ID] [--chart] [--json]` | Trade plans: entry, structural stop, targets, costs, money, margin, lifecycle, Current Setup Score, eligibility |

`--snapshot latest|ID` re-analyses a saved snapshot offline. In that mode the broker calculator is unavailable, so money and margin use labelled conservative estimates.

## Data providers (`snd`, `analyze`, `scalp`)
| Option | Meaning |
|---|---|
| `--provider mt5` (default) | live terminal (Windows) |
| `--provider snapshot --source latest\|RUN_ID\|FILE` | saved snapshot (same as `--snapshot`) |
| `--provider csv --source DIR [--asof EPOCH]` | CSV files `<SYMBOL>_<TF>.csv` with `time_raw` (or `time`), `open`, `high`, `low`, `close` [, `tick_volume`, `spread`, `time_utc`]; optional `symbols.yaml` with contract specs. `--asof` keeps only candles closed at that time (replay) |
| `--provider synthetic [--source SEED[:CUT]]` | deterministic synthetic data |
| `--provider remote` | placeholder (exits with a configuration error; not implemented) |

Offline providers have no broker calculator: money and margin use labelled conservative estimates, and the outputs go to `runs/<label>/`.

## Profiles and entry types (`analyze`, `scalp`; Phase 4.1)
- `--profile A1|B|C`: A1 is the default. B and C are experimental. Profile A (v0.4.0-alpha) is reproduced only from the
  release tag (`python scripts/baseline_compare.py`). See [trading-profiles.md](trading-profiles.md).
- `--entry-types SND_CONFIRMED_PULLBACK,BREAKOUT_RETEST,SND_FRESH_FIRST_TOUCH` overrides the profile's entry types
  ([entry-types.md](entry-types.md)).
- `--provider synthetic --source SEED:CUT:m1` adds deterministic synthetic M1 candles (for profile C).
- `--risk-scenario low` selects the 1% research scenario (`research_scenarios_reduced` in risk.yaml).

## Modes
- **intelligence** (default): technical plans for every instrument. Account limitations are listed but not binding.
- **account**: reads balance, equity and free margin (when `account.read_balance: true`), applies the kill switches, and reports `ELIGIBLE` / `REJECTED` with reasons.

## Exit codes
`0` success · `1` unexpected error · `2` configuration error · `3` MT5 unavailable (not installed, not running, or not connected)

## Output folders (gitignored)
`runs/<run_id>/` contains `snapshot.json`, `market.json`, `snd/`, `analysis/`, `plans/`, `plans_<mode>.json`, `charts/`, `charts3/` and `charts4/`. `state/` holds clock observations and account HWM state, and optionally `cashflows.yaml` (manual deposit/withdrawal ledger).
