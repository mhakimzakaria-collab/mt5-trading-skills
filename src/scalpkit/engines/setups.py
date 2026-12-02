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

ZONE AVAILABILITY  a zone is usable over [close of its confirmation candle, end), where end is the close of
the candle that invalidated it, or the time a setup on it was structurally invalidated. Zones that have since
ended are still walked over their usable period (HISTORICAL MEMBERSHIP: the group at walk candle j is formed
only from zones usable at j, never from zones that end or appear later). Groups are re-formed whenever the
usable set changes (union-find linking with the zone-group link gap). Higher-timeframe zones become usable as
soon as they exist; their touches are measured on walk-timeframe candles.

IDENTITY  a setup's identity is hash(entry type, side, member zone ids at the first touch, first-touch time) and
never changes. The GROUP identity is mutable: when zones expire, break, join, split or merge, the setup follows
its zones (lineage = the current group with the largest overlap, ties to the lowest group key); current_group_id
only says where it is displayed. When two live setups end up in one group the older one survives and the other
ends EXPIRED with merged_into. When every zone of a setup's lineage has ended, the setup ends (INVALIDATED when a
zone broke, EXPIRED otherwise).

RE-ARM LEDGER  every ended type-2 setup leaves its price region in a ledger. A new setup may not start in an
overlapping region until a walk close lies at least rearm_atr * ATR beyond the region on the away side (new
market evidence). Refusals are recorded (rearm_blocks). This is a region rule, not a global ban: a genuine new
approach after departure starts a new setup.

TRUNCATED HISTORY  in a rolling window (live provider, replay lookback: live) zones can predate the first walk
candle, so their earlier touches are unknown. Then no new setup starts until tapped_valid + confirmed_valid
minutes of evidence have been walked; a touch seen during that warm-up is an UNKNOWN_CYCLE ledger entry (blocked
until its possible lifetime has passed, then a re-arm is required). Zones older than the window are never
treated as fresh. Disclosed in history_truncated / walk_note.

CROSS-TYPE DE-DUPLICATION  with several entry types enabled, one touch cycle of one zone region yields one
executable setup: the earliest consumption wins, ties by ENTRY_TYPE_PRIORITY. The other is marked duplicate_of
(per-type statistics are kept; the plan fails DUPLICATE_OPPORTUNITY; replay never fills it).

DISTINCT TOUCH  candle j touches if its wick reaches the near edge (d=+1: low <= edge; d=-1: high >= edge).
A touch is DISTINCT only when the setup is ARMED. The walk starts armed when the first usable candle closes at
least rearm_atr * ATR away from the edge; any touch disarms; a close >= rearm_atr * ATR beyond the edge on the
away side re-arms. Consecutive candles inside the zone therefore never count as separate touches.

TYPE 2  SND_CONFIRMED_PULLBACK (primary model; default)
  TAPPED          first distinct touch of the group (setup identity is fixed here)
  CONFIRMED       a configured confirmation (see CONFIRMATIONS) whose evidence candle opened at or after the
                  first touch and became visible (candle close) within tapped_valid_minutes of the first touch.
                  The entry range, the near/far edges and the structural anchor are FROZEN here (see ENTRY
                  INTEGRITY below).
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
  After a terminal state a later distinct touch starts a NEW setup (new identity) only after the re-arm
  condition of the ledger has been met; terminal setups are never resurrected.

ENTRY INTEGRITY (Type 2 only)
  The zone whose edge was reached at the first touch is the setup's ORIGINAL TOUCHED ZONE (touched_zone_id,
  touched_zone_range). Its identity, touch evidence and structural stop anchor are kept for the whole life of
  the setup. At confirmation the entry range is the touched zone intersected with the zones that were already
  members at the first touch, are still members, strictly overlap the touched zone and are not EXHAUSTED at
  that close; with no common range it is the touched zone itself. Group merges, bridges, timeframe priority and
  zones that join after the touch never move, replace or widen it: they are context and confluence only.
  Later distinct touches count only at the touched zone's own proximal edge (a return only to an adjacent zone
  is not a second touch). When the touched zone leaves the usable set (broken / expired / exhausted) the setup
  ends (INVALIDATED / EXPIRED, with the reason); no other zone is substituted.
  EXHAUSTED (max_retests visits) zones stay in the context, structure, grouping, confluence and diagnostics
  layers, but in default A1 they never anchor or define a Type 2 entry: an exhausted touched zone opens no
  setup (exhausted_touch_skips), a touched zone that becomes exhausted before the entry EXPIRES the setup, and
  an exhausted overlapping member is excluded from the intersection. setup.exhausted_entry_anchor = true
  (EXPERIMENTAL, off by default, not approved) keeps such zones and flags the plan / research record with
  exhausted_entry_anchor = true and an "EXPERIMENTAL" basis note.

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
    "exhausted_entry_anchor": False,   # EXPERIMENTAL, off by default: let an EXHAUSTED zone anchor a type-2 entry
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


