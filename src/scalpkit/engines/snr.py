"""Support & resistance: causal swing clusters, daily levels, session levels, and a level lifecycle.

CLUSTERS (formation is immutable). Confirmed swings (``swings.confirmed_swings``, usable only from their
confirmation candle) are processed in confirmation order:
  * within cluster_tol_atr * ATR(confirmation) of a CONFIRMED level  -> extra reaction pivot (lifecycle)
  * else within tolerance of an unconfirmed CANDIDATE (single swing) -> the level is CONFIRMED now:
      band = [min, max] of the two pivots, widened symmetrically to >= min_band_atr * ATR
  * else -> new candidate
  Nearest match wins; ties -> earliest. A level never exists before its second pivot is confirmed.

LIFECYCLE (as of a candle; close-confirmed breaks vs wick penetration kept apart). Role at start:
support if the close is above the band centre, else resistance. For a support (resistance mirrored):
  TOUCH          low reaches band_high + touch_tol_atr*ATR, close holds (counted once per approach; re-armed
                 after a close >= rearm_atr*ATR beyond the band)
  SWEEP_RECLAIM  low pierces band_low by >= sweep_min_atr*ATR, close back >= band_low (liquidity sweep)
  BREAK          close < band_low - break_close_atr*ATR  (candle-close confirmed)
  FALSE_BREAKOUT a close back on the original side within false_break_bars after a BREAK -> level intact
  ACCEPTED       accept_bars closes stay beyond after a BREAK
  RETEST         within retest_window candles after a BREAK, price returns to the band from the other side
                 and closes on the break side -> ROLE REVERSAL (status FLIPPED)
  FLIP_FAILED    a FLIPPED level broken back through -> INVALIDATED
  BROKEN_NO_RETEST / EXPIRED (max_age_bars) are terminal.
"""

from __future__ import annotations

import math

import pandas as pd

from .swings import confirmed_swings

DEFAULTS = {
    "timeframes": ["H1", "M30", "M15"],
    "swing_k": {"D1": 2, "H1": 3, "M30": 3, "M15": 3, "M5": 2, "M1": 2},
    "cluster_tol_atr": 0.35,
    "min_band_atr": 0.15,
    "touch_tol_atr": 0.10,
    "break_close_atr": 0.25,
    "sweep_min_atr": 0.05,
    "rearm_atr": 0.5,
    "false_break_bars": 2,
    "accept_bars": 2,
    "retest_window": 12,
    "max_age_bars": {"D1": 120, "H1": 480, "M30": 480, "M15": 480, "M5": 576, "M1": 720},
    "recency_half_life_bars": 100,
    "tf_weight": {"D1": 1.0, "H1": 1.0, "M30": 0.8, "M15": 0.6, "M5": 0.4, "M1": 0.2},
    "sessions": {"ASIA": ["Asia/Tokyo", "09:00", "15:00"], "LONDON": ["Europe/London", "08:00", "16:30"],
                 "NEW_YORK": ["America/New_York", "08:00", "17:00"]},
}

INACTIVE = {"BROKEN_NO_RETEST", "INVALIDATED", "EXPIRED"}


def merged(p: dict | None) -> dict:
    q = {**DEFAULTS, **(p or {})}
    for k in ("swing_k", "max_age_bars", "tf_weight", "sessions"):
        q[k] = {**DEFAULTS[k], **((p or {}).get(k) or {})}
    return q


def _r(x, nd=6):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), nd)


def _candle(P, i, role):
    return {"role": role, "time_raw": int(P.t[i]), "time_utc": P.utc[i], "open": float(P.o[i]),
            "high": float(P.h[i]), "low": float(P.l[i]), "close": float(P.c[i])}


