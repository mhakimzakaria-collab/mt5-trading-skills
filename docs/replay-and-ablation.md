# Offline replay, ablation and benchmarks (Phase 4.1 P4)

Source: `src/scalpkit/research/` (`config.py`, `replay.py`, `fills.py`, `evaluate.py`, `ablation.py`).
Tests: `tests/test_phase41_research.py`. Everything here is **offline and read-only**: snapshot, CSV and
synthetic providers only (`--provider mt5` is refused). Nothing places orders.

```bash
masi replay --provider synthetic --source 2:2600 --workers 4          # replay + simulated fills + report
masi replay --config my-research.json --out runs/research/my-run      # reproducible config, resumable
masi ablate --provider synthetic --source 2:2600 --workers 4          # all single-factor ablations
masi ablate --provider synthetic --source 2:2600 --compare            # profiles A1/B/C, entry types 1/2/3
masi replay --provider csv --source path/to/csv-dir --symbols XAUUSD,EURUSD
python scripts/baseline_compare.py                                    # Profile A (v0.4.0-alpha tag) vs A1
python scripts/benchmark_replay.py                                    # before / after optimisation timing
```

## Replay
- **Chronological.** Every `stride_bars` closed M5 candles after `warmup_bars`, the full pipeline runs as of
  time T. Analysis uses only candles closed at or before T (`analysis.align`), including every higher timeframe.
- **Live-equivalent lookback (M-3, default `lookback: live`).** Each step sees the candle windows the live
  provider would have fetched at T: the last N closed candles per timeframe from `engine candles.bars` (D1
  300, the others 500). `masi market` fetches N + 1 bars and drops the forming one.
  - `lookback: full` keeps every candle up to T. It is a research mode, and its cost grows with history.
  - `{"bars": {"M5": 1000}}` is a custom window. Unlisted timeframes keep the live count. Every count must be
    at least `MIN_LOOKBACK` (100; D1 30), so indicator warm-up and zone / structure history are never starved.
  - **Disclosure:** a step whose data holds fewer closed candles than the window records `lookback_short`
    (timeframe → available count). The run reports `snapshot_meta.lookback` (mode, bars, number of short
    steps, by timeframe). Those steps saw less context than live would have.
  - **Setup evidence across the window edge:** the setup engine's evidence warm-up and unknown-cycle blocking
    apply (`snd-setup-lifecycle.md`), so a window never invents a setup from truncated candles.
  - **CLI:** `masi replay --lookback live|full|M5=1000,M15=800`. The lookback is part of the checkpoint
    fingerprint.
  - **Tests:** `tests/test_phase41_corrective_replay.py` covers equivalence with the live pipeline on the same
    windows, full-mode equivalence, no future candles in any timeframe's window, prefix invariance,
    serial = parallel, validation, and no resurrection across consecutive steps.
  The quote is rebuilt from that M5 candle (bid = close, ask = close + candle spread).
- **Per step and per candidate**, it records: entry type, setup ID, states, opportunity class, primary reason,
  binding / advisory / not-evaluated checks, executable order prices, expiry, zone timeframe, score, and the
  M15 regime.
- **Signals.** The first `ENTRY_READY` per setup is the signal (single entry). Account-aware runs also
  require `trade_eligibility == ELIGIBLE`. Plans superseded by the single-entry rule and cross-type duplicates
  (`duplicate_of`, see `snd-setup-lifecycle.md`) never become signals, so one opportunity gives at most one
  simulated fill.
- **Reproducible.** The config is one JSON dict (defaults in `research/config.py`). Its hash is written into
  every report and checkpoint.
- **Resumable, never stale (M-1).** Per-step records go to `replay_steps.jsonl`. The first line holds the
  **checkpoint fingerprint** (`research/integrity.py`). A rerun resumes only when every component matches:
  - checkpoint schema version;
  - dataset content hash (SHA-256 of the candle rows of every symbol and timeframe used);
  - code (package version + SHA-256 of every `scalpkit` source file);
  - effective engine / risk configuration hash, after profile resolution, overrides and local config files;
  - profile and effective entry types;
  - execution assumptions (mode, risk scenario, fill policy, cost scenarios, slippage fraction);
  - replay settings (provider, symbols, warm-up, stride, window, lookback, engine overrides);
  - split fractions.

  Otherwise the run stops with the list of differing components. Results from other code, data or
  configuration are never reused. A torn last line (an interrupted write) is dropped and recomputed. Serial,
  parallel and resumed runs give identical steps (`tests/test_phase41_corrective_research.py`).

## Metrics
Each cost scenario reports:

- signals, fills, fill rate, cancellations, position-limit skips;
- wins / losses, win rate, expectancy (R), total R, profit factor, maximum drawdown (R);
- net money, average holding time, exit reasons, ambiguous candles.

These are grouped by **instrument, zone timeframe, session, regime, profile, entry type and split**.
Sessions use raw broker hours shifted by the snapshot's offset when it is known, otherwise raw hours (disclosed).
Groups with fewer than 30 trades carry a sample warning.

## Research controls
- **Splits.** 60 / 20 / 20 chronological train / validation / holdout, by evaluation time.
- **Holdout registry (H-2).** Holdout metrics are withheld unless `unlock_holdout: true` **and** the shared
  holdout registry agrees.
  - **Location:** `$MASI_HOLDOUT_REGISTRY` if set, otherwise `~/.masi/research/holdout_registry.json`. It is
    per user, outside the repository and independent of output directories, checkpoint locations,
    configuration names and experiment names.
  - **What is recorded:** the first unlock records the frozen configuration hash, per-symbol data
    fingerprints and timeframes, and the holdout period. The frozen hash covers every key except run
    mechanics and reporting (`workers`, `checkpoint`, `unlock_holdout`, `benchmark`, `bootstrap`) and names
    (`name`, `experiment`, `label`, `notes`).
  - **What is refused:** a later unlock by a **different** frozen configuration, when it shares a symbol whose
    holdout period overlaps a recorded one. Shifting the split fractions does not escape this. For synthetic
    data a refusal also needs identical candle content, because seeds share names and timestamps. The same
    frozen configuration may read its holdout again.
  - **Atomic updates:** an exclusive lock file serialises updates, so concurrent unlocks cannot both succeed. A
    lock left by a crashed process is broken after 120 s. Each report states the registry used, and a
    `holdout_decision.json` receipt is written to the output directory.
  - **Lifecycle:** the registry grows by one entry per first unlock. To start a genuinely new study, use new
    (later) data. Do not edit the registry.
  - **Limitations:** this is a research-governance safeguard against *accidental* holdout reuse, **not** a
    tamper-proof security boundary. Deleting or editing the file, or pointing `MASI_HOLDOUT_REGISTRY`
    elsewhere, defeats it. It must never be committed (it lives outside the repository). The test suite
    redirects it to a temporary file.
- **Random-entry benchmark (seeded).** For every real trade: random market entries at evaluation times of the
  same symbol and split, in a random direction, with the same stop and target distances, costs and intrabar policy.
- **Block bootstrap (seeded).** A moving-block bootstrap of the R series gives 90% intervals for expectancy and
  profit factor, plus P(expectancy ≤ 0).
- **Cost scenarios.** `base` (commission UNKNOWN, excluded) and `stressed` (1.5× spread, 2× slippage,
  7 per lot commission). Signals come from the base evaluation; the scenarios change the fills.
- **Intrabar sensitivity.** The same signals under CONSERVATIVE / OPEN_DISTANCE / M1 / OPTIMISTIC.
- **Rejection attribution.** Every failed binding check is counted, overlaps included. **Sole blockers** are
  candidates failing exactly one binding check: the checks whose relaxation would change the outcome.
  Advisory failures and not-evaluated checks are counted separately.

## Ablation and comparison
`research/ablation.py::FACTORS` holds single-factor variants of the base profile: extra confirmation types,
an unbounded pullback limit, reconfirmation, no revocation, confirmed window 60 / 240 minutes, rearm 0.3 /
0.8 ATR, the FIRST_MEANINGFUL target policy, minimum net RR 1.2, and cost share 0.25 / 0.35. Each variant
changes exactly one factor. Comparisons use train + validation only.

## Dataset requirements for real calibration (not available in the cloud environment)
- **Instruments:** all 14 (XAUUSD, XAGUSD, EURUSD, GBPUSD, USDJPY, AUDUSD, USDCHF, USDCAD, NAS100, US30,
  SPX500, GER40, WTI, BRENT).
- **Timeframes:** M1 (for profile C and M1 ambiguity resolution), M5 (walk / entry), M15, M30, H1, D1.
- **History:** at least 12 months, preferably 24+, covering several volatility regimes, every session and
  DST transitions.
- **Per candle:** open, high, low, close, tick volume and spread (points), all on broker server time.
- **Metadata:** the broker clock offset history (sessions), symbol specifications (tick size, tick value,
  contract size, volume limits, stops level), and real commission per lot.
- **Format:** the CSV provider layout (`docs/cli.md`), or saved snapshots. No credentials, account numbers or
  personal paths in the data.

Until such data is analysed, **no profile or threshold is calibrated** and no profitability claim is made.
Synthetic results show that the machinery works, nothing more.