# --------------------------------------------------------------------------- SND setups (types 1 and 2)
# Phase 4.1 corrective checkpoint (H-1): setups are reconstructed per SIDE with TIME-CORRECT zone membership.
# At walk candle j a zone is usable iff its confirmation candle closed at or before j opened and it had not
# ended yet (its own invalidation / expiry candle closed after j opened; or a setup on it was structurally
# invalidated). Groups at j are formed from the zones usable at j only (same linking rule as zone_groups), so
# a zone that expires, is invalidated or appears LATER never changes what happened EARLIER. Setup identity is
# fixed at the first touch (entry type, side, member zones usable at that touch, touch time) and does not depend
# on the mutable group id; a setup follows its zones (lineage) across group merges and splits.
def _zone_span(z: dict, T: int, include_statuses, max_retests: int | None) -> tuple[int, int | None, str | None]:
    f, lc = z["formation"], z["lifecycle"]
    sec = TF_SECONDS.get(f.get("timeframe", "M15"), 900)
    start = int(f["confirmation_time_raw"])
    end, why = None, None
    inv = lc.get("invalidation") or {}
    if inv.get("invalidated") and inv.get("time_raw") is not None:
        end, why = int(inv["time_raw"]) + sec, inv.get("reason") or "ended"
    if "EXHAUSTED" not in include_statuses and max_retests:
        ev = lc.get("events") or []
        if len(ev) >= max_retests and ev[max_retests - 1].get("visit_time_raw") is not None:
            te = int(ev[max_retests - 1]["visit_time_raw"]) + sec
            if end is None or te < end:
                end, why = te, "exhausted"
    return start, end, why


def _causal_anchor_key(z):
    """Anchor choice from information fixed at confirmation (no later freshness / score changes)."""
    from .zone_groups import TF_RANK

    f, sc = z["formation"], z.get("score") or {}
    return (-TF_RANK.get(f["timeframe"], 0), -float(sc.get("at_confirmation", sc.get("total", 0.0))),
            -f["confirmation_time_raw"], f["zone_id"])


def _group_id(side: str, ids) -> str:
    return f"G-{side[0]}-{canonical_hash(sorted(ids))[:10]}"


