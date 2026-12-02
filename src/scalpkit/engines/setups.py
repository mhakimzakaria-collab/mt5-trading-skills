"""Persistent setup lifecycle (Phase 4.1): deterministic, event-sourced reconstruction from closed candles.

A SETUP is separate from a ZONE. The zone lifecycle (engines/snd.py) describes the zone itself. The setup
lifecycle describes one trading opportunity built on a zone group (or, for breakout-retests, on a broken
structural level). Setups are rebuilt at every analysis time T by walking the closed candles of the walk
timeframe (M5 by default) from the moment the zone became available up to T. Nothing is stored between runs,
so historical replay and live snapshot reconstruction give the same answer for the same candles (prefix
invariance), and nothing after T is ever read.

NOTATION  d = +1 for a demand / bullish setup, -1 for a supply / bearish setup. ATR = ATR14 of the last M15
candle closed at or before the walk candle's close (causal). "Near edge" = the entry-range edge price meets
first coming from the away side; "far edge" = the other edge.

ZONE AVAILABILITY  a member zone is usable from the close of its confirmation candle
(formation.confirmation_time_raw). At walk candle j only members available before j opened are used; the
group's touch edge at j is the near edge of those members (higher-timeframe zones become usable as soon as
they exist; their touches are measured on walk-timeframe candles, so no higher-timeframe visibility delay).

DISTINCT TOUCH  candle j touches if its wick reaches the near edge (d=+1: low <= edge; d=-1: high >= edge).
A touch is DISTINCT only when the setup is ARMED. The walk starts armed when the first usable candle closes at
least rearm_atr * ATR away from the edge; any touch disarms; a close >= rearm_atr * ATR beyond the edge on the
away side re-arms. Consecutive candles inside the zone therefore never count as separate touches.

TYPE 2  SND_CONFIRMED_PULLBACK (primary model; default)
  TAPPED          first distinct touch of the group (setup identity is fixed here)
  CONFIRMED       a configured confirmation (see CONFIRMATIONS) whose evidence candle opened at or after the
                  first touch and became visible (candle close) within tapped_valid_minutes of the first touch.
                  The entry range (group core of the members usable at that moment), the near/far edges and
                  the structural anchor are FROZEN here.
  position at each later close c (dep = d * (c - near_edge) / ATR):
    inside the range, or 0 < dep <= entry_dev_atr   -> ENTRY_CANDIDATE, order MARKET
    entry_dev_atr < dep <= pullback_limit_max_atr  -> ENTRY_CANDIDATE, order LIMIT at the near edge
                                                      (pending pullback order; price has departed)
    dep beyond pullback_limit_max_atr              -> AWAITING_PULLBACK (departed; no executable order)
    beyond the range on the stop side (dep < 0)    -> CONFIRMED (awaiting a reclaim; no order)
  a later distinct touch (the second touch) never resets the confirmation; when price returns into the
  range the setup becomes ENTRY_CANDIDATE again without a new BOS (unless require_reconfirmation)
  CONSUMED        the order presented at the previous close would have filled on this candle: MARKET at the
                  candle open; LIMIT when the candle reaches the near edge (BUY LIMIT ask = edge + spread fills
                  when bid <= edge; SELL LIMIT at bid = edge fills when bid >= edge)
  EXPIRED         TAPPED for longer than tapped_valid_minutes, or confirmed for longer than
                  confirmed_valid_minutes after the confirmation became visible
  INVALIDATED     an M15 close beyond the frozen anchor distal by invalidation_close_atr * ATR (the zone has
                  failed; no new setup is started on this group afterwards), or a contradictory event after
                  confirmation (profile: M15_SIGNIFICANT_CHOCH = an accepted opposite external M15 CHoCH;
                  M5_CHOCH = any non-rejected opposite M5 CHoCH)
  a confirming break that is later REJECTED (closes back through its level within accept_bars) revokes the
  confirmation from the moment the rejection is visible, unless the entry was already consumed; the setup
  returns to TAPPED (same identity, same first-touch expiry) and may confirm again.
  After a terminal state a later distinct touch starts a NEW setup (new identity); terminal setups are never
  resurrected.

TYPE 1  SND_FRESH_FIRST_TOUCH (experimental): a fresh group (no touch since availability) whose best zone
  score >= fresh_min_zone_score. While price is within fresh_limit_max_atr of the near edge a LIMIT at the
  near edge is presented (ENTRY_CANDIDATE); the first touch consumes it (or EXPIRES it when no order was
  pending). No prior confirmation.

TYPE 3  BREAKOUT_RETEST (experimental): a close-confirmed M15 BOS/CHoCH (accepted when
  retest_require_accepted) of level L defines a virtual entry range L +/- retest_band_atr * ATR. The break is
  the structural evidence (CONFIRMED at its visibility); the same pullback / consumption / expiry
  (retest_valid_minutes) / invalidation rules then apply. It does not need the original SND zone.

CONFIRMATIONS (closed candles only; visible at the evidence candle's close)
  STRUCTURE         structure_tf (M5) CHoCH/BOS in the trade direction (external 1.0, internal 0.7)
  REJECTION         a walk candle that touches the near edge and closes back beyond it with body ratio
                    >= rejection_body_ratio in the trade direction and the close in the outer
                    rejection_close_frac of its range
  SWEEP_RECLAIM     a structure_tf liquidity sweep on the zone side within 0.5 ATR of the zone, or a walk
                    candle whose wick passes the far edge and closes back inside / beyond it
  M1_STRUCTURE / M1_SWEEP_RECLAIM   the same on M1 (needs M1 candles)
"""

