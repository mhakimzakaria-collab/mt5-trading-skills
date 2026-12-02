# AGENTS.md: instructions for AI coding assistants and developers

This file is the primary briefing for **Claude Code, ChatGPT, OpenAI Codex and any other assistant or developer** working on this repository. Read it fully before changing code. It assumes no prior conversation history.

## 1. Project overview
**MT5 AI Scalping Intelligence (MASI)** is a read-only, multi-asset MetaTrader 5 trading-intelligence framework (Python package `scalpkit`, distribution `masi-mt5`). It analyses real MT5 candles with deterministic technical analysis and produces **conditional** trading plans with risk and eligibility checks.

**It is not an Expert Advisor and must never execute trades.**

Current phase: **Phases 1–4 complete (v0.4.0-alpha). Phase 4.1 (opportunity calibration) is implemented on `feature/phase-4.1-opportunity-calibration` (unreleased; historical calibration not done).** Phase 5 (Asset Behaviour Profiling) has not started and requires the maintainer's approval.

## 2. Architecture and module responsibilities
| Path | Responsibility |
|---|---|
| `src/scalpkit/mt5base/` | Read-only MT5 primitives: client with allow-list, broker-clock/timezone helpers, rate frames, timeframes, causal indicators, reference swings. Derived from the maintainer's mt5-gdrive (see `THIRD_PARTY_NOTICES.md`) |
| `src/scalpkit/providers/` | Interchangeable market-data providers: live MT5 (Windows, optional), saved snapshot, historical CSV, synthetic, remote-API placeholder. The engine only consumes their snapshot-shaped output |
| `src/scalpkit/adapter/` | `mt5_readonly` (allow-list + `order_calc_*`, deny-list), `symbols` (broker resolution), `specs` (contract specs, quotes, lots, calculators), `clock` (runtime verification), `candles`, `market` (hashed snapshot) |
| `src/scalpkit/core/` | `config` (packaged defaults + local overrides), `hashing`, `gaps` (gap classification; never fill candles), `atr` |
| `src/scalpkit/engines/` | `snd`, `swings`, `structure`, `snr`, `volatility`, `zone_groups`, `setups` (persistent setup lifecycle, entry types 1/2/3), `confluence`, `analysis` (multi-timeframe orchestration), runners |
| `src/scalpkit/decision/` | `plan` (entry/SL/TP/costs/money/eligibility), `lifecycle`, `diagnostics` (opportunity classes, reasons, funnel), `score` (Current Setup Score), `account` (kill switches) |
| `src/scalpkit/core/profiles.py` | trading profiles (A1 default; B, C experimental) × entry types; Profile A = the v0.4.0-alpha tag only |
| `src/scalpkit/research/` | offline replay, simulated fills, metrics, splits / holdout lock, benchmark, bootstrap, ablation (never live, never orders) |
| `src/scalpkit/report/` | text reports, SVG/HTML charts (**rendering only**, no analysis logic) |
| `src/scalpkit/demo.py` | offline synthetic demonstration |
| `src/scalpkit/cli.py` | command line (`masi` / `python -m scalpkit`) |
| `tests/` | offline tests (`fakes.py` fake MT5 module, `synth.py` synthetic candles) |

The data flow and the causality rules are described in `docs/architecture.md`.

## 3. Install and test
```bash
python -m venv .venv
# Windows: .\.venv\Scripts\activate    Linux/macOS: . .venv/bin/activate
pip install -e .            # add ".[live]" on Windows for live MT5 access
python -m unittest discover -s tests -t .
masi demo                   # offline synthetic demonstration
masi safety                 # read-only allow/deny lists
```
- The full suite must pass before every commit.
- Live commands (`market`, `clock`, `symbols`, `--provider mt5`) need Windows with a running, logged-in MT5 terminal. Never run them in CI or cloud sessions.
- **Cloud / Linux development** (Claude Code on the web, Codex, CI) uses the offline providers: `masi scalp --provider synthetic`, `--provider csv --source DIR`, or `--provider snapshot --source FILE`. MetaTrader5 is an optional extra (`.[live]`) and must never be required by tests.

