"""Trade-plan construction: entry, structural stop loss, structural targets, costs, money, margin, eligibility.

PRICE BASIS. All plan prices (entry, SL, TPs) are on the chart (BID) basis, the same basis as the candles.
A BUY fills at ask ~ entry + spread; that cost is carried separately in the estimated net figures together
with slippage and commission. Broker values (tick size/value, contract size, lot limits, stop level,
calculator margin/profit) are VERIFIED; costs are ESTIMATED and labelled as such.

ENTRY (group = non-destructive zone group from Phase 3; d = +1 BUY at demand, -1 SELL at supply)
  entry range      the group's core interval (intersection of member zones, else the anchor zone)
  max deviation    entry_dev_atr * ATR(M15) beyond the range edge on the "away" side (no chasing)
  POTENTIAL/TAPPED -> CONFIRMATION_BASED entry, reference price = range edge on the near side; WAIT
  CONFIRMED        price inside the range or within max deviation -> MARKET at the current price;
                   price farther (but within max_chase of the group) -> LIMIT at the range edge (a pullback
                   order at the zone, never a chase); both are ENTRY_READY once risk/data checks pass
  required confirmation: M5 close-confirmed CHoCH/BOS in the trade direction after the latest tap, not
                   rejected (the confirming event and its timestamp are reported)
STOP LOSS (never tightened to fit risk)
  anchor  = most distal of: anchor-zone distal; lowest low (highest high) of M15 candles since the latest tap
            if within sweep_window_atr of that distal (liquidity sweep extreme); the latest confirmed M15
            external swing on the protective side if within swing_window_atr beyond the anchor
  SL      = anchor -/+ max(sl_buffer_atr * ATR, sl_spread_mult * reference spread), rounded AWAY from the
            entry to the broker tick size; widened (never tightened) to the broker minimum stop distance
TARGETS (no target is invented to reach a preferred RR)
  candidates in the trade direction: opposing zone groups (near edge), active opposing S/R levels (near band
  edge), daily and verified session levels, confirmed external swings (M15 and H1). Candidates closer than
  0.25 ATR are merged. TP = candidate front-run by frontrun_atr*ATR (SELL also + spread, because SELL exits
  fill at ask); rounded toward the entry.
  Candidates must lie beyond both the entry and the current price.
  TP1 = nearest candidate >= min_tp_atr away; TP2 = next >= tp_separation_atr beyond TP1;
  TP3 = only when a further candidate comes from a higher timeframe (H1 / D1 / daily level).
  Targets are ALTERNATIVE exit scenarios for one single entry, never additional positions.
"""

from __future__ import annotations

import math
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from ..adapter.specs import normalise_lots
from .lifecycle import DIRECTION_BY_STATE, Lifecycle
from .score import current_setup_score

