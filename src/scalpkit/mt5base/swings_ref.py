# Derived from mt5-gdrive (same maintainer; MIT), commit b77e6f9, file src/mt5_gdrive/analysis/swings.py.
# Modifications for MASI: none (verbatim); used as the reference implementation in tests.
# See THIRD_PARTY_NOTICES.md.
"""Confirmed swing highs / lows and market structure, strictly causal.

A fractal swing high at pivot bar i (k bars each side) can only be known once bar
i+k has CLOSED. It is therefore recorded on row i+k ("confirmation row") with both
timestamps kept: ``*_pivot_raw`` (when the extreme happened) and the confirmation
row's own time (when it became knowable). Nothing is back-dated.

Ties: the pivot must be strictly higher than the k bars to its left and >= the k
bars to its right, so a flat top produces one swing (its first bar).

Windows never cross segment boundaries (see quality.py); structure state resets
at each segment start.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

SWING_COLUMNS = ["swing_high_confirmed", "swing_low_confirmed", "last_swing_high", "prev_swing_high",
                 "last_swing_low", "prev_swing_low", "last_swing_high_pivot_raw", "last_swing_low_pivot_raw",
                 "last_swing_high_confirmed_raw", "last_swing_low_confirmed_raw", "structure"]


def _segment_swings(g: pd.DataFrame, k: int) -> pd.DataFrame:
    h, l, t = g["high"], g["low"], g["time_raw"]
    w = 2 * k + 1
    # value at row j refers to pivot i = j - k
    piv_h = h.shift(k)
    piv_l = l.shift(k)
    right_max = h.rolling(k, min_periods=k).max()  # bars i+1..j (=j-k+1..j)
    right_min = l.rolling(k, min_periods=k).min()
    left_max = h.shift(k + 1).rolling(k, min_periods=k).max()  # bars i-k..i-1
    left_min = l.shift(k + 1).rolling(k, min_periods=k).min()
    enough = pd.Series(np.arange(len(g)) >= w - 1, index=g.index)
    sh = enough & (piv_h > left_max) & (piv_h >= right_max)
    sl = enough & (piv_l < left_min) & (piv_l <= right_min)
    out = pd.DataFrame(index=g.index)
    out["swing_high_confirmed"] = sh
    out["swing_low_confirmed"] = sl
    for kind, mask, piv in (("high", sh, piv_h), ("low", sl, piv_l)):
        price = piv.where(mask)
        last = price.ffill()
        prev = price.dropna().shift(1).reindex(g.index).ffill()
        out[f"last_swing_{kind}"] = last
        out[f"prev_swing_{kind}"] = prev
        out[f"last_swing_{kind}_pivot_raw"] = t.shift(k).where(mask).ffill()
        out[f"last_swing_{kind}_confirmed_raw"] = t.where(mask).ffill()
    hh = out["last_swing_high"] > out["prev_swing_high"]
    lh = out["last_swing_high"] < out["prev_swing_high"]
    hl = out["last_swing_low"] > out["prev_swing_low"]
    ll = out["last_swing_low"] < out["prev_swing_low"]
    known = out[["last_swing_high", "prev_swing_high", "last_swing_low", "prev_swing_low"]].notna().all(axis=1)
    out["structure"] = np.select([~known, hh & hl, lh & ll], ["UNKNOWN", "BULLISH", "BEARISH"], default="MIXED")
    return out


def compute_swings(frame: pd.DataFrame, k: int) -> pd.DataFrame:
    out = pd.DataFrame(index=frame.index, columns=SWING_COLUMNS)
    out["swing_high_confirmed"] = False
    out["swing_low_confirmed"] = False
    out["structure"] = "UNKNOWN"
    use = frame["usable"].to_numpy(dtype=bool)
    if not use.any():
        return out
    u = frame.loc[use, ["segment_id", "high", "low", "time_raw"]]
    parts = [_segment_swings(g, k) for _, g in u.groupby("segment_id", sort=False)]
    sw = pd.concat(parts).reindex(u.index)
    for col in SWING_COLUMNS:
        out.loc[u.index, col] = sw[col]
    return out