from __future__ import annotations

import bisect

from ..core.hashing import canonical_hash

TF_SECONDS = {"D1": 86400, "H1": 3600, "M30": 1800, "M15": 900, "M5": 300, "M1": 60}
ENTRY_TYPES = ("SND_FRESH_FIRST_TOUCH", "SND_CONFIRMED_PULLBACK", "BREAKOUT_RETEST")
CONFIRMED_FAMILY = ("CONFIRMED", "AWAITING_PULLBACK", "ENTRY_CANDIDATE")
TERMINAL = ("CONSUMED", "EXPIRED", "INVALIDATED")
DEFAULTS = {
    "walk_tf": "M5",
    "rearm_atr": 0.5,
    "entry_dev_atr": 0.25,
    "pullback_limit_max_atr": 1.0,
    "tapped_valid_minutes": 120,
    "confirmed_valid_minutes": 120,
    "confirmations": ["STRUCTURE"],
    "structure_tf": "M5",
    "structure_degrees": ["external", "internal"],
    "require_reconfirmation": False,
    "revoke_on_failed_break": True,
    "invalidation_close_atr": 0.10,
    "contradiction": "M15_SIGNIFICANT_CHOCH",
    "terminal_display_minutes": 60,
    "watch_atr": 3.0,
    "rejection_body_ratio": 0.5,
    "rejection_close_frac": 0.6,
    "sweep_zone_atr": 0.5,
    "fresh_min_zone_score": 70.0,
    "fresh_limit_max_atr": 1.5,
    "retest_band_atr": 0.25,
    "retest_require_accepted": True,
    "retest_degrees": ["external"],
    "retest_valid_minutes": 180,
    "retest_max_breaks": 2,
}
NOTE = ("Setup lifecycle reconstructed from closed candles only (deterministic, replay-safe). States are "
        "technical; execution and account eligibility are evaluated separately in the trade plan.")


def params(p: dict | None) -> dict:
    return {**DEFAULTS, **(p or {})}


# --------------------------------------------------------------------------- shared geometry (one definition)
def departure_atr(d: int, price: float, near_edge: float, atr: float) -> float:
    """> 0: price is beyond the near edge on the away side (departed from the entry range), in ATR units."""
    return d * (price - near_edge) / atr if atr else 0.0


def classify_position(d: int, price: float, lo: float, hi: float, atr: float, dev_atr: float,
                      limit_max_atr: float | None) -> tuple[str, float]:
    """Single departure rule shared by the setup walk (candle closes), confluence and the trade plan (live
    executable quote). Returns (MARKET | LIMIT | AWAIT_PULLBACK | AWAIT_RECLAIM, departure in ATR)."""
    near = hi if d == 1 else lo
    dep = departure_atr(d, price, near, atr)
    if lo <= price <= hi or 0 < dep <= dev_atr:
        return "MARKET", dep
    if dep > dev_atr:
        if limit_max_atr is None or dep <= limit_max_atr:
            return "LIMIT", dep
        return "AWAIT_PULLBACK", dep
    return "AWAIT_RECLAIM", dep


def _iv(z):
    f = z["formation"]
    return min(f["proximal"], f["distal"]), max(f["proximal"], f["distal"])


# --------------------------------------------------------------------------- walk series
class _Walk:
    def __init__(self, P: dict, tf: str):
        F = P.get(tf)
        self.ok = F is not None and F.n > 0
        if not self.ok:
            return
        self.tf, self.sec = tf, TF_SECONDS[tf]
        self.t = [int(x) for x in F.t]
        self.o, self.h, self.l, self.c = (list(map(float, a)) for a in (F.o, F.h, F.l, F.c))
        m15 = P.get("M15")
        self.m15_close = [int(x) + 900 for x in m15.t] if m15 is not None and m15.n else []
        self.m15_c = [float(x) for x in m15.c] if self.m15_close else []
        self.m15_atr = [float(x) for x in m15.atr] if self.m15_close else []

    def atr_at(self, close_time: int) -> float | None:
        k = bisect.bisect_right(self.m15_close, close_time) - 1
        if k < 0:
            return None
        a = self.m15_atr[k]
        return a if a == a and a > 0 else None

    def m15_closes_between(self, t0: int, t1: int):
        """M15 candles whose close lies in (t0, t1]."""
        i = bisect.bisect_right(self.m15_close, t0)
        j = bisect.bisect_right(self.m15_close, t1)
        return [(self.m15_close[k], self.m15_c[k], self.m15_atr[k]) for k in range(i, j)]


