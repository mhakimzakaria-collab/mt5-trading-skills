# MASI handover (v0.4.0-alpha)

A sanitized, self-contained handover for any developer or AI assistant (Claude Code, ChatGPT, OpenAI Codex). Read `AGENTS.md` for the binding rules.

## 1. State of the project
- **Phases complete**: 1 (MT5 connectivity and data), 2 (supply & demand), 3 (S/R, structure, volatility, confluence), 4 (entry, exit, risk, setup scoring), plus standalone packaging.
- **Next phase**: 5, Asset Behaviour Profiling. Not started; needs the maintainer's approval.
- **Nature of the software**: research software, strictly read-only. There is no order execution, scores are provisional rankings (not probabilities), and no profitability is claimed.

## 2. Clone, install, test, demo
```bash
git clone https://github.com/mhakimzakaria-collab/mt5-trading-skills.git
cd mt5-trading-skills
python -m venv .venv
# Windows: .\.venv\Scripts\activate      Linux/macOS: . .venv/bin/activate
pip install -e .                 # Windows live use: pip install -e ".[live]"
python -m unittest discover -s tests -t .
masi demo                        # synthetic, offline
masi init-config                 # copy default configuration to ./config for editing
```
- **Live use** (Windows only): install MetaTrader 5, log in (a demo account is recommended), keep the terminal open, then run `masi market`, `masi analyze --chart`, `masi scalp --chart` or `masi scalp --mode account`.
- **Never** enter credentials anywhere: MASI attaches to the running terminal.

## 2a. Cloud development readiness
- **Engine is separate from data sources.** The analysis engine is separated from data acquisition by `scalpkit.providers`: live MT5, saved snapshot, historical CSV, synthetic, and a remote placeholder.
- **MT5 is optional.** MetaTrader5 is an optional extra (`.[live]`), imported lazily only by the live provider. A subprocess test runs a full plan with any MetaTrader5 import forced to fail.
- **Verified clean environments.** A fresh checkout installs and runs the offline suite and the demo with no access to the maintainer's PC. This is verified by GitHub Actions on Linux and Windows runners and by clean virtual environments.
- **Instructions for agents.** `AGENTS.md` (all assistants) and `CLAUDE.md` (Claude Code, including web / cloud and mobile) describe the cloud workflow. Repository skills go in `.claude/skills/` (convention only; none implemented yet).
- **Future deployment.** The VPS, persistent MT5, read-only REST API, authenticated remote MCP and mobile access are documented in `docs/FUTURE_DEPLOYMENT.md`. **Not implemented.**

## 3. Architecture (original vs standalone)
- **During Phases 1–4** the read-only client, timezone primitives and indicators came from a separately hosted pipeline package owned by the maintainer.
- **For v0.4.0-alpha** only the required primitives were extracted into `scalpkit.mt5base`. Provenance is recorded in `THIRD_PARTY_NOTICES.md`. Drive, OAuth, scheduling, storage and credentials were left out, and the login branch was removed.
- The package installs and tests with **no private dependency**. Defaults ship inside the wheel (`scalpkit/data/config`).
- Details: `docs/architecture.md`.

## 4. Validation summary (as of this release)
- **Offline suite**: the full test suite passes against an editable install and against a built wheel in clean virtual environments (Python 3.12 and 3.13). It includes candle-by-candle replay and prefix invariance for every engine and for trade plans, multi-timeframe look-ahead tests, price-scaling invariance, read-only enforcement and a CLI smoke test.
- **Live read-only validation**: on a demo account across all 14 instruments, in both modes. At the time of the run no setup was entry-ready, so the result was NO TRADE / WAIT. The engine reports this rather than loosening rules.

## 5. Monetary calculation discrepancy (investigated)
- **Observation.** Comparing MASI's monetary risk with the broker calculator (`order_calc_profit`) across 28 live plans showed a maximum difference of 2.3%.
- **Affected scope.** Only one index CFD was affected (4 plans); every other instrument matched to the cent.
- **Cause.** The stop distances produced exact half-cent amounts (e.g. 0.445). Binary floating point stored them fractionally below the half-cent, so MASI's nearest-cent rounding went down while the broker rounded up. MASI therefore under-stated risk by at most USD 0.005 per plan. It was **not** caused by tick value, currency conversion or spread.
- **Eligibility impact.** None of the 28 plans changed eligibility. In principle, an under-statement of up to half a cent could matter only if the risk sat within half a cent of the cap.
- **Fix.**
  - Money that counts against limits (risk, cost, margin) is now rounded **up** to the cent, and rewards **down**.
  - The broker calculator result is **authoritative** whenever it is available. If it disagrees with the estimate by more than 5%, the larger value is used.
  - Without a calculator, a conservative estimate is used, with +2% for cross-currency symbols.
  - Every plan states `risk_money_source` / `margin_source` (verified vs estimated). Tests cover all of this.

## 6. Security and privacy
- **Repository history and contents.** The public repository has its own sanitized history. It contains no account identifiers, balances, equity, credentials, tokens, private configuration, snapshots, logs, raw broker datasets, live broker charts or personal paths. Commit identity uses a GitHub noreply address.
- **Ignored outputs.** `.gitignore` excludes `runs/`, `state/`, local `config/*.yaml`, `.env*` and credential patterns.
- **Publishing updates.** Follow `docs/PUBLISHING.md`. `scripts/export_public.py` copies only allow-listed files and scans them before any commit.

## 7. Remaining limitations
- No historical validation yet: detection accuracy, weights and thresholds are provisional.
- Commission is unknown unless configured. Slippage is assumed. Broker candle spreads understate cost.
- Session features are limited to the verified UTC range of the broker clock (the DST calendar may stay unverified).
- The live window is about 500 candles per timeframe. There is no holiday calendar (closures are classified by duration).
- Open positions are declared in config, because position and deal queries are blocked by design.
- There is no economic-news filter yet (news status is always `UNAVAILABLE`).
- Entry-ready setups are rare by design.

## 8. Proposed Phase 5 roadmap (Asset Behaviour Profiling), pending approval
1. **History store.** A deeper read-only history (6–12 months, M5–H1 per instrument) in a local, gitignored store, validated with the gap classifier.
2. **Replay runner.** Reuse the existing candle-by-candle harness to emit zone, level, structure and plan events using only information available at each step.
3. **Event statistics** per symbol × timeframe × session (UTC-verified only) × regime: zone reaction and failure rates, fresh vs retested, MFE/MAE, time to reaction, breakout-retest success, false-breakout rate, spread/ATR, and gross/net RR of hypothetical structural trades.
4. **Bias controls.** De-clustering of overlapping events, a block bootstrap by trading day, Wilson intervals, effective sample size, placebo levels (lift over random) and frozen definitions with out-of-sample windows.
5. **Asset Behaviour Score.** Kept separate from the Current Setup Score, with `INSUFFICIENT_SAMPLE` flags. No probabilities without calibration.
6. **Scan command.** A `scan` command ranking instruments by Asset Behaviour Score and current opportunities. Claude Code skills follow in Phase 6.