# --------------------------------------------------------------------------- lifecycle
def level_lifecycle(P, lo: float, hi: float, start: int, asof: int, q: dict, max_age: int) -> dict:
    centre = (lo + hi) / 2
    if start > asof or start >= P.n:
        return {"status": "PENDING_START", "role": None, "events": [], "touches": 0, "sweeps": 0,
                "retests": 0, "false_breakouts": 0, "last_reaction_index": None}
    r = 1 if P.c[max(start - 1, 0)] >= centre else -1
    state, armed, brk_t, brk_ev = "INTACT", False, None, None
    ev, touches, sweeps, retests, fbs, last_react = [], 0, 0, 0, 0, None
    for t in range(start, asof + 1):
        a = P.atr[t]
        if a != a or a <= 0:
            continue
        o_, h_, l_, c_ = P.o[t], P.h[t], P.l[t], P.c[t]
        tt, bk, sw, ra = q["touch_tol_atr"] * a, q["break_close_atr"] * a, q["sweep_min_atr"] * a, q["rearm_atr"] * a
        rec = lambda kind, **kw: ev.append({"kind": kind, "time_raw": int(P.t[t]), "close": float(c_),
                                            "role_before": "SUPPORT" if r == 1 else "RESISTANCE", **kw})
        if state in ("INTACT", "FLIPPED"):
            breaking = (c_ < lo - bk) if r == 1 else (c_ > hi + bk)
            wick_beyond = (l_ < lo - sw) if r == 1 else (h_ > hi + sw)
            reclaim = (c_ >= lo) if r == 1 else (c_ <= hi)
            touching = (l_ <= hi + tt) if r == 1 else (h_ >= lo - tt)
            if breaking:
                if state == "FLIPPED":
                    rec("FLIP_FAILED", confirmation="CANDLE_CLOSE")
                    state = "INVALIDATED"
                    break
                rec("BREAK", confirmation="CANDLE_CLOSE", break_distance_atr=round(float(abs(c_ - (lo if r == 1 else hi)) / a), 4),
                    acceptance="PENDING")
                brk_ev, brk_t, state = ev[-1], t, "BROKEN"
            elif wick_beyond and reclaim:
                rec("SWEEP_RECLAIM", confirmation="WICK_ONLY",
                    penetration_atr=round(float(((lo - l_) if r == 1 else (h_ - hi)) / a), 4))
                sweeps += 1
                armed, last_react = False, t
            elif touching and armed:
                rec("TOUCH", confirmation="WICK_TOUCH_CLOSE_HELD")
                touches += 1
                armed, last_react = False, t
            if state in ("INTACT", "FLIPPED") and ((c_ >= hi + ra) if r == 1 else (c_ <= lo - ra)):
                armed = True
        elif state == "BROKEN":
            back = (c_ >= lo) if r == 1 else (c_ <= hi)
            k = t - brk_t
            if back:
                if k <= q["false_break_bars"]:
                    rec("FALSE_BREAKOUT", confirmation="CANDLE_CLOSE")
                    brk_ev["acceptance"] = "REJECTED"
                    fbs += 1
                else:
                    rec("RECLAIMED", confirmation="CANDLE_CLOSE")
                state, armed, last_react = "INTACT", False, t
                continue
            if k == q["accept_bars"] and brk_ev.get("acceptance") == "PENDING":
                brk_ev["acceptance"] = "ACCEPTED"
            retest_touch = (h_ >= lo - tt) if r == 1 else (l_ <= hi + tt)
            if retest_touch and k >= 1:
                rec("RETEST", confirmation="CLOSE_HELD_BREAK_SIDE", role_after="RESISTANCE" if r == 1 else "SUPPORT")
                retests += 1
                r, state, armed, last_react = -r, "FLIPPED", False, t
                continue
            if k > q["retest_window"]:
                state = "BROKEN_NO_RETEST"
                break
        if t - start >= max_age:
            state = "EXPIRED"
            break
    return {"status": state, "role": "SUPPORT" if r == 1 else "RESISTANCE", "events": ev, "touches": touches,
            "sweeps": sweeps, "retests": retests, "false_breakouts": fbs, "last_reaction_index": last_react}


def _invalidation(lo, hi, role, atr, q):
    if role == "SUPPORT":
        return {"close_below": _r(lo - q["break_close_atr"] * atr), "rule": "candle close below band_low - break_close_atr*ATR; wicks alone do not invalidate"}
    return {"close_above": _r(hi + q["break_close_atr"] * atr), "rule": "candle close above band_high + break_close_atr*ATR; wicks alone do not invalidate"}


