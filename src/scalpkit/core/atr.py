"""ATR via the causal indicator code in ``scalpkit.mt5base.indicators``."""

from __future__ import annotations

import math

import pandas as pd

from scalpkit.mt5base.indicators import compute_indicators


def atr_last_closed(df: pd.DataFrame, params: dict) -> dict:
    """ATR14 / ATR100 / ratio on CLOSED bars only (single segment; Phase 2 adds the Data Quality Guard)."""
    closed = df[df["is_closed"]].copy()
    if len(closed) < int(params["atr_period"]) + 1:
        return {"atr": None, "atr_long": None, "atr_ratio": None}
    closed["usable"] = True
    closed["segment_id"] = 0
    ind = compute_indicators(closed, params)
    last = ind.iloc[-1]

    def f(x):
        return None if x is None or (isinstance(x, float) and math.isnan(x)) else float(x)

    return {"atr": f(last["atr"]), "atr_long": f(last["atr_long"]), "atr_ratio": f(last["atr_ratio"])}