# --------------------------------------------------------------------------- confirmation evidence
def _structure_events(struct: dict, tf: str, degrees, d: int, P: dict) -> list[dict]:
    want = ("CHOCH_UP", "BOS_UP") if d == 1 else ("CHOCH_DOWN", "BOS_DOWN")
    sec = TF_SECONDS[tf]
    out = []
    for deg in degrees:
        for e in ((struct.get(tf) or {}).get(deg) or {}).get("events", []):
            if e["kind"] in want and e.get("confirmation") in (None, "CANDLE_CLOSE"):
                rev = None
                if e.get("acceptance") == "REJECTED" and e.get("acceptance_time_raw") is not None:
                    rev = int(e["acceptance_time_raw"]) + sec
                out.append({"type": ("M1_" if tf == "M1" else "") + "STRUCTURE", "timeframe": tf, "degree": deg,
                            "kind": e["kind"], "level": e.get("level"), "time_raw": int(e["break_time_raw"]),
                            "visible_time_raw": int(e["break_time_raw"]) + sec, "revoke_time_raw": rev,
                            "acceptance": e.get("acceptance"), "displacement": e.get("displacement"),
                            "value": 1.0 if deg == "external" else 0.7})
    return out


def _sweep_events(struct: dict, tf: str, d: int, zlo: float, zhi: float, atr_ref: float) -> list[dict]:
    want = "LIQUIDITY_SWEEP_LOW" if d == 1 else "LIQUIDITY_SWEEP_HIGH"
    sec = TF_SECONDS[tf]
    out = []
    for deg in ("external", "internal"):
        for e in ((struct.get(tf) or {}).get(deg) or {}).get("events", []):
            if e["kind"] == want:
                gap = max(0.0, max(zlo, e["level"]) - min(zhi, e["level"]))
                if gap <= atr_ref:
                    out.append({"type": ("M1_" if tf == "M1" else "") + "SWEEP_RECLAIM", "timeframe": tf, "degree": deg,
                                "kind": e["kind"], "level": e["level"], "wick_extreme": e.get("wick_extreme"),
                                "time_raw": int(e["break_time_raw"]), "visible_time_raw": int(e["break_time_raw"]) + sec,
                                "revoke_time_raw": None, "value": 0.8})
    return out


def _contradictions(struct: dict, d: int, mode: str) -> list[int]:
    """Visibility times of contradictory events (opposite direction)."""
    out = []
    if mode == "M15_SIGNIFICANT_CHOCH":
        opp = "CHOCH_DOWN" if d == 1 else "CHOCH_UP"
        for e in ((struct.get("M15") or {}).get("external") or {}).get("events", []):
            if e["kind"] == opp and e.get("acceptance") == "ACCEPTED" and e.get("acceptance_time_raw") is not None:
                out.append(int(e["acceptance_time_raw"]) + 900)
    elif mode == "M5_CHOCH":
        opp = "CHOCH_DOWN" if d == 1 else "CHOCH_UP"
        for deg in ("external", "internal"):
            for e in ((struct.get("M5") or {}).get(deg) or {}).get("events", []):
                if e["kind"] == opp and e.get("acceptance") != "REJECTED":
                    out.append(int(e["break_time_raw"]) + 300)
    return sorted(out)


# --------------------------------------------------------------------------- instance bookkeeping
def _new_instance(entry_type, side, d, ident, extra, state, time_raw, reason):
    code = {"SND_FRESH_FIRST_TOUCH": "T1", "SND_CONFIRMED_PULLBACK": "T2", "BREAKOUT_RETEST": "T3"}[entry_type]
    inst = {"setup_id": f"S{code}-{side[0]}-{canonical_hash([entry_type, side, ident])[:12]}",
            "entry_type": entry_type, "side": side, "d": d, **extra,
            "touch_times_raw": [], "distinct_touch_count": 0,
            "confirmation": None, "revocations": [],
            "departure": {"departed": False, "first_departed_time_raw": None, "max_departure_atr": None,
                          "returned_to_range": False, "return_time_raw": None},
            "entry_range": None, "anchor": None,
            "state": state, "state_time_raw": time_raw, "order": None, "order_price": None,
            "expiry_time_raw": None, "invalidation": None, "consumption": {"consumed": False},
            "history": [{"state": state, "time_raw": time_raw, "reason": reason}], "terminal_reason": None}
    return inst


def _go(inst, state, time_raw, reason, order=None, order_price=None):
    inst["order"], inst["order_price"] = order, order_price
    if inst["state"] != state:
        inst["state"], inst["state_time_raw"] = state, time_raw
        inst["history"].append({"state": state, "time_raw": time_raw, "reason": reason})
        if state in TERMINAL:
            inst["terminal_reason"] = reason