# --------------------------------------------------------------------------- clusters
def detect_levels(P, params: dict | None = None, asof: int | None = None) -> list[dict]:
    q = merged(params)
    last = P.n - 1 if asof is None else asof
    k = q["swing_k"].get(P.tf, 3)
    sws = sorted(confirmed_swings(P, k, upto=last), key=lambda s: (s["confirm_index"], s["type"]))
    cands: list[dict] = []
    levels: list[dict] = []
    for s in sws:
        a = s["atr_at_confirm"]
        if a is None or a <= 0:
            continue
        tol = q["cluster_tol_atr"] * a
        best = None
        for L in levels:
            d = abs(s["price"] - L["_centre"])
            if d <= tol and (best is None or d < best[0]):
                best = (d, L)
        if best:
            best[1]["_extra"].append(s)
            continue
        bc = None
        for c in cands:
            d = abs(s["price"] - c["price"])
            if d <= tol and (bc is None or d < bc[0]):
                bc = (d, c)
        if bc is None:
            cands.append(s)
            continue
        c0 = bc[1]
        cands.remove(c0)
        mn, mx = min(c0["price"], s["price"]), max(c0["price"], s["price"])
        centre = (mn + mx) / 2
        half = max((mx - mn) / 2, q["min_band_atr"] * a / 2)
        types = {c0["type"], s["type"]}
        levels.append({"_centre": centre, "_lo": centre - half, "_hi": centre + half, "_a": a,
                       "_members": [c0, s], "_extra": [], "_confirm": s["confirm_index"],
                       "origin": "MIXED" if len(types) == 2 else ("SUPPORT_ORIGIN" if types == {"LOW"} else "RESISTANCE_ORIGIN")})
    out = []
    w = q["tf_weight"].get(P.tf, 0.5)
    for L in levels:
        lc = level_lifecycle(P, L["_lo"], L["_hi"], L["_confirm"] + 1, last, q, q["max_age_bars"].get(P.tf, 480))
        extra = [x for x in L["_extra"] if x["confirm_index"] <= last]
        reactions = 2 + len(extra) + lc["touches"] + lc["sweeps"] + lc["retests"]
        react_q = [m["reaction_atr"] for m in L["_members"] + extra if m["reaction_atr"] is not None]
        mean_rq = sum(react_q) / len(react_q) if react_q else 0.0
        last_idx = max([L["_confirm"]] + [x["confirm_index"] for x in extra] +
                       ([lc["last_reaction_index"]] if lc["last_reaction_index"] is not None else []))
        recency = 0.5 ** ((last - last_idx) / q["recency_half_life_bars"])
        flip = 1.0 if (lc["retests"] or L["origin"] == "MIXED") else 0.0
        comp = {"reactions": (min(reactions / 5, 1.0), 35), "reaction_quality": (min(mean_rq / 2, 1.0), 20),
                "timeframe": (w, 15), "role_reversal": (flip, 10), "recency": (recency, 20)}
        bd = {k2: {"value": round(v, 4), "weight": wt, "points": round(v * wt, 2)} for k2, (v, wt) in comp.items()}
        first = L["_members"][0]
        out.append({
            "level_id": f"{P.symbol}-{P.tf}-L-{first['pivot_time_raw']}-{L['_members'][1]['pivot_time_raw']}",
            "symbol": P.symbol, "timeframe": P.tf, "source": "SWING_CLUSTER",
            "formation": {
                "centre": _r(L["_centre"]), "band_low": _r(L["_lo"]), "band_high": _r(L["_hi"]),
                "width_atr": _r((L["_hi"] - L["_lo"]) / L["_a"], 4), "atr_ref": _r(L["_a"]),
                "origin": L["origin"], "confirmation_time_raw": int(P.t[L["_confirm"]]) + P.tf_seconds,
                "member_pivots": [{"type": m["type"], "price": m["price"], "pivot_time_raw": m["pivot_time_raw"],
                                   "confirmation_time_raw": m["confirmation_time_raw"], "reaction_atr": m["reaction_atr"],
                                   "candle": _candle(P, m["pivot_index"], "pivot")} for m in L["_members"]],
            },
            "lifecycle": {
                "asof_time_raw": int(P.t[last]), "status": lc["status"], "role": lc["role"],
                "reaction_count": reactions, "extra_reaction_pivots": [
                    {"type": x["type"], "price": x["price"], "pivot_time_raw": x["pivot_time_raw"]} for x in extra],
                "touches": lc["touches"], "sweeps": lc["sweeps"], "retests": lc["retests"],
                "false_breakouts": lc["false_breakouts"], "events": lc["events"],
                "distance_atr": _r((P.c[last] - L["_centre"]) / P.atr[last], 4) if P.atr[last] == P.atr[last] else None,
            },
            "strength": {"total": round(sum(v["points"] for v in bd.values()), 2), "breakdown": bd,
                         "active": lc["status"] not in INACTIVE,
                         "note": "level strength ranks technical significance (0-100); not a probability"},
            "invalidation": _invalidation(L["_lo"], L["_hi"], lc["role"], L["_a"], q),
        })
    return out


# --------------------------------------------------------------------------- daily / session levels
def _point_level(P, kind, price, start_idx, asof, src_candle, q, ref_time_raw, extra=None):
    a = P.atr[min(start_idx, asof)] if start_idx <= asof else P.atr[asof]
    a = a if a == a and a > 0 else None
    half = (q["min_band_atr"] * a / 2) if a else 0.0
    lo, hi = price - half, price + half
    lc = level_lifecycle(P, lo, hi, start_idx, asof, q, q["max_age_bars"].get(P.tf, 480)) if a else \
        {"status": "INSUFFICIENT_DATA", "role": None, "events": [], "touches": 0, "sweeps": 0, "retests": 0, "false_breakouts": 0}
    return {"level_id": f"{P.symbol}-{kind}-{ref_time_raw}", "symbol": P.symbol, "timeframe": "D1" if kind in ("PDH", "PDL") else P.tf,
            "source": kind, "formation": {"centre": _r(price), "band_low": _r(lo), "band_high": _r(hi), "atr_ref": _r(a),
                                          "confirmation_time_raw": ref_time_raw, "source_candle": src_candle, **(extra or {})},
            "lifecycle": {"asof_time_raw": int(P.t[asof]), "evaluated_on": P.tf, "status": lc["status"], "role": lc["role"],
                          "touches": lc["touches"], "sweeps": lc["sweeps"], "retests": lc["retests"],
                          "false_breakouts": lc["false_breakouts"], "events": lc["events"],
                          "distance_atr": _r((P.c[asof] - price) / P.atr[asof], 4) if P.atr[asof] == P.atr[asof] else None},
            "invalidation": _invalidation(lo, hi, lc["role"] or "SUPPORT", a or 0.0, q)}


