"""SND / SNR confluence and setup state (technical only; no BUY/SELL, no probabilities).

Each active zone GROUP (not each zone: nested zones vote once) is assessed against seven FAMILIES.
A family contributes at most once, so correlated signals cannot stack (e.g. several nearby levels count
as one level-confluence value; the zone's departure size lives only in zone quality).

  A zone_quality      20  best member zone score/100, +0.10 per extra timeframe in the group (cap 1)
  B level_confluence  15  best matching-role level whose band lies within prox_atr*ATR(setup TF) of the
                          group envelope: strength/100 * (1 - gap/(prox_atr*ATR)); daily/session levels
                          count with strength 60; a FLIPPED level (breakout + retest) adds 0.15
  C htf_structure     20  H1 external structure: same direction 1, ranging/undefined 0.5, opposite 0
  D liquidity         10  recent (lookback_bars of setup TF) sweep-and-reclaim of liquidity on the
                          zone side within 1 ATR of the group (structure sweep or level SWEEP_RECLAIM)
  E ltf_confirmation  15  M5 close-confirmed CHoCH/BOS in the zone direction AFTER the latest tap of the
                          group, within confirm_window_bars, not rejected (external 1.0, internal 0.7)
  F setup_structure   10  latest M15 close break in the zone direction (1.0 with displacement, 0.6 without)
  G volatility        10  M15 regime: trending/ranging/transition 1, expansion 0.7, compression 0.5,
                          excessive or insufficient 0

Setup states (a zone alone is never a trade):
  NOT_NEAR                       price farther than watch_atr from the group and no recent tap
  POTENTIAL_SETUP                price within watch_atr, group not tapped recently
  TAPPED_AWAITING_CONFIRMATION   a member zone was visited within tap_recency_bars, no LTF confirmation
  CONFIRMED_SETUP                tapped AND family E > 0 AND price still within max_chase_atr of the group
  CONFIRMED_PRICE_DEPARTED       confirmed, but price already moved > max_chase_atr away (late; not chased)
entry_window: IN_ZONE (inside the group), NEAR (<= max_chase_atr), DEPARTED (> max_chase_atr), APPROACHING.
Conflicts (HTF opposite, D1 opposite, opposing level/zone near, congestion, spread spike) are listed.
"""

from __future__ import annotations

from .setups import departure_atr

TF_SECONDS = {"D1": 86400, "H1": 3600, "M30": 1800, "M15": 900, "M5": 300, "M1": 60}
DEFAULTS = {"prox_atr": 0.5, "watch_atr": 3.0, "max_chase_atr": 1.0, "tap_recency_bars": 8, "confirm_window_bars": 24,
            "lookback_bars": 16, "obstacle_atr": 1.0, "setup_tf": "M15", "entry_tf": "M5", "htf": "H1",
            "weights": {"zone_quality": 20, "level_confluence": 15, "htf_structure": 20, "liquidity": 10,
                        "ltf_confirmation": 15, "setup_structure": 10, "volatility": 10}}
RANK = {"CONFIRMED_SETUP": 0, "TAPPED_AWAITING_CONFIRMATION": 1, "CONFIRMED_AWAITING_PULLBACK": 2,
        "CONFIRMED_PRICE_DEPARTED": 2, "POTENTIAL_SETUP": 3, "SETUP_CONSUMED": 4, "SETUP_EXPIRED": 4,
        "SETUP_INVALIDATED": 4, "NOT_NEAR": 5}
NOTE = ("Confluence score ranks technical alignment (0-100). It is NOT a win probability and NOT a trade "
        "signal: BUY/SELL decisions require Phase 4 risk, cost and eligibility checks.")


def _dirn(structure: str | None) -> int:
    return 1 if structure == "BULLISH" else -1 if structure == "BEARISH" else 0


def _gap_to(lo, hi, a, b):
    return max(0.0, max(lo, a) - min(hi, b))