def _confirmed_step(inst, W, j, close_j, atr, q, contra, sweep_win, sp_note=None):
    """Advance a confirmed-family instance through walk candle j. Returns True if it became terminal."""
    d = inst["d"]
    er = inst["entry_range"]
    # 1) consumption of the order presented at the previous close
    if inst["order"] == "MARKET":
        inst["consumption"] = {"consumed": True, "time_raw": W.t[j], "order": "MARKET", "price_chart": W.o[j],
                               "basis": "market order at the open of the next candle (technical reconstruction)"}
        _go(inst, "CONSUMED", W.t[j], "entry consumed: market order at candle open")
        return True
    if inst["order"] == "LIMIT":
        edge = inst["order_price"]
        if (W.l[j] <= edge) if d == 1 else (W.h[j] >= edge):
            inst["consumption"] = {"consumed": True, "time_raw": W.t[j], "order": "LIMIT", "price_chart": edge,
                                   "basis": "pending limit at the near edge reached (BUY: bid <= edge, ask = edge + "
                                            "spread; SELL: bid >= edge)"}
            _go(inst, "CONSUMED", W.t[j], "entry consumed: pending pullback limit filled")
            return True
    # 2) contradiction
    cv = inst["confirmation"]["visible_time_raw"]
    for tv in contra:
        if cv < tv <= close_j:
            inst["invalidation"] = {"reason": f"contradictory event ({q['contradiction']})", "time_raw": tv}
            _go(inst, "INVALIDATED", tv, f"contradictory event {q['contradiction']} after confirmation")
            return True
    # 3) expiry
    if close_j > inst["expiry_time_raw"]:
        _go(inst, "EXPIRED", inst["expiry_time_raw"], "confirmed setup window ended before entry")
        return True
    # 4) position at this close
    pos, dep = classify_position(d, W.c[j], er["low"], er["high"], atr, q["entry_dev_atr"], q["pullback_limit_max_atr"])
    dp = inst["departure"]
    dp["max_departure_atr"] = round(dep, 4) if dp["max_departure_atr"] is None else round(max(dp["max_departure_atr"], dep), 4)
    if dep > q["entry_dev_atr"] and not dp["departed"]:
        dp["departed"], dp["first_departed_time_raw"] = True, close_j
    if dp["departed"] and pos == "MARKET" and not dp["returned_to_range"]:
        dp["returned_to_range"], dp["return_time_raw"] = True, close_j
    if pos == "MARKET":
        _go(inst, "ENTRY_CANDIDATE", close_j, "price inside the entry range: market entry candidate", "MARKET", None)
    elif pos == "LIMIT":
        _go(inst, "ENTRY_CANDIDATE", close_j, "price departed within the pullback-limit distance: pending limit at "
            "the near edge", "LIMIT", er["near_edge"])
    elif pos == "AWAIT_PULLBACK":
        _go(inst, "AWAITING_PULLBACK", close_j, f"price departed {round(dep, 2)} ATR: awaiting a pullback")
    else:
        _go(inst, "CONFIRMED", close_j, "price beyond the entry range on the stop side: awaiting a reclaim")
    return False


# --------------------------------------------------------------------------- SND group setups (types 1 and 2)
def _group_members(g, zones_by_id):
    ms = [zones_by_id[z] for z in g["member_zone_ids"] if z in zones_by_id]
    from .zone_groups import _anchor_key

    return sorted(ms, key=lambda z: z["formation"]["confirmation_time_raw"]), _anchor_key


def _active_geometry(members, anchor_key, d, t_open):
    act = [z for z in members if z["formation"]["confirmation_time_raw"] <= t_open]
    if not act:
        return None
    ivs = [_iv(z) for z in act]
    lo, hi = min(a for a, _ in ivs), max(b for _, b in ivs)
    c0, c1 = max(a for a, _ in ivs), min(b for _, b in ivs)
    anchor = sorted(act, key=anchor_key)[0]
    core = (c0, c1) if c0 <= c1 else _iv(anchor)
    return {"touch_edge": hi if d == 1 else lo, "envelope": (lo, hi), "core": core,
            "anchor_id": anchor["formation"]["zone_id"], "anchor_distal": anchor["formation"]["distal"],
            "member_ids": sorted(z["formation"]["zone_id"] for z in act)}


def _freeze(geo, d):
    lo, hi = geo["core"]
    return {"low": lo, "high": hi, "near_edge": hi if d == 1 else lo, "far_edge": lo if d == 1 else hi,
            "basis": "group core of the member zones usable at confirmation (frozen)"}


def _zone_expiry(members, snd_max_age: dict) -> int | None:
    ex = []
    for z in members:
        f = z["formation"]
        tf = f.get("timeframe", "M15")
        ex.append(f["confirmation_time_raw"] + int(snd_max_age.get(tf, 240)) * TF_SECONDS.get(tf, 900))
    return max(ex) if ex else None


