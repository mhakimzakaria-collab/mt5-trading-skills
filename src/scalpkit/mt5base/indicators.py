# Derived from mt5-gdrive (same maintainer; MIT), commit b77e6f9, file src/mt5_gdrive/analysis/indicators.py.
# Modifications for MASI: none (verbatim).
# See THIRD_PARTY_NOTICES.md.
"""Causal, segment-aware technical indicators.

Every value at row t uses only rows <= t of the *same segment* (see quality.py):
no centred windows, no future data, and no window ever spans an unexplained gap
or an invalid candle. Rows inside a warm-up period are NaN, never extrapolated.

Definitions (documented in docs/ANALYZER.md):
* EMA(n): exponential, alpha = 2/(n+1), first value after n bars.
* TR, ATR(n): Wilder RMA (alpha = 1/n) seeded with the SMA of the first n TRs.
* +DI/-DI/ADX(n): Wilder (1978); ADX = RMA of DX, first value after 2n-1 bars.
* Bollinger bandwidth: (upper - lower) / middle = 2 * k * stdev(n, ddof=0) / SMA(n).
* ATR ratio: ATR(short) / ATR(long).
* ATR%: ATR / close (price-level neutral; gold roughly doubled over the dataset).
* Volatility / bandwidth percentile: rank of the current ATR% (or Bollinger
  bandwidth) among the trailing ``vol_percentile_window`` rows (current row
  included, nothing after it; needs at least half the window of valid values).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

INDICATOR_COLUMNS = ["ema_fast", "ema_slow", "atr", "atr_long", "atr_ratio", "atr_pct", "plus_di", "minus_di",
                     "adx", "bb_bandwidth", "vol_percentile", "bbw_percentile", "ema_fast_slope_atr"]


def _rma(x: pd.Series, n: int) -> pd.Series:
    """Wilder RMA seeded with the SMA of the first n valid values (per call = per segment)."""
    x = x.astype(float)
    valid = x.notna().to_numpy()
    if valid.sum() < n:
        return pd.Series(np.nan, index=x.index)
    first = int(np.argmax(valid))
    seed_pos = first + n - 1
    z = pd.Series(np.nan, index=x.index)
    z.iloc[seed_pos] = x.iloc[first:seed_pos + 1].mean()
    z.iloc[seed_pos + 1:] = x.iloc[seed_pos + 1:]
    return z.ewm(alpha=1.0 / n, adjust=False, ignore_na=True).mean().where(np.arange(len(x)) >= seed_pos)


def _segment_indicators(g: pd.DataFrame, a: dict) -> pd.DataFrame:
    h, l, c = g["high"], g["low"], g["close"]
    pc, ph, pl = c.shift(1), h.shift(1), l.shift(1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    tr.iloc[0] = h.iloc[0] - l.iloc[0]
    up, down = h - ph, pl - l
    pdm = np.where((up > down) & (up > 0), up, 0.0)
    mdm = np.where((down > up) & (down > 0), down, 0.0)
    pdm = pd.Series(pdm, index=g.index).where(ph.notna())
    mdm = pd.Series(mdm, index=g.index).where(ph.notna())
    n = a["adx_period"]
    atr_n = _rma(tr.iloc[1:].reindex(g.index), n) if len(g) > 1 else pd.Series(np.nan, index=g.index)
    atr = _rma(tr, a["atr_period"])
    atr_long = _rma(tr, a["atr_long_period"])
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = 100 * _rma(pdm, n) / atr_n
        mdi = 100 * _rma(mdm, n) / atr_n
        dx = 100 * (pdi - mdi).abs() / (pdi + mdi)
    adx = _rma(dx.replace([np.inf, -np.inf], np.nan), n)
    ef = c.ewm(span=a["ema_fast"], adjust=False, min_periods=a["ema_fast"]).mean()
    es = c.ewm(span=a["ema_slow"], adjust=False, min_periods=a["ema_slow"]).mean()
    bp = a["bb_period"]
    mid = c.rolling(bp, min_periods=bp).mean()
    sd = c.rolling(bp, min_periods=bp).std(ddof=0)
    L = a["slope_lookback"]
    out = pd.DataFrame(index=g.index)
    out["ema_fast"] = ef
    out["ema_slow"] = es
    out["atr"] = atr
    out["atr_long"] = atr_long
    out["atr_ratio"] = atr / atr_long
    out["atr_pct"] = atr / c
    out["plus_di"] = pdi
    out["minus_di"] = mdi
    out["adx"] = adx
    out["bb_bandwidth"] = 2 * a["bb_std"] * sd / mid
    out["ema_fast_slope_atr"] = (ef - ef.shift(L)) / (L * atr)
    return out


def compute_indicators(frame: pd.DataFrame, a: dict) -> pd.DataFrame:
    """Return indicator columns aligned to ``frame`` (rows that are not usable get NaN)."""
    out = pd.DataFrame(np.nan, index=frame.index, columns=INDICATOR_COLUMNS)
    use = frame["usable"].to_numpy(dtype=bool)
    if not use.any():
        return out
    u = frame.loc[use, ["segment_id", "high", "low", "close"]]
    parts = [_segment_indicators(g, a) for _, g in u.groupby("segment_id", sort=False)]
    ind = pd.concat(parts).reindex(u.index)
    # The volatility percentile ranks real ATR% measurements of earlier segments too (they are genuine
    # values, not interpolations), but only rows that were usable; it never looks forward.
    w = a["vol_percentile_window"]
    ind["vol_percentile"] = ind["atr_pct"].rolling(w, min_periods=max(w // 2, 2)).rank(pct=True)
    ind["bbw_percentile"] = ind["bb_bandwidth"].rolling(w, min_periods=max(w // 2, 2)).rank(pct=True)
    out.loc[u.index, ind.columns] = ind
    return out[INDICATOR_COLUMNS]