## 4. Non-negotiable constraints
1. **Read-only MT5.** Never call or expose `order_send`, `order_check`, `positions_*`, `orders_*`, `history_*`, `login`, or any function outside the allow-list. Never add authentication, auto-trading, order management, grid, martingale or layering. Only `order_calc_margin` / `order_calc_profit` are allowed, as calculators. `tests/test_safety.py` and `tests/test_standalone.py` enforce this; never weaken them.
2. **No look-ahead.** At analysis time T, use only candles closed at T. Swings are usable only after their k right-side candles close. Higher-timeframe candles forming at T are excluded. Every new engine needs a candle-by-candle replay / prefix-invariance test (see `tests/test_snd_replay.py`, `tests/test_phase3_mtf.py`, `tests/test_phase4.py`).
3. **ATR-normalised thresholds** only, never fixed price distances. Keep the price-scaling invariance tests passing.
4. **Risk policy.** Do not change it without explicit approval:
   - reference balance USD 100, leverage 1:500, fixed lot 0.01;
   - default risk cap **2%**; 1% / 3% / 5% only as explicitly selected research scenarios; never raised automatically;
   - single entry, max one open position;
   - a trade whose estimated loss would breach the active floor is rejected; `EQUITY_NEAR_FLOOR` is advisory only;
   - execution checks (cost, net RR, spread, quote, trade mode) bind in both modes; profiles never override `risk.yaml`;
   - USD 50 realized-balance hard stop until the HWM reaches USD 300, then a persistent 25% trailing drawdown;
   - **never tighten a structural stop loss to satisfy the risk cap**;
   - **never fabricate targets**;
   - hard rejections always override scores;
   - the broker calculator is authoritative for money when available; otherwise use a labelled conservative estimate.
5. **Honesty.** Scores are provisional rankings, **not probabilities**. Synthetic replay results test the machinery, not edge; never present them as performance. Keep the research holdout locked until a configuration is frozen. Never claim profitability, accuracy or win rates without out-of-sample validation. Report NO TRADE when nothing qualifies, and never fabricate live opportunities. Public examples must be synthetic.
6. **Candles are never filled or interpolated.** Unexplained gaps break continuity.

## 5. Sensitive data handling
- Never commit or paste account numbers, balances, equity, credentials, tokens, `.env` files, local config overrides (`config/*.yaml`), `runs/`, `state/`, logs, raw broker datasets or live broker charts. `.gitignore` covers these; do not loosen it.
- Do not add personal names, emails or filesystem paths to code, docs, tests or commit metadata.
- Tests must use `tests/fakes.py` and the synthetic builders only.

## 6. Coding conventions
- Python ≥ 3.12 (CI: 3.12, 3.13), standard library `unittest`, no new runtime dependencies without approval.
- Deterministic code (no randomness without a fixed seed; no wall-clock dependence inside engines).
- Each engine module starts with a docstring that states its rules mathematically and lists its thresholds. Every threshold is configurable in `src/scalpkit/data/config/engine.example.yaml`.
- Separate immutable formation records from as-of lifecycle state.
- Rendering code must not contain analysis logic.

## 7. Regression testing requirements
- Run the full suite on every change. Add tests for new behaviour, plus a replay test for any new engine.
- Setup-lifecycle changes need BUY **and** SELL scenarios (`tests/scenarios.py` mirrors them) and a prefix-invariance check; optimisations need an equivalence test (`tests/test_phase41_research.py`).
- When a test encoded a verified bug, change it with a docstring explaining why, and keep baseline evidence (`scripts/baseline_compare.py` against `v0.4.0-alpha`).
- Do not delete or weaken existing tests, safety checks or trading filters to make tests pass.
- For packaging changes, also build the wheel and run `masi demo` from a clean virtual environment, as CI does.

## 8. Git conventions
- `main` is the published branch; work on feature branches (`feat/...`, `fix/...`, `docs/...`) and merge via pull request.
- Imperative commit subjects (e.g. "Add replay test for level lifecycle") with an explanatory body. No force pushes to `main`.
- Commit identity must not expose personal email addresses.

## 9. Documentation requirements
Update `README.md`, `CHANGELOG.md`, the CLI reference (`docs/cli.md`) and the relevant `docs/` page when behaviour, configuration or commands change. Clearly separate implemented from planned features.

## 10. Approval required (ask the maintainer first)
- Starting a new phase (next: Phase 5).
- Any architectural change (new layers, replacing engines, persistence formats, new external services or dependencies).
- Any change to risk policy, safety allow-lists, scoring weights presented as defaults, or public claims.
- Publishing releases or changing repository settings.

## 11. Future deployment
A Windows VPS, persistent MT5, a read-only REST API, an authenticated remote MCP server, remote scanning and mobile access are **designed but not implemented**: see `docs/FUTURE_DEPLOYMENT.md`. Do not implement any of them without approval.

## 12. Known limitations
See `README.md#known-limitations` and `docs/HANDOVER.md`. The main ones: no historical validation yet; commission unknown unless configured; candle spreads understate cost; session features are limited to the verified UTC range; the live window is about 500 candles; there is no news filter.