def snd_setups(g: dict, zones_by_id: dict, P: dict, struct: dict, T: int, q: dict, entry_types, snd_max_age: dict,
               W: _Walk | None = None) -> dict:
    """Rebuild type-1 / type-2 setups on one zone group. Returns {entry_type: {instances, current, potential}}."""
    W = W or _Walk(P, q["walk_tf"])
    out = {}
    if not W.ok:
        return out
    d = 1 if g["side"] == "DEMAND" else -1
    members, akey = _group_members(g, zones_by_id)
    if not members:
        return out
    avail0 = members[0]["formation"]["confirmation_time_raw"]
    j0 = bisect.bisect_left(W.t, avail0)
    contra = _contradictions(struct, d, q["contradiction"])
    zexp = _zone_expiry(members, snd_max_age)
    stf = q["structure_tf"] if q["structure_tf"] in P else "M5"
    struct_ev = sorted(_structure_events(struct, stf, q["structure_degrees"], d, P), key=lambda e: e["visible_time_raw"]) \
        if "STRUCTURE" in q["confirmations"] else []
    m1_ev = sorted(_structure_events(struct, "M1", ["external", "internal"], d, P), key=lambda e: e["visible_time_raw"]) \
        if "M1_STRUCTURE" in q["confirmations"] and "M1" in P else []

    want2 = "SND_CONFIRMED_PULLBACK" in entry_types
    want1 = "SND_FRESH_FIRST_TOUCH" in entry_types
    inst2, all2 = None, []
    inst1, all1 = None, []
    armed, dead, touched_ever = None, False, False
    prev_close = None
    fresh_ok = want1 and g.get("best_score", 0) >= q["fresh_min_zone_score"]
    for j in range(j0, len(W.t)):
        t_open, close_j = W.t[j], W.t[j] + W.sec
        if close_j > T:
            break
        geo = _active_geometry(members, akey, d, t_open)
        if geo is None:
            continue
        atr = W.atr_at(close_j)
        if atr is None:
            continue
        edge = geo["touch_edge"]
        touched = (W.l[j] <= edge) if d == 1 else (W.h[j] >= edge)
        if armed is None:
            armed = departure_atr(d, W.o[j], edge, atr) >= q["rearm_atr"]
        distinct = touched and armed
        # structural invalidation on M15 closes since the previous walk candle
        inv_hit = None
        if prev_close is not None and not dead:
            anchor_inst = inst2 if inst2 and inst2["anchor"] and inst2["state"] not in TERMINAL else None
            distal = anchor_inst["anchor"]["distal"] if anchor_inst else geo["anchor_distal"]
            for (mt, mc, ma) in W.m15_closes_between(prev_close, close_j):
                if ma == ma and d * (mc - distal) < -q["invalidation_close_atr"] * ma:
                    inv_hit = (mt, mc, distal)
                    break
        prev_close = close_j
        if inv_hit:
            dead = True
            for inst in (inst2, inst1):
                if inst and inst["state"] not in TERMINAL:
                    inst["invalidation"] = {"reason": "M15 close beyond the structural anchor", "time_raw": inv_hit[0],
                                            "close": inv_hit[1], "anchor_distal": inv_hit[2]}
                    _go(inst, "INVALIDATED", inv_hit[0], f"M15 close {inv_hit[1]} beyond the anchor distal {inv_hit[2]}")
        # ---------------- type 1: fresh first touch
        if fresh_ok and not dead and not touched_ever:
            if inst1 is None:
                inst1 = _new_instance("SND_FRESH_FIRST_TOUCH", g["side"], d, [geo["member_ids"], avail0],
                                      {"zone_id": geo["anchor_id"], "member_zone_ids": geo["member_ids"],
                                       "zone_available_time_raw": avail0}, "POTENTIAL", close_j, "fresh zone available")
                inst1["entry_range"] = _freeze(geo, d)
                inst1["anchor"] = {"zone_id": geo["anchor_id"], "distal": geo["anchor_distal"]}
                inst1["expiry_time_raw"] = zexp
                all1.append(inst1)
            if inst1["state"] not in TERMINAL:
                if touched:
                    if inst1["order"] == "LIMIT":
                        inst1["consumption"] = {"consumed": True, "time_raw": t_open, "order": "LIMIT",
                                                "price_chart": inst1["order_price"], "basis": "first touch filled the pending limit"}
                        _go(inst1, "CONSUMED", t_open, "first touch filled the pending fresh-zone limit")
                    else:
                        _go(inst1, "EXPIRED", close_j, "first touch happened without a pending order")
                elif zexp is not None and close_j > zexp:
                    _go(inst1, "EXPIRED", zexp, "zone expired before the first touch")
                else:
                    dep = departure_atr(d, W.c[j], inst1["entry_range"]["near_edge"], atr)
                    if 0 < dep <= q["fresh_limit_max_atr"]:
                        _go(inst1, "ENTRY_CANDIDATE", close_j, "fresh zone within reach: pending limit at the near edge",
                            "LIMIT", inst1["entry_range"]["near_edge"])
                    else:
                        _go(inst1, "POTENTIAL", close_j, "fresh zone; price not within the fresh-limit distance")
        if touched:
            touched_ever = True
        # ---------------- type 2: confirmed second-touch pullback
        if want2:
            ended_here = False                          # a candle that ends a setup cannot also open the next one
            if inst2 is not None and inst2["state"] not in TERMINAL:
                if distinct:
                    inst2["touch_times_raw"].append(t_open)
                    inst2["distinct_touch_count"] += 1
                st = inst2["state"]
                if st in CONFIRMED_FAMILY:
                    cf = inst2["confirmation"]
                    if cf.get("revoke_time_raw") and cf["revoke_time_raw"] <= close_j and q["revoke_on_failed_break"]:
                        inst2["revocations"].append({**cf, "revoked_at": cf["revoke_time_raw"]})
                        inst2["confirmation"], inst2["entry_range"] = None, None
                        _go(inst2, "TAPPED", cf["revoke_time_raw"], "confirming break failed (rejected): confirmation revoked")
                    elif q["require_reconfirmation"] and distinct:
                        inst2["revocations"].append({**cf, "revoked_at": close_j, "reason": "reconfirmation required"})
                        inst2["confirmation"], inst2["entry_range"] = None, None
                        _go(inst2, "TAPPED", close_j, "profile requires reconfirmation after a new touch")
                    else:
                        _confirmed_step(inst2, W, j, close_j, atr, q, contra, None)
                if inst2["state"] == "TAPPED":
                    _tapped_step(inst2, W, j, t_open, close_j, atr, q, geo, d, struct_ev, m1_ev, struct, stf, contra)
                ended_here = inst2["state"] == "CONSUMED"
            if (inst2 is None or inst2["state"] in TERMINAL) and distinct and not dead and not ended_here:
                ident = [geo["member_ids"], t_open]
                inst2 = _new_instance("SND_CONFIRMED_PULLBACK", g["side"], d, ident,
                                      {"zone_id": geo["anchor_id"], "member_zone_ids": geo["member_ids"],
                                       "group_id": g["group_id"], "zone_available_time_raw": avail0,
                                       "zone_formation_time_raw": (zones_by_id[geo["anchor_id"]]["formation"].get("formation_time_raw")),
                                       "first_touch_time_raw": t_open},
                                      "TAPPED", t_open, "first distinct touch of the zone group")
                inst2["touch_times_raw"].append(t_open)
                inst2["distinct_touch_count"] = 1
                inst2["anchor"] = {"zone_id": geo["anchor_id"], "distal": geo["anchor_distal"]}
                inst2["expiry_time_raw"] = t_open + int(q["tapped_valid_minutes"]) * 60
                all2.append(inst2)
                _tapped_step(inst2, W, j, t_open, close_j, atr, q, geo, d, struct_ev, m1_ev, struct, stf, contra)
        if touched:
            armed = False
        if departure_atr(d, W.c[j], edge, atr) >= q["rearm_atr"]:
            armed = True
    # current price (last close) relative to the group for POTENTIAL / watch decisions
    last_geo = _active_geometry(members, akey, d, T)
    atr_T = W.atr_at(T)
    dist = None
    jT = bisect.bisect_right(W.t, T - W.sec) - 1          # last walk candle closed at or before T
    if last_geo and atr_T and jT >= 0:
        dist = departure_atr(d, W.c[jT], last_geo["touch_edge"], atr_T)
    potential = (not dead) and dist is not None and 0 < dist <= q["watch_atr"]
    for et, insts in (("SND_CONFIRMED_PULLBACK", all2), ("SND_FRESH_FIRST_TOUCH", all1)):
        if et in entry_types:
            for i in insts:
                _finalise(i, T)
            out[et] = {"instances": insts, "current": _current(insts, T, q), "potential": potential,
                       "distance_atr": None if dist is None else round(dist, 4), "zone_dead": dead,
                       "potential_expiry_time_raw": zexp}
    return out


