"""Volatility regime, tick-volume anomalies and spread/execution conditions (causal, per segment).

Indicators come from ``scalpkit.mt5base.indicators.compute_indicators`` (Wilder ATR14 / ATR100, ADX14,
Bollinger bandwidth, percentiles); nothing is reimplemented.

Regime of a candle (two dimensions, then one label by precedence):
  trend      TRENDING if ADX >= adx_trend, RANGING if ADX < adx_range, else TRANSITION
  volatility EXCESSIVE  if ATR14/ATR100 >= ratio_excessive or the candle range >= range_excessive_atr * ATR14
             EXPANSION  if ratio >= ratio_expansion or BB-bandwidth percentile >= 0.80
             COMPRESSION if ratio <= ratio_compression and BB-bandwidth percentile <= 0.20
             NORMAL     otherwise
  label      INSUFFICIENT_DATA (warm-up) > EXCESSIVE_VOLATILITY > COMPRESSION > EXPANSION > TRENDING > RANGING > TRANSITION

Tick-volume anomaly: robust z = (ln V - median(ln V)) / (1.4826 * MAD) over the previous ``tv_window``
closed candles (current excluded). |z| >= tv_z_threshold -> anomaly. Fewer than tv_window/2 prior
candles -> INSUFFICIENT_DATA. Tick volume counts price updates, not traded volume.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from scalpkit.mt5base.indicators import compute_indicators

DEFAULTS = {
    "atr_period": 14, "atr_long_period": 100, "adx_period": 14, "bb_period": 20, "bb_std": 2.0,
    "percentile_window": 200, "adx_trend": 25.0, "adx_range": 20.0,
    "ratio_excessive": 2.0, "range_excessive_atr": 3.0, "ratio_expansion": 1.3, "ratio_compression": 0.8,
    "bbw_high_pct": 0.80, "bbw_low_pct": 0.20, "tv_window": 96, "tv_z_threshold": 3.0,
}


def _f(x, nd=4):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), nd)


def indicators(P, params: dict | None = None) -> pd.DataFrame:
    q = {**DEFAULTS, **(params or {})}
    frame = pd.DataFrame({"high": P.h, "low": P.l, "close": P.c, "segment_id": P.seg, "usable": True})
    ip = {"ema_fast": 20, "ema_slow": 50, "adx_period": q["adx_period"], "atr_period": q["atr_period"],
          "atr_long_period": q["atr_long_period"], "bb_period": q["bb_period"], "bb_std": q["bb_std"],
          "slope_lookback": 5, "vol_percentile_window": q["percentile_window"]}
    return compute_indicators(frame, ip) if P.n else pd.DataFrame()


def classify_row(ind_row, rng: float, q: dict) -> dict:
    atr, ratio, adx, bbp = ind_row["atr"], ind_row["atr_ratio"], ind_row["adx"], ind_row["bbw_percentile"]
    if any(x != x for x in (atr, ratio, adx, bbp)):
        return {"regime": "INSUFFICIENT_DATA", "trend_state": "UNKNOWN", "volatility_state": "UNKNOWN"}
    trend = "TRENDING" if adx >= q["adx_trend"] else "RANGING" if adx < q["adx_range"] else "TRANSITION"
    if ratio >= q["ratio_excessive"] or rng >= q["range_excessive_atr"] * atr:
        vol = "EXCESSIVE"
    elif ratio >= q["ratio_expansion"] or bbp >= q["bbw_high_pct"]:
        vol = "EXPANSION"
    elif ratio <= q["ratio_compression"] and bbp <= q["bbw_low_pct"]:
        vol = "COMPRESSION"
    else:
        vol = "NORMAL"
    label = ("EXCESSIVE_VOLATILITY" if vol == "EXCESSIVE" else "COMPRESSION" if vol == "COMPRESSION"
             else "EXPANSION" if vol == "EXPANSION" else trend)
    return {"regime": label, "trend_state": trend, "volatility_state": vol}


def tick_volume_z(tv: np.ndarray, seg: np.ndarray, i: int, window: int) -> float | None:
    lo = i - window
    if lo < 0:
        return None
    w = tv[lo:i]
    if (seg[lo:i] != seg[i]).any():  # never spans a continuity break
        return None
    lw = np.log(np.maximum(w, 1))
    med = np.median(lw)
    mad = np.median(np.abs(lw - med))
    if mad <= 0:
        return None
    return float((math.log(max(tv[i], 1)) - med) / (1.4826 * mad))


def analyze(P, tick_volume: np.ndarray | None, params: dict | None = None, asof: int | None = None) -> dict:
    q = {**DEFAULTS, **(params or {})}
    if P.n == 0:
        return {"regime": "INSUFFICIENT_DATA"}
    a = P.n - 1 if asof is None else asof
    ind = indicators(P, q)
    row = ind.iloc[a]
    cls = classify_row(row, float(P.h[a] - P.l[a]), q)
    z = None
    tv_status = "INSUFFICIENT_DATA"
    if tick_volume is not None:
        z = tick_volume_z(np.asarray(tick_volume, dtype=float), P.seg, a, q["tv_window"])
        if z is not None:
            tv_status = "ANOMALY_HIGH" if z >= q["tv_z_threshold"] else "ANOMALY_LOW" if z <= -q["tv_z_threshold"] else "NORMAL"
    recent = [classify_row(ind.iloc[i], float(P.h[i] - P.l[i]), q)["regime"] for i in range(max(0, a - 19), a + 1)]
    return {
        "asof_time_raw": int(P.t[a]),
        **cls,
        "atr14": _f(row["atr"], 6), "atr100": _f(row["atr_long"], 6), "atr_ratio": _f(row["atr_ratio"]),
        "adx": _f(row["adx"], 2), "bb_bandwidth": _f(row["bb_bandwidth"], 6), "bbw_percentile": _f(row["bbw_percentile"], 3),
        "atr_pct_percentile": _f(row["vol_percentile"], 3),
        "tick_volume": {"z": _f(z, 3), "status": tv_status, "window": q["tv_window"],
                        "note": "tick volume = number of price updates, not traded volume"},
        "regime_last_20": {r: recent.count(r) for r in sorted(set(recent))},
        "contraction_expansion": ("CONTRACTING" if row["atr_ratio"] == row["atr_ratio"] and row["atr_ratio"] < 1.0 else
                                  "EXPANDING" if row["atr_ratio"] == row["atr_ratio"] else "UNKNOWN"),
    }


# --------------------------------------------------------------------------- spread / execution
SPREAD_DEFAULTS = {"min_obs": 20, "elevated_ratio": 1.5, "spike_ratio": 2.0, "max_spread_to_atr": 0.25,
                   "basis_tf": "M15"}


def spread_assessment(spread_points: np.ndarray, times_raw: np.ndarray, utc_iso: list, point: float,
                      live_spread_price: float | None, live_hour_raw: int | None, atr_by_tf: dict,
                      session_of=None, params: dict | None = None) -> dict:
    """Historical candle spreads (broker-defined, often the minimum in the bar: they UNDERSTATE cost)
    grouped by session when UTC is verified for those candles, else by broker hour. The live spread is
    compared with the median of its own group. Small groups -> INSUFFICIENT_DATA (never a guess)."""
    q = {**SPREAD_DEFAULTS, **(params or {})}
    sp = np.asarray(spread_points, dtype=float) * float(point or 0)
    t = np.asarray(times_raw, dtype="int64")
    hours = (t % 86400) // 3600
    groups, basis = {}, "broker_hour"
    if session_of is not None and utc_iso and all(u for u in utc_iso):
        basis = "session_utc_verified"
        for v, u in zip(sp, utc_iso):
            groups.setdefault(session_of(u), []).append(v)
        live_key = session_of(utc_iso[-1]) if live_hour_raw is not None else None
    else:
        for v, hh in zip(sp, hours):
            groups.setdefault(int(hh), []).append(v)
        live_key = None if live_hour_raw is None else int((live_hour_raw % 86400) // 3600)
    med = {str(k): (round(float(np.median(v)), 8) if len(v) >= q["min_obs"] else None) for k, v in sorted(groups.items())}
    counts = {str(k): len(v) for k, v in sorted(groups.items())}
    ref = med.get(str(live_key)) if live_key is not None else None
    status, ratio = "INSUFFICIENT_DATA", None
    if live_spread_price is None:
        status = "NO_LIVE_QUOTE"
    elif ref:
        ratio = live_spread_price / ref
        status = "SPIKE" if ratio >= q["spike_ratio"] else "ELEVATED" if ratio >= q["elevated_ratio"] else "NORMAL"
    overall = float(np.median(sp)) if len(sp) else None
    s2a = {tf: (round(overall / a, 4) if (overall and a) else None) for tf, a in atr_by_tf.items()}
    live2a = {tf: (round(live_spread_price / a, 4) if (live_spread_price and a) else None) for tf, a in atr_by_tf.items()}
    return {
        "basis": basis, "group_key_now": live_key, "group_median": med, "group_counts": counts,
        "live_spread": live_spread_price, "live_vs_group_median": None if ratio is None else round(ratio, 3),
        "status": status, "median_spread_to_atr": s2a, "live_spread_to_atr": live2a,
        "prelim_cost_flag": bool(live2a.get("M5") and live2a["M5"] > q["max_spread_to_atr"]),
        "note": "candle spreads are broker-defined (often the bar minimum) and understate real cost; "
                "flags are preliminary and never exclude an instrument",
    }