def assess(groups: list[dict], congestion: list[dict], zones_by_id: dict, levels: list[dict], structure: dict,
           regime: dict, price: float, asof_raw: int, atr_setup: float, spread_status: str | None,
           params: dict | None = None, confirmations: dict | None = None) -> list[dict]:
    """``confirmations`` (Phase 4.1): {group_id: confirmation} from the persistent setup lifecycle
    (engines/setups.py). When given, family E is the live setup's confirmation (it survives later touches) and
    is 0 for groups without a live confirmed setup. Without it (stand-alone use) family E only counts while the
    group is TAPPED, so a stale confirmation never inflates the score of a setup that is no longer tapped."""
    q = {**DEFAULTS, **(params or {})}
    w = {**DEFAULTS["weights"], **((params or {}).get("weights") or {})}
    stf, etf, htf = q["setup_tf"], q["entry_tf"], q["htf"]
    out = []
    if not atr_setup or atr_setup != atr_setup:
        return out
    for g in groups:
        d = 1 if g["side"] == "DEMAND" else -1
        lo, hi = g["envelope"]["low"], g["envelope"]["high"]
        # unified departure rule (engines/setups.departure_atr): measured from the entry-range (core) near edge
        ref_edge = (g["core"]["high"] if d == 1 else g["core"]["low"]) if "core" in g else g["proximal"]
        dist = departure_atr(d, price, ref_edge, atr_setup)  # >= 0: price on the away side
        inside = lo <= price <= hi
        # latest tap of any member zone
        visits = []
        for zid in g["member_zone_ids"]:
            z = zones_by_id.get(zid)
            if z:
                visits += [e["visit_time_raw"] for e in z["lifecycle"]["events"]]
        last_visit = max(visits) if visits else None
        tapped = last_visit is not None and (asof_raw - last_visit) <= q["tap_recency_bars"] * TF_SECONDS[stf]
        fam, why = {}, {}
        # A
        fam["zone_quality"] = min(1.0, g["best_score"] / 100 + 0.10 * (g["confluence_count"] - 1))
        why["zone_quality"] = f"best zone {g['best_score']} over {g['confluence_count']} timeframe(s)"
        # B
        want = "SUPPORT" if d == 1 else "RESISTANCE"
        best, bwhy = 0.0, "no matching level within range"
        for L in levels:
            lc, fm = L["lifecycle"], L["formation"]
            if lc.get("role") != want or lc.get("status") in ("BROKEN_NO_RETEST", "INVALIDATED", "EXPIRED", "INSUFFICIENT_DATA"):
                continue
            gap = _gap_to(lo, hi, fm["band_low"], fm["band_high"])
            lim = q["prox_atr"] * atr_setup
            if gap > lim:
                continue
            strength = (L.get("strength") or {}).get("total", 60.0)
            v = strength / 100 * (1 - gap / lim) + (0.15 if lc.get("retests") else 0.0)
            if v > best:
                best, bwhy = min(v, 1.0), f"{L['level_id']} ({L['source']}, {lc['status']}, gap {gap / atr_setup:.2f} ATR)"
        fam["level_confluence"], why["level_confluence"] = best, bwhy
        # C
        hs = (structure.get(htf) or {}).get("structure")
        fam["htf_structure"] = 1.0 if _dirn(hs) == d else 0.5 if _dirn(hs) == 0 else 0.0
        why["htf_structure"] = f"{htf} external structure {hs}"
        # D
        liq, lwhy, liq_ev = 0.0, "no recent liquidity sweep on the zone side", None
        horizon = asof_raw - q["lookback_bars"] * TF_SECONDS[stf]
        want_sweep = "LIQUIDITY_SWEEP_LOW" if d == 1 else "LIQUIDITY_SWEEP_HIGH"
        for tf in (stf, etf):
            for deg in ("external", "internal"):
                for e in ((structure.get(tf) or {}).get(deg) or {}).get("events", []):
                    if e["kind"] == want_sweep and e["break_time_raw"] >= horizon and \
                            _gap_to(lo, hi, e["level"], e["level"]) <= atr_setup:
                        liq, lwhy = 1.0, f"{tf} {deg} {e['kind']} at {e['level']}"
                        liq_ev = {"timeframe": tf, "degree": deg, "kind": e["kind"], "level": e["level"],
                                  "wick_extreme": e.get("wick_extreme"), "time_raw": e["break_time_raw"]}
        for L in levels:
            for e in L["lifecycle"].get("events", []):
                if e["kind"] == "SWEEP_RECLAIM" and e["time_raw"] >= horizon and L["lifecycle"].get("role") == want and \
                        _gap_to(lo, hi, L["formation"]["band_low"], L["formation"]["band_high"]) <= atr_setup:
                    liq, lwhy = 1.0, f"{L['level_id']} sweep & reclaim"
        fam["liquidity"], why["liquidity"] = liq, lwhy
        # E
        conf, cwhy, conf_ev = 0.0, "no LTF confirmation after the latest tap", None
        if confirmations is not None:
            c0 = confirmations.get(g["group_id"])
            if c0:
                conf = float(c0.get("value") or 0.0)
                cwhy = f"persistent {c0.get('type')} confirmation ({c0.get('timeframe')} {c0.get('kind')} at {c0.get('time_raw')})"
                conf_ev = {"timeframe": c0.get("timeframe"), "degree": c0.get("degree"), "kind": c0.get("kind"),
                           "level": c0.get("level"), "break_time_raw": c0.get("time_raw"), "acceptance": c0.get("acceptance"),
                           "type": c0.get("type"), "visible_time_raw": c0.get("visible_time_raw")}
            else:
                cwhy = "no live confirmed setup on this group"
        elif last_visit is not None and tapped:
            win_end = last_visit + q["confirm_window_bars"] * TF_SECONDS[etf]
            want_k = ("CHOCH_UP", "BOS_UP") if d == 1 else ("CHOCH_DOWN", "BOS_DOWN")
            for deg, val in (("external", 1.0), ("internal", 0.7)):
                for e in ((structure.get(etf) or {}).get(deg) or {}).get("events", []):
                    if e["kind"] in want_k and last_visit <= e["break_time_raw"] <= win_end and e.get("acceptance") != "REJECTED":
                        if val > conf:
                            conf, cwhy = val, f"{etf} {deg} {e['kind']} at {e['break_time_raw']} ({e.get('acceptance')})"
                            conf_ev = {"timeframe": etf, "degree": deg, **{k: e.get(k) for k in (
                                "kind", "level", "break_time_raw", "break_close", "acceptance", "significance", "displacement")}}
        fam["ltf_confirmation"], why["ltf_confirmation"] = conf, cwhy
        # F
        lb = ((structure.get(stf) or {}).get("external") or {}).get("last_break") or \
             ((structure.get(stf) or {}).get("internal") or {}).get("last_break")
        if lb and lb["dir"] == d:
            fam["setup_structure"] = 1.0 if lb.get("displacement") else 0.6
            why["setup_structure"] = f"{stf} {lb['degree']} {lb['kind']} (displacement {lb.get('displacement')})"
        else:
            fam["setup_structure"] = 0.0
            why["setup_structure"] = f"latest {stf} break {lb['kind'] if lb else 'none'}"
        # G
        rg = (regime.get(stf) or {}).get("regime", "INSUFFICIENT_DATA")
        fam["volatility"] = {"TRENDING": 1.0, "RANGING": 1.0, "TRANSITION": 1.0, "EXPANSION": 0.7,
                             "COMPRESSION": 0.5}.get(rg, 0.0)
        why["volatility"] = f"{stf} regime {rg}"
        bd = {k: {"value": round(v, 4), "weight": w[k], "points": round(v * w[k], 2), "evidence": why[k]}
              for k, v in fam.items()}
        total = round(sum(x["points"] for x in bd.values()), 2)
        # state
        window = "IN_ZONE" if inside else ("NEAR" if dist <= q["max_chase_atr"] else
                                           ("DEPARTED" if tapped else "APPROACHING"))
        if tapped and conf > 0:
            state = "CONFIRMED_SETUP" if window in ("IN_ZONE", "NEAR") else "CONFIRMED_PRICE_DEPARTED"
        elif tapped:
            state = "TAPPED_AWAITING_CONFIRMATION"
        elif dist <= q["watch_atr"]:
            state = "POTENTIAL_SETUP"
        else:
            state = "NOT_NEAR"
        conflicts = []
        if _dirn(hs) == -d:
            conflicts.append(f"{htf} structure opposite ({hs})")
        ds = (structure.get("D1") or {}).get("structure")
        if _dirn(ds) == -d:
            conflicts.append(f"D1 structure opposite ({ds})")
        for c in congestion:
            if g["group_id"] in (c["demand_group"], c["supply_group"]):
                conflicts.append(f"congestion with opposing group ({c['kind']})")
        opp_side = "SUPPLY" if d == 1 else "DEMAND"
        obstacles = []
        for og in groups:
            if og["side"] == opp_side:
                gap = d * (og["proximal"] - price) / atr_setup
                if gap > 0:
                    obstacles.append({"ref": og["group_id"], "price": og["proximal"], "distance_atr": round(gap, 3)})
        opp_role = "RESISTANCE" if d == 1 else "SUPPORT"
        for L in levels:
            if L["lifecycle"].get("role") == opp_role and L["lifecycle"].get("status") not in ("BROKEN_NO_RETEST", "INVALIDATED", "EXPIRED"):
                edge = L["formation"]["band_low"] if d == 1 else L["formation"]["band_high"]
                gap = d * (edge - price) / atr_setup
                if gap > 0:
                    obstacles.append({"ref": L["level_id"], "price": edge, "distance_atr": round(gap, 3)})
        obstacles.sort(key=lambda o: o["distance_atr"])
        if obstacles and obstacles[0]["distance_atr"] <= q["obstacle_atr"]:
            conflicts.append(f"opposing obstacle {obstacles[0]['ref']} within {obstacles[0]['distance_atr']} ATR")
        if spread_status == "SPIKE":
            conflicts.append("live spread spike")
        out.append({
            "group_id": g["group_id"], "side": g["side"], "direction_hypothesis": "LONG" if d == 1 else "SHORT",
            "setup_state": state, "confluence_score": total, "breakdown": bd,
            "distance_atr": round(dist, 3), "price_inside_group": inside, "entry_window": window,
            "ltf_confirmation_event": conf_ev, "liquidity_event": liq_ev, "last_tap_time_raw": last_visit,
            "conflicts": conflicts,
            "references_for_phase4": {
                "entry_reference": g["proximal"], "structural_invalidation_reference": g["distal"],
                "opposing_targets": obstacles[:3],
                "note": "reference prices only; entries, SL and TP are produced in Phase 4"},
            "recommendation": None, "note": NOTE,
        })
    rank = RANK
    return sorted(out, key=lambda x: (rank[x["setup_state"]], -x["confluence_score"], x["group_id"]))