def _tapped_step(inst, W, j, t_open, close_j, atr, q, geo, d, struct_ev, m1_ev, struct, stf, contra):
    first = inst["first_touch_time_raw"]
    deadline = first + int(q["tapped_valid_minutes"]) * 60
    cands = []
    for e in struct_ev + m1_ev:
        if e["time_raw"] >= first and e["visible_time_raw"] <= close_j and e["visible_time_raw"] <= deadline \
                and not any(r["time_raw"] == e["time_raw"] and r["type"] == e["type"] for r in inst["revocations"]):
            if e.get("revoke_time_raw") and e["revoke_time_raw"] <= close_j and q["revoke_on_failed_break"]:
                continue
            cands.append(e)
    zlo, zhi = geo["envelope"]
    edge, far = geo["touch_edge"], (zlo if d == 1 else zhi)
    if "REJECTION" in q["confirmations"] and close_j <= deadline:
        rng = W.h[j] - W.l[j]
        body = d * (W.c[j] - W.o[j])
        touched = (W.l[j] <= edge) if d == 1 else (W.h[j] >= edge)
        if touched and rng > 0 and body >= q["rejection_body_ratio"] * rng and d * (W.c[j] - edge) > 0:
            frac = (W.c[j] - W.l[j]) / rng if d == 1 else (W.h[j] - W.c[j]) / rng
            if frac >= q["rejection_close_frac"]:
                cands.append({"type": "REJECTION", "timeframe": W.tf, "kind": "ZONE_REJECTION_CANDLE", "level": edge,
                              "time_raw": t_open, "visible_time_raw": close_j, "revoke_time_raw": None, "value": 0.8})
    for typ, tf in (("SWEEP_RECLAIM", stf), ("M1_SWEEP_RECLAIM", "M1")):
        if typ in q["confirmations"] and close_j <= deadline:
            for e in _sweep_events(struct, tf, d, zlo, zhi, q["sweep_zone_atr"] * atr):
                if e["time_raw"] >= first and e["visible_time_raw"] <= close_j:
                    cands.append(e)
            if typ == "SWEEP_RECLAIM" and ((W.l[j] < far and W.c[j] > far) if d == 1 else (W.h[j] > far and W.c[j] < far)):
                cands.append({"type": "SWEEP_RECLAIM", "timeframe": W.tf, "kind": "ZONE_FAR_EDGE_SWEEP", "level": far,
                              "wick_extreme": W.l[j] if d == 1 else W.h[j], "time_raw": t_open,
                              "visible_time_raw": close_j, "revoke_time_raw": None, "value": 0.8})
    if cands:
        cf = sorted(cands, key=lambda e: (e["visible_time_raw"], -e["value"], e["type"]))[0]
        inst["confirmation"] = cf
        inst["entry_range"] = _freeze(geo, d)
        inst["confirmation_latency_seconds"] = cf["visible_time_raw"] - first
        inst["expiry_time_raw"] = cf["visible_time_raw"] + int(q["confirmed_valid_minutes"]) * 60
        _go(inst, "CONFIRMED", cf["visible_time_raw"], f"{cf['type']} confirmation ({cf.get('timeframe')} {cf.get('kind')})")
        if cf["visible_time_raw"] <= close_j:
            pos, dep = classify_position(d, W.c[j], inst["entry_range"]["low"], inst["entry_range"]["high"], atr,
                                         q["entry_dev_atr"], q["pullback_limit_max_atr"])
            inst["departure"]["max_departure_atr"] = round(dep, 4)
            if dep > q["entry_dev_atr"]:
                inst["departure"]["departed"], inst["departure"]["first_departed_time_raw"] = True, close_j
            if pos == "MARKET":
                _go(inst, "ENTRY_CANDIDATE", close_j, "confirmed with price inside the entry range", "MARKET", None)
            elif pos == "LIMIT":
                _go(inst, "ENTRY_CANDIDATE", close_j, "confirmed after departure: pending limit at the near edge",
                    "LIMIT", inst["entry_range"]["near_edge"])
            elif pos == "AWAIT_PULLBACK":
                _go(inst, "AWAITING_PULLBACK", close_j, f"confirmed {round(dep, 2)} ATR away: awaiting a pullback")
        return
    if close_j > deadline:
        _go(inst, "EXPIRED", deadline, "no confirmation within the tapped window")