def _groups_of(zs: list[dict], d: int, link_gap_atr: float) -> list[dict]:
    """Same linking rule as zone_groups.group_zones (union-find on the price gap), for the zones usable now."""
    from .zone_groups import _gap

    zs = sorted(zs, key=lambda z: z["formation"]["zone_id"])
    parent = list(range(len(zs)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    ivs = [_iv(z) for z in zs]
    for i in range(len(zs)):
        for j in range(i + 1, len(zs)):
            tol = link_gap_atr * min(zs[i]["formation"]["atr_ref"], zs[j]["formation"]["atr_ref"])
            if _gap(ivs[i], ivs[j]) <= tol:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[max(ri, rj)] = min(ri, rj)
    comps: dict[int, list] = {}
    for i in range(len(zs)):
        comps.setdefault(find(i), []).append(i)
    out = []
    for idx in comps.values():
        act = [zs[i] for i in idx]
        iv = [ivs[i] for i in idx]
        lo, hi = min(a for a, _ in iv), max(b for _, b in iv)
        c0, c1 = max(a for a, _ in iv), min(b for _, b in iv)
        anchor = sorted(act, key=_causal_anchor_key)[0]
        core = (c0, c1) if c0 <= c1 else _iv(anchor)
        edge = hi if d == 1 else lo
        ids = sorted(z["formation"]["zone_id"] for z in act)
        # the zone defining the touch edge (outermost proximal); ties -> causal anchor order
        edge_zone = sorted([z for z, v in zip(act, iv) if (v[1] if d == 1 else v[0]) == edge], key=_causal_anchor_key)[0]
        out.append({"key": tuple(ids), "ids": set(ids), "touch_edge": edge, "envelope": (lo, hi), "core": core,
                    "anchor_id": anchor["formation"]["zone_id"], "anchor_distal": anchor["formation"]["distal"],
                    "member_ids": ids, "edge_zone": edge_zone["formation"]["zone_id"],
                    "best_score_at_confirmation": max(float((z.get("score") or {}).get("at_confirmation",
                                                            (z.get("score") or {}).get("total", 0.0))) for z in act)})
    return sorted(out, key=lambda g: g["key"])


def _active_geometry(members, anchor_key, d, t_open):
    """Geometry of the given (current) members usable at t_open (used for the as-of-T watch distance)."""
    act = [z for z in members if z["formation"]["confirmation_time_raw"] <= t_open]
    if not act:
        return None
    ivs = [_iv(z) for z in act]
    lo, hi = min(a for a, _ in ivs), max(b for _, b in ivs)
    return {"touch_edge": hi if d == 1 else lo, "envelope": (lo, hi)}


def _freeze(geo, d):
    lo, hi = geo["core"]
    out = {"low": lo, "high": hi, "near_edge": hi if d == 1 else lo, "far_edge": lo if d == 1 else hi,
           "basis": geo.get("basis") or "group core of the member zones usable at confirmation (frozen)"}
    for k in ("touched_zone_id", "zone_ids", "excluded_exhausted_zone_ids", "exhausted_zone_ids"):
        if k in geo:
            out[k] = geo[k]
    return out


# --------------------------------------------------------------------------- type-2 entry integrity
# Phase 4.1 entry-integrity correction (approved Option A + narrow Option B). A type-2 (confirmed second-touch
# pullback) setup is anchored on the zone it ORIGINALLY touched. Its entry range is the intersection of that
# zone with the eligible member zones that genuinely overlap it; zones that are only adjacent (linked by the
# group gap) or that bridge two groups are context, never the entry. Timeframe priority cannot replace the
# touched zone, a joining zone cannot widen the range beyond it, and an EXHAUSTED zone (max_retests visits
# reached, visible before the decision) neither anchors nor narrows the entry unless the experimental
# setup.exhausted_entry_anchor is enabled (off by default; such setups are flagged exhausted_entry_anchor).
def _exhausted_at(z: dict, max_retests: int | None) -> int | None:
    """Close time of the candle of the zone's max_retests-th visit (when EXHAUSTED became visible), else None."""
    if not max_retests:
        return None
    ev = z["lifecycle"].get("events") or []
    if len(ev) >= max_retests and ev[max_retests - 1].get("visit_time_raw") is not None:
        return int(ev[max_retests - 1]["visit_time_raw"]) + TF_SECONDS.get(z["formation"].get("timeframe", "M15"), 900)
    return None


def _t2_geometry(tz: str, g: dict, zones_by_id: dict, d: int, t_vis: int, exh_at: dict, allow_exhausted: bool,
                 touch_members=None) -> dict:
    """Entry geometry of a type-2 setup: its ORIGINAL touched zone, intersected only with zones that were already
    members at the first touch (the touch evidence), are still usable, genuinely overlap it and are eligible.
    Zones that joined later (bridges, adjacent higher-timeframe zones) are context only."""
    zt = _iv(zones_by_id[tz])
    allowed = set(touch_members) if touch_members is not None else set(g["member_ids"])
    used, excl, exh_used = [tz], [], []
    if exh_at.get(tz) is not None and exh_at[tz] <= t_vis:
        exh_used.append(tz)
    for zid in g["member_ids"]:
        if zid == tz or zid not in allowed:                    # joined after the first touch: context only
            continue
        iv = _iv(zones_by_id[zid])
        if not max(iv[0], zt[0]) < min(iv[1], zt[1]):          # adjacent / bridging zone: context only
            continue
        if exh_at.get(zid) is not None and exh_at[zid] <= t_vis:
            if not allow_exhausted:
                excl.append(zid)
                continue
            exh_used.append(zid)
        used.append(zid)
    ivs = [_iv(zones_by_id[z]) for z in used]
    lo, hi = max(a for a, _ in ivs), min(b for _, b in ivs)
    basis = ("original touched zone" + (" intersected with the overlapping eligible zones" if len(used) > 1 else "")
             + " (frozen at confirmation)")
    if lo >= hi:                                               # no common overlap: the touched zone alone
        lo, hi, used = zt[0], zt[1], [tz]
        basis = "original touched zone (overlapping zones share no common range; frozen at confirmation)"
    geo = {"core": (lo, hi), "envelope": zt, "touch_edge": zt[1] if d == 1 else zt[0], "basis": basis,
           "touched_zone_id": tz, "zone_ids": sorted(used), "excluded_exhausted_zone_ids": sorted(excl)}
    if exh_used and allow_exhausted:
        geo["exhausted_zone_ids"] = sorted(set(exh_used) & set(used))
        if geo["exhausted_zone_ids"]:
            geo["basis"] += "; EXPERIMENTAL: includes EXHAUSTED zones (setup.exhausted_entry_anchor)"
    return geo


def _zone_expiry(members, snd_max_age: dict) -> int | None:
    ex = []
    for z in members:
        f = z["formation"]
        tf = f.get("timeframe", "M15")
        ex.append(f["confirmation_time_raw"] + int(snd_max_age.get(tf, 240)) * TF_SECONDS.get(tf, 900))
    return max(ex) if ex else None


def _region(geo) -> tuple[float, float]:
    return geo["envelope"]


def _overlap(a, b) -> bool:
    return a is not None and b is not None and max(a[0], b[0]) <= min(a[1], b[1])


def snd_side_setups(side: str, zones_by_id: dict, P: dict, struct: dict, T: int, q: dict, entry_types,
                    snd_max_age: dict, W: _Walk, gq: dict, max_retests: int | None = None) -> dict:
    """Type-1 / type-2 setups of one side, reconstructed with time-correct membership.

    Returns {"t2": [instances], "t1": [instances], "dead": {zone_id: time}, "blocked": [...]} where every
    instance carries ``lineage`` (zone ids it follows at the end of the walk)."""
    d = 1 if side == "DEMAND" else -1
    res = {"t2": [], "t1": [], "dead": {}, "rearm_blocks": []}
    if not W.ok:
        return res
    inc = list(gq.get("include_statuses") or ["ACTIVE_FRESH", "ACTIVE_TESTED", "EXHAUSTED"])
    link = float(gq.get("link_gap_atr", 0.25))
    spans = {}
    for zid, z in zones_by_id.items():
        if z["formation"]["side"] != side:
            continue
        st, en, why = _zone_span(z, T, inc, max_retests)
        if st > T or (en is not None and en <= st):
            continue
        spans[zid] = (st, en, why)
    if not spans:
        return res
    from .snd import DEFAULT_PARAMS as _SNDP

    mr = max_retests or _SNDP["max_retests"]
    exh_at = {zid: _exhausted_at(zones_by_id[zid], mr) for zid in spans}
    allow_exh = bool(q.get("exhausted_entry_anchor"))
    want2 = "SND_CONFIRMED_PULLBACK" in entry_types
    want1 = "SND_FRESH_FIRST_TOUCH" in entry_types
    contra = _contradictions(struct, d, q["contradiction"])
    stf = q["structure_tf"] if q["structure_tf"] in P else "M5"
    struct_ev = sorted(_structure_events(struct, stf, q["structure_degrees"], d, P), key=lambda e: e["visible_time_raw"]) \
        if "STRUCTURE" in q["confirmations"] else []
    m1_ev = sorted(_structure_events(struct, "M1", ["external", "internal"], d, P), key=lambda e: e["visible_time_raw"]) \
        if "M1_STRUCTURE" in q["confirmations"] and "M1" in P else []
    events = sorted({st for st, _, _ in spans.values()} | {en for _, en, _ in spans.values() if en is not None})
    first = min(st for st, _, _ in spans.values())
    j0 = bisect.bisect_left(W.t, first)
    # Truncated evidence (rolling live window): zones usable before the first walk candle may already be inside
    # a touch cycle whose first touch is no longer visible. Arming and touches are tracked from the first walk
    # candle, but no new setup is opened until one full setup lifetime has been observed in the window, and
    # zones usable before the window are never treated as fresh. Disclosed in the result.
    warm_end = None
    if first < W.t[0]:
        life = int(q["tapped_valid_minutes"]) + int(q["confirmed_valid_minutes"])
        warm_end = W.t[0] + life * 60
        res["history_truncated"] = {"walk_start_time_raw": W.t[0], "earliest_zone_available_time_raw": first,
                                    "warmup_end_time_raw": warm_end, "warmup_minutes": life,
                                    "note": "zones older than the walk window: setups are opened only after one full "
                                            "setup lifetime of observed candles; earlier touch cycles are unknown"}
    pre_window = {z for z, (st, _, _) in spans.items() if st < W.t[0]}
    dead: dict[str, int] = {}                     # zone_id -> time a setup on it was structurally invalidated
    zst: dict[str, dict] = {}                     # per-zone arming / touched-ever, from its first usable candle
    t1_hosts: set = set()                         # zones that already hosted a fresh-first-touch setup
    live2: list[dict] = []
    live1: list[dict] = []
    all2: list[dict] = []
    all1: list[dict] = []
    ledger: list[dict] = []                       # terminal type-2 regions awaiting re-arm
    tz_ended: list[dict] = []                     # type-2 setups ended because their touched zone is ineligible
    groups, gkey_state, prev_close = [], None, None

    def usable(t_open):
        return [zones_by_id[z] for z, (st, en, _) in spans.items()
                if st <= t_open and (en is None or t_open < en) and (z not in dead or t_open < dead[z])]

    def end_reason(lin):
        if any(z in dead for z in lin):
            return "INVALIDATED", "member zones structurally invalidated"
        whys = {spans[z][2] for z in lin if z in spans and spans[z][2]}
        if "close_beyond_distal" in whys:
            return "INVALIDATED", "member zones invalidated (close beyond distal)"
        return "EXPIRED", "member zones ended (" + ", ".join(sorted(whys or {"ended"})) + ")"

    def tz_ineligible(inst, t_open, usable_ids):
        """Type-2 entry integrity: the original touched zone ended, or became EXHAUSTED (visible before this
        candle) without the experimental exhausted-anchor option. Returns (state, reason) or None."""
        tz = inst.get("touched_zone_id")
        if not tz or inst["state"] in TERMINAL:
            return None
        if tz not in usable_ids:
            st, why = end_reason({tz})
            return st, f"original touched zone {tz} ended: {why}"
        if not allow_exh and exh_at.get(tz) is not None and exh_at[tz] <= t_open:
            return "EXPIRED", (f"original touched zone {tz} became EXHAUSTED (max_retests visits) before the entry: no "
                               "executable entry anchor (setup.exhausted_entry_anchor is off)")
        return None

    def end_t2(inst, st, why, t_open):
        _go(inst, st, t_open, why)
        if st == "INVALIDATED":
            inst["invalidation"] = {"reason": why, "time_raw": t_open}
        tz_ended.append(inst)

    def remap(t_open, close_j):
        """Follow every instance to the group holding most of its zones; end live ones whose zones all ended;
        on a merge the older live setup of a type keeps the group."""
        usable_ids = set().union(*[g["ids"] for g in groups]) if groups else set()
        for inst in all2:
            r = tz_ineligible(inst, t_open, usable_ids)
            if r:
                end_t2(inst, r[0], r[1], t_open)
        for coll, live in ((all2, live2), (all1, live1)):
            for inst in coll:
                lin = inst["lineage"]
                if not lin:
                    continue
                best = None
                for g in groups:
                    n = len(lin & g["ids"])
                    if n and (best is None or n > best[0]):
                        best = (n, g)
                if best is None:
                    if inst["state"] not in TERMINAL:
                        st, why = end_reason(lin)
                        _go(inst, st, t_open, why)
                        if st == "INVALIDATED":
                            inst["invalidation"] = {"reason": why, "time_raw": t_open}
                    inst["_gkey"] = None              # lineage kept: the as-of-T display maps it to its group
                    continue
                g = best[1]
                if inst.get("_gkey") is not None and inst["_gkey"] != g["key"]:
                    inst.setdefault("group_changes", []).append({"time_raw": t_open, "group_id": _group_id(side, g["ids"]),
                                                                 "member_zone_ids": g["member_ids"]})
                inst["lineage"], inst["_gkey"] = set(g["ids"]), g["key"]
            by_key: dict = {}
            for inst in [i for i in live if i["state"] not in TERMINAL and i.get("_gkey") is not None]:
                by_key.setdefault(inst["_gkey"], []).append(inst)
            for k, insts in by_key.items():
                insts.sort(key=lambda i: (i["history"][0]["time_raw"], i["setup_id"]))
                for loser in insts[1:]:
                    _go(loser, "EXPIRED", t_open, f"zone groups merged: superseded by the older setup {insts[0]['setup_id']}")
                    loser["merged_into"] = insts[0]["setup_id"]

    for j in range(j0, len(W.t)):
        t_open, close_j = W.t[j], W.t[j] + W.sec
        if close_j > T:
            break
        k = bisect.bisect_right(events, t_open)
        sig = (k, len(dead))
        if sig != gkey_state:
            zs = usable(t_open)
            groups = _groups_of(zs, d, link) if zs else []
            gkey_state = sig
            remap(t_open, close_j)
            live2[:] = [i for i in live2 if i["state"] not in TERMINAL]
            live1[:] = [i for i in live1 if i["state"] not in TERMINAL]
        if not groups:
            prev_close = close_j
            continue
        warming = warm_end is not None and t_open < warm_end
        atr = W.atr_at(close_j)
        if atr is None:
            prev_close = close_j
            continue
        for g in groups:                                   # first usable candle of a zone: initial arming
            for zid in g["member_ids"]:
                if zid not in zst:
                    iv = _iv(zones_by_id[zid])
                    zst[zid] = {"armed": departure_atr(d, W.o[j], iv[1] if d == 1 else iv[0], atr) >= q["rearm_atr"],
                                "touched": zid in pre_window}       # unknown freshness counts as touched
        ended_now: list[dict] = tz_ended[:]
        tz_ended.clear()
        if not allow_exh:
            for inst in live2:
                tz = inst.get("touched_zone_id")
                if inst["state"] not in TERMINAL and tz and exh_at.get(tz) is not None and exh_at[tz] <= t_open:
                    r = tz_ineligible(inst, t_open, {tz})
                    if r:
                        end_t2(inst, r[0], r[1], t_open)
            ended_now += tz_ended
            tz_ended.clear()
        regroup = False
        for g in groups:
            edge = g["touch_edge"]
            touched = (W.l[j] <= edge) if d == 1 else (W.h[j] >= edge)
            distinct = touched and zst[g["edge_zone"]]["armed"]
            inst2 = next((i for i in live2 if i["state"] not in TERMINAL and i.get("_gkey") == g["key"]), None)
            inst1 = next((i for i in live1 if i["state"] not in TERMINAL and i.get("_gkey") == g["key"]), None)
            # structural invalidation on M15 closes since the previous walk candle
            inv_hit = None
            g_dead = any(z in dead for z in g["ids"])
            if prev_close is not None and not g_dead:
                distal = inst2["anchor"]["distal"] if inst2 and inst2.get("anchor") else g["anchor_distal"]
                for (mt, mc, ma) in W.m15_closes_between(prev_close, close_j):
                    if ma == ma and d * (mc - distal) < -q["invalidation_close_atr"] * ma:
                        inv_hit = (mt, mc, distal)
                        break
            if inv_hit:
                g_dead = True
                regroup = True
                for zid in g["ids"]:
                    dead.setdefault(zid, inv_hit[0])
                for inst in (inst2, inst1):
                    if inst and inst["state"] not in TERMINAL:
                        inst["invalidation"] = {"reason": "M15 close beyond the structural anchor", "time_raw": inv_hit[0],
                                                "close": inv_hit[1], "anchor_distal": inv_hit[2]}
                        _go(inst, "INVALIDATED", inv_hit[0], f"M15 close {inv_hit[1]} beyond the anchor distal {inv_hit[2]}")
                        ended_now.append(inst)
            # ---------------- type 1: fresh first touch
            fresh = want1 and not g_dead and not any(zst[z]["touched"] for z in g["ids"])
            if inst1 is None and fresh and not warming and not (g["ids"] & t1_hosts) \
                    and g["best_score_at_confirmation"] >= q["fresh_min_zone_score"]:
                avail0 = min(spans[z][0] for z in g["ids"])
                inst1 = _new_instance("SND_FRESH_FIRST_TOUCH", side, d, [g["member_ids"], avail0],
                                      {"zone_id": g["anchor_id"], "member_zone_ids": g["member_ids"],
                                       "group_id": _group_id(side, g["ids"]), "zone_available_time_raw": avail0,
                                       "first_touch_time_raw": None}, "POTENTIAL", close_j, "fresh zone available")
                inst1["entry_range"] = _freeze(g, d)
                inst1["anchor"] = {"zone_id": g["anchor_id"], "distal": g["anchor_distal"]}
                inst1["expiry_time_raw"] = _zone_expiry([zones_by_id[z] for z in g["ids"]], snd_max_age)
                inst1["region"] = list(_region(g))
                inst1["lineage"], inst1["_gkey"] = set(g["ids"]), g["key"]
                t1_hosts |= g["ids"]
                all1.append(inst1)
                live1.append(inst1)
            if inst1 is not None and inst1["state"] not in TERMINAL:
                if touched:
                    inst1["first_touch_time_raw"] = t_open
                    if inst1["order"] == "LIMIT":
                        inst1["consumption"] = {"consumed": True, "time_raw": t_open, "order": "LIMIT",
                                                "price_chart": inst1["order_price"], "basis": "first touch filled the pending limit"}
                        _go(inst1, "CONSUMED", t_open, "first touch filled the pending fresh-zone limit")
                    else:
                        _go(inst1, "EXPIRED", close_j, "first touch happened without a pending order")
                elif inst1["expiry_time_raw"] is not None and close_j > inst1["expiry_time_raw"]:
                    _go(inst1, "EXPIRED", inst1["expiry_time_raw"], "zone expired before the first touch")
                else:
                    dep = departure_atr(d, W.c[j], inst1["entry_range"]["near_edge"], atr)
                    if 0 < dep <= q["fresh_limit_max_atr"]:
                        _go(inst1, "ENTRY_CANDIDATE", close_j, "fresh zone within reach: pending limit at the near edge",
                            "LIMIT", inst1["entry_range"]["near_edge"])
                    else:
                        _go(inst1, "POTENTIAL", close_j, "fresh zone; price not within the fresh-limit distance")
            # ---------------- type 2: confirmed second-touch pullback
            if not want2:
                continue
            ended_here = False                          # a candle that ends a setup cannot also open the next one
            if inst2 is not None and inst2["state"] not in TERMINAL:
                tz = inst2.get("touched_zone_id")
                if tz:
                    ztz = _iv(zones_by_id[tz])
                    tz_touch = ((W.l[j] <= ztz[1]) if d == 1 else (W.h[j] >= ztz[0])) and zst[tz]["armed"]
                else:
                    tz_touch = distinct
                if tz_touch:                             # a later distinct touch of the ORIGINAL zone only
                    inst2["touch_times_raw"].append(t_open)
                    inst2["distinct_touch_count"] += 1
                if inst2["state"] in CONFIRMED_FAMILY:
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
                    geo2 = _t2_geometry(tz, g, zones_by_id, d, close_j, exh_at, allow_exh,
                                        inst2.get("member_zone_ids")) if tz else g
                    if tz:
                        inst2["reference_range"] = _freeze(geo2, d)
                        inst2["reference_range"]["basis"] = geo2["basis"].replace("frozen at confirmation",
                                                                                  "not frozen until confirmation")
                    _tapped_step(inst2, W, j, t_open, close_j, atr, q, geo2, d, struct_ev, m1_ev, struct, stf, contra)
                if inst2["state"] in TERMINAL:
                    ended_now.append(inst2)
                ended_here = inst2["state"] == "CONSUMED"
            if (inst2 is None or inst2["state"] in TERMINAL) and distinct and not g_dead and not ended_here and warming:
                res.setdefault("warmup_skipped_touches", []).append({"time_raw": t_open, "group_id": _group_id(side, g["ids"])})
                # an unseen touch cycle may be running here: block the region for one full setup lifetime, then
                # require a re-arm (conservative; never opens a setup the full history would not have)
                reg = list(_region(g))
                ledger.append({"setup_id": "UNKNOWN_CYCLE", "region": reg, "edge": reg[1] if d == 1 else reg[0],
                               "end_time_raw": t_open, "until": t_open + (warm_end - W.t[0]), "rearmed": False,
                               "state": "UNKNOWN"})
            elif (inst2 is None or inst2["state"] in TERMINAL) and distinct and not g_dead and not ended_here:
                reg = _region(g)
                block = next((L for L in ledger if (not L["rearmed"] or t_open < (L.get("until") or 0))
                              and _overlap(L["region"], reg)), None)
                tz = g["edge_zone"]
                if block is not None:
                    res["rearm_blocks"].append({"time_raw": t_open, "group_id": _group_id(side, g["ids"]),
                                                "blocked_by": block["setup_id"], "reason": "no re-arm since the previous "
                                                "setup in this range ended (price has not closed >= rearm_atr away)"})
                elif not allow_exh and exh_at.get(tz) is not None and exh_at[tz] <= t_open:
                    res.setdefault("exhausted_touch_skips", []).append(
                        {"time_raw": t_open, "zone_id": tz, "group_id": _group_id(side, g["ids"]),
                         "reason": "touched zone already EXHAUSTED: not an executable type-2 entry anchor"})
                else:
                    inst2 = _new_instance("SND_CONFIRMED_PULLBACK", side, d, [g["member_ids"], t_open],
                                          {"zone_id": g["anchor_id"], "member_zone_ids": g["member_ids"],
                                           "group_id": _group_id(side, g["ids"]), "zone_available_time_raw":
                                           min(spans[z][0] for z in g["ids"]),
                                           "zone_formation_time_raw": zones_by_id[g["anchor_id"]]["formation"].get("formation_time_raw"),
                                           "first_touch_time_raw": t_open},
                                          "TAPPED", t_open, "first distinct touch of the zone group")
                    inst2["touch_times_raw"].append(t_open)
                    inst2["distinct_touch_count"] = 1
                    inst2["anchor"] = {"zone_id": g["anchor_id"], "distal": g["anchor_distal"]}
                    inst2["expiry_time_raw"] = t_open + int(q["tapped_valid_minutes"]) * 60
                    inst2["region"] = list(reg)
                    inst2["touch_edge_at_first_touch"] = g["touch_edge"]
                    inst2["touched_zone_id"] = tz
                    inst2["touched_zone_range"] = list(_iv(zones_by_id[tz]))
                    inst2["lineage"], inst2["_gkey"] = set(g["ids"]), g["key"]
                    all2.append(inst2)
                    live2.append(inst2)
                    geo2 = _t2_geometry(tz, g, zones_by_id, d, close_j, exh_at, allow_exh, g["member_ids"])
                    inst2["reference_range"] = _freeze(geo2, d)
                    inst2["reference_range"]["basis"] = geo2["basis"].replace("frozen at confirmation",
                                                                              "not frozen until confirmation")
                    _tapped_step(inst2, W, j, t_open, close_j, atr, q, geo2, d, struct_ev, m1_ev, struct, stf, contra)
                    if inst2["state"] in TERMINAL:
                        ended_now.append(inst2)
        # ---------------- end of candle: ledger, per-zone touch / re-arm
        for L in ledger:
            if not L["rearmed"] and close_j > (L.get("until") or 0) and departure_atr(d, W.c[j], L["edge"], atr) >= q["rearm_atr"]:
                L["rearmed"], L["rearm_time_raw"] = True, close_j
        for inst in ended_now:
            if inst["entry_type"] == "SND_CONFIRMED_PULLBACK" and inst.get("region"):
                reg = list(inst["region"])
                er = inst.get("entry_range")
                if er:
                    reg = [min(reg[0], er["low"]), max(reg[1], er["high"])]
                edge = reg[1] if d == 1 else reg[0]
                L = {"setup_id": inst["setup_id"], "region": reg, "edge": edge, "end_time_raw": inst["state_time_raw"],
                     "rearmed": departure_atr(d, W.c[j], edge, atr) >= q["rearm_atr"], "state": inst["state"]}
                ledger.append(L)
        for g in groups:
            for zid in g["member_ids"]:
                iv = _iv(zones_by_id[zid])
                prox = iv[1] if d == 1 else iv[0]
                if (W.l[j] <= prox) if d == 1 else (W.h[j] >= prox):
                    zst[zid]["armed"], zst[zid]["touched"] = False, True
                if departure_atr(d, W.c[j], prox, atr) >= q["rearm_atr"]:
                    zst[zid]["armed"] = True
        live2[:] = [i for i in live2 if i["state"] not in TERMINAL]
        live1[:] = [i for i in live1 if i["state"] not in TERMINAL]
        if regroup:
            gkey_state = None
        prev_close = close_j
    res.update(t2=all2, t1=all1, dead=dead, ledger=ledger)
    return res


def snd_setups_all(groups: list[dict], zones_by_id: dict, P: dict, struct: dict, T: int, q: dict, entry_types,
                   snd_max_age: dict, W: _Walk, gq: dict, max_retests: int | None = None) -> dict:
    """Per current group (as of T): {entry_type: {instances, current, potential, ...}} built from the side walks."""
    out: dict = {}
    if not W.ok:
        return out
    atr_T = W.atr_at(T)
    jT = bisect.bisect_right(W.t, T - W.sec) - 1          # last walk candle closed at or before T
    sides = {}
    for side in ("DEMAND", "SUPPLY"):
        if any(g["side"] == side for g in groups):
            sides[side] = snd_side_setups(side, zones_by_id, P, struct, T, q, entry_types, snd_max_age, W, gq, max_retests)
    for g in groups:
        side = g["side"]
        d = 1 if side == "DEMAND" else -1
        S = sides.get(side) or {"t2": [], "t1": [], "dead": {}}
        ids = set(g["member_zone_ids"])
        members = [zones_by_id[z] for z in g["member_zone_ids"] if z in zones_by_id]
        geo = _active_geometry(members, None, d, T)
        dist = departure_atr(d, W.c[jT], geo["touch_edge"], atr_T) if (geo and atr_T and jT >= 0) else None
        dead = any(z in S["dead"] for z in ids)
        potential = (not dead) and dist is not None and 0 < dist <= q["watch_atr"]
        zexp = _zone_expiry(members, snd_max_age)
        res = {}
        for et, insts in (("SND_CONFIRMED_PULLBACK", S["t2"]), ("SND_FRESH_FIRST_TOUCH", S["t1"])):
            if et not in entry_types:
                continue
            mine = []
            for i in insts:
                lin = i.get("lineage") or set()
                if not lin:
                    continue
                # the current group holding most of the instance's zones (ties: lowest group id)
                cands = sorted(((-len(lin & set(x["member_zone_ids"])), x["group_id"]) for x in groups if x["side"] == side))
                if cands and cands[0][0] < 0 and cands[0][1] == g["group_id"]:
                    mine.append(i)
            for i in mine:
                _finalise(i, T)
                i["current_group_id"] = g["group_id"]
            res[et] = {"instances": mine, "current": _current(mine, T, q), "potential": potential,
                       "distance_atr": None if dist is None else round(dist, 4), "zone_dead": dead,
                       "potential_expiry_time_raw": zexp, "history_truncated": S.get("history_truncated")}
        out[g["group_id"]] = res
    return out


def snd_setups(g: dict, zones_by_id: dict, P: dict, struct: dict, T: int, q: dict, entry_types, snd_max_age: dict,
               W: _Walk | None = None, group_params: dict | None = None, max_retests: int | None = None) -> dict:
    """Setups of one current group (convenience wrapper over the time-correct side walk)."""
    from .zone_groups import DEFAULTS as GDEF

    W = W or _Walk(P, q["walk_tf"])
    gq = {**GDEF, **(group_params or {})}
    return snd_setups_all([g], zones_by_id, P, struct, T, q, entry_types, snd_max_age, W, gq, max_retests).get(g["group_id"], {})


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
    if (inst.get("entry_range") or {}).get("exhausted_zone_ids"):
        inst["exhausted_entry_anchor"] = True          # experimental behaviour: identifiable in research statistics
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


# --------------------------------------------------------------------------- cross-type de-duplication (M-2)
ENTRY_TYPE_PRIORITY = ("SND_CONFIRMED_PULLBACK", "BREAKOUT_RETEST", "SND_FRESH_FIRST_TOUCH")


def _cycle_start(inst) -> int | None:
    if inst["entry_type"] == "SND_CONFIRMED_PULLBACK":
        return inst.get("first_touch_time_raw")
    if inst["entry_type"] == "BREAKOUT_RETEST":
        return (inst.get("confirmation") or {}).get("visible_time_raw")
    return inst["history"][0]["time_raw"]


def _inst_region(inst):
    er = inst.get("entry_range")
    reg = inst.get("region")
    if er and reg:
        return (min(er["low"], reg[0]), max(er["high"], reg[1]))
    if er:
        return (er["low"], er["high"])
    return tuple(reg) if reg else None


def dedupe(instances: list[dict]) -> list[dict]:
    """One underlying opportunity = one executable entry, across entry types (single-entry policy).

    Instance B duplicates instance A when both are on the same side, their price regions overlap, A's entry was
    consumed at t_A, and B's touch cycle had already started at t_A (B started at or before t_A) without B having
    been consumed earlier. The earliest consumption wins; simultaneous consumptions are ordered by
    ENTRY_TYPE_PRIORITY, then setup_id. B keeps its own lifecycle (research statistics stay independent) but is
    marked ``duplicate_of`` and is never presented as an executable trade. Concurrent ENTRY_READY candidates
    that are not consumed yet are resolved by the plan-level single-entry rule (highest Current Setup Score)."""
    cons = sorted([i for i in instances if (i.get("consumption") or {}).get("consumed")],
                  key=lambda i: (i["consumption"]["time_raw"], ENTRY_TYPE_PRIORITY.index(i["entry_type"]), i["setup_id"]))
    marks = []
    for a in cons:
        if a.get("duplicate_of"):
            continue
        ta, ra = a["consumption"]["time_raw"], _inst_region(a)
        for b in instances:
            if b is a or b["side"] != a["side"] or b.get("duplicate_of"):
                continue
            cs = _cycle_start(b)
            if cs is None or cs > ta or not _overlap(ra, _inst_region(b)):
                continue
            bc = (b.get("consumption") or {})
            if bc.get("consumed") and (bc["time_raw"], ENTRY_TYPE_PRIORITY.index(b["entry_type"]), b["setup_id"]) < \
                    (ta, ENTRY_TYPE_PRIORITY.index(a["entry_type"]), a["setup_id"]):
                continue
            b["duplicate_of"] = {"setup_id": a["setup_id"], "entry_type": a["entry_type"], "consumed_time_raw": ta,
                                 "reason": "the same underlying opportunity (overlapping range, same touch cycle) was "
                                           "already entered by another entry type"}
            marks.append(b)
    return marks


# --------------------------------------------------------------------------- orchestration
def build(groups: list[dict], zones_by_id: dict, P: dict, struct: dict, T: int, p: dict | None, entry_types,
          snd_max_age: dict, group_params: dict | None = None, max_retests: int | None = None) -> dict:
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
        from .zone_groups import DEFAULTS as GDEF

        gq = {**GDEF, **(group_params or {})}
        by_group = snd_setups_all(groups, zones_by_id, P, struct, T, q, entry_types, snd_max_age, W, gq, max_retests)
        trunc = [et.get("history_truncated") for by in by_group.values() for et in by.values() if et.get("history_truncated")]
        if trunc:
            w = min(t["warmup_end_time_raw"] for t in trunc)
            walk_note = ((walk_note + "; ") if walk_note else "") + (
                "walk window starts after older zones became usable: earlier touch cycles are unknown; new setups "
                f"open only after the evidence warm-up ({'complete' if T >= w else 'IN PROGRESS'} at T)")
    retests = retest_setups(P, struct, T, q, W) if "BREAKOUT_RETEST" in entry_types else []
    if len(entry_types) > 1:
        seen, pool = set(), []
        for by_type in by_group.values():
            for et in by_type.values():
                for i in et["instances"]:
                    if id(i) not in seen:
                        seen.add(id(i))
                        pool.append(i)
        pool += [i for i in retests if id(i) not in seen]
        dedupe(pool)
    return {"by_group": by_group, "retests": retests, "params": q, "entry_types": list(entry_types),
            "note": NOTE + (f" {walk_note}." if walk_note else ""), "walk_tf": q["walk_tf"], "walk_note": walk_note}


def public(inst: dict | None) -> dict | None:
    """Instance without bulky internals (history kept: it is the evidence trail)."""
    if inst is None:
        return None
    out = {k: v for k, v in inst.items() if k not in ("d", "lineage") and not k.startswith("_")}
    if "lineage" in inst:
        out["lineage_zone_ids"] = sorted(inst["lineage"])
    return out
