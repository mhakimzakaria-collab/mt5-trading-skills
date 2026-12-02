"""Phase 3 multi-timeframe orchestration (Market Intelligence mode).

Timestamp-safe alignment: one analysis time T = close time of the last CLOSED candle of the entry
timeframe (M5). Every timeframe keeps only candles with open_time + tf_seconds <= T, so a higher
timeframe candle that is still forming at T can never be used (tested in test_mtf.py).
"""

from __future__ import annotations

import pandas as pd

from ..core.hashing import canonical_hash
from . import confluence, setups, snd, snr, structure, volatility, zone_groups

TF_SECONDS = {"D1": 86400, "H1": 3600, "M30": 1800, "M15": 900, "M5": 300, "M1": 60}
ALL_TFS = ["D1", "H1", "M30", "M15", "M5", "M1"]


def cutoff_time(frames: dict[str, pd.DataFrame], entry_tf: str = "M5") -> int | None:
    f = frames.get(entry_tf)
    if f is None or f.empty:
        return None
    closed = f[f["is_closed"].astype(bool)] if "is_closed" in f else f
    if closed.empty:
        return None
    return int(closed["time_raw"].max()) + TF_SECONDS[entry_tf]


def align(frames: dict[str, pd.DataFrame], T: int) -> dict[str, pd.DataFrame]:
    out = {}
    for tf, f in frames.items():
        if f is None or f.empty:
            out[tf] = f
            continue
        g = f.copy()
        if "is_closed" in g:
            g = g[g["is_closed"].astype(bool)]
        g = g[(g["time_raw"] + TF_SECONDS[tf]) <= T].reset_index(drop=True)
        g["is_closed"] = True
        out[tf] = g
    return out


def mtf_summary(struct: dict, regimes: dict) -> dict:
    ctx = {tf: (struct.get(tf) or {}).get("structure") for tf in ("D1", "H1", "M30", "M15", "M5")}
    dirs = {tf: s for tf, s in ctx.items() if s in ("BULLISH", "BEARISH")}
    conflicts = []
    pairs = [("D1", "H1"), ("H1", "M15"), ("M15", "M5"), ("H1", "M30")]
    for a, b in pairs:
        if ctx.get(a) in ("BULLISH", "BEARISH") and ctx.get(b) in ("BULLISH", "BEARISH") and ctx[a] != ctx[b]:
            conflicts.append(f"{a} {ctx[a]} vs {b} {ctx[b]}")
    core = [ctx.get(t) for t in ("H1", "M15")]
    if all(c == "BULLISH" for c in core) and ctx.get("D1") != "BEARISH":
        label = "ALIGNED_BULLISH"
    elif all(c == "BEARISH" for c in core) and ctx.get("D1") != "BULLISH":
        label = "ALIGNED_BEARISH"
    elif "BULLISH" in dirs.values() and "BEARISH" in dirs.values():
        label = "CONFLICTING"
    else:
        label = "MIXED_OR_RANGING"
    return {"structure_by_tf": ctx, "internal_by_tf": {tf: (struct.get(tf) or {}).get("internal_structure") for tf in ctx},
            "regime_by_tf": {tf: (regimes.get(tf) or {}).get("regime") for tf in ALL_TFS},
            "alignment": label, "conflicts": conflicts,
            "note": "conflicting timeframes are reported, never forced into one bias"}


STATE_MAP = {"POTENTIAL": "POTENTIAL_SETUP", "TAPPED": "TAPPED_AWAITING_CONFIRMATION", "CONFIRMED": "CONFIRMED_SETUP",
             "ENTRY_CANDIDATE": "CONFIRMED_SETUP", "AWAITING_PULLBACK": "CONFIRMED_AWAITING_PULLBACK",
             "CONSUMED": "SETUP_CONSUMED", "EXPIRED": "SETUP_EXPIRED", "INVALIDATED": "SETUP_INVALIDATED"}


