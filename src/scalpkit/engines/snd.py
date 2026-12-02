"""Supply & Demand zone engine: deterministic, ATR-normalised, strictly causal.

Vocabulary (all on CLOSED candles of one symbol/timeframe; ATR = Wilder ATR14 of that TF,
computed per continuous segment, so ATR_i uses bars <= i only):

  range_i = H-L, body_i = |C-O|, body_ratio_i = body/range (0 if range = 0)
  atr_prev_i = ATR_{i-1} (same segment)                      -> classifies candle i
  BASE candle   body_ratio <= base_max_body_ratio  AND range <= base_max_range_atr * atr_prev
  LEG candle    body_ratio >= leg_min_body_ratio   AND range >= leg_min_range_atr  * atr_prev

Pattern = LEG-IN -> BASE -> LEG-OUT
  BASE     maximal run of 1..base_max_count consecutive base candles ending at b_end, followed by a
           non-base candle; total base range <= base_zone_max_range_atr * atr_ref, atr_ref = ATR_{b_end}
  LEG-IN   smallest k in 1..leg_in_max_bars with |C_{b_start-1} - O_{b_start-k}| >= leg_in_min_atr * atr_ref
  LEG-OUT  smallest j in 1..leg_out_max_bars such that bars b_end+1..b_end+j contain a leg candle in the
           out direction, a close beyond the base, departure >= departure_min_atr * atr_ref, and no close
           beyond the distal line.  Confirmation candle c = b_end + j.
  Types    leg-in up/down x leg-out up/down = RBR, DBR (demand) / DBD, RBD (supply)

Boundaries (demand; supply mirrored)
  proximal = max(max(O,C)) of base candles (body top); if body width < min_body_width_atr * atr_ref the
             base wick high is used instead (boundary_method = "wick")
  distal   = min(L of base candles, L of first leg-out candle)
  width_atr = (proximal - distal) / atr_ref, rejected if > max_width_atr

Immutable vs time-dependent
  A FORMATION (boundaries, source candles, departure, displacement, formation score) is created once
  candle c has CLOSED and never changes afterwards.  The LIFECYCLE (visits, freshness, invalidation,
  expiry, reaction events, lifecycle score) is evaluated "as of" an analysis bar and only reads candles
  up to that bar.  Appending future candles therefore cannot change anything known earlier
  (verified by the prefix-invariance replay tests).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from scalpkit.mt5base.indicators import compute_indicators
from scalpkit.mt5base.timeframes import get_timeframe

from ..core.gaps import CONTINUOUS, classify_series
from ..core.hashing import canonical_hash

DEFAULT_PARAMS = {
    "timeframes": ["H1", "M30", "M15", "M5"],
    "atr_period": 14,
    "warmup_bars": 30,
    "base_max_body_ratio": 0.5,
    "base_max_range_atr": 1.0,
    "base_max_count": 5,
    "base_zone_max_range_atr": 1.5,
    "leg_min_body_ratio": 0.6,
    "leg_min_range_atr": 1.0,
    "leg_in_max_bars": 3,
    "leg_in_min_atr": 1.0,
    "leg_out_max_bars": 3,
    "departure_min_atr": 2.0,
    "min_body_width_atr": 0.25,
    "max_width_atr": 1.5,
    "rearm_distance_atr": 0.5,
    "invalidation_close_atr": 0.10,
    "max_retests": 3,
    "max_age_bars": {"D1": 120, "H1": 240, "M30": 240, "M15": 192, "M5": 288, "M1": 480},
    "reaction_target_atr": 1.0,
    "reaction_horizon_bars": 20,
    # Gap-assisted departures (a weekend / holiday / session gap inside the departure):
    #   discount (default) - zone kept; departure SCORE uses the departure minus the price gap's contribution
    #   reject             - zone not formed when a gap contributes in the departure direction
    #   allow              - Phase 2 behaviour (gap counted like continuous movement), flagged only
    "gap_assisted_departure": "discount",
    "weights": {"departure": 25, "displacement": 15, "base": 15, "width": 10, "speed": 10,
                "freshness": 15, "reaction_history": 10},
}

SCORE_NOTE = "Zone quality score ranks technical quality (0-100). It is NOT a win probability."


def merged_params(p: dict | None) -> dict:
    out = {**DEFAULT_PARAMS, **(p or {})}
    out["max_age_bars"] = {**DEFAULT_PARAMS["max_age_bars"], **((p or {}).get("max_age_bars") or {})}
    out["weights"] = {**DEFAULT_PARAMS["weights"], **((p or {}).get("weights") or {})}
    return out


# --------------------------------------------------------------------------- preparation
@dataclass
class Prepared:
    symbol: str
    tf: str
    tf_seconds: int
    t: np.ndarray
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    seg: np.ndarray
    bar_in_seg: np.ndarray
    atr: np.ndarray
    atr_prev: np.ndarray
    is_base: np.ndarray
    is_leg: np.ndarray
    utc: list
    params: dict
    dropped_forming: int
    gap_kind: list  # kind of the gap BEFORE each candle (core.gaps), 'NONE' if contiguous

    @property
    def n(self) -> int:
        return len(self.t)


def prepare(df: pd.DataFrame, symbol: str, tf: str, params: dict | None = None,
            gap_params: dict | None = None) -> Prepared:
    """Closed candles only. Forming candles (is_closed == False) are dropped and counted."""
    p = merged_params(params)
    tfo = get_timeframe(tf)
    d = df.sort_values("time_raw").reset_index(drop=True)
    dropped = 0
    if "is_closed" in d:
        dropped = int((~d["is_closed"].astype(bool)).sum())
        d = d[d["is_closed"].astype(bool)].reset_index(drop=True)
    t = d["time_raw"].to_numpy(dtype="int64")
    kinds = classify_series(t, tfo.seconds, gap_params)
    seg = np.zeros(len(t), dtype="int64")
    for i in range(1, len(t)):
        seg[i] = seg[i - 1] + (0 if kinds[i] in CONTINUOUS else 1)
    bis = np.zeros(len(t), dtype="int64")
    for i in range(1, len(t)):
        bis[i] = bis[i - 1] + 1 if seg[i] == seg[i - 1] else 0
    frame = pd.DataFrame({"high": d["high"].astype(float), "low": d["low"].astype(float),
                          "close": d["close"].astype(float), "segment_id": seg, "usable": True})
    ind_params = {"ema_fast": 2, "ema_slow": 3, "adx_period": p["atr_period"], "atr_period": p["atr_period"],
                  "atr_long_period": p["atr_period"], "bb_period": 2, "bb_std": 2.0, "slope_lookback": 1,
                  "vol_percentile_window": 4}
    atr = compute_indicators(frame, ind_params)["atr"].to_numpy(dtype=float) if len(t) else np.array([])
    atr_prev = np.full(len(t), np.nan)
    if len(t) > 1:
        same = seg[1:] == seg[:-1]
        atr_prev[1:] = np.where(same, atr[:-1], np.nan)
    o, h, l, c = (d[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    rng = h - l
    body = np.abs(c - o)
    with np.errstate(divide="ignore", invalid="ignore"):
        br = np.where(rng > 0, body / rng, 0.0)
    ok = ~np.isnan(atr_prev)
    is_base = ok & (br <= p["base_max_body_ratio"]) & (rng <= p["base_max_range_atr"] * np.nan_to_num(atr_prev))
    is_leg = ok & (br >= p["leg_min_body_ratio"]) & (rng >= p["leg_min_range_atr"] * np.nan_to_num(atr_prev))
    utc = list(d["time_utc"]) if "time_utc" in d else [None] * len(t)
    return Prepared(symbol, tf, tfo.seconds, t, o, h, l, c, seg, bis, atr, atr_prev, is_base, is_leg, utc, p,
                    dropped, kinds)


def _f(x, nd=6):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), nd)


def _utc_plus(utc, seconds: int):
    if not utc:
        return None
    ts = pd.Timestamp(utc)
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    return (ts + pd.Timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _candle(P: Prepared, i: int, role: str) -> dict:
    return {"role": role, "time_raw": int(P.t[i]), "time_utc": P.utc[i], "open": float(P.o[i]),
            "high": float(P.h[i]), "low": float(P.l[i]), "close": float(P.c[i])}


# --------------------------------------------------------------------------- formation detection
def _try_formation(P: Prepared, b_end: int, cidx: int) -> dict | None:
    p = P.params
    j = cidx - b_end
    if b_end < 1 or cidx >= P.n or not P.is_base[b_end] or P.is_base[b_end + 1]:
        return None
    s = P.seg[b_end]
    if any(P.seg[k] != s for k in range(b_end, cidx + 1)):
        return None
    atr_ref = P.atr[b_end]
    if math.isnan(atr_ref) or atr_ref <= 0 or P.bar_in_seg[b_end] < p["warmup_bars"]:
        return None
    b_start = b_end
    while b_start - 1 >= 0 and P.seg[b_start - 1] == s and P.is_base[b_start - 1]:
        b_start -= 1
    nbase = b_end - b_start + 1
    if nbase > p["base_max_count"]:
        return None
    bh, bl = P.h[b_start:b_end + 1].max(), P.l[b_start:b_end + 1].min()
    if (bh - bl) > p["base_zone_max_range_atr"] * atr_ref:
        return None
    # leg-in
    legin_k = legin_net = None
    for k in range(1, p["leg_in_max_bars"] + 1):
        i0 = b_start - k
        if i0 < 0 or P.seg[i0] != s:
            break
        net = P.c[b_start - 1] - P.o[i0]
        if abs(net) >= p["leg_in_min_atr"] * atr_ref:
            legin_k, legin_net = k, net
            break
    if legin_k is None:
        return None
    legin_dir = 1 if legin_net > 0 else -1
    # leg-out (bars b_end+1 .. cidx)
    out = range(b_end + 1, cidx + 1)
    body_top = max(max(P.o[i], P.c[i]) for i in range(b_start, b_end + 1))
    body_bot = min(min(P.o[i], P.c[i]) for i in range(b_start, b_end + 1))
    first = b_end + 1
    cand = []
    for side in (1, -1):  # 1 = demand (leg-out up), -1 = supply (leg-out down)
        if side == 1:
            prox, method = body_top, "body"
            dist = min(bl, P.l[first])
            if prox - dist < p["min_body_width_atr"] * atr_ref:
                prox, method = bh, "wick"
            legs_ok = any(P.is_leg[i] and P.c[i] > P.o[i] for i in out)
            beyond = max(P.c[i] for i in out) > bh
            dep = max(P.h[i] for i in out) - prox
            broke = any(P.c[i] < dist - p["invalidation_close_atr"] * atr_ref for i in out)
        else:
            prox, method = body_bot, "body"
            dist = max(bh, P.h[first])
            if dist - prox < p["min_body_width_atr"] * atr_ref:
                prox, method = bl, "wick"
            legs_ok = any(P.is_leg[i] and P.c[i] < P.o[i] for i in out)
            beyond = min(P.c[i] for i in out) < bl
            dep = prox - min(P.l[i] for i in out)
            broke = any(P.c[i] > dist + p["invalidation_close_atr"] * atr_ref for i in out)
        width = abs(prox - dist)
        if legs_ok and beyond and not broke and dep >= p["departure_min_atr"] * atr_ref \
                and width / atr_ref <= p["max_width_atr"] and width > 0:
            cand.append((side, prox, dist, method, dep, width))
    if len(cand) != 1:
        return None
    side, prox, dist, method, dep, width = cand[0]
    gap_info = _departure_gap(P, b_end, cidx, side, atr_ref)
    if p["gap_assisted_departure"] == "reject" and gap_info["gap_contribution_atr"] > 0:
        return None
    pattern = {(1, 1): "RBR", (-1, 1): "DBR", (-1, -1): "DBD", (1, -1): "RBD"}[(legin_dir, side)]
    # displacement: largest leg-out body and largest fair-value gap fully inside bars <= cidx
    max_body = max(abs(P.c[i] - P.o[i]) for i in out)
    fvg = 0.0
    for m in range(max(b_end, 1), cidx):  # middle candle m; m-1 and m+1 both <= cidx
        g = (P.l[m + 1] - P.h[m - 1]) if side == 1 else (P.l[m - 1] - P.h[m + 1])
        fvg = max(fvg, g)
    src = ([_candle(P, i, "leg_in") for i in range(b_start - legin_k, b_start)]
           + [_candle(P, i, "base") for i in range(b_start, b_end + 1)]
           + [_candle(P, i, "leg_out") for i in out])
    sym_tf = f"{P.symbol}-{P.tf}"
    f = {
        "zone_id": f"{sym_tf}-{pattern}-{int(P.t[b_start])}",
        "symbol": P.symbol,
        "timeframe": P.tf,
        "pattern": pattern,
        "side": "DEMAND" if side == 1 else "SUPPLY",
        "formation_time_raw": int(P.t[b_start]),
        "formation_time_utc": P.utc[b_start],
        "base_end_time_raw": int(P.t[b_end]),
        "confirmation_candle_open_raw": int(P.t[cidx]),
        "confirmation_time_raw": int(P.t[cidx]) + P.tf_seconds,  # close of the confirmation candle
        "confirmation_time_utc": _utc_plus(P.utc[cidx], P.tf_seconds),
        "proximal": _f(prox),
        "distal": _f(dist),
        "boundary_method": method,
        "width": _f(width),
        "atr_ref": _f(atr_ref),
        "width_atr": _f(width / atr_ref, 4),
        "base_candles": nbase,
        "base_range_atr": _f((bh - bl) / atr_ref, 4),
        "leg_in_bars": legin_k,
        "leg_in_net_atr": _f(legin_net / atr_ref, 4),
        "departure_bars": j,
        "departure_atr": _f(dep / atr_ref, 4),
        "departure_gap": {**gap_info,
                          "effective_departure_atr": _f(dep / atr_ref - gap_info["gap_contribution_atr"], 4),
                          "policy": p["gap_assisted_departure"],
                          "meets_min_without_gap": bool(dep / atr_ref - gap_info["gap_contribution_atr"] >= p["departure_min_atr"])},
        "displacement": {"max_body_atr": _f(max_body / atr_ref, 4), "fvg_atr": _f(max(fvg, 0.0) / atr_ref, 4),
                         "fvg_present": bool(fvg > 0)},
        "source_candles": src,
        "segment_id": int(s),
    }
    f["formation_score"] = formation_score(f, P.params)
    f["_idx"] = {"b_start": b_start, "b_end": b_end, "c": cidx}
    return f


def detect_formations(P: Prepared, upto: int | None = None) -> list[dict]:
    """All formations whose confirmation candle index <= upto (default: last closed candle)."""
    last = P.n - 1 if upto is None else min(upto, P.n - 1)
    done: set[int] = set()
    out = []
    jmax = P.params["leg_out_max_bars"]
    for cidx in range(1, last + 1):
        for j in range(1, jmax + 1):
            b_end = cidx - j
            if b_end < 1 or b_end in done:
                continue
            f = _try_formation(P, b_end, cidx)
            if f is not None:
                done.add(b_end)
                out.append(f)
    return out


# --------------------------------------------------------------------------- scoring
def _departure_gap(P: Prepared, b_end: int, cidx: int, side: int, atr_ref: float) -> dict:
    """Classify the departure path b_end -> cidx by the gaps it crosses and measure how much of the
    departure the opening price gaps supplied (in the departure direction, ATR units)."""
    kinds, contrib = [], 0.0
    for m in range(b_end + 1, cidx + 1):
        k = P.gap_kind[m]
        if k != "NONE":
            kinds.append(k)
            contrib += max(0.0, side * (P.o[m] - P.c[m - 1]))
    if not kinds:
        label = "CONTINUOUS"
    else:
        rank = {"UNEXPLAINED": 6, "POSSIBLE_HOLIDAY": 5, "HOLIDAY_EXTENDED_WEEKEND": 4, "WEEKEND": 3,
                "SHORT_CLOSURE": 2, "RECURRING_SESSION_BREAK": 1, "SESSION_BREAK": 1}
        worst = max(kinds, key=lambda k: rank.get(k, 0))
        base = {"WEEKEND": "WEEKEND_GAP", "HOLIDAY_EXTENDED_WEEKEND": "HOLIDAY_GAP", "POSSIBLE_HOLIDAY": "HOLIDAY_GAP",
                "RECURRING_SESSION_BREAK": "SESSION_BREAK", "SESSION_BREAK": "SESSION_BREAK",
                "SHORT_CLOSURE": "SHORT_CLOSURE", "UNEXPLAINED": "DATA_GAP"}.get(worst, "DATA_GAP")
        label = f"{base}_ASSISTED" if contrib > 0 else f"{base}_NO_PRICE_GAP"
    return {"classification": label, "gap_kinds": kinds, "gap_contribution_atr": round(contrib / atr_ref, 4)}


def _scored_departure(f: dict, p: dict) -> float:
    g = f.get("departure_gap") or {}
    if p.get("gap_assisted_departure", "discount") == "discount" and g.get("effective_departure_atr") is not None:
        return max(g["effective_departure_atr"], 0.0)
    return f["departure_atr"]


def formation_score(f: dict, p: dict) -> dict:
    w = p["weights"]
    nb = f["base_candles"]
    comp = {
        "departure": min(_scored_departure(f, p) / 4.0, 1.0),
        "displacement": 0.5 * min(f["displacement"]["fvg_atr"] / 0.5, 1.0) + 0.5 * min(f["displacement"]["max_body_atr"] / 2.0, 1.0),
        "base": 0.5 * (1.0 if nb <= 2 else 0.7 if nb == 3 else 0.4) + 0.5 * max(0.0, 1 - f["base_range_atr"] / p["base_zone_max_range_atr"]),
        "width": max(0.0, 1 - f["width_atr"] / p["max_width_atr"]),
        "speed": {1: 1.0, 2: 0.6}.get(f["departure_bars"], 0.3),
    }
    return {k: {"value": round(v, 4), "weight": w[k], "points": round(v * w[k], 2)} for k, v in comp.items()}


def total_score(f: dict, lc: dict, p: dict) -> dict:
    w = p["weights"]
    visits = lc["retest_count"]
    fresh = {0: 1.0, 1: 0.6, 2: 0.3}.get(visits, 0.0)
    rh = lc["reaction_history"]
    resolved = rh["successes"] + rh["failures"]
    rhv, rh_basis = (rh["successes"] / resolved, "observed") if resolved else (0.5, "neutral_no_resolved_visits")
    life = {"freshness": {"value": fresh, "weight": w["freshness"], "points": round(fresh * w["freshness"], 2)},
            "reaction_history": {"value": round(rhv, 4), "weight": w["reaction_history"],
                                 "points": round(rhv * w["reaction_history"], 2), "basis": rh_basis}}
    bd = {**f["formation_score"], **life}
    total = round(sum(v["points"] for v in bd.values()), 2)
    return {"total": total, "active": lc["status"] in ("ACTIVE_FRESH", "ACTIVE_TESTED"), "breakdown": bd,
            "note": SCORE_NOTE}


# --------------------------------------------------------------------------- lifecycle (as of a bar)
def _event(P: Prepared, f: dict, v: int, visit_no: int, asof: int) -> dict:
    """Reaction to visit starting at candle v, using only candles <= asof.

    Demand (supply mirrored): entry reference = proximal. SUCCESS when a later candle's high reaches
    proximal + reaction_target_atr * atr_ref before any close beyond distal (by invalidation_close_atr).
    On the visit candle itself only a failing close counts (intrabar order unknown). A candle that both
    reaches the target and closes beyond distal is AMBIGUOUS_SAME_BAR and counted as a failure.
    TIMEOUT after reaction_horizon_bars; PENDING if the horizon extends past ``asof``.
    """
    p = P.params
    side = 1 if f["side"] == "DEMAND" else -1
    prox, dist, atr = f["proximal"], f["distal"], f["atr_ref"]
    tgt = prox + side * p["reaction_target_atr"] * atr
    inv = dist - side * p["invalidation_close_atr"] * atr
    H = p["reaction_horizon_bars"]
    mfe = 0.0
    mae = max(0.0, side * (prox - (P.l[v] if side == 1 else P.h[v])))
    outcome, res_i, react_i = "PENDING", None, None
    end = min(v + H, asof)
    for i in range(v, end + 1):
        if P.seg[i] != P.seg[v]:
            outcome, res_i = "UNRESOLVED_DATA_GAP", i
            break
        adverse = side * (prox - (P.l[i] if side == 1 else P.h[i]))
        mae = max(mae, adverse)
        closed_beyond = (P.c[i] < inv) if side == 1 else (P.c[i] > inv)
        if i > v:
            fav = side * ((P.h[i] if side == 1 else P.l[i]) - prox)
            mfe = max(mfe, fav)
            hit = (P.h[i] >= tgt) if side == 1 else (P.l[i] <= tgt)
            if hit and closed_beyond:
                outcome, res_i = "AMBIGUOUS_SAME_BAR", i
                break
            if hit:
                outcome, res_i, react_i = "SUCCESS", i, i
                break
        if closed_beyond:
            outcome, res_i = "FAIL", i
            break
    else:
        if v + H <= asof:
            outcome, res_i = "TIMEOUT", v + H
    return {
        "zone_id": f["zone_id"], "visit_number": visit_no, "fresh_visit": visit_no == 1,
        "visit_time_raw": int(P.t[v]), "visit_time_utc": P.utc[v],
        "outcome": outcome, "counts_as": {"SUCCESS": "success", "FAIL": "failure",
                                          "AMBIGUOUS_SAME_BAR": "failure"}.get(outcome, "unresolved"),
        "resolved_time_raw": None if res_i is None else int(P.t[res_i]),
        "bars_to_resolution": None if res_i is None else int(res_i - v),
        "time_to_reaction_bars": None if react_i is None else int(react_i - v),
        "mfe_atr": round(mfe / atr, 4), "mae_atr": round(mae / atr, 4),
        "reaction_distance_atr": round(mfe / atr, 4),
        "target_atr": p["reaction_target_atr"], "horizon_bars": H,
        "session": None, "regime": None,  # tagged in Phase 3 (session needs verified UTC, regime engine)
    }


def lifecycle(P: Prepared, f: dict, asof: int) -> dict:
    p = P.params
    side = 1 if f["side"] == "DEMAND" else -1
    prox, dist, atr = f["proximal"], f["distal"], f["atr_ref"]
    c0 = f["_idx"]["c"]
    away = prox + side * p["rearm_distance_atr"] * atr
    inv = dist - side * p["invalidation_close_atr"] * atr
    armed = any((P.c[i] >= away) if side == 1 else (P.c[i] <= away) for i in range(f["_idx"]["b_end"] + 1, c0 + 1))
    visits, visit_starts, max_pen, sweeps = 0, [], 0.0, 0
    status, inv_reason, inv_time, first_touch = None, None, None, None
    gap = False
    width = abs(prox - dist)
    max_age = p["max_age_bars"].get(P.tf, 240)
    for i in range(c0 + 1, asof + 1):
        if P.seg[i] != f["segment_id"]:
            gap = True
        closed_beyond = (P.c[i] < inv) if side == 1 else (P.c[i] > inv)
        touched = (P.l[i] <= prox) if side == 1 else (P.h[i] >= prox)
        if touched:
            pen = side * (prox - (P.l[i] if side == 1 else P.h[i])) / width if width else 0.0
            max_pen = max(max_pen, min(pen, 9.99))
            if (P.l[i] < dist if side == 1 else P.h[i] > dist) and not closed_beyond:
                sweeps += 1
            if armed:
                visits += 1
                visit_starts.append(i)
                armed = False
                first_touch = first_touch if first_touch is not None else int(P.t[i])
        if closed_beyond:
            status, inv_reason, inv_time = "INVALIDATED", "close_beyond_distal", int(P.t[i])
            break
        if (P.c[i] >= away) if side == 1 else (P.c[i] <= away):
            armed = True
        if i - c0 >= max_age:
            status, inv_reason, inv_time = "EXPIRED", "max_age_bars", int(P.t[i])
            break
    if status is None:
        status = "EXHAUSTED" if visits >= p["max_retests"] else ("ACTIVE_TESTED" if visits else "ACTIVE_FRESH")
    events = [_event(P, f, v, k + 1, asof) for k, v in enumerate(visit_starts)]
    succ = sum(e["counts_as"] == "success" for e in events)
    fail = sum(e["counts_as"] == "failure" for e in events)
    last_close = float(P.c[asof])
    return {
        "asof_time_raw": int(P.t[asof]),
        "asof_time_utc": P.utc[asof],
        "bars_since_confirmation": int(asof - c0),
        "status": status,
        "freshness": "FRESH" if visits == 0 else "TESTED",
        "retest_count": visits,
        "first_touch_time_raw": first_touch,
        "max_penetration_pct": round(max_pen * 100, 1),
        "sweeps_beyond_distal": sweeps,
        "invalidation": {"invalidated": status in ("INVALIDATED", "EXPIRED"), "reason": inv_reason,
                         "time_raw": inv_time},
        "data_gap_since_formation": gap,
        "last_close": last_close,
        "distance_from_proximal_atr": round(side * (last_close - prox) / atr, 4),
        "reaction_history": {"visits": len(events), "successes": succ, "failures": fail,
                             "unresolved": len(events) - succ - fail},
        "events": events,
    }


# --------------------------------------------------------------------------- public API
def public(f: dict) -> dict:
    return {k: v for k, v in f.items() if not k.startswith("_")}


def analyze(P: Prepared, asof: int | None = None) -> list[dict]:
    """Zones known as of candle index ``asof`` (default: last closed candle), lifecycle evaluated as of it."""
    if P.n == 0:
        return []
    a = P.n - 1 if asof is None else asof
    zones = []
    for f in detect_formations(P, upto=a):
        lc = lifecycle(P, f, a)
        sc = total_score(f, lc, P.params)
        # score as it was when the zone became usable (fresh, no reactions): a causal input for the setup engine
        sc["at_confirmation"] = total_score(f, {"retest_count": 0, "status": "ACTIVE_FRESH",
                                                "reaction_history": {"successes": 0, "failures": 0}}, P.params)["total"]
        zones.append({"formation": public(f), "lifecycle": lc, "score": sc})
    return zones


def params_hash(p: dict) -> str:
    return canonical_hash(merged_params(p))


def flatten_events(zones: list[dict]) -> list[dict]:
    """Event rows for asset behaviour profiling (Phase 5)."""
    rows = []
    for z in zones:
        f = z["formation"]
        for e in z["lifecycle"]["events"]:
            rows.append({"symbol": f["symbol"], "timeframe": f["timeframe"], "pattern": f["pattern"],
                         "side": f["side"], "width_atr": f["width_atr"], "departure_atr": f["departure_atr"],
                         **e})
    return rows