def daily_levels(d1_closed: pd.DataFrame, P, params: dict | None = None, asof: int | None = None) -> list[dict]:
    """PDH / PDL from the last D1 candle CLOSED at the analysis time (broker day), evaluated on P (e.g. M15)."""
    q = merged(params)
    last = P.n - 1 if asof is None else asof
    t_close = int(P.t[last]) + P.tf_seconds
    d = d1_closed[(d1_closed["time_raw"] + 86400) <= t_close]
    if d.empty:
        return []
    row = d.iloc[-1]
    d_close = int(row["time_raw"]) + 86400
    start = next((i for i in range(P.n) if P.t[i] >= d_close), None)
    if start is None or start > last:
        start = last + 1
    src = {"time_raw": int(row["time_raw"]), "open": float(row["open"]), "high": float(row["high"]),
           "low": float(row["low"]), "close": float(row["close"]), "note": "broker day"}
    return [_point_level(P, "PDH", float(row["high"]), start, last, src, q, d_close),
            _point_level(P, "PDL", float(row["low"]), start, last, src, q, d_close)]


def session_of_utc(utc_iso: str, sessions: dict) -> str | None:
    ts = pd.Timestamp(utc_iso)
    for name, (tz, a, b) in sessions.items():
        loc = ts.tz_convert(tz)
        m = loc.hour * 60 + loc.minute
        ah, am = map(int, a.split(":"))
        bh, bm = map(int, b.split(":"))
        if ah * 60 + am <= m < bh * 60 + bm and loc.weekday() < 5:
            return name
    return None


def session_levels(P, params: dict | None = None, asof: int | None = None) -> dict:
    """Highs/lows of the most recent COMPLETED session of each name (and the developing one), only from
    candles whose UTC time is verified. Otherwise the session is reported UNAVAILABLE (never guessed)."""
    q = merged(params)
    last = P.n - 1 if asof is None else asof
    end_utc = P.utc[last]
    if not end_utc:
        return {"status": "UNAVAILABLE_CLOCK_UNVERIFIED", "levels": []}
    now = pd.Timestamp(end_utc) + pd.Timedelta(seconds=P.tf_seconds)
    groups: dict[tuple, list[int]] = {}
    for i in range(0, last + 1):
        u = P.utc[i]
        if not u:
            continue
        for name, (tz, a, b) in q["sessions"].items():
            loc = pd.Timestamp(u).tz_convert(tz)
            m = loc.hour * 60 + loc.minute
            ah, am = map(int, a.split(":"))
            bh, bm = map(int, b.split(":"))
            if ah * 60 + am <= m < bh * 60 + bm and loc.weekday() < 5:
                groups.setdefault((name, loc.date().isoformat()), []).append(i)
    out = []
    for name, (tz, a, b) in q["sessions"].items():
        keys = sorted(k for k in groups if k[0] == name)
        for key in keys[-2:]:
            idx = groups[key]
            bh, bm = map(int, b.split(":"))
            sess_end = pd.Timestamp(f"{key[1]} {b}").tz_localize(tz).tz_convert("UTC")
            complete = now >= sess_end
            # completeness also requires no unverified candle inside the session window
            hi_i = max(idx, key=lambda i: P.h[i])
            lo_i = min(idx, key=lambda i: P.l[i])
            start = max(idx) + 1
            extra = {"session": name, "session_date_local": key[1], "complete": bool(complete), "candles": len(idx)}
            out.append(_point_level(P, f"{name}_HIGH", float(P.h[hi_i]), start, last, _candle(P, hi_i, "session_high"), q,
                                    int(P.t[max(idx)]) + P.tf_seconds, extra))
            out.append(_point_level(P, f"{name}_LOW", float(P.l[lo_i]), start, last, _candle(P, lo_i, "session_low"), q,
                                    int(P.t[max(idx)]) + P.tf_seconds, extra))
    return {"status": "AVAILABLE" if out else "NO_SESSIONS_IN_WINDOW", "levels": out}
