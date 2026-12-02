# Changelog

All notable changes to MT5 AI Scalping Intelligence (MASI). Versions follow [PEP 440](https://peps.python.org/pep-0440/). The release tag is `v0.4.0-alpha`.

## [Unreleased] – Phase 4.1 opportunity calibration (branch `feature/phase-4.1-opportunity-calibration`)

No release tag. Profile A (the v0.4.0-alpha behaviour) is reproducible only from the tag
(`scripts/baseline_compare.py`). A1, the new default, is **not** identical to A; the differences below are intentional.

### Final SND entry-integrity correction
Report: `docs/phase-reports/phase-4.1-entry-integrity.md`. Validated code commit `9aa47cc`.

- **Type 2 entries stay on the original touched zone.** The zone touched at the first touch keeps the setup's
  identity, touch evidence and structural stop anchor. The frozen entry range is that zone intersected with
  overlapping, non-EXHAUSTED members present at the first touch; otherwise the touched zone. Zones that join
  later (bridges, adjacent higher-timeframe zones) are context only; the range never moves to an untouched
  zone or widens. Later touches count only at the touched zone's edge. If the touched zone is broken, expires
  or becomes EXHAUSTED before the entry, the setup ends with an explicit reason and no zone is substituted.
  Plans show `touched_zone_id` and `touched_zone_range`.
- **EXHAUSTED zones never anchor a default A1 entry.** They stay in context, structure, grouping, confluence and
  diagnostics. `setup.exhausted_entry_anchor` (default `false`) is experimental, not approved, and flags any
  entry it allows.
- Type 1 and Type 3, the risk policy, cost thresholds, single-entry policy and read-only adapter are unchanged.
- **Intended effect:** fewer ENTRY_READY signals. In the synthetic rolling study, distinct ENTRY_READY setups go
  from 4 to 2 (seed 4: the flagged merge case; seed 7: an EXHAUSTED H1 zone). No resurrection or duplicate.
- `scripts/check_snapshot_candles.py`: read-only closed-candle validation of a saved snapshot against its own
  observation time; used by the updated live-validation runbook (explicit blockers, per-scan symbol tables,
  evidence privacy review).
- **Tests:** 373 to 401 (28 added); none removed or weakened.

### Corrective checkpoint (findings of the Phase 4.1 acceptance review)
Report: `docs/phase-reports/phase-4.1-corrective-checkpoint.md`. Review: `docs/phase-reports/phase-4.1-acceptance-report.md`.

- **H-1, no setup resurrection from group membership changes.** Setups were reconstructed from the zones active
  *now*, so a zone expiring, breaking, joining, splitting or merging rewrote the setup history, and a consumed
  setup could reappear as a new first touch. The setup walk now uses each zone's own usable period
  `[confirmation close, end)` at every historical time (historical membership only, never future membership).
  - Persistent setup identity is separate from the mutable group identity. A setup follows its zones through
    group changes; `current_group_id` only says where it is displayed.
  - Merges keep the older live setup; the other ends EXPIRED with `merged_into`.
  - A re-arm ledger of ended setup regions: a new setup in that price region needs a close at least `rearm_atr`
    beyond it (new market evidence). It is a region rule, not a global ban.
  - Rolling windows: when zones predate the window, no new setup starts until the evidence warm-up has passed,
    and the truncation is disclosed (`history_truncated`, `setup_walk_note` in `masi scalp --json`).
- **H-2, shared holdout registry.** The holdout lock lived in each run's output directory and could be
  bypassed by changing the directory, the configuration, the checkpoint location or the experiment name. It is
  now one registry per user outside the repository (`$MASI_HOLDOUT_REGISTRY`, else
  `~/.masi/research/holdout_registry.json`), keyed by dataset content fingerprints, instruments and timeframes,
  and holdout bounds. Updates are atomic (exclusive lock file + `os.replace`). It is a research-governance
  safeguard, not a tamper-proof security boundary.
- **M-1, checkpoint fingerprint.** Resume requires the same schema version, dataset content hash, code version
  and source hash, effective configuration, profile and entry types, execution assumptions, replay settings
  (including lookback) and split fractions. A stale checkpoint is refused with the list of differing parts.
- **M-2, cross-entry-type de-duplication.** One touch cycle of one zone region yields one executable setup:
  earliest consumption wins, ties by priority `SND_CONFIRMED_PULLBACK`, `BREAKOUT_RETEST`,
  `SND_FRESH_FIRST_TOUCH`. The duplicate keeps its per-type statistics, is marked `duplicate_of` and fails the
  technical check `DUPLICATE_OPPORTUNITY`; replay never fills it.
- **M-3, live-equivalent replay.** `lookback: live` (default) gives each step the live provider's windows (the
  last N closed candles per timeframe); `full` and custom windows (`--lookback M5=1000`) remain. Short history is
  disclosed per step and per run, never silently truncated. Per-step cost no longer grows with history
  (`docs/benchmarks.md`).
- **L-1.** `plan.max_chase_atr` is formally deprecated: an override prints a migration warning pointing to
  `setup.pullback_limit_max_atr` and is never mapped silently.
- **L-2.** The packaged example configs carry `config_schema: 2`. A local `config/<name>.example.yaml` copied by
  an older version is refused with the missing keys and migration steps; user files are never modified.
- **L-3.** Profile C: the live-window lookback bounds the M1 walk to 500 candles (measured: C costs the same per
  step as A1 in live mode); the M1 limitation is documented. No rewrite.
- **Live-validation tooling:** `docs/live-validation-runbook.md` and `scripts/live_compare.py` (sanitized
  comparison and consecutive-scan continuity check). Tested on synthetic data only; **live validation has not
  been run.**
- **Tests:** 320 to 373 (53 added); none removed or weakened.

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
