"""Market structure: swing sequence (HH/HL/LH/LL), BOS / CHoCH, sweeps, displacement, acceptance.

Two degrees on the same timeframe (configurable):
  internal  k = 2, minimum swing amplitude 0.5 ATR   -> minor structure (never labelled significant)
  external  k = 5, minimum swing amplitude 1.5 ATR   -> major structure (significant BOS / CHoCH)

Swing filter (zig-zag, causal): a newly confirmed swing is kept only if its distance from the last kept
OPPOSITE swing is >= min_swing_atr * ATR(confirmation). Two consecutive swings of the same type keep the
more extreme one. Labels: highs HH / LH / EH, lows HL / LL / EL versus the previous kept same-type swing.

Breaks are evaluated on each candle t against kept swings confirmed BEFORE t:
  close break   C_t beyond the swing by >= break_close_atr * ATR_t      -> BOS / CHoCH (one per swing)
  wick only     H_t beyond the swing but the close is not a close break:
                  close back on the original side -> LIQUIDITY_SWEEP (sweep & reclaim)
                  close beyond but < threshold    -> UNCONFIRMED_PENETRATION
  BOS   = break in the direction of the current break-state (or first break)
  CHoCH = first close break against the current break-state
Displacement: the breaking candle (or one of the 2 before it) has body >= disp_body_atr * ATR and
body/range >= disp_body_ratio.
Acceptance: the next ``accept_bars`` closes all stay beyond the broken swing -> ACCEPTED; any close back
through it first -> REJECTED (failed breakout; the break-state reverts). Until then PENDING.
Significance: internal breaks are MINOR. External breaks are PROVISIONAL while pending, SIGNIFICANT once
ACCEPTED and FAILED when REJECTED, so a break that fails two candles later is never called significant
(live check 2026-12-01: ~1 accepted external break per 20 candles, ~1 accepted CHoCH per 80-95 candles).
"""

from __future__ import annotations

from .swings import confirmed_swings

DEFAULTS = {
    "internal": {"k": 2, "min_swing_atr": 0.5},
    "external": {"k": 5, "min_swing_atr": 1.5},
    "break_close_atr": 0.10,
    "accept_bars": 2,
    "disp_body_atr": 1.2,
    "disp_body_ratio": 0.6,
    "recent_events": 12,
}


def merged(p: dict | None) -> dict:
    q = {**DEFAULTS, **(p or {})}
    q["internal"] = {**DEFAULTS["internal"], **((p or {}).get("internal") or {})}
    q["external"] = {**DEFAULTS["external"], **((p or {}).get("external") or {})}
    return q


def _disp(P, t, q) -> bool:
    for i in range(max(0, t - 2), t + 1):
        rng = P.h[i] - P.l[i]
        body = abs(P.c[i] - P.o[i])
        a = P.atr[i]
        if rng > 0 and a == a and body >= q["disp_body_atr"] * a and body / rng >= q["disp_body_ratio"]:
            return True
    return False


