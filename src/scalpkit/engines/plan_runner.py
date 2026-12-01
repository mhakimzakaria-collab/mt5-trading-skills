"""Phase 4 orchestration: analysis -> trade plans for every symbol, in MARKET_INTELLIGENCE or ACCOUNT_AWARE mode."""

from __future__ import annotations

import copy
import datetime as dt
import json
from pathlib import Path

from ..core.config import resolve_path
from ..core.hashing import canonical_hash
from ..decision import account as account_mod
from ..decision.plan import build_plan
from . import analysis
from .snd_runner import snapshot_frame

MODES = ("MARKET_INTELLIGENCE", "ACCOUNT_AWARE")


def _ts(raw):
    return None if raw is None else dt.datetime.fromtimestamp(int(raw), dt.timezone.utc).strftime("%Y-%m-%d %H:%M")


def apply_scenario(cfg: dict, scenario: str) -> dict:
    cfg = copy.deepcopy(cfg)
    r = cfg["risk"]
    if scenario in (None, "default"):
        r["active_risk_cap_pct"] = float(r["risk_cap_pct"])
        r["active_scenario"] = "default"
    else:
        if scenario not in (r.get("research_scenarios") or {}):
            raise ValueError(f"unknown risk scenario {scenario!r}; available: default, {', '.join(r.get('research_scenarios') or {})}")
        r["active_risk_cap_pct"] = float(r["research_scenarios"][scenario])
        r["active_scenario"] = f"{scenario} (RESEARCH SCENARIO)"
    return cfg


def account_context(snap: dict, cfg: dict, mode: str, persist: bool) -> dict:
    a = snap.get("account") or {}
    bal = a.get("balance") if a.get("balance_read") else None
    eq = a.get("equity") if a.get("balance_read") else None
    st = resolve_path("state/account.json") if persist else None
    cf = resolve_path("state/cashflows.yaml")
    ctx = account_mod.evaluate(bal if mode == "ACCOUNT_AWARE" else None, eq if mode == "ACCOUNT_AWARE" else None,
                               cfg["risk"], st, cf, persist=persist and mode == "ACCOUNT_AWARE")
    ctx["free_margin"] = a.get("margin_free") if (mode == "ACCOUNT_AWARE" and a.get("balance_read") and a.get("margin_free") is not None) \
        else ctx["realized_balance"]
    ctx["currency"] = a.get("currency") or cfg["risk"].get("account_currency")
    return ctx


def single_entry(plans: list[dict]) -> None:
    """At most one ENTRY_READY plan per symbol (single-entry rule): keep the highest Current Setup Score."""
    ready = [p for p in plans if p.get("lifecycle_state") == "ENTRY_READY"]
    if len(ready) <= 1:
        return
    ready.sort(key=lambda p: (-p["score"]["total"], p["group_id"]))
    for p in ready[1:]:
        p["lifecycle_path"].append({"state": "REJECTED", "time_raw": p["lifecycle_path"][-1]["time_raw"],
                                    "reason": f"single-entry rule: superseded by {ready[0]['group_id']}", "evidence": {}})
        p["lifecycle_state"], p["direction"] = "REJECTED", "NO TRADE"
        p.setdefault("account_rejections" if p["mode"] == "ACCOUNT_AWARE" else "account_limitations", []).append("SINGLE_ENTRY_SUPERSEDED")
        if p["mode"] == "ACCOUNT_AWARE":
            p["trade_eligibility"] = "REJECTED"


