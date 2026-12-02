"""Trade-plan construction: entry, structural stop loss, structural targets, executable prices, costs, money,
margin, and separate technical / execution / account checks.

PRICE AND EXECUTION CONVENTION (Phase 4.1; see docs/execution-costs.md)
  Candles and structural levels are on the chart (BID) basis. s = reference spread (max of the session /
  hour median of candle spreads and the live spread). Executable order prices:
    BUY   entry at ASK: MARKET ask = bid + s; LIMIT order price = near edge + s (fills when bid reaches the edge)
          SL and TP are triggered by the BID: SL order = SL level, TP order = TP level
    SELL  entry at BID: MARKET = bid; LIMIT order price = near edge (fills when bid reaches the edge)
          SL and TP are triggered by the ASK: SL order = SL level + s, TP order = TP level + s
  So for BOTH directions: executable risk = SL distance + s and executable reward = TP distance - s, i.e. the
  spread is paid exactly once (it is never deducted again). Slippage and commission are separate:
    slippage per order type = slippage_spread_fraction_by_order[type] * s (market, limit, stop, take_profit;
      ESTIMATED; defaults keep the v0.4.0 assumption of 0.5 x s on every leg)
    commission = commission_per_lot_round_turn when configured (CONFIGURED); otherwise UNKNOWN: excluded from
      the numbers, flagged NOT_EVALUATED and disclosed (never silently assumed to be zero)
  gross RR = TP distance / SL distance (chart basis, before any cost; identical for mirrored BUY and SELL)
  net RR   = (reward_exec - slip_entry - slip_tp - commission) / (risk_exec + slip_entry + slip_sl + commission)
  cost share of the stop = (s + slip_entry + slip_sl + commission) / SL distance

ENTRY (setup = persistent setup from engines/setups.py; d = +1 BUY, -1 SELL)
  entry range       the setup's frozen entry range (type 2: the original touched zone, intersected with the
                    eligible zones overlapping it, at confirmation; broken level +/- band for breakout-retests);
                    before confirmation the range that would be frozen is the reference
  position          classify_position() on the live bid (the same rule the setup walk uses on candle closes):
                    MARKET inside the range or <= entry_dev_atr beyond the near edge; LIMIT at the near edge
                    when departed but within pullback_limit_max_atr; AWAITING_PULLBACK beyond that; CONFIRMED
                    (await reclaim) when price is beyond the range on the stop side
STOP LOSS (never tightened to fit risk)
  anchor  = most distal of: the frozen anchor distal; the lowest low (highest high) of M15 candles since the
            first touch if within sweep_window_atr of it (liquidity sweep extreme); the latest confirmed M15
            external swing on the protective side if within swing_window_atr beyond the anchor
  SL      = anchor -/+ max(sl_buffer_atr * ATR, sl_spread_mult * s), rounded AWAY from the entry to the tick;
            widened (never tightened) to the broker minimum stop distance
TARGETS (no target is invented to reach a preferred RR)
  candidates in the trade direction: opposing zone groups (near edge), active opposing S/R levels (near band
  edge), daily and verified session levels, confirmed external swings (M15 and H1), all identifiable at T.
  Candidates closer than merge_atr are merged. TP level = candidate front-run by frontrun_atr * ATR (chart
  basis; the SELL exit spread is carried by the executable TP order price, not by the level), rounded toward
  the entry. target_policy NEAREST (default): TP1 = nearest candidate >= min_tp_atr; FIRST_MEANINGFUL
  (research): candidates sourced only from minor timeframes (M5 / M15 swings) closer than meaningful_tp_atr
  are listed as intervening obstacles and skipped for TP1. TP2 = next >= tp_separation_atr beyond TP1; TP3 =
  only when a further candidate comes from a higher timeframe (H1 / D1 / daily level).
CHECKS
  technical  INVALID_GEOMETRY, SL_TOO_WIDE_FOR_SCALPING, NO_STRUCTURAL_TARGET, GROSS_RR_BELOW_MINIMUM
  execution  NET_RR_BELOW_MINIMUM, COST_TOO_HIGH_VS_SL, SPREAD_SPIKE, TRADE_DISABLED / TRADE_CLOSE_ONLY,
             NO_EXECUTABLE_QUOTE  (binding in BOTH modes: an opportunity is never execution-ready when they fail)
  account    MIN_LOT_ABOVE_CONFIG, RISK_NOT_DETERMINABLE, RISK_ABOVE_CAP, MARGIN_TOO_HIGH, ACCOUNT_HALTED,
             RISK_WOULD_BREACH_FLOOR, POSITION_LIMIT, SINGLE_ENTRY_SUPERSEDED (binding only in ACCOUNT_AWARE);
             EQUITY_NEAR_FLOOR is an advisory warning
  data       DATA_STALE_QUOTE, DATA_STALE_CANDLES, DATA_UNAVAILABLE (binding in both modes)
"""

from __future__ import annotations

import math
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from ..adapter.specs import normalise_lots
from ..engines.setups import CONFIRMED_FAMILY, classify_position
from ..engines.setups import params as setup_params
from .lifecycle import ALLOWED, DIRECTION_BY_STATE, Lifecycle
from .score import current_setup_score