def _finalise(inst, T):
    cf = inst.get("confirmation")
    inst["confirmation_age_seconds"] = (T - cf["visible_time_raw"]) if cf else None
    if inst["state"] in CONFIRMED_FAMILY and inst["state"] not in TERMINAL and inst.get("expiry_time_raw") and T > inst["expiry_time_raw"]:
        _go(inst, "EXPIRED", inst["expiry_time_raw"], "setup window ended")


def _current(insts, T, q):
    """The live instance, else the most recent terminal one if it ended within terminal_display_minutes."""
    if not insts:
        return None
    last = insts[-1]
    if last["state"] not in TERMINAL:
        return last
    if T - (last["state_time_raw"] or 0) <= int(q["terminal_display_minutes"]) * 60:
        return last
    return None


# --------------------------------------------------------------------------- type 3: breakout and retest
def retest_setups(P: dict, struct: dict, T: int, q: dict, W: _Walk | None = None) -> list[dict]:
    W = W or _Walk(P, q["walk_tf"])
    if not W.ok:
        return []
    out = []
    for d in (1, -1):
        want = ("CHOCH_UP", "BOS_UP") if d == 1 else ("CHOCH_DOWN", "BOS_DOWN")
        evs = []
        for deg in q["retest_degrees"]:
            for e in ((struct.get("M15") or {}).get(deg) or {}).get("events", []):
                if e["kind"] not in want or e.get("confirmation") not in (None, "CANDLE_CLOSE"):
                    continue
                if q["retest_require_accepted"]:
                    if e.get("acceptance") != "ACCEPTED":
                        continue
                    vis = int(e["acceptance_time_raw"]) + 900
                else:
                    if e.get("acceptance") == "REJECTED":
                        continue
                    vis = int(e["break_time_raw"]) + 900
                if vis <= T and T - vis <= (int(q["retest_valid_minutes"]) + int(q["terminal_display_minutes"])) * 60:
                    evs.append((vis, deg, e))
        evs.sort(key=lambda x: x[0])
        contra = _contradictions(struct, d, q["contradiction"])
        for vis, deg, e in evs[-int(q["retest_max_breaks"]):]:
            j0 = bisect.bisect_left(W.t, vis)
            atr0 = W.atr_at(vis)
            if atr0 is None:
                continue
            L, band = float(e["level"]), q["retest_band_atr"] * atr0
            side = "DEMAND" if d == 1 else "SUPPLY"
            er = {"low": L - band, "high": L + band, "near_edge": L + d * band, "far_edge": L - d * band,
                  "basis": f"broken M15 level {L} +/- {q['retest_band_atr']} ATR (frozen at break visibility)"}
            cf = {"type": "BREAK_ACCEPTED" if q["retest_require_accepted"] else "BREAK", "timeframe": "M15", "degree": deg,
                  "kind": e["kind"], "level": L, "time_raw": int(e["break_time_raw"]), "visible_time_raw": vis,
                  "acceptance": e.get("acceptance"), "displacement": e.get("displacement"), "revoke_time_raw": None,
                  "value": 1.0 if e.get("displacement") else 0.7}
            inst = _new_instance("BREAKOUT_RETEST", side, d, ["M15", deg, e["kind"], L, int(e["break_time_raw"])],
                                 {"zone_id": None, "member_zone_ids": [], "group_id": f"R-{side[0]}-{int(e['break_time_raw'])}",
                                  "broken_level": L, "zone_available_time_raw": vis, "first_touch_time_raw": None},
                                 "POTENTIAL", int(e["break_time_raw"]) + 900, f"M15 {e['kind']} close beyond {L}")
            _go(inst, "CONFIRMED", vis, f"{'accepted ' if q['retest_require_accepted'] else ''}M15 {e['kind']} of {L}: "
                "awaiting the retest")
            inst["confirmation"], inst["entry_range"] = cf, er
            inst["anchor"] = {"zone_id": None, "distal": er["far_edge"]}
            inst["expiry_time_raw"] = vis + int(q["retest_valid_minutes"]) * 60
            inst["confirmation_latency_seconds"] = vis - int(e["break_time_raw"])
            prev_close = vis
            armed = True
            for j in range(j0, len(W.t)):
                t_open, close_j = W.t[j], W.t[j] + W.sec
                if close_j > T or inst["state"] in TERMINAL:
                    break
                atr = W.atr_at(close_j) or atr0
                touched = (W.l[j] <= er["near_edge"]) if d == 1 else (W.h[j] >= er["near_edge"])
                if touched and armed:
                    inst["touch_times_raw"].append(t_open)
                    inst["distinct_touch_count"] += 1
                if touched:
                    armed = False
                if departure_atr(d, W.c[j], er["near_edge"], atr) >= q["rearm_atr"]:
                    armed = True
                for (mt, mc, ma) in W.m15_closes_between(prev_close, close_j):
                    if ma == ma and d * (mc - er["far_edge"]) < -q["invalidation_close_atr"] * ma:
                        inst["invalidation"] = {"reason": "M15 close back through the broken level (failed breakout)",
                                                "time_raw": mt, "close": mc}
                        _go(inst, "INVALIDATED", mt, "failed breakout: M15 close back through the retest band")
                        break
                prev_close = close_j
                if inst["state"] in TERMINAL:
                    break
                _confirmed_step(inst, W, j, close_j, atr, q, contra, None)
            _finalise(inst, T)
            cur = _current([inst], T, q)
            if cur:
                out.append(cur)
    return out


