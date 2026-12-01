# Phase 2: Supply & demand detection (public summary)

## Rules (ATR14 of the timeframe; closed candles; per continuous segment)
- **Candles.** Base: body/range ≤ 0.5 and range ≤ 1.0·ATR(prev). Leg: body/range ≥ 0.6 and range ≥ 1.0·ATR(prev).
- **Pattern.** Leg-in (net ≥ 1 ATR over ≤ 3 candles) → maximal run of 1–5 base candles (total ≤ 1.5 ATR) → leg-out (≤ 3 candles, a leg candle, a close beyond the base, departure ≥ 2 ATR, no close beyond distal). Types RBR/DBR = demand, DBD/RBD = supply.
- **Boundaries.** Proximal = base body edge (wick if the body width is < 0.25 ATR). Distal = base and first-departure extreme. Width ≤ 1.5 ATR.
- **Formation is immutable.** It is created only at the close of the confirmation candle.
- **Lifecycle (as of a candle).**
  - Visits are counted only after a close ≥ 0.5 ATR away.
  - States: FRESH / TESTED / EXHAUSTED (3+ visits).
  - Sweeps are wick-only.
  - Invalidation: a close ≥ 0.1 ATR beyond distal.
  - Expiry by age.
- **Reaction events.** SUCCESS (+1 ATR before a failing close), FAIL, AMBIGUOUS_SAME_BAR (counted as failure), TIMEOUT, PENDING. MFE/MAE and time to reaction are recorded for future profiling.
- **Gap classifier.** Weekend, holiday-extended weekend, possible holiday, short closure, recurring session break (learned only from earlier occurrences), unexplained. Only some kinds keep continuity, and candles are never filled.

## Validation
- **Regression tests** for:
  - all pattern types and rejection cases;
  - confirmation timing;
  - incomplete and missing candles;
  - the full lifecycle;
  - overlapping and duplicate zones;
  - price-scaling invariance.
- **Candle-by-candle replay.** At every candle, the prefix analysis equals the full series as of that candle. Formations are immutable, and resolved events never change.
- **Live read-only detection** on 14 instruments × 4 timeframes. Charts were reviewed visually by the maintainer. **Visual agreement is not an accuracy measurement.**
- **Live investigation.** An apparent multi-week gap turned out to be a terminal history-sync artefact on first symbol selection. It was fixed with a history-stabilisation wait and unexplained-gap flags.