TF_SECONDS = {"D1": 86400, "H1": 3600, "M30": 1800, "M15": 900, "M5": 300, "M1": 60}
DEFAULTS = {
    "entry_dev_atr": 0.25, "sl_buffer_atr": 0.15, "sl_spread_mult": 2.0,
    "sweep_window_atr": 1.0, "swing_window_atr": 0.5, "max_sl_atr": 2.5, "min_tp_atr": 0.5,
    "tp_separation_atr": 0.5, "merge_atr": 0.25, "frontrun_atr": 0.05, "min_rr_gross": 1.5, "min_rr_net": 1.5,
    "max_cost_share_of_sl": 0.15, "tapped_valid_bars_m5": 24, "confirmed_valid_bars_m5": 6,
    "stale_candle_seconds": 660, "target_policy": "NEAREST", "meaningful_tp_atr": 1.0,
    "spread_gate": None,          # None | NORMAL_ONLY (profile C: an ELEVATED spread also blocks execution)
}
HTF_SOURCES = ("H1", "D1", "PDH", "PDL")
MINOR_SOURCES = ("M5", "M15", "M1")
SLIPPAGE_DEFAULT = {"market": 0.5, "limit": 0.5, "stop": 0.5, "take_profit": 0.5}
CHECK_ORDER = {
    "data": ["DATA_UNAVAILABLE", "DATA_STALE_QUOTE", "DATA_STALE_CANDLES"],
    "technical": ["INVALID_GEOMETRY", "SL_TOO_WIDE_FOR_SCALPING", "NO_STRUCTURAL_TARGET", "GROSS_RR_BELOW_MINIMUM"],
    "execution": ["NO_EXECUTABLE_QUOTE", "TRADE_DISABLED", "TRADE_CLOSE_ONLY", "SPREAD_SPIKE", "SPREAD_ABOVE_PROFILE_GATE", "COST_TOO_HIGH_VS_SL",
                  "NET_RR_BELOW_MINIMUM", "COMMISSION"],
    "account": ["ACCOUNT_HALTED", "RISK_NOT_DETERMINABLE", "MIN_LOT_ABOVE_CONFIG", "RISK_ABOVE_CAP",
                "RISK_WOULD_BREACH_FLOOR", "MARGIN_TOO_HIGH", "POSITION_LIMIT", "SINGLE_ENTRY_SUPERSEDED"],
}


def _round(price: float, tick: float, mode: str) -> float:
    if not tick:
        return price
    q = Decimal(str(price)) / Decimal(str(tick))
    q = q.to_integral_value(rounding=ROUND_FLOOR if mode == "down" else ROUND_CEILING)
    return float(q * Decimal(str(tick)))


def _ceil_cent(x):
    """Money that counts against limits (risk, cost, margin) is rounded UP to the cent (conservative)."""
    return None if x is None else math.ceil(round(x * 100, 6)) / 100


def _floor_cent(x):
    """Money in the trader's favour (reward) is rounded DOWN to the cent (conservative)."""
    return None if x is None else math.floor(round(x * 100, 6)) / 100


CROSS_CURRENCY_BUFFER = 0.02   # fallback buffer when the profit/margin currency differs from the account currency
CALC_MISMATCH_TOLERANCE = 0.05


def _f(x, nd=6):
    return None if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))) else round(float(x), nd)


def reference_spread(res: dict, quote: dict) -> tuple[float | None, str]:
    sp = res.get("spread") or {}
    key = sp.get("group_key_now")
    med = (sp.get("group_median") or {}).get(str(key)) if key is not None else None
    live = quote.get("spread_price")
    if med and live:
        return max(med, live), "max(session/hour median, live)"
    if live:
        return live, "live (historical median insufficient)"
    if med:
        return med, "historical median (no live quote)"
    return None, "UNAVAILABLE"


def _targets(d, entry, res, group, atr, sp_ref, q, setup_tf="M15", price=None):
    """Structural targets beyond BOTH the entry and the current price (a level price already traded through
    is not a target for a pending limit entry). Chart basis; executable spread handled by order prices."""
    ref = entry if price is None else (max(entry, price) if d == 1 else min(entry, price))
    c = []
    for g in res["zone_groups"]:
        if g["side"] == ("SUPPLY" if d == 1 else "DEMAND") and d * (g["proximal"] - entry) > 0:
            c.append((g["proximal"], f"zone group {g['group_id']} ({'/'.join(g['timeframes'])})", g["timeframes"][0]))
    for L in res["levels"] + res["daily_levels"] + res["session_levels"]["levels"]:
        lc = L["lifecycle"]
        if lc.get("status") in ("BROKEN_NO_RETEST", "INVALIDATED", "EXPIRED", "INSUFFICIENT_DATA"):
            continue
        want = "RESISTANCE" if d == 1 else "SUPPORT"
        if lc.get("role") not in (want, None):
            continue
        edge = L["formation"]["band_low"] if d == 1 else L["formation"]["band_high"]
        if d * (edge - entry) > 0:
            src = L["source"] if L["source"] != "SWING_CLUSTER" else L["timeframe"]
            c.append((edge, f"level {L['level_id']}", src))
    for tf in (setup_tf, "H1"):
        for sw in ((res["structure"].get(tf) or {}).get("external") or {}).get("swings", []):
            if sw["type"] == ("HIGH" if d == 1 else "LOW") and d * (sw["price"] - entry) > 0:
                c.append((sw["price"], f"{tf} external swing {sw['type'].lower()} {sw.get('label') or ''}".strip(), tf))
    c.sort(key=lambda x: d * (x[0] - entry))
    merged = []
    for price_, src, tf in c:
        if merged and abs(price_ - merged[-1]["level"]) <= q["merge_atr"] * atr:
            merged[-1]["sources"].append(src)
            merged[-1]["tfs"].append(tf)
            merged[-1]["htf"] = merged[-1]["htf"] or tf in HTF_SOURCES
            continue
        merged.append({"level": price_, "sources": [src], "tfs": [tf], "htf": tf in HTF_SOURCES})
    out = []
    for m in merged:
        raw = m["level"] - d * q["frontrun_atr"] * atr
        m["tp"] = raw
        m["distance_atr"] = d * (raw - entry) / atr
        m["minor_only"] = all(t in MINOR_SOURCES for t in m["tfs"])
        out.append(m)
    return [m for m in out if m["distance_atr"] >= q["min_tp_atr"] and d * (m["level"] - ref) > 0]


def _select_targets(cands, d, atr, q):
    """Deterministic target selection. Returns (targets, intervening_obstacles)."""
    obstacles = []
    pool = cands
    if q.get("target_policy") == "FIRST_MEANINGFUL":
        pool = []
        for c in cands:
            if not pool and c["minor_only"] and c["distance_atr"] < q["meaningful_tp_atr"]:
                obstacles.append(c)
                continue
            pool.append(c)
    tps = []
    if pool:
        tps.append(pool[0])
        for c in pool[1:]:
            if d * (c["tp"] - tps[-1]["tp"]) >= q["tp_separation_atr"] * atr:
                tps.append(c)
                break
        if len(tps) == 2:
            for c in pool:
                if d * (c["tp"] - tps[-1]["tp"]) >= q["tp_separation_atr"] * atr and c["htf"]:
                    tps.append(c)
                    break
    return tps, obstacles