def _retest_breakdown(inst: dict, struct: dict, regimes: dict, levels: list, atr: float | None, w: dict) -> dict:
    """Score families for a breakout-retest setup (same family definitions as confluence; no SND zone)."""
    d = 1 if inst["side"] == "DEMAND" else -1
    cf = inst["confirmation"]
    fam, why = {}, {}
    fam["zone_quality"], why["zone_quality"] = 0.0, "no SND zone (breakout-retest)"
    best, bw = 0.0, "no matching level at the broken level"
    want = "SUPPORT" if d == 1 else "RESISTANCE"
    L0 = inst["broken_level"]
    for L in levels:
        f = L["formation"]
        if atr and L["lifecycle"].get("role") == want and max(0.0, max(f["band_low"], L0) - min(f["band_high"], L0)) <= 0.5 * atr:
            v = (L.get("strength") or {}).get("total", 60.0) / 100
            if v > best:
                best, bw = min(v, 1.0), f"{L['level_id']} flipped at the broken level"
    fam["level_confluence"], why["level_confluence"] = best, bw
    hs = (struct.get("H1") or {}).get("structure")
    hd = 1 if hs == "BULLISH" else -1 if hs == "BEARISH" else 0
    fam["htf_structure"] = 1.0 if hd == d else 0.5 if hd == 0 else 0.0
    why["htf_structure"] = f"H1 external structure {hs}"
    fam["liquidity"], why["liquidity"] = 0.0, "not assessed for breakout-retest"
    fam["ltf_confirmation"], why["ltf_confirmation"] = 0.0, "retest entry (no separate LTF trigger)"
    fam["setup_structure"] = float(cf.get("value") or 0.0)
    why["setup_structure"] = f"M15 {cf.get('degree')} {cf.get('kind')} accepted (displacement {cf.get('displacement')})"
    rg = (regimes.get("M15") or {}).get("regime", "INSUFFICIENT_DATA")
    fam["volatility"] = {"TRENDING": 1.0, "RANGING": 1.0, "TRANSITION": 1.0, "EXPANSION": 0.7, "COMPRESSION": 0.5}.get(rg, 0.0)
    why["volatility"] = f"M15 regime {rg}"
    return {k: {"value": round(v, 4), "weight": w.get(k, 10), "points": round(v * w.get(k, 10), 2), "evidence": why[k]}
            for k, v in fam.items()}


def _opportunities(setups_: list, S: dict, struct: dict, regimes: dict, levels: list, atr: float | None,
                   entry_types: list, profile: str | None) -> list:
    """One record per (setup, entry type). Confluence setups carry the persistent setup instance in ``setup``."""
    out = []
    for s in setups_:
        by_type = S["by_group"].get(s["group_id"], {})
        t2 = by_type.get("SND_CONFIRMED_PULLBACK")
        if t2 is not None:
            cur = t2["current"]
            s["setup"] = setups.public(cur)
            s["entry_type"] = "SND_CONFIRMED_PULLBACK"
            s["setup_potential"] = t2["potential"]
            s["potential_expiry_time_raw"] = t2["potential_expiry_time_raw"]
            s["phase3_setup_state"] = s["setup_state"]
            if cur is not None:
                s["setup_state"] = STATE_MAP[cur["state"]]
            else:
                s["setup_state"] = "POTENTIAL_SETUP" if t2["potential"] else "NOT_NEAR"
            if cur is not None or t2["potential"]:
                out.append(s)
        t1 = by_type.get("SND_FRESH_FIRST_TOUCH")
        if t1 is not None and t1["current"] is not None:
            o = {**s, "setup": setups.public(t1["current"]), "entry_type": "SND_FRESH_FIRST_TOUCH",
                 "setup_state": STATE_MAP[t1["current"]["state"]]}
            out.append(o)
    w = confluence.DEFAULTS["weights"]
    for inst in S["retests"]:
        bd = _retest_breakdown(inst, struct, regimes, levels, atr, w)
        out.append({"group_id": inst["group_id"], "side": inst["side"],
                    "direction_hypothesis": "LONG" if inst["side"] == "DEMAND" else "SHORT",
                    "setup_state": STATE_MAP[inst["state"]], "confluence_score": round(sum(x["points"] for x in bd.values()), 2),
                    "breakdown": bd, "conflicts": [], "liquidity_event": None, "entry_type": "BREAKOUT_RETEST",
                    "setup": setups.public(inst), "recommendation": None})
    for o in out:
        o["profile"] = profile or "A1"
    return out