TF_SECONDS = {"D1": 86400, "H1": 3600, "M30": 1800, "M15": 900, "M5": 300, "M1": 60}
DEFAULTS = {
    "entry_dev_atr": 0.25, "max_chase_atr": 1.0, "sl_buffer_atr": 0.15, "sl_spread_mult": 2.0,
    "sweep_window_atr": 1.0, "swing_window_atr": 0.5, "max_sl_atr": 2.5, "min_tp_atr": 0.5,
    "tp_separation_atr": 0.5, "merge_atr": 0.25, "frontrun_atr": 0.05, "min_rr_gross": 1.5, "min_rr_net": 1.5,
    "max_cost_share_of_sl": 0.15, "potential_valid_bars_m15": 8, "tapped_valid_bars_m5": 24,
    "confirmed_valid_bars_m5": 6, "stale_candle_seconds": 660,
}
HTF_SOURCES = ("H1", "D1", "PDH", "PDL")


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
    is not a target for a pending limit entry)."""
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
    for price, src, tf in c:
        if merged and abs(price - merged[-1]["level"]) <= q["merge_atr"] * atr:
            merged[-1]["sources"].append(src)
            merged[-1]["htf"] = merged[-1]["htf"] or tf in HTF_SOURCES
            continue
        merged.append({"level": price, "sources": [src], "htf": tf in HTF_SOURCES})
    out = []
    for m in merged:
        raw = m["level"] - q["frontrun_atr"] * atr if d == 1 else m["level"] + (sp_ref or 0) + q["frontrun_atr"] * atr
        m["tp"] = raw
        m["distance_atr"] = d * (raw - entry) / atr
        out.append(m)
    return [m for m in out if m["distance_atr"] >= q["min_tp_atr"] and d * (m["level"] - ref) > 0]


def build_plan(setup: dict, res: dict, P: dict, sym: dict, cfg: dict, mode: str, account: dict | None,
               calc=None) -> dict | None:
    q = {**DEFAULTS, **(cfg["engine"].get("plan") or {})}
    risk = cfg["risk"]
    if setup["setup_state"] == "NOT_NEAR":
        return None
    g = next(x for x in res["zone_groups"] if x["group_id"] == setup["group_id"])
    zones_by_id = {z["formation"]["zone_id"]: z for z in res["zones"]}
    d = 1 if g["side"] == "DEMAND" else -1
    spec, quote = sym.get("spec") or {}, sym.get("quote") or {}
    tick = spec.get("tick_size") or spec.get("point")
    T = res["analysis_time_raw"]
    vol15 = res["volatility"].get("M15") or {}
    atr = vol15.get("atr14")
    bid, ask = quote.get("bid"), quote.get("ask")
    sp_ref, sp_src = reference_spread(res, quote)
    reasons_tech, reasons_acct, notes = [], [], []
    if not atr or not tick or bid is None:
        return {"group_id": g["group_id"], "status": "INSUFFICIENT_DATA", "direction": "NO TRADE",
                "lifecycle_state": "REJECTED", "reasons": ["missing ATR, tick size or live quote"]}
    price = bid  # chart basis
    lo, hi = g["core"]["low"], g["core"]["high"]
    near_edge = hi if d == 1 else lo
    far_edge = lo if d == 1 else hi
    max_dev = q["entry_dev_atr"] * atr
    no_chase = _round(near_edge + d * max_dev, tick, "down" if d == 1 else "up")
    in_range = lo <= price <= hi
    beyond_near = d * (price - near_edge)          # > 0: price on the away side of the range
    tap = setup.get("last_tap_time_raw")
    conf_ev = setup.get("ltf_confirmation_event")
    state = {"POTENTIAL_SETUP": "POTENTIAL", "TAPPED_AWAITING_CONFIRMATION": "TAPPED", "CONFIRMED_SETUP": "CONFIRMED",
             "CONFIRMED_PRICE_DEPARTED": "CONFIRMED_PRICE_DEPARTED"}[setup["setup_state"]]
    # ---- entry
    if state in ("POTENTIAL", "TAPPED"):
        etype, entry = "CONFIRMATION_BASED", near_edge
    elif state == "CONFIRMED":
        if in_range or 0 < beyond_near <= max_dev:
            etype, entry = "MARKET", price
        elif beyond_near > max_dev:
            etype, entry = "LIMIT", near_edge
        else:  # price pushed through the range towards the stop: needs a reclaim
            etype, entry = "CONFIRMATION_BASED", near_edge
            notes.append("price is beyond the entry range on the stop side; wait for a reclaim")
    else:
        etype, entry = "NONE", near_edge
    entry = _round(entry, tick, "down" if d == 1 else "up")
    # ---- stop loss
    anchor_zone = zones_by_id.get(g["anchor_zone_id"])
    anchor = anchor_zone["formation"]["distal"] if anchor_zone else g["distal"]
    sl_basis = [f"anchor zone {g['anchor_zone_id']} distal {anchor}"]
    m15 = P.get("M15")
    if tap and m15 is not None and m15.n:
        idx = [i for i in range(m15.n) if m15.t[i] >= tap - 900]
        if idx:
            ext = min(m15.l[i] for i in idx) if d == 1 else max(m15.h[i] for i in idx)
            if d * (anchor - ext) > 0 and d * (anchor - ext) <= q["sweep_window_atr"] * atr:
                anchor = ext
                sl_basis.append(f"liquidity sweep extreme since tap {ext}")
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
    if sl_dist <= 0:
        reasons_tech.append("INVALID_GEOMETRY")
    elif sl_dist / atr > q["max_sl_atr"]:
        reasons_tech.append("SL_TOO_WIDE_FOR_SCALPING")
    # ---- targets
    cands = _targets(d, entry, res, g, atr, sp_ref, q, price=price)
    tps = []
    if cands:
        tps.append(cands[0])
        for c in cands[1:]:
            if d * (c["tp"] - tps[-1]["tp"]) >= q["tp_separation_atr"] * atr:
                tps.append(c)
                break
        if len(tps) == 2:
            for c in cands:
                if d * (c["tp"] - tps[-1]["tp"]) >= q["tp_separation_atr"] * atr and c["htf"]:
                    tps.append(c)
                    break
    for t in tps:
        t["tp"] = _round(t["tp"], tick, "down" if d == 1 else "up")
    if not tps:
        reasons_tech.append("NO_STRUCTURAL_TARGET")
    # ---- costs and money
    lots_info = normalise_lots(float(risk["fixed_lot"]), spec.get("volume_min") or 0.01, spec.get("volume_step") or 0.01,
                               spec.get("volume_max"))
    lots = lots_info["lots"]
    costs_cfg = risk.get("costs") or {}
    slip = float(costs_cfg.get("slippage_spread_fraction", 0.5)) * (sp_ref or 0)
    comm_money = costs_cfg.get("commission_per_lot_round_turn")
    tvl = spec.get("tick_value_loss") or spec.get("tick_value")
    tvp = spec.get("tick_value_profit") or spec.get("tick_value")
    per_price = (tvl / tick * lots) if (tvl and tick) else None
    comm_price = (float(comm_money) * lots / per_price) if (comm_money is not None and per_price) else 0.0
    cost_price = (sp_ref or 0) + 2 * slip + comm_price
    uncertain = []
    if comm_money is None:
        uncertain.append("commission unknown for this account (not included; configure risk.costs.commission_per_lot_round_turn)")
    if not sp_ref:
        uncertain.append("no spread reference available")
    uncertain.append(f"slippage assumed {costs_cfg.get('slippage_spread_fraction', 0.5)} x reference spread per side")
    if sl_dist > 0:
        gross_rr = [d * (t["tp"] - entry) / sl_dist for t in tps]
        net_rr = [(d * (t["tp"] - entry) - cost_price) / (sl_dist + cost_price) for t in tps]
    else:
        gross_rr, net_rr = [], []
    if gross_rr and gross_rr[0] < q["min_rr_gross"]:
        reasons_tech.append("GROSS_RR_BELOW_MINIMUM")
    risk_money = sl_dist / tick * tvl * lots if (tvl and sl_dist > 0) else None
    cost_money = cost_price / tick * tvl * lots if tvl else None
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
    # ---- authoritative risk basis: broker calculator when available, else a conservative estimate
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
    # ---- account / execution checks (always computed; binding only in ACCOUNT_AWARE mode)
    acct = account or {}
    bal_basis = acct.get("realized_balance", float(risk["start_balance"]))
    cap_pct = float(risk.get("active_risk_cap_pct", risk["risk_cap_pct"]))
    cap_money = bal_basis * cap_pct / 100
    free = acct.get("free_margin", bal_basis)
    if lots_info["status"] == "MIN_LOT_ABOVE_CONFIG":
        reasons_acct.append("MIN_LOT_ABOVE_CONFIG")
    if risk_basis is None and mode == "ACCOUNT_AWARE":
        reasons_acct.append("RISK_NOT_DETERMINABLE")
    if risk_basis is not None and (risk_basis + (cost_money_c or 0)) > cap_money:
        reasons_acct.append("RISK_ABOVE_CAP")
    if margin is not None and margin > float(risk.get("margin_cap_pct_of_free", 50)) / 100 * free:
        reasons_acct.append("MARGIN_TOO_HIGH")
    if net_rr and net_rr[0] < q["min_rr_net"]:
        reasons_acct.append("NET_RR_BELOW_MINIMUM")
    if sl_dist > 0 and cost_price / sl_dist > q["max_cost_share_of_sl"]:
        reasons_acct.append("COST_TOO_HIGH_VS_SL")
    sp_status = (res.get("spread") or {}).get("status")
    if sp_status == "SPIKE":
        reasons_acct.append("SPREAD_SPIKE")
    if spec.get("trade_mode") in ("DISABLED", "CLOSE_ONLY"):
        reasons_acct.append(f"TRADE_{spec['trade_mode']}")
    if acct.get("halted"):
        reasons_acct.append("ACCOUNT_HALTED")
    if acct.get("equity_near_floor"):
        reasons_acct.append("EQUITY_NEAR_FLOOR")
    if int(risk.get("open_positions", 0)) >= int(risk.get("max_open_positions", 1)):
        reasons_acct.append("POSITION_LIMIT")
    # data freshness (binding in both modes)
    reasons_data = []
    tick_t = quote.get("tick_time_raw")
    age = quote.get("quote_age_seconds")
    if age is not None and age > int(cfg["engine"]["market"].get("stale_quote_seconds", 60)):
        reasons_data.append("DATA_STALE_QUOTE")
    if tick_t and tick_t - T > q["stale_candle_seconds"]:
        reasons_data.append("DATA_STALE_CANDLES")
    if sym.get("availability") != "AVAILABLE":
        reasons_data.append("DATA_UNAVAILABLE")
    # ---- expiry
    if state == "POTENTIAL":
        expiry = T + q["potential_valid_bars_m15"] * 900
    elif state == "TAPPED":
        expiry = (tap or T) + q["tapped_valid_bars_m5"] * 300
    elif conf_ev:
        expiry = conf_ev["break_time_raw"] + 300 + q["confirmed_valid_bars_m5"] * 300
    else:
        expiry = T
    # ---- invalidation
    inval = {"close_beyond": _f(anchor - d * 0.0), "rule": f"M15 candle close {'below' if d == 1 else 'above'} the structural "
             f"anchor {anchor} (stop loss {sl} sits beyond it); or an opposite significant M15 CHoCH; or the zone invalidates"}
    invalidated = False
    last_close = float(m15.c[-1]) if m15 is not None and m15.n else None
    if last_close is not None and d * (last_close - anchor) < 0:
        invalidated = True
    lb = ((res["structure"].get("M15") or {}).get("external") or {}).get("last_break")
    if lb and lb["dir"] == -d and lb["kind"].startswith("CHOCH") and lb.get("significance") == "SIGNIFICANT" and \
            conf_ev and lb["break_time_raw"] > conf_ev["break_time_raw"]:
        invalidated = True
    # ---- score
    css = current_setup_score(setup, cost_price, sl_dist if sl_dist > 0 else None, net_rr[0] if net_rr else None, sp_status,
                              (cfg["engine"].get("plan") or {}).get("score_weights"))
    # ---- lifecycle
    lc = Lifecycle()
    first = "TAPPED" if tap is not None and state != "POTENTIAL" else "POTENTIAL"
    lc.go(first, tap if first == "TAPPED" else T, "zone group tapped" if first == "TAPPED" else "price within watch distance of the group")
    if state in ("CONFIRMED", "CONFIRMED_PRICE_DEPARTED"):
        lc.go("CONFIRMED", conf_ev["break_time_raw"] if conf_ev else T, "M5 close-confirmed break after the tap", conf_ev or {})
    blocking = reasons_tech + reasons_data + (reasons_acct if mode == "ACCOUNT_AWARE" else [])
    if invalidated:
        lc.go("INVALIDATED", T, "structural invalidation", {"anchor": anchor, "last_close": last_close})
    elif state == "CONFIRMED_PRICE_DEPARTED":
        lc.go("CONFIRMED_PRICE_DEPARTED", T, f"price {round(setup['distance_atr'], 2)} ATR from the group (> max chase); not chased")
    elif T > expiry:
        lc.go("EXPIRED", T, f"setup window ended at {expiry}")
    elif blocking:
        lc.go("REJECTED", T, "hard rejection: " + ", ".join(blocking))
    elif state == "CONFIRMED":
        lc.go("RISK_VALIDATED", T, "risk, cost and data checks passed" + (" (technical only)" if mode != "ACCOUNT_AWARE" else ""))
        if etype == "MARKET":
            lc.go("ENTRY_READY", T, "price inside the acceptable entry range: market entry")
        elif etype == "LIMIT":
            lc.go("ENTRY_READY", T, "price beyond the acceptable range but within max chase: limit order at the range edge")
    final = lc.state
    direction = DIRECTION_BY_STATE[final]
    if direction == "TRADE":
        direction = "BUY" if d == 1 else "SELL"
    if reasons_tech or final in ("INVALIDATED", "EXPIRED", "CONFIRMED_PRICE_DEPARTED"):
        tech_status = "INVALID"
    elif state == "CONFIRMED" and etype in ("MARKET", "LIMIT"):
        tech_status = "VALID"        # technically valid even if the account check rejects it
    else:
        tech_status = "WAITING"
    if mode == "ACCOUNT_AWARE":
        eligibility = "REJECTED" if (reasons_acct or reasons_data) else "ELIGIBLE"
    else:
        eligibility = "NOT_EVALUATED (Market Intelligence mode)"
    # ---- evidence and reasons
    az = anchor_zone["formation"] if anchor_zone else {}
    support = [v["evidence"] for k, v in setup["breakdown"].items() if v["value"] > 0]
    oppose = list(setup["conflicts"]) + [f"{k}: {v['evidence']}" for k, v in setup["breakdown"].items() if v["value"] == 0]
    return {
        "group_id": g["group_id"], "side": g["side"], "direction": direction, "direction_hypothesis": setup["direction_hypothesis"],
        "mode": mode, "lifecycle_state": final, "lifecycle_path": lc.path, "technical_status": tech_status,
        "trade_eligibility": eligibility, "technical_rejections": reasons_tech, "data_rejections": reasons_data,
        "account_rejections": reasons_acct if mode == "ACCOUNT_AWARE" else [],
        "account_limitations": reasons_acct if mode != "ACCOUNT_AWARE" else [],
        "price_basis": "chart/BID basis; BUY fills at ask (spread carried in net estimates)",
        "entry": {"type": etype, "price": _f(entry), "range_low": _f(lo), "range_high": _f(hi),
                  "max_deviation": _f(max_dev, 8), "acceptable_limit": _f(no_chase),
                  "current_bid": bid, "current_ask": ask,
                  "required_confirmation": f"M5 candle-close CHoCH/BOS {'up' if d == 1 else 'down'} after the latest tap of the group, not rejected",
                  "confirmation_event": conf_ev, "confirmation_time_raw": conf_ev["break_time_raw"] if conf_ev else None,
                  "no_chase_rule": f"no entry beyond {_f(no_chase)} (range edge + {q['entry_dev_atr']} ATR, tick-rounded)"},
        "stop_loss": {"price": _f(sl), "distance": _f(sl_dist), "distance_atr": _f(sl_dist / atr, 3), "anchor": _f(anchor),
                      "buffer": _f(buffer), "basis": sl_basis, "broker_min_stop": _f(stops_level),
                      "policy": "structural; never tightened to fit the risk cap"},
        "targets": [{"name": f"TP{i + 1}", "price": _f(t["tp"]), "structural_level": _f(t["level"]), "sources": t["sources"],
                     "distance_atr": _f(t["distance_atr"], 3), "rr_gross": _f(gross_rr[i], 3) if i < len(gross_rr) else None,
                     "rr_net_est": _f(net_rr[i], 3) if i < len(net_rr) else None,
                     "reward_money_gross": _floor_cent(reward_money[i]) if i < len(reward_money) else None,
                     "reward_money_net_est": _floor_cent(reward_money[i] - (cost_money or 0)) if i < len(reward_money) else None}
                    for i, t in enumerate(tps)],
        "targets_note": "alternative exit scenarios for one entry; TP3 only when a higher-timeframe level justifies it",
        "costs": {"reference_spread": _f(sp_ref), "spread_source": sp_src, "slippage_per_side_est": _f(slip),
                  "commission_price_equiv": _f(comm_price), "total_cost_price_est": _f(cost_price),
                  "total_cost_money_est": cost_money_c, "uncertainty": uncertain, "spread_status": sp_status},
        "money": {"lots": lots, "lot_normalisation": lots_info, "risk_money_gross": _ceil_cent(risk_money),
                  "risk_money_verified": _ceil_cent(risk_verified), "risk_money_basis": risk_basis,
                  "risk_money_source": risk_src,
                  "risk_money_net_est": _ceil_cent((risk_basis or 0) + (cost_money or 0)) if risk_basis is not None else None,
                  "risk_cap_pct": cap_pct, "risk_cap_money": _f(cap_money, 2), "balance_basis": _f(bal_basis, 2),
                  "balance_source": acct.get("balance_source", "CONFIG"), "margin": _ceil_cent(margin), "margin_source": margin_src,
                  "free_margin": _f(free, 2), "tick_size": tick, "tick_value_loss": tvl, "tick_value_profit": tvp,
                  "contract_size": spec.get("contract_size"), "currency": acct.get("currency") or risk.get("account_currency"),
                  "verified_broker_values": ["tick_size", "tick_value_loss", "tick_value_profit", "contract_size", "volume_min",
                                             "volume_step", "stops_level"], "calculator_check": calc_check,
                  "note": ("eligibility uses risk_money_basis: the broker calculator result when available (authoritative), "
                           "else a conservative estimate; money against limits is rounded up, rewards down; "
                           "net figures include ESTIMATED costs")},
        "score": css,
        "expiry_time_raw": expiry,
        "invalidation": inval,
        "zones": {"group": {k: g[k] for k in ("group_id", "side", "envelope", "core", "anchor_zone_id", "member_zone_ids", "timeframes")},
                  "anchor_zone": {k: az.get(k) for k in ("zone_id", "pattern", "timeframe", "proximal", "distal", "width_atr",
                                                          "departure_atr", "confirmation_time_raw")},
                  "anchor_zone_candles": az.get("source_candles", [])},
        "liquidity_event": setup.get("liquidity_event"),
        "reasons_supporting": support, "reasons_opposing": oppose, "notes": notes,
        "confluence_score": setup["confluence_score"],
    }
