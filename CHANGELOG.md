# Changelog

All notable changes to MT5 AI Scalping Intelligence (MASI). Versions follow [PEP 440](https://peps.python.org/pep-0440/). The release tag is `v0.4.0-alpha`.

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