def plan_symbol(e: dict, snap: dict, cfg: dict, mode: str, acct: dict, calc=None) -> tuple[dict, dict, dict]:
    frames = {tf: snapshot_frame(snap, e["broker_symbol"], tf) for tf in analysis.ALL_TFS}
    res, P = analysis.run_symbol(e["canonical"], frames, cfg, quote=e.get("quote"), point=(e.get("spec") or {}).get("point"))
    if res.get("status") != "OK":
        return res, P, {"canonical": e["canonical"], "status": res.get("status"), "plans": []}
    plans = []
    for s in res["setups"]:
        p = build_plan(s, res, P, e, cfg, mode, acct, calc)
        if p:
            plans.append(p)
    single_entry(plans)
    order = {"ENTRY_READY": 0, "RISK_VALIDATED": 1, "CONFIRMED": 2, "TAPPED": 3, "POTENTIAL": 4,
             "REJECTED": 5, "CONFIRMED_PRICE_DEPARTED": 6, "EXPIRED": 7, "INVALIDATED": 8}
    plans.sort(key=lambda p: (order.get(p.get("lifecycle_state"), 9), -(p.get("score") or {}).get("total", 0)))
    q = e.get("quote") or {}
    dg = (e.get("spec") or {}).get("digits")
    rnd = (lambda v: round(v, dg) if (v is not None and dg is not None) else v)
    out = {
        "canonical": e["canonical"], "broker_symbol": e["broker_symbol"], "status": "OK", "mode": mode,
        "analysis_time_raw": res["analysis_time_raw"], "bid": rnd(q.get("bid")), "ask": rnd(q.get("ask")),
        "spread_points": q.get("spread_points"), "quote_age_seconds": q.get("quote_age_seconds"),
        "mtf": res["mtf"], "spread": {k: (res.get("spread") or {}).get(k) for k in ("status", "basis", "live_vs_group_median")},
        "news_status": snap.get("news_status", "UNAVAILABLE"),
        "data_quality": {"availability": e["availability"], "unavailable_reasons": e["unavailable_reasons"],
                         "prelim_eligibility_flags": e.get("prelim_eligibility_flags", []), "timeframes": res["data_quality"]},
        "plans": plans,
        "decision": next((p["direction"] for p in plans if p["lifecycle_state"] == "ENTRY_READY"),
                         "WAIT" if any(p["direction"] == "WAIT" for p in plans) else "NO TRADE"),
    }
    out["result_hash"] = canonical_hash(out)
    return res, P, out


def run(snap: dict, cfg: dict, mode: str = "MARKET_INTELLIGENCE", scenario: str | None = None,
        only: list[str] | None = None, out_dir: Path | None = None, charts: bool = False, calc=None,
        persist_account: bool = False) -> dict:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    cfg = apply_scenario(cfg, scenario)
    acct = account_context(snap, cfg, mode, persist_account)
    want = {o.upper() for o in only} if only else None
    summary = {"run_id": snap["run_id"], "snapshot_hash": snap["snapshot_hash"], "mode": mode,
               "risk_scenario": cfg["risk"]["active_scenario"], "risk_cap_pct": cfg["risk"]["active_risk_cap_pct"],
               "account": {k: acct[k] for k in ("balance_source", "performance_balance", "hwm_performance_balance",
                                                "threshold_reached", "active_floor", "floor_rule", "halted", "equity_near_floor")}
               if mode == "ACCOUNT_AWARE" else {"balance_source": "CONFIG (reference only)", "reference_balance": acct["realized_balance"]},
               "clock": {k: snap["clock"].get(k) for k in ("current_offset", "dst_calendar", "historical_conversion")},
               "news_status": snap.get("news_status", "UNAVAILABLE"), "single_position_rule":
               f"max {cfg['risk'].get('max_open_positions', 1)} open position(s); declared open: {cfg['risk'].get('open_positions', 0)}",
               "symbols": []}
    for e in snap["symbols"]:
        if want and e["canonical"].upper() not in want:
            continue
        if not e["broker_symbol"] or e["broker_symbol"] not in snap["candles"]:
            summary["symbols"].append({"canonical": e["canonical"], "status": "NO_DATA", "plans": [], "decision": "NO TRADE"})
            continue
        res, P, out = plan_symbol(e, snap, cfg, mode, acct, calc)
        summary["symbols"].append(out)
        if out_dir is not None and out.get("status") == "OK":
            d = out_dir / "plans"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{e['canonical']}.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
            if charts:
                from ..report.plan_report import write_plan_charts
                write_plan_charts(out_dir / "charts4", e, res, P, out, snap)
    tech = [(s["canonical"], p) for s in summary["symbols"] for p in s.get("plans", []) if p.get("technical_status") == "VALID"]
    summary["totals"] = {
        "symbols": len(summary["symbols"]),
        "plans": sum(len(s.get("plans", [])) for s in summary["symbols"]),
        "technically_valid": len(tech),
        "entry_ready": sum(p.get("lifecycle_state") == "ENTRY_READY" for s in summary["symbols"] for p in s.get("plans", [])),
        "account_eligible": sum(p.get("trade_eligibility") == "ELIGIBLE" for s in summary["symbols"] for p in s.get("plans", [])),
        "by_state": {},
    }
    for s in summary["symbols"]:
        for p in s.get("plans", []):
            k = p.get("lifecycle_state")
            summary["totals"]["by_state"][k] = summary["totals"]["by_state"].get(k, 0) + 1
    return summary