# --------------------------------------------------------------------------- setup information (unified)
def _legacy_info(setup: dict, res: dict, q: dict, sq: dict) -> dict:
    """v0.4.0 confluence-only setup (no persistent lifecycle): interpreted at T only. Kept for callers that build
    setups by hand (tests, research notebooks). Departed confirmed setups are no longer terminal."""
    g = next(x for x in res["zone_groups"] if x["group_id"] == setup["group_id"])
    zones_by_id = {z["formation"]["zone_id"]: z for z in res["zones"]}
    d = 1 if g["side"] == "DEMAND" else -1
    lo, hi = g["core"]["low"], g["core"]["high"]
    az = zones_by_id.get(g["anchor_zone_id"])
    T = res["analysis_time_raw"]
    st = {"POTENTIAL_SETUP": "POTENTIAL", "TAPPED_AWAITING_CONFIRMATION": "TAPPED", "CONFIRMED_SETUP": "CONFIRMED",
          "CONFIRMED_PRICE_DEPARTED": "CONFIRMED", "CONFIRMED_AWAITING_PULLBACK": "CONFIRMED"}[setup["setup_state"]]
    tap = setup.get("last_tap_time_raw")
    ce = setup.get("ltf_confirmation_event")
    conf = None
    if ce and st == "CONFIRMED":
        conf = {**ce, "type": "STRUCTURE", "time_raw": ce["break_time_raw"], "visible_time_raw": ce["break_time_raw"] + 300}
    hist = []
    if st == "POTENTIAL" or tap is None:
        hist.append({"state": "POTENTIAL", "time_raw": T, "reason": "price within watch distance of the group"})
    if tap is not None and st != "POTENTIAL":
        hist.append({"state": "TAPPED", "time_raw": tap, "reason": "zone group tapped"})
    if conf:
        hist.append({"state": "CONFIRMED", "time_raw": conf["time_raw"], "reason": "M5 close-confirmed break after the tap"})
    if st == "POTENTIAL":
        expiry = None
    elif st == "TAPPED":
        expiry = (tap or T) + q["tapped_valid_bars_m5"] * 300
    elif conf:
        expiry = conf["break_time_raw"] + 300 + q["confirmed_valid_bars_m5"] * 300
    else:
        expiry = T
    state = st
    if expiry is not None and T > expiry:
        hist.append({"state": "EXPIRED", "time_raw": expiry, "reason": f"setup window ended at {expiry}"})
        state = "EXPIRED"
    return {"source": "LEGACY_CONFLUENCE", "setup_id": None, "entry_type": "SND_CONFIRMED_PULLBACK", "side": g["side"],
            "d": d, "group_id": g["group_id"], "group": g, "zone_id": g["anchor_zone_id"],
            "member_zone_ids": g["member_zone_ids"], "state": state, "history": hist,
            "entry_range": {"low": lo, "high": hi, "near_edge": hi if d == 1 else lo, "far_edge": lo if d == 1 else hi},
            "anchor": {"zone_id": g["anchor_zone_id"], "distal": az["formation"]["distal"] if az else g["distal"]},
            "first_touch_time_raw": tap, "confirmation": conf, "expiry_time_raw": expiry, "touch_times_raw": [tap] if tap else [],
            "distinct_touch_count": 1 if tap else 0, "consumption": {"consumed": False},
            "departure": {}, "invalidation": None, "legacy_invalidation_check": True,
            "anchor_zone": az}


def _new_info(setup: dict, res: dict) -> dict:
    inst = setup.get("setup")
    zones_by_id = {z["formation"]["zone_id"]: z for z in res["zones"]}
    g = next((x for x in res["zone_groups"] if x["group_id"] == setup.get("group_id")), None)
    if inst is None:   # no setup instance yet: POTENTIAL (awaiting the first touch) on the group
        d = 1 if g["side"] == "DEMAND" else -1
        lo, hi = g["core"]["low"], g["core"]["high"]
        az = zones_by_id.get(g["anchor_zone_id"])
        T = res["analysis_time_raw"]
        return {"source": "SETUP_ENGINE", "setup_id": None, "entry_type": setup.get("entry_type", "SND_CONFIRMED_PULLBACK"),
                "side": g["side"], "d": d, "group_id": g["group_id"], "group": g, "zone_id": g["anchor_zone_id"],
                "member_zone_ids": g["member_zone_ids"], "state": "POTENTIAL",
                "history": [{"state": "POTENTIAL", "time_raw": T, "reason": "zone available, awaiting the first touch"}],
                "entry_range": {"low": lo, "high": hi, "near_edge": hi if d == 1 else lo, "far_edge": lo if d == 1 else hi},
                "anchor": {"zone_id": g["anchor_zone_id"], "distal": az["formation"]["distal"] if az else g["distal"]},
                "first_touch_time_raw": None, "confirmation": None,
                "expiry_time_raw": setup.get("potential_expiry_time_raw"), "touch_times_raw": [], "distinct_touch_count": 0,
                "consumption": {"consumed": False}, "departure": {}, "invalidation": None, "anchor_zone": az}
    d = 1 if inst["side"] == "DEMAND" else -1
    er = inst.get("entry_range")
    if er is None and inst.get("reference_range"):   # TAPPED type 2: the touched-zone range that would be frozen
        er = inst["reference_range"]
    if er is None:  # TAPPED (not confirmed yet): reference range = current group core
        lo, hi = g["core"]["low"], g["core"]["high"]
        er = {"low": lo, "high": hi, "near_edge": hi if d == 1 else lo, "far_edge": lo if d == 1 else hi,
              "basis": "current group core (not frozen until confirmation)"}
    az = zones_by_id.get(inst.get("zone_id")) if inst.get("zone_id") else None
    return {"source": "SETUP_ENGINE", **inst, "d": d, "group": g, "group_id": inst.get("group_id") or setup.get("group_id"),
            "entry_range": er, "anchor_zone": az}