def run_symbol(canonical: str, frames: dict[str, pd.DataFrame], cfg: dict, quote: dict | None = None,
               point: float | None = None, T: int | None = None, hash_result: bool = True) -> dict:
    eng = cfg["engine"]
    snd_p, snr_p = eng.get("snd") or {}, eng.get("snr") or {}
    st_p, vol_p, conf_p = eng.get("structure") or {}, eng.get("volatility") or {}, eng.get("confluence") or {}
    gp, gap_p = eng.get("zone_groups") or {}, eng.get("gaps")
    T = T if T is not None else cutoff_time(frames)
    if T is None:
        return {"canonical": canonical, "status": "INSUFFICIENT_DATA", "reason": "no closed entry-timeframe candles"}, {}
    A = align(frames, T)
    P = {tf: snd.prepare(A[tf], canonical, tf, snd_p, gap_p) for tf in ALL_TFS if A.get(tf) is not None and not A[tf].empty}
    data_q = {tf: {"closed_candles": P[tf].n if tf in P else 0,
                   "last_candle_open_raw": int(P[tf].t[-1]) if tf in P and P[tf].n else None,
                   "segments": int(P[tf].seg.max() + 1) if tf in P and P[tf].n else 0,
                   "stale": bool(tf in P and P[tf].n and (T - int(P[tf].t[-1]) - TF_SECONDS[tf]) > 3 * 86400)}
              for tf in ALL_TFS}
    # engines
    struct = {tf: structure.analyze(P[tf], st_p) for tf in P}
    regimes = {}
    for tf in P:
        tv = A[tf]["tick_volume"].to_numpy() if "tick_volume" in A[tf] else None
        regimes[tf] = volatility.analyze(P[tf], tv, vol_p)
    zones = []
    for tf in (snd_p.get("timeframes") or snd.DEFAULT_PARAMS["timeframes"]):
        if tf in P:
            zones += snd.analyze(P[tf])
    levels = []
    for tf in (snr_p.get("timeframes") or snr.DEFAULTS["timeframes"]):
        if tf in P:
            levels += snr.detect_levels(P[tf], snr_p)
    stf = (conf_p.get("setup_tf") or "M15")
    daily = snr.daily_levels(A["D1"], P[stf], snr_p) if "D1" in A and A["D1"] is not None and not A["D1"].empty and stf in P else []
    sess = snr.session_levels(P[stf], snr_p) if stf in P else {"status": "INSUFFICIENT_DATA", "levels": []}
    grouped = zone_groups.group_zones(zones, gp)
    zones_by_id = {z["formation"]["zone_id"]: z for z in zones}
    # spread assessment on the setup timeframe's candle spreads
    spread = None
    if stf in P and "spread" in A[stf] and point:
        atr_by = {tf: regimes[tf].get("atr14") for tf in regimes}
        sess_fn = (lambda u: snr.session_of_utc(u, snr.merged(snr_p)["sessions"]) or "OFF_SESSION")
        utc = list(A[stf]["time_utc"]) if "time_utc" in A[stf] else []
        live = (quote or {}).get("spread_price")
        spread = volatility.spread_assessment(A[stf]["spread"].to_numpy(), A[stf]["time_raw"].to_numpy(), utc, point,
                                              live, T, atr_by, sess_fn if utc and all(utc) else None,
                                              eng.get("spread") or {})
    # Phase 4.1: price reference = close of the last closed entry-timeframe candle (the same candle basis the
    # setup walk uses); the live executable quote is applied in the trade plan
    etf_ = (conf_p.get("entry_tf") or "M5")
    price = float(P[etf_].c[-1]) if etf_ in P and P[etf_].n else (float(P[stf].c[-1]) if stf in P and P[stf].n else None)
    atr_s = regimes.get(stf, {}).get("atr14")
    all_levels = levels + daily + sess["levels"]
    entry_types = list(eng.get("entry_types") or ["SND_CONFIRMED_PULLBACK"])
    snd_age = {**snd.DEFAULT_PARAMS["max_age_bars"], **(snd_p.get("max_age_bars") or {})}
    S = setups.build(grouped["groups"], zones_by_id, P, struct, T, eng.get("setup"), entry_types, snd_age,
                     group_params=gp, max_retests=snd.merged_params(snd_p)["max_retests"])
    confirmations = {}
    for gid, by_type in S["by_group"].items():
        cur = (by_type.get("SND_CONFIRMED_PULLBACK") or {}).get("current")
        if cur and cur["state"] in setups.CONFIRMED_FAMILY and cur.get("confirmation"):
            confirmations[gid] = cur["confirmation"]
    setups_ = confluence.assess(grouped["groups"], grouped["congestion"], zones_by_id, all_levels, struct, regimes,
                                price, T, atr_s, (spread or {}).get("status"), conf_p,
                                confirmations=confirmations) if price is not None else []
    opportunities = _opportunities(setups_, S, struct, regimes, levels, atr_s, entry_types, eng.get("profile"))
    res = {
        "canonical": canonical, "status": "OK", "mode": "MARKET_INTELLIGENCE",
        "analysis_time_raw": T, "analysis_basis": "close of the last closed M5 candle; all TFs truncated to candles closed at T",
        "price_reference": {"setup_tf_close": price, "live_bid": (quote or {}).get("bid"), "live_ask": (quote or {}).get("ask")},
        "data_quality": data_q,
        "mtf": mtf_summary(struct, regimes),
        "structure": struct, "volatility": regimes, "spread": spread,
        "zones": zones, "zone_groups": grouped["groups"], "congestion": grouped["congestion"],
        "levels": levels, "daily_levels": daily, "session_levels": sess,
        "setups": setups_,
        "opportunities": opportunities,
        "profile": eng.get("profile") or "A1", "entry_types": entry_types,
        "setup_lifecycle_note": S["note"], "setup_walk_tf": S["walk_tf"], "setup_walk_note": S["walk_note"],
        "scores_note": "Asset Behaviour Score (Phase 5) and Current Setup Score (Phase 4) are separate and not "
                       "computed here; confluence_score is one technical input, not a probability.",
    }
    # replay (research) skips this hash: it is pure overhead there and changes no other field
    res["result_hash"] = canonical_hash({k: v for k, v in res.items()}) if hash_result else None
    return res, P