# --------------------------------------------------------------------------- orchestration
def build(groups: list[dict], zones_by_id: dict, P: dict, struct: dict, T: int, p: dict | None, entry_types,
          snd_max_age: dict) -> dict:
    """All setups as of T. Returns {"by_group": {group_id: {entry_type: ...}}, "retests": [...], "params": q}."""
    q = params(p)
    W = _Walk(P, q["walk_tf"])
    walk_note = None
    if not W.ok and q["walk_tf"] != "M5":                  # e.g. profile C without M1 data: fall back, disclosed
        walk_note = f"walk timeframe {q['walk_tf']} unavailable: fell back to M5"
        q = {**q, "walk_tf": "M5"}
        W = _Walk(P, "M5")
    by_group = {}
    if any(et in entry_types for et in ("SND_CONFIRMED_PULLBACK", "SND_FRESH_FIRST_TOUCH")):
        for g in groups:
            by_group[g["group_id"]] = snd_setups(g, zones_by_id, P, struct, T, q, entry_types, snd_max_age, W)
    retests = retest_setups(P, struct, T, q, W) if "BREAKOUT_RETEST" in entry_types else []
    return {"by_group": by_group, "retests": retests, "params": q, "entry_types": list(entry_types),
            "note": NOTE + (f" {walk_note}." if walk_note else ""), "walk_tf": q["walk_tf"], "walk_note": walk_note}


def public(inst: dict | None) -> dict | None:
    """Instance without bulky internals (history kept: it is the evidence trail)."""
    if inst is None:
        return None
    return {k: v for k, v in inst.items() if k not in ("d",)}
