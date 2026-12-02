# Changelog

All notable changes to MT5 AI Scalping Intelligence (MASI). Versions follow [PEP 440](https://peps.python.org/pep-0440/). The release tag is `v0.4.0-alpha`.

## [Unreleased] – Phase 4.1 opportunity calibration (branch `feature/phase-4.1-opportunity-calibration`)

No release tag. Profile A (the v0.4.0-alpha behaviour) is reproducible only from the tag
(`scripts/baseline_compare.py`). A1, the new default, is **not** identical to A; the differences below are intentional.

### Fixed (verified issues from the Phase 4.1 assessment)
- **Second-touch reset.** v0.4.0 recomputed confirmation from the latest tap, so a re-tap erased an earlier
  confirmation, and `CONFIRMED_PRICE_DEPARTED` was terminal. Setups are now persistent
  (`engines/setups.py`):
  - the confirmation survives departure and the second touch;
  - departure is a flag, and the confirmed second-touch pullback needs no new BOS.
- **Lifecycle bookkeeping.**
  - Distinct touches use a re-arm rule, so consecutive candles in the zone count as one touch.
  - The entry range and anchor are frozen at confirmation.
  - Consumption is reconstructed and there is no duplicate setup after a fill.
  - A confirming break later rejected revokes the confirmation; contradictory events invalidate the setup;
    terminal setups are never resurrected.
  - Setup IDs are stable across replay windows.
- **One departure rule** (`classify_position`) for the setup walk, confluence and the trade plan. v0.4.0
  measured departure on a different price and edge than the entry.
- **SELL spread counted twice.** The SELL target level no longer adds the spread; the spread is paid once on
  both sides. BUY figures are unchanged.
- **Costs labelled.** Slippage is set per order type, and commission is CONFIGURED or UNKNOWN (NOT_EVALUATED;
  never assumed zero).
- **Execution checks** (`COST_TOO_HIGH_VS_SL`, `NET_RR_BELOW_MINIMUM`, spread spike, quote, trade mode) now
  block `ENTRY_READY` in Market Intelligence mode too. They were account-only before.
- **Validity separated.** Technical validity, execution feasibility and account eligibility are reported
  separately on every plan.
- **Expiry.** A higher-timeframe zone is not born expired; explicit tapped and confirmed windows replace the
  M15-bar counts.

### Added
- **Risk policy:**
  - `RISK_WOULD_BREACH_FLOOR` rejects a trade whose estimated loss would reach the active floor;
  - `EQUITY_NEAR_FLOOR` is an advisory warning;
  - a 1% research scenario (`--risk-scenario low`, `research_scenarios_reduced`).
- **Entry types:** `SND_CONFIRMED_PULLBACK` (primary), and `SND_FRESH_FIRST_TOUCH` and `BREAKOUT_RETEST`
  (experimental, off by default).
- **Profiles:** A1 (default), B and C (experimental), selected with `--profile` / `--entry-types`.
- **Synthetic M1 candles** (`SEED:CUT:m1`).
- **Optional target policy:** `FIRST_MEANINGFUL` (default `NEAREST` unchanged).
- **Diagnostics:** 12 opportunity classes, the primary and all overlapping reasons, failed vs not-evaluated
  checks, a flat candidate record, a per-symbol explanation, and a run funnel.
- **Offline research framework** (`scalpkit.research`, `masi replay` / `masi ablate`): chronological replay,
  simulated fills, intrabar-ambiguity policies, cost scenarios, metrics by instrument / timeframe / session /
  regime / profile / entry type, 60/20/20 splits with a holdout lock, a seeded random-entry benchmark, block
  bootstrap, rejection attribution, single-factor ablation, checkpoint/resume and parallel workers.
- **Scripts:** `scripts/baseline_compare.py` (A vs A1) and `scripts/benchmark_replay.py`.
- **Docs:** setup lifecycle (state diagram), entry types, trading profiles, execution costs, replay and
  ablation, benchmarks, the Phase 4.1 assessment and implementation reports.

### Changed tests (documented)
- `test_departed_is_no_trade` now expects AWAITING_PULLBACK / WAIT. The old expectation encoded the verified
  terminal-departure bug; the "never actionable while departed" guarantee is kept.
- `test_single_entry_per_symbol` now runs in ACCOUNT_AWARE mode, where behaviour is unchanged. A new test
  covers the Market Intelligence behaviour (flag instead of reject).
- The demo / synthetic default pin moved from (2, 2094) to (2, 2468). Under A1 the old pin is an
  AWAITING_PULLBACK setup blocked by `COST_TOO_HIGH_VS_SL`, which now binds in Market Intelligence mode.
- 87 new tests (233 → 320). `tests/test_safety.py` and `tests/test_standalone.py` are unchanged.

## [0.4.0a0] – 2026-12-01 (release `v0.4.0-alpha`, pre-release)

### Standalone package and financial follow-up
- **Packaging**:
  - removed the private `mt5-gdrive` dependency; the minimum required read-only primitives were extracted into `scalpkit.mt5base` with provenance headers and `THIRD_PARTY_NOTICES.md` (no Drive, OAuth, scheduling or credentials; login branch removed);
  - default configuration packaged in the wheel (`scalpkit/data/config`) plus a new `init-config` command; runtime folders resolve from `MASI_HOME` or the working directory; `MASI_CONFIG_DIR` supported;
  - MIT license, `masi` console script, optional `live` extra for the Windows-only MetaTrader5 package.
- **Money calculations**:
  - the broker calculator result is **authoritative** for risk and margin when available; a > 5% mismatch uses the larger value; without the calculator a conservative estimate is used (+2% for cross-currency symbols), and the source is labelled on every plan;
  - money that counts against limits is rounded up to the cent and rewards down. This fixes a half-cent under-statement found by comparison with the broker calculator.
- **Providers and cloud readiness**:
  - `scalpkit.providers` (live MT5, saved snapshot, historical CSV with `asof` replay, synthetic, remote placeholder);
  - `--provider`, `--source` and `--asof` on `snd` / `analyze` / `scalp`;
  - MetaTrader5 only as the optional `live` extra;
  - `CLAUDE.md`, the `.claude/skills/` convention, and `docs/FUTURE_DEPLOYMENT.md` (design only).
- **Tooling and docs**:
  - CLI tests; standalone-package tests; offline CI on Windows and Linux with wheel build, clean-install and demo smoke tests;
  - `AGENTS.md`, CLI reference, handover and publishing procedure.

### Phase 4: trade planning, risk and eligibility
- **Entry and stop**:
  - entry engine: market / limit / confirmation-based, acceptable range, tick-rounded no-chase limit, required M5 confirmation and its timestamp, expiry, invalidation;
  - structural stop loss (zone distal, sweep extreme, protective swing) with an ATR/spread buffer, tick rounding away from the entry, broker minimum stop (only widens), never tightened to fit risk.
- **Targets and costs**:
  - structural TP1/TP2 and an optional higher-timeframe TP3, beyond both the entry and the current price; no fabricated targets;
  - costs: session/hour median vs live spread, slippage assumption, commission disclosed as unknown unless configured; gross and estimated net RR.
- **Money and account**:
  - money from broker tick values, with live verification via `order_calc_profit` / `order_calc_margin` (calculation only);
  - kill switches: performance balance net of cash flows, persistent high-water mark, $50 hard stop, 25% trailing drawdown;
  - Market Intelligence vs Account-Aware modes, explicit research risk scenarios, single-entry and position-limit rules.
- **Lifecycle and score**:
  - setup lifecycle (POTENTIAL … ENTRY_READY / REJECTED / EXPIRED / INVALIDATED) with validated transitions and an evidence trail;
  - provisional Current Setup Score; hard rejections are independent of the score.
- **Tooling**: trade-plan chart layer, `scalp` and `demo` commands, offline synthetic demonstration.

### Phase 3: support/resistance, market structure, confluence
- Causal swing-cluster levels with lifecycle (touch, sweep & reclaim, close break, false breakout, retest/role reversal), previous-day and UTC-verified session levels.
- Internal/external structure, close-confirmed BOS/CHoCH, wick-only sweeps, displacement, acceptance and significance.
- Volatility regimes, tick-volume anomalies, session-aware spread assessment.
- Non-destructive zone grouping and congestion detection; gap-assisted departure policy.
- Timestamp-safe multi-timeframe alignment; 7-family confluence with setup states.
- Layered SVG and interactive HTML charts; `analyze` command.

### Phase 2: supply & demand
- ATR-normalised RBR/DBR/DBD/RBD detection with immutable formations and an as-of lifecycle.
- Reaction events for future profiling.
- Gap classifier (weekend, holiday, recurring/short session breaks, unexplained; never filled) and a history-sync wait for newly selected symbols.
- Market Intelligence vs preliminary-eligibility split; three-part broker clock status; `snd` command.

### Phase 1: market data foundation
- Read-only MT5 adapter: pipeline allow-list + calculator functions, explicit deny-list, no login.
- Runtime broker clock verification; deterministic symbol resolution; contract specs; live quotes; closed/forming candles; hashed snapshots.
- `market`, `clock`, `symbols`, `verify-snapshot`, `safety` commands.
