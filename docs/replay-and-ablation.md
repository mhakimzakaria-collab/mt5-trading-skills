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
  The quote is rebuilt from that M5 candle (bid = close, ask = close + candle spread).
- **Per step and per candidate**, it records: entry type, setup ID, states, opportunity class, primary reason,
  binding / advisory / not-evaluated checks, executable order prices, expiry, zone timeframe, score, and the
  M15 regime.
- **Signals.** The first `ENTRY_READY` per setup is the signal (single entry). Account-aware runs also
  require `trade_eligibility == ELIGIBLE`.
- **Reproducible.** The config is one JSON dict (defaults in `research/config.py`). Its hash is written into
  every report and checkpoint.
- **Resumable.** Per-step records go to `replay_steps.jsonl`. A rerun resumes from them, and a checkpoint
  written under a different evaluation config is refused.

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
- **Holdout lock.** Holdout metrics are withheld unless `unlock_holdout: true`. The first unlock writes
  `holdout.lock.json` with the full config hash; a later unlock with a different config is **refused**. The
  holdout can be read once per frozen configuration and cannot be used for tuning.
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