# --------------------------------------------------------------------------- plan
def build_plan(setup: dict, res: dict, P: dict, sym: dict, cfg: dict, mode: str, account: dict | None,
               calc=None) -> dict | None:
    q = {**DEFAULTS, **(cfg["engine"].get("plan") or {})}
    sq = setup_params(cfg["engine"].get("setup"))
    q["entry_dev_atr"] = sq.get("entry_dev_atr", q["entry_dev_atr"]) if "setup" in setup else q["entry_dev_atr"]
    risk = cfg["risk"]
    if setup.get("setup_state") == "NOT_NEAR" and setup.get("setup") is None:
        return None
    info = _new_info(setup, res) if ("setup" in setup) else _legacy_info(setup, res, q, sq)
    d, g = info["d"], info.get("group")
    spec, quote = sym.get("spec") or {}, sym.get("quote") or {}
    tick = spec.get("tick_size") or spec.get("point")
    T = res["analysis_time_raw"]
    vol15 = res["volatility"].get("M15") or {}
    atr = vol15.get("atr14")
    bid, ask = quote.get("bid"), quote.get("ask")
    sp_ref, sp_src = reference_spread(res, quote)
    notes = []
    gid = info.get("group_id")
    if not atr or not tick or bid is None:
        return {"group_id": gid, "setup_id": info.get("setup_id"), "entry_type": info["entry_type"],
                "status": "INSUFFICIENT_DATA", "direction": "NO TRADE", "lifecycle_state": "REJECTED",
                "setup_state": info["state"], "side": info["side"],
                "reasons": ["missing ATR, tick size or live quote"],
                "checks": [{"filter": "DATA_INPUTS", "category": "data", "status": "NOT_EVALUATED",
                            "detail": "missing ATR, tick size or live quote"}]}
    price = bid  # chart basis
    er = info["entry_range"]
    lo, hi, near_edge = er["low"], er["high"], er["near_edge"]
    max_dev = q["entry_dev_atr"] * atr
    no_chase = _round(near_edge + d * max_dev, tick, "down" if d == 1 else "up")
    state = info["state"]
    limit_max = sq["pullback_limit_max_atr"]
    pos, dep_exec = classify_position(d, price, lo, hi, atr, q["entry_dev_atr"], limit_max)
    # ---- setup state at T on the live executable price (only for live confirmed-family setups)
    setup_state = state
    if state in CONFIRMED_FAMILY:
        setup_state = {"MARKET": "ENTRY_CANDIDATE", "LIMIT": "ENTRY_CANDIDATE", "AWAIT_PULLBACK": "AWAITING_PULLBACK",
                       "AWAIT_RECLAIM": "CONFIRMED"}[pos]
        if pos == "AWAIT_RECLAIM":
            notes.append("price is beyond the entry range on the stop side; wait for a reclaim")
    elif state == "ENTRY_CANDIDATE":   # type-1 pending limit
        setup_state = "ENTRY_CANDIDATE"
    # ---- entry
    if setup_state == "ENTRY_CANDIDATE" and info["entry_type"] == "SND_FRESH_FIRST_TOUCH":
        etype, entry = "LIMIT", near_edge
    elif setup_state == "ENTRY_CANDIDATE":
        etype, entry = (pos, price) if pos == "MARKET" else ("LIMIT", near_edge)
    elif state in ("CONSUMED", "EXPIRED", "INVALIDATED"):
        etype, entry = "NONE", near_edge
    else:
        etype, entry = "CONFIRMATION_BASED" if state in ("POTENTIAL", "TAPPED") else "PENDING_PULLBACK", near_edge
    entry = _round(entry, tick, "down" if d == 1 else "up")
    # ---- stop loss
    anchor = info["anchor"]["distal"]
    sl_basis = [f"structural anchor {info['anchor'].get('zone_id') or 'level'} distal {anchor}"]
    m15 = P.get("M15")
    tap = info.get("first_touch_time_raw")
    if tap is None and info["entry_type"] == "BREAKOUT_RETEST" and info.get("confirmation"):
        tap = info["confirmation"]["visible_time_raw"]
    if tap and m15 is not None and m15.n:
        idx = [i for i in range(m15.n) if m15.t[i] >= tap - 900]
        if idx:
            ext = min(m15.l[i] for i in idx) if d == 1 else max(m15.h[i] for i in idx)
            if d * (anchor - ext) > 0 and d * (anchor - ext) <= q["sweep_window_atr"] * atr:
                anchor = ext
                sl_basis.append(f"liquidity sweep extreme since the first touch {ext}")
    for sw in reversed(((res["structure"].get("M15") or {}).get("external") or {}).get("swings", [])):
        if sw["type"] == ("LOW" if d == 1 else "HIGH"):
            if 0 <= d * (anchor - sw["price"]) <= q["swing_window_atr"] * atr:
                anchor = sw["price"]
                sl_basis.append(f"M15 external swing {sw['type'].lower()} {sw['price']}")
            break
    buffer = max(q["sl_buffer_atr"] * atr, q["sl_spread_mult"] * (sp_ref or 0))
    sl = _round(anchor - d * buffer, tick, "down" if d == 1 else "up")
    stops_level = (spec.get("stops_level_points") or 0) * (spec.get("point") or 0)
    min_stop = stops_level + (sp_ref or 0) if stops_level else 0.0
    if min_stop and d * (entry - sl) < min_stop:
        sl = _round(entry - d * min_stop, tick, "down" if d == 1 else "up")
        sl_basis.append(f"widened to broker minimum stop distance {stops_level} (+spread)")
    sl_dist = d * (entry - sl)
    checks = []

    def chk(name, cat, failed, value=None, threshold=None, status=None, detail=None):
        checks.append({"filter": name, "category": cat, "status": status or ("FAIL" if failed else "PASS"),
                       "value": _f(value, 4) if isinstance(value, float) else value, "threshold": threshold,
                       **({"detail": detail} if detail else {})})

    chk("INVALID_GEOMETRY", "technical", sl_dist <= 0, _f(sl_dist))
    chk("SL_TOO_WIDE_FOR_SCALPING", "technical", sl_dist > 0 and sl_dist / atr > q["max_sl_atr"],
        sl_dist / atr if sl_dist > 0 else None, q["max_sl_atr"])
    # ---- targets
    cands = _targets(d, entry, res, g, atr, sp_ref, q, price=price)
    tps, obstacles = _select_targets(cands, d, atr, q)
    for t in tps:
        t["tp"] = _round(t["tp"], tick, "down" if d == 1 else "up")
    chk("NO_STRUCTURAL_TARGET", "technical", not tps, len(tps))
    dup = info.get("duplicate_of")
    chk("DUPLICATE_OPPORTUNITY", "technical", bool(dup), (dup or {}).get("setup_id"), None,
        detail=(f"same opportunity already entered by {dup['entry_type']} {dup['setup_id']}" if dup else None))
    # ---- executable prices, costs and money
    s = sp_ref or 0.0
    lots_info = normalise_lots(float(risk["fixed_lot"]), spec.get("volume_min") or 0.01, spec.get("volume_step") or 0.01,
                               spec.get("volume_max"))
    lots = lots_info["lots"]
    costs_cfg = risk.get("costs") or {}
    base_frac = float(costs_cfg.get("slippage_spread_fraction", 0.5))
    fr = {**{k: base_frac for k in SLIPPAGE_DEFAULT}, **(costs_cfg.get("slippage_spread_fraction_by_order") or {})}
    entry_kind = "market" if etype == "MARKET" else "limit"
    slip_e, slip_sl, slip_tp = float(fr[entry_kind]) * s, float(fr["stop"]) * s, float(fr["take_profit"]) * s
    comm_money = costs_cfg.get("commission_per_lot_round_turn")
    tvl = spec.get("tick_value_loss") or spec.get("tick_value")
    tvp = spec.get("tick_value_profit") or spec.get("tick_value")
    per_price = (tvl / tick * lots) if (tvl and tick) else None
    comm_known = comm_money is not None
    comm_price = (float(comm_money) * lots / per_price) if (comm_known and per_price) else 0.0
    if d == 1:
        entry_order = _round(entry + s, tick, "up")
        sl_order = sl
        tp_orders = [t["tp"] for t in tps]
    else:
        entry_order = entry
        sl_order = _round(sl + s, tick, "up")
        tp_orders = [_round(t["tp"] + s, tick, "up") for t in tps]
    risk_exec = d * (entry_order - sl_order)
    loss_cost = s + slip_e + slip_sl + comm_price           # cost on the losing path (relative to chart SL distance)
    win_cost = s + slip_e + slip_tp + comm_price
    uncertain = []
    if not comm_known:
        uncertain.append("commission unknown for this account (UNKNOWN): excluded from the figures and flagged "
                         "(configure risk.costs.commission_per_lot_round_turn)")
    if not sp_ref:
        uncertain.append("no spread reference available")
    uncertain.append(f"slippage ESTIMATED per order type (x reference spread): {fr}")
    if sl_dist > 0:
        gross_rr = [d * (t["tp"] - entry) / sl_dist for t in tps]
        net_rr = [(d * (tpo - entry_order) - slip_e - slip_tp - comm_price) / (risk_exec + slip_e + slip_sl + comm_price)
                  for tpo in tp_orders]
    else:
        gross_rr, net_rr = [], []
    chk("GROSS_RR_BELOW_MINIMUM", "technical", bool(gross_rr) and gross_rr[0] < q["min_rr_gross"],
        gross_rr[0] if gross_rr else None, q["min_rr_gross"],
        status=None if gross_rr else "NOT_EVALUATED", detail=None if gross_rr else "no target or no valid stop")
    risk_money = sl_dist / tick * tvl * lots if (tvl and sl_dist > 0) else None
    cost_money = loss_cost / tick * tvl * lots if tvl else None
    win_cost_money = win_cost / tick * tvl * lots if tvl else None
    reward_money = [d * (t["tp"] - entry) / tick * tvp * lots for t in tps] if tvp else []
    calc_check = None
    if calc is not None and risk_money is not None:
        try:
            calc_check = calc(d, spec["broker_symbol"], lots, entry, sl, tps[0]["tp"] if tps else None)
        except Exception as e:  # informational only
            calc_check = {"error": str(e)}
    af = sym.get("affordability_info") or {}
    m_ref = af.get("margin_buy" if d == 1 else "margin_sell")
    m_lots = (af.get("lot_normalisation") or {}).get("lots") or lots
    acct_ccy = (account or {}).get("currency") or risk.get("account_currency")
    cross_profit = bool(spec.get("currency_profit")) and spec.get("currency_profit") != acct_ccy
    cross_margin = bool(spec.get("currency_margin")) and spec.get("currency_margin") != acct_ccy
    margin_est = (m_ref * (entry / (ask if d == 1 else bid)) * (lots / m_lots)) if (m_ref and ask and bid) else None
    margin, margin_src = margin_est, "UNAVAILABLE"
    if margin_est is not None:
        margin = margin_est * (1 + (CROSS_CURRENCY_BUFFER if cross_margin else 0.0))
        margin_src = ("ESTIMATED_CONSERVATIVE: snapshot order_calc_margin scaled to entry"
                      + (f" +{int(CROSS_CURRENCY_BUFFER * 100)}% cross-currency buffer" if cross_margin else ""))
    if calc_check and calc_check.get("margin") is not None:
        margin, margin_src = calc_check["margin"], "VERIFIED_BROKER_CALCULATOR: order_calc_margin at entry"
    risk_verified = abs(calc_check["loss_at_sl"]) if (calc_check and calc_check.get("loss_at_sl") is not None) else None
    if risk_verified is not None and risk_money:
        if abs(risk_verified - risk_money) / risk_money <= CALC_MISMATCH_TOLERANCE:
            risk_basis, risk_src = risk_verified, "VERIFIED_BROKER_CALCULATOR"
        else:
            risk_basis = max(risk_verified, risk_money)
            risk_src = "CALCULATOR_MISMATCH_USING_MAX"
            notes.append(f"broker loss at SL {risk_verified} differs from the estimate {round(risk_money, 4)} by more than "
                         f"{int(CALC_MISMATCH_TOLERANCE * 100)}%; the larger value is used")
    elif risk_money is not None:
        risk_basis = risk_money * (1 + (CROSS_CURRENCY_BUFFER if cross_profit else 0.0))
        risk_src = "ESTIMATED_CONSERVATIVE" + (f" (+{int(CROSS_CURRENCY_BUFFER * 100)}% cross-currency buffer)" if cross_profit else "")
    else:
        risk_basis, risk_src = None, "UNAVAILABLE"
    risk_basis = _ceil_cent(risk_basis)
    cost_money_c = _ceil_cent(cost_money)
    # ---- execution checks (binding in both modes)
    sp_status = (res.get("spread") or {}).get("status")
    chk("NO_EXECUTABLE_QUOTE", "execution", ask is None, ask)
    tm = spec.get("trade_mode")
    chk("TRADE_DISABLED", "execution", tm == "DISABLED", tm)
    chk("TRADE_CLOSE_ONLY", "execution", tm == "CLOSE_ONLY", tm)
    chk("SPREAD_SPIKE", "execution", sp_status == "SPIKE", sp_status, "live < 2x median",
        status=None if sp_status in ("NORMAL", "ELEVATED", "SPIKE") else "NOT_EVALUATED",
        detail=None if sp_status in ("NORMAL", "ELEVATED", "SPIKE") else f"spread status {sp_status}")
    if q.get("spread_gate") == "NORMAL_ONLY":
        known = sp_status in ("NORMAL", "ELEVATED", "SPIKE")
        chk("SPREAD_ABOVE_PROFILE_GATE", "execution", known and sp_status != "NORMAL", sp_status, "NORMAL",
            status=None if known else "NOT_EVALUATED")
    cshare = loss_cost / sl_dist if sl_dist > 0 else None
    chk("COST_TOO_HIGH_VS_SL", "execution", cshare is not None and cshare > q["max_cost_share_of_sl"], cshare,
        q["max_cost_share_of_sl"], status=None if cshare is not None else "NOT_EVALUATED")
    chk("NET_RR_BELOW_MINIMUM", "execution", bool(net_rr) and net_rr[0] < q["min_rr_net"],
        net_rr[0] if net_rr else None, q["min_rr_net"], status=None if net_rr else "NOT_EVALUATED")
    chk("COMMISSION", "execution", False, comm_money, None, status="PASS" if comm_known else "NOT_EVALUATED",
        detail=None if comm_known else "commission unknown: net figures exclude it")
    # ---- account checks (binding only in ACCOUNT_AWARE)
    acct = account or {}
    bal_basis = acct.get("realized_balance", float(risk["start_balance"]))
    cap_pct = float(risk.get("active_risk_cap_pct", risk["risk_cap_pct"]))
    cap_money = bal_basis * cap_pct / 100
    free = acct.get("free_margin", bal_basis)
    ks = risk.get("kill_switch") or {}
    pb = acct.get("performance_balance", bal_basis)
    floor = acct.get("active_floor", float(ks.get("hard_stop_balance", 0.0)))
    loss_total = (risk_basis or 0) + (cost_money_c or 0)
    chk("ACCOUNT_HALTED", "account", bool(acct.get("halted")), pb, floor)
    chk("RISK_NOT_DETERMINABLE", "account", risk_basis is None, risk_basis)
    chk("MIN_LOT_ABOVE_CONFIG", "account", lots_info["status"] == "MIN_LOT_ABOVE_CONFIG", lots, float(risk["fixed_lot"]))
    chk("RISK_ABOVE_CAP", "account", risk_basis is not None and loss_total > cap_money, _f(loss_total, 2), _f(cap_money, 2))
    chk("RISK_WOULD_BREACH_FLOOR", "account", risk_basis is not None and (pb - loss_total) <= floor,
        _f(pb - loss_total, 2), _f(floor, 2))
    chk("MARGIN_TOO_HIGH", "account", margin is not None and margin > float(risk.get("margin_cap_pct_of_free", 50)) / 100 * free,
        _f(margin, 2) if margin is not None else None, _f(float(risk.get("margin_cap_pct_of_free", 50)) / 100 * free, 2))
    chk("POSITION_LIMIT", "account", int(risk.get("open_positions", 0)) >= int(risk.get("max_open_positions", 1)),
        int(risk.get("open_positions", 0)), int(risk.get("max_open_positions", 1)))
    warnings = []
    if acct.get("equity_near_floor"):
        warnings.append("EQUITY_NEAR_FLOOR")
    # ---- data freshness (binding in both modes)
    tick_t = quote.get("tick_time_raw")
    age = quote.get("quote_age_seconds")
    chk("DATA_STALE_QUOTE", "data", age is not None and age > int(cfg["engine"]["market"].get("stale_quote_seconds", 60)),
        age, int(cfg["engine"]["market"].get("stale_quote_seconds", 60)))
    chk("DATA_STALE_CANDLES", "data", bool(tick_t and tick_t - T > q["stale_candle_seconds"]),
        (tick_t - T) if tick_t else None, q["stale_candle_seconds"])
    chk("DATA_UNAVAILABLE", "data", sym.get("availability") != "AVAILABLE", sym.get("availability"))
    fails = lambda cat: [c["filter"] for c in checks if c["category"] == cat and c["status"] == "FAIL"]
    reasons_tech, reasons_exec, reasons_acct, reasons_data = fails("technical"), fails("execution"), fails("account"), fails("data")
    # ---- invalidation (legacy confluence-only setups: v0.4.0 rule at T)
    invalidated = state == "INVALIDATED"
    inval_info = info.get("invalidation")
    last_close = float(m15.c[-1]) if m15 is not None and m15.n else None
    if info.get("legacy_invalidation_check"):
        if last_close is not None and d * (last_close - anchor) < 0:
            invalidated = True
            inval_info = {"reason": "M15 close beyond the structural anchor", "time_raw": T, "close": last_close}
        lb = ((res["structure"].get("M15") or {}).get("external") or {}).get("last_break")
        conf = info.get("confirmation")
        if lb and lb["dir"] == -d and lb["kind"].startswith("CHOCH") and lb.get("significance") == "SIGNIFICANT" and \
                conf and lb["break_time_raw"] > conf["time_raw"]:
            invalidated = True
            inval_info = {"reason": "opposite significant M15 CHoCH", "time_raw": T}
    inval = {"close_beyond": _f(info["anchor"]["distal"]),
             "rule": f"M15 candle close {'below' if d == 1 else 'above'} the structural anchor {info['anchor']['distal']} "
                     f"(stop loss {sl} sits beyond it); or a contradictory event after confirmation; or the zone invalidates",
             "status": inval_info}
    # ---- score
    css = current_setup_score(setup, loss_cost, sl_dist if sl_dist > 0 else None, net_rr[0] if net_rr else None, sp_status,
                              (cfg["engine"].get("plan") or {}).get("score_weights"))
    # ---- lifecycle path: engine history (evidence trail) + the plan decision at T
    lc = Lifecycle()
    for h in info["history"]:
        if h["state"] in ALLOWED.get(lc.state, set()):
            lc.go(h["state"], h["time_raw"], h["reason"])
    blocking = reasons_tech + reasons_data + reasons_exec + (reasons_acct if mode == "ACCOUNT_AWARE" else [])
    if invalidated and lc.state != "INVALIDATED" and "INVALIDATED" in ALLOWED.get(lc.state, set()):
        lc.go("INVALIDATED", (inval_info or {}).get("time_raw", T), "structural invalidation", {"anchor": anchor, "last_close": last_close})
    elif lc.state not in ("CONSUMED", "EXPIRED", "INVALIDATED"):
        if setup_state != lc.state and setup_state in ALLOWED.get(lc.state, set()):
            lc.go(setup_state, T, {"ENTRY_CANDIDATE": "entry candidate at the live price",
                                   "AWAITING_PULLBACK": f"price departed {round(dep_exec, 2)} ATR: awaiting a pullback",
                                   "CONFIRMED": "awaiting a reclaim of the entry range"}.get(setup_state, setup_state))
        if lc.state == "ENTRY_CANDIDATE" and etype in ("MARKET", "LIMIT"):
            if blocking:
                lc.go("REJECTED", T, "hard rejection: " + ", ".join(blocking))
            else:
                lc.go("RISK_VALIDATED", T, "technical, execution and data checks passed" +
                      (" (account checks advisory in Market Intelligence mode)" if mode != "ACCOUNT_AWARE" else ""))
                lc.go("ENTRY_READY", T, "market entry inside the acceptable range" if etype == "MARKET" else
                      "pending limit order at the entry-range edge (pullback entry)")
        elif blocking and reasons_tech and lc.state in ("POTENTIAL", "TAPPED", "CONFIRMED", "AWAITING_PULLBACK"):
            lc.go("REJECTED", T, "hard rejection: " + ", ".join(blocking))
    final = lc.state
    if invalidated:
        setup_state = "INVALIDATED"
    direction = DIRECTION_BY_STATE[final]
    if direction == "TRADE":
        direction = "BUY" if d == 1 else "SELL"
    if reasons_tech or final == "INVALIDATED":
        tech_status = "INVALID"
    elif final in ("EXPIRED", "CONSUMED"):
        tech_status = "ENDED"
    elif setup_state == "ENTRY_CANDIDATE" and etype in ("MARKET", "LIMIT"):
        tech_status = "VALID"        # technically valid even if execution or account checks reject it
    else:
        tech_status = "WAITING"
    exec_unknown = [c["filter"] for c in checks if c["category"] == "execution" and c["status"] == "NOT_EVALUATED"]
    execution_feasibility = ("INFEASIBLE" if reasons_exec else
                             "FEASIBLE_WITH_UNKNOWN_COSTS" if exec_unknown else "FEASIBLE")
    account_eligibility = "INELIGIBLE" if reasons_acct else "ELIGIBLE"
    if mode == "ACCOUNT_AWARE":
        eligibility = "REJECTED" if (reasons_acct or reasons_data or reasons_exec) else "ELIGIBLE"
    else:
        eligibility = "NOT_EVALUATED (Market Intelligence mode)"
    # ---- evidence and reasons
    az = (info.get("anchor_zone") or {}).get("formation", {}) if info.get("anchor_zone") else {}
    support = [v["evidence"] for k, v in setup["breakdown"].items() if v["value"] > 0]
    oppose = list(setup.get("conflicts", [])) + [f"{k}: {v['evidence']}" for k, v in setup["breakdown"].items() if v["value"] == 0]
    conf = info.get("confirmation")
    conf_ev = None
    if conf:
        conf_ev = {k: conf.get(k) for k in ("type", "timeframe", "degree", "kind", "level", "acceptance", "displacement",
                                            "visible_time_raw", "value")}
        conf_ev["break_time_raw"] = conf.get("time_raw")
    req = {"SND_CONFIRMED_PULLBACK": f"confirmation ({', '.join(sq['confirmations'])}) "
                                     f"{'up' if d == 1 else 'down'} after the first touch; the entry follows on the "
                                     "pullback into the frozen entry range (no new BOS needed)",
           "SND_FRESH_FIRST_TOUCH": "none (experimental fresh-zone first touch)",
           "BREAKOUT_RETEST": "accepted M15 structure break; entry on the retest of the broken level"}[info["entry_type"]]
    if info.get("source") == "LEGACY_CONFLUENCE":
        req = f"M5 candle-close CHoCH/BOS {'up' if d == 1 else 'down'} after the latest tap of the group, not rejected"
    exp_t = info.get("expiry_time_raw")
    return {
        "group_id": gid, "setup_id": info.get("setup_id"), "entry_type": info["entry_type"], "setup_source": info["source"],
        "duplicate_of": info.get("duplicate_of"),
        "side": info["side"], "direction": direction,
        "direction_hypothesis": setup.get("direction_hypothesis") or ("LONG" if d == 1 else "SHORT"),
        "mode": mode, "setup_state": setup_state, "lifecycle_state": final, "lifecycle_path": lc.path,
        "technical_status": tech_status, "execution_feasibility": execution_feasibility,
        "account_eligibility": account_eligibility, "account_binding": mode == "ACCOUNT_AWARE",
        "trade_eligibility": eligibility, "technical_rejections": reasons_tech, "data_rejections": reasons_data,
        "execution_rejections": reasons_exec,
        "account_rejections": reasons_acct if mode == "ACCOUNT_AWARE" else [],
        "account_limitations": reasons_acct if mode != "ACCOUNT_AWARE" else [],
        "account_warnings": warnings, "checks": checks,
        "price_basis": "chart/BID basis for levels; executable order prices in 'execution' (spread paid once)",
        "entry": {"type": etype, "price": _f(entry), "range_low": _f(lo), "range_high": _f(hi),
                  "range_basis": er.get("basis"), "near_edge": _f(near_edge),
                  "max_deviation": _f(max_dev, 8), "acceptable_limit": _f(no_chase),
                  "current_bid": bid, "current_ask": ask,
                  "departure_executable_atr": _f(dep_exec, 4), "price_departed": dep_exec > q["entry_dev_atr"],
                  "required_confirmation": req,
                  "confirmation_event": conf_ev, "confirmation_time_raw": conf.get("time_raw") if conf else None,
                  "no_chase_rule": f"no market entry beyond {_f(no_chase)} (range edge + {q['entry_dev_atr']} ATR, tick-rounded); "
                                   f"pending limits only within {limit_max} ATR"},
        "execution": {"order_type": etype, "entry_order_price": _f(entry_order) if etype in ("MARKET", "LIMIT") else None,
                      "sl_order_price": _f(sl_order), "tp_order_prices": [_f(x) for x in tp_orders],
                      "fills": {"BUY": "entry at ask; SL/TP triggered by bid", "SELL": "entry at bid; SL/TP triggered by ask",
                                "MARKET": "fills at the current executable price (+ slippage)",
                                "LIMIT": "fills when the executable quote reaches the order price (BUY: ask <= order; SELL: bid >= order)",
                                "STOP_LOSS": "stop order; adverse slippage assumed", "TAKE_PROFIT": "limit order"},
                      "risk_distance_exec": _f(risk_exec), "spread_reference": _f(sp_ref)},
        "stop_loss": {"price": _f(sl), "distance": _f(sl_dist), "distance_atr": _f(sl_dist / atr, 3), "anchor": _f(anchor),
                      "buffer": _f(buffer), "basis": sl_basis, "broker_min_stop": _f(stops_level),
                      "policy": "structural; never tightened to fit the risk cap"},
        "targets": [{"name": f"TP{i + 1}", "price": _f(t["tp"]), "order_price": _f(tp_orders[i]),
                     "structural_level": _f(t["level"]), "sources": t["sources"],
                     "distance_atr": _f(t["distance_atr"], 3), "rr_gross": _f(gross_rr[i], 3) if i < len(gross_rr) else None,
                     "rr_net_est": _f(net_rr[i], 3) if i < len(net_rr) else None,
                     "reward_money_gross": _floor_cent(reward_money[i]) if i < len(reward_money) else None,
                     "reward_money_net_est": _floor_cent(reward_money[i] - (win_cost_money or 0)) if i < len(reward_money) else None}
                    for i, t in enumerate(tps)],
        "target_policy": q.get("target_policy"),
        "intervening_obstacles": [{"level": _f(o["level"]), "sources": o["sources"], "distance_atr": _f(o["distance_atr"], 3)}
                                  for o in obstacles],
        "targets_note": "alternative exit scenarios for one entry; TP3 only when a higher-timeframe level justifies it",
        "costs": {"reference_spread": _f(sp_ref), "spread_source": sp_src,
                  "spread_status_basis": "VERIFIED_LIVE" if (quote.get("spread_price") and sp_ref == quote.get("spread_price"))
                  else ("ESTIMATED_HISTORICAL" if sp_ref else "UNKNOWN"),
                  "slippage_fraction_by_order": fr, "slippage_entry_est": _f(slip_e), "slippage_sl_est": _f(slip_sl),
                  "slippage_tp_est": _f(slip_tp), "slippage_status": "ESTIMATED",
                  "commission_status": "CONFIGURED" if comm_known else "UNKNOWN",
                  "commission_price_equiv": _f(comm_price) if comm_known else None,
                  "net_basis": "includes configured commission" if comm_known else "EXCLUDES_UNKNOWN_COMMISSION",
                  "total_cost_price_est": _f(loss_cost), "total_cost_money_est": cost_money_c,
                  "cost_share_of_sl": _f(cshare, 4) if cshare is not None else None,
                  "uncertainty": uncertain, "spread_status": sp_status},
        "money": {"lots": lots, "lot_normalisation": lots_info, "risk_money_gross": _ceil_cent(risk_money),
                  "risk_money_verified": _ceil_cent(risk_verified), "risk_money_basis": risk_basis,
                  "risk_money_source": risk_src,
                  "risk_money_net_est": _ceil_cent((risk_basis or 0) + (cost_money or 0)) if risk_basis is not None else None,
                  "risk_cap_pct": cap_pct, "risk_cap_money": _f(cap_money, 2), "balance_basis": _f(bal_basis, 2),
                  "balance_source": acct.get("balance_source", "CONFIG"), "margin": _ceil_cent(margin), "margin_source": margin_src,
                  "free_margin": _f(free, 2), "performance_balance": _f(pb, 2), "active_floor": _f(floor, 2),
                  "tick_size": tick, "tick_value_loss": tvl, "tick_value_profit": tvp,
                  "contract_size": spec.get("contract_size"), "currency": acct.get("currency") or risk.get("account_currency"),
                  "verified_broker_values": ["tick_size", "tick_value_loss", "tick_value_profit", "contract_size", "volume_min",
                                             "volume_step", "stops_level"], "calculator_check": calc_check,
                  "note": ("eligibility uses risk_money_basis: the broker calculator result when available (authoritative), "
                           "else a conservative estimate; money against limits is rounded up, rewards down; "
                           "net figures include ESTIMATED costs")},
        "score": css,
        "expiry_time_raw": exp_t,
        "invalidation": inval,
        "setup": {k: info.get(k) for k in ("setup_id", "entry_type", "zone_id", "member_zone_ids", "zone_formation_time_raw",
                                           "zone_available_time_raw", "first_touch_time_raw", "touch_times_raw",
                                           "distinct_touch_count", "confirmation_latency_seconds", "confirmation_age_seconds",
                                           "departure", "consumption", "revocations", "broken_level", "terminal_reason",
                                           "touched_zone_id", "touched_zone_range", "exhausted_entry_anchor")},
        "zones": {"group": {k: g[k] for k in ("group_id", "side", "envelope", "core", "anchor_zone_id", "member_zone_ids", "timeframes")}
                  if g else None,
                  "anchor_zone": {k: az.get(k) for k in ("zone_id", "pattern", "timeframe", "proximal", "distal", "width_atr",
                                                          "departure_atr", "confirmation_time_raw")},
                  "anchor_zone_candles": az.get("source_candles", [])},
        "liquidity_event": setup.get("liquidity_event"),
        "reasons_supporting": support, "reasons_opposing": oppose, "notes": notes,
        "confluence_score": setup.get("confluence_score"),
    }
