"""Recent candles per timeframe, with explicit closed / forming flags.

A bar is CLOSED when ``open_time_raw + tf_seconds <= server_now_raw``. When the
server time is unknown (clock unverified), the newest bar is conservatively
treated as forming (``is_closed = False``, ``closed_basis = 'assumed_forming'``).
Only closed bars may feed confirmed signals (Phase 2+).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from scalpkit.mt5base.frames import rates_to_frame
from scalpkit.mt5base.timeframes import get_timeframe

from ..core.gaps import classify_all


def fetch_recent(client, symbol: str, tf_name: str, bars: int) -> pd.DataFrame:
    tf = get_timeframe(tf_name)
    mt5 = client.mt5
    rates = mt5.copy_rates_from_pos(symbol, getattr(mt5, tf.mt5_constant), 0, int(bars) + 1)
    return rates_to_frame(rates)


def mark_closed(df: pd.DataFrame, tf_name: str, server_now_raw: int | None) -> pd.DataFrame:
    tf = get_timeframe(tf_name)
    df = df.sort_values("time_raw").reset_index(drop=True)
    if df.empty:
        df["is_closed"] = pd.Series(dtype=bool)
        return df
    if server_now_raw is not None:
        df["is_closed"] = (df["time_raw"].to_numpy(dtype="int64") + tf.seconds) <= int(server_now_raw)
        df.attrs["closed_basis"] = "server_now"
    else:
        closed = np.ones(len(df), dtype=bool)
        closed[-1] = False
        df["is_closed"] = closed
        df.attrs["closed_basis"] = "assumed_forming"
    return df


def basic_checks(df: pd.DataFrame, tf_name: str, gap_params: dict | None = None) -> dict:
    """Lightweight integrity checks on the live window (full Data Quality Guard is Phase 2)."""
    tf = get_timeframe(tf_name)
    if df.empty:
        return {"bars": 0, "closed_bars": 0, "issues": ["no_data"]}
    t = df["time_raw"].to_numpy(dtype="int64")
    issues = []
    if (np.diff(t) <= 0).any():
        issues.append("non_increasing_time")
    if tf.name != "D1" and (t % tf.seconds != 0).any():
        issues.append("misaligned_time")
    bad = (df["high"] < df[["open", "close"]].max(axis=1)) | (df["low"] > df[["open", "close"]].min(axis=1)) | (
        df["high"] < df["low"])
    if bad.any():
        issues.append(f"invalid_ohlc:{int(bad.sum())}")
    gaps = np.diff(t) // tf.seconds - 1 if len(t) > 1 else np.array([])
    largest_gap_bars = int(gaps.max()) if gaps.size else 0
    classified = classify_all(t, tf.seconds, gap_params)
    counts: dict[str, int] = {}
    for g in classified:
        counts[g["kind"]] = counts.get(g["kind"], 0) + 1
    return {
        "bars": int(len(df)),
        "closed_bars": int(df["is_closed"].sum()),
        "forming_bar_present": bool((~df["is_closed"]).any()),
        "first_time_raw": int(t[0]),
        "last_time_raw": int(t[-1]),
        "largest_gap_bars": largest_gap_bars,
        "gap_counts": counts,
        "unexplained_gaps": [g for g in classified if g["kind"] == "UNEXPLAINED"],
        "possible_holiday_gaps": [g for g in classified if g["kind"] == "POSSIBLE_HOLIDAY"],
        "issues": issues,
    }