def analyze_degree(P, degree: str, params: dict | None = None, asof: int | None = None) -> dict:
    q = merged(params)
    dq = q[degree]
    last = P.n - 1 if asof is None else asof
    pending = {}  # confirm_index -> swings confirmed at that candle
    for s in confirmed_swings(P, dq["k"], upto=last):
        pending.setdefault(s["confirm_index"], []).append(s)
    kept: list[dict] = []
    events: list[dict] = []
    state, prev_state = "UNDEFINED", "UNDEFINED"
    open_ev = []  # events awaiting acceptance
    broken = set()
    swept = set()

    def label(sw):
        same = [x for x in kept[:-1] if x["type"] == sw["type"]]
        if not same:
            return None
        p0 = same[-1]["price"]
        if sw["type"] == "HIGH":
            return "HH" if sw["price"] > p0 else "LH" if sw["price"] < p0 else "EH"
        return "HL" if sw["price"] > p0 else "LL" if sw["price"] < p0 else "EL"

    for t in range(0, last + 1):
        a = P.atr[t]
        # 1) acceptance of open break events
        for ev in list(open_ev):
            lvl, d = ev["level"], ev["dir"]
            back = (P.c[t] <= lvl) if d == 1 else (P.c[t] >= lvl)
            if back:
                ev["acceptance"] = "REJECTED"
                ev["acceptance_time_raw"] = int(P.t[t])
                if ev["degree"] == "external":
                    ev["significance"], ev["significant"] = "FAILED", False
                open_ev.remove(ev)
                if ev["kind"].startswith("CHOCH") or state != ev["state_before"]:
                    state = ev["state_before"]
            elif t - ev["_t"] >= q["accept_bars"]:
                ev["acceptance"] = "ACCEPTED"
                ev["acceptance_time_raw"] = int(P.t[t])
                if ev["degree"] == "external":
                    ev["significance"], ev["significant"] = "SIGNIFICANT", True
                open_ev.remove(ev)
        # 2) breaks against kept swings confirmed before t
        if a == a and kept:
            for typ, d in (("HIGH", 1), ("LOW", -1)):
                cands = [x for x in kept if x["type"] == typ and x["_id"] not in broken]
                if not cands:
                    continue
                sw = cands[-1]
                lvl = sw["price"]
                thr = lvl + d * q["break_close_atr"] * a
                wick = (P.h[t] > lvl) if d == 1 else (P.l[t] < lvl)
                close_break = (P.c[t] > thr) if d == 1 else (P.c[t] < thr)
                if close_break:
                    bull = d == 1
                    against = (state == "BEARISH" and bull) or (state == "BULLISH" and not bull)
                    kind = ("CHOCH_" if against else "BOS_") + ("UP" if bull else "DOWN")
                    ev = {"kind": kind, "degree": degree, "significant": False,
                          "significance": "PROVISIONAL" if degree == "external" else "MINOR",
                          "dir": d, "level": lvl, "broken_swing_pivot_time_raw": sw["pivot_time_raw"],
                          "broken_swing_label": sw.get("label"),
                          "break_time_raw": int(P.t[t]), "break_close": float(P.c[t]),
                          "break_distance_atr": round(float(d * (P.c[t] - lvl) / a), 4),
                          "confirmation": "CANDLE_CLOSE", "displacement": _disp(P, t, q),
                          "state_before": state, "acceptance": "PENDING", "acceptance_time_raw": None, "_t": t}
                    events.append(ev)
                    open_ev.append(ev)
                    broken.add(sw["_id"])
                    prev_state, state = state, ("BULLISH" if bull else "BEARISH")
                elif wick and sw["_id"] not in swept:
                    reclaimed = (P.c[t] < lvl) if d == 1 else (P.c[t] > lvl)
                    events.append({"kind": "LIQUIDITY_SWEEP_" + ("HIGH" if d == 1 else "LOW") if reclaimed
                                   else "UNCONFIRMED_PENETRATION_" + ("UP" if d == 1 else "DOWN"),
                                   "degree": degree, "significant": False, "significance": "WICK_ONLY", "dir": d, "level": lvl,
                                   "broken_swing_pivot_time_raw": sw["pivot_time_raw"],
                                   "broken_swing_label": sw.get("label"), "break_time_raw": int(P.t[t]),
                                   "wick_extreme": float(P.h[t] if d == 1 else P.l[t]), "break_close": float(P.c[t]),
                                   "penetration_atr": round(float(d * ((P.h[t] if d == 1 else P.l[t]) - lvl) / a), 4),
                                   "confirmation": "WICK_ONLY", "_t": t})
                    swept.add(sw["_id"])
        # 3) swings confirmed at t become available from t+1
        for sw in pending.get(t, []):
            aa = sw["atr_at_confirm"]
            if aa is None:
                continue
            sw = {**sw, "_id": (sw["type"], sw["pivot_index"])}
            if kept and kept[-1]["type"] == sw["type"]:
                more = sw["price"] > kept[-1]["price"] if sw["type"] == "HIGH" else sw["price"] < kept[-1]["price"]
                if more:
                    kept[-1] = sw
                    sw["label"] = label(sw)
                continue
            opp = kept[-1] if kept else None
            if opp is None or abs(sw["price"] - opp["price"]) >= dq["min_swing_atr"] * aa:
                kept.append(sw)
                sw["label"] = label(sw)

    highs = [x for x in kept if x["type"] == "HIGH"]
    lows = [x for x in kept if x["type"] == "LOW"]
    if len(highs) >= 2 and len(lows) >= 2:
        hh, hl = highs[-1]["price"] > highs[-2]["price"], lows[-1]["price"] > lows[-2]["price"]
        lh, ll = highs[-1]["price"] < highs[-2]["price"], lows[-1]["price"] < lows[-2]["price"]
        seq = "BULLISH" if hh and hl else "BEARISH" if lh and ll else "RANGING"
    else:
        seq = "UNDEFINED"
    structure = seq if seq != "UNDEFINED" else state
    clean = lambda d: {k: v for k, v in d.items() if not k.startswith("_")}
    breaks = [e for e in events if e["confirmation"] == "CANDLE_CLOSE"]
    return {
        "degree": degree, "k": dq["k"], "min_swing_atr": dq["min_swing_atr"],
        "asof_time_raw": int(P.t[last]) if P.n else None,
        "break_state": state, "sequence_bias": seq, "structure": structure,
        "swings": [clean(x) for x in kept],
        "events": [clean(e) for e in events],
        "last_break": clean(breaks[-1]) if breaks else None,
        "counts": {k: sum(e["kind"].startswith(k) for e in events)
                   for k in ("BOS_UP", "BOS_DOWN", "CHOCH_UP", "CHOCH_DOWN", "LIQUIDITY_SWEEP", "UNCONFIRMED")},
        "significant_breaks": sum(e.get("significance") == "SIGNIFICANT" for e in events),
        "failed_breaks": sum(e.get("significance") == "FAILED" for e in events),
    }


def analyze(P, params: dict | None = None, asof: int | None = None) -> dict:
    if P.n == 0:
        return {"internal": None, "external": None, "structure": "INSUFFICIENT_DATA"}
    ext = analyze_degree(P, "external", params, asof)
    inn = analyze_degree(P, "internal", params, asof)
    return {"external": ext, "internal": inn, "structure": ext["structure"],
            "internal_structure": inn["structure"],
            "internal_vs_external": "ALIGNED" if ext["structure"] == inn["structure"] else "DIVERGENT"}
