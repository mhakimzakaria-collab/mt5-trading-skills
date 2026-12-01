# Phase 3: Support/resistance, structure, volatility, confluence (public summary)

## Rules
- **Swings**: fractal with k candles each side, usable only from the close of candle i+k. Identical to the reference implementation `scalpkit.mt5base.swings_ref`, and tested for equality.
- **S/R levels.**
  - A second confirmed swing within 0.35 ATR confirms a level; the band is ≥ 0.15 ATR.
  - Lifecycle: TOUCH, SWEEP_RECLAIM (wick only), BREAK (close ≥ 0.25 ATR), FALSE_BREAKOUT (≤ 2 candles), ACCEPTED (2 closes), RETEST → FLIPPED (role reversal), FLIP_FAILED, expiry.
  - Strength: reactions, reaction size, timeframe, role reversal and recency, 0–100. It is a ranking.
- **Daily and session levels.** PDH/PDL come only from closed D1 candles. Session highs/lows (Asia/London/New York, DST-aware) use only candles whose UTC time is verified.
- **Structure.**
  - Internal (k = 2, ≥ 0.5 ATR) and external (k = 5, ≥ 1.5 ATR).
  - BOS/CHoCH need a candle close ≥ 0.1 ATR beyond the swing. Wick-only events are liquidity sweeps or unconfirmed penetration.
  - Acceptance: 2 closes.
  - Significance: external breaks are PROVISIONAL → SIGNIFICANT or FAILED.
- **Volatility.**
  - Regime from ADX, ATR14/ATR100 and Bollinger-bandwidth percentile.
  - Tick-volume robust z-scores.
  - Spread vs session/hour medians, with INSUFFICIENT_DATA when samples are thin.
- **Zone groups.** Same-side zones within 0.25 ATR are linked into groups with relations OVERLAP / NESTED / ADJACENT. Original records are untouched. Opposing overlaps are reported as congestion and never merged.
- **Gap-assisted departures** are classified. By default their departure score excludes the gap's contribution.
- **Multi-timeframe.** One analysis time T; every timeframe uses only candles closed at T. Conflicts are listed, never forced into one bias.
- **Confluence.** Seven families, each counted once. Setup states: POTENTIAL / TAPPED / CONFIRMED / CONFIRMED_PRICE_DEPARTED / NOT_NEAR. No BUY/SELL in this phase.

## Validation
- **Replay and prefix invariance**: structure and levels at every candle or every third candle, volatility, and the full multi-timeframe pipeline.
- **Future values cannot leak**: altering future higher-timeframe candles leaves the result unchanged.
- **Scaling invariance.**
- **Live read-only analysis** on all 14 instruments.
- **Classifier issues found live, now fixed**: a holiday early close was breaking indicator continuity, and an unmapped gap kind.
