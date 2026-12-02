"""Opportunity diagnostics (Phase 4.1 P2): classification, rejection attribution and per-symbol explanations.

Every trade plan is classified into exactly one opportunity class (the stage it reached, then the most
fundamental blocking reason), but ALL overlapping reasons are kept: a candidate can be awaiting a pullback and,
at the same time, fail the cost check. Checks are reported as FAIL, PASS or NOT_EVALUATED (for example
commission unknown, or no executable quote), so "did not fail" is never confused with "was not checked".

Opportunity classes
  ENTRY_READY                            technically valid, executable, account checks pass (or advisory and pass)
  TECHNICALLY_VALID_ACCOUNT_INELIGIBLE   technically valid and executable; an account check fails (MI: advisory)
  TECHNICALLY_VALID_EXECUTION_INELIGIBLE technically valid; an execution check fails (cost, net RR, spread, quote)
  AWAITING_FIRST_TOUCH                   zone near, not touched since it became usable (POTENTIAL)
  AWAITING_CONFIRMATION                  touched (TAPPED), no confirmation yet
  AWAITING_PULLBACK                      confirmed; price not yet in an executable position (e.g. awaiting a reclaim)
  PRICE_DEPARTED                         confirmed; price departed beyond the pullback-limit distance
  EXPIRED / INVALIDATED / CONSUMED       terminal setup states
  INSUFFICIENT_DATA                      a data check fails (stale or unavailable data / quote) or no analysis
  NO_VALID_SETUP                         technical rejection (geometry, stop too wide, no target, gross RR), or no
                                         candidate at all on the symbol
Scores are rankings, not probabilities.
"""

from __future__ import annotations

CLASSES = ["ENTRY_READY", "TECHNICALLY_VALID_ACCOUNT_INELIGIBLE", "TECHNICALLY_VALID_EXECUTION_INELIGIBLE",
           "AWAITING_FIRST_TOUCH", "AWAITING_CONFIRMATION", "AWAITING_PULLBACK", "PRICE_DEPARTED", "EXPIRED",
           "INVALIDATED", "CONSUMED", "INSUFFICIENT_DATA", "NO_VALID_SETUP"]
# symbol-level ranking: how far the best candidate progressed towards an executable entry
PROGRESS = ["ENTRY_READY", "TECHNICALLY_VALID_ACCOUNT_INELIGIBLE", "TECHNICALLY_VALID_EXECUTION_INELIGIBLE",
            "AWAITING_PULLBACK", "PRICE_DEPARTED", "AWAITING_CONFIRMATION", "AWAITING_FIRST_TOUCH", "CONSUMED",
            "EXPIRED", "INVALIDATED", "NO_VALID_SETUP", "INSUFFICIENT_DATA"]
CATEGORY_PRIORITY = ["data", "technical", "execution", "account"]
_STATE_CLASS = {"POTENTIAL": "AWAITING_FIRST_TOUCH", "TAPPED": "AWAITING_CONFIRMATION", "CONFIRMED": "AWAITING_PULLBACK",
                "AWAITING_PULLBACK": "PRICE_DEPARTED", "ENTRY_CANDIDATE": "AWAITING_PULLBACK",
                "EXPIRED": "EXPIRED", "INVALIDATED": "INVALIDATED", "CONSUMED": "CONSUMED"}
_STAGE_REASON = {
    "AWAITING_FIRST_TOUCH": "zone not touched since it became usable",
    "AWAITING_CONFIRMATION": "touched; no qualifying confirmation yet",
    "AWAITING_PULLBACK": "confirmed; price not in an executable position (awaiting a reclaim / pullback)",
    "PRICE_DEPARTED": "confirmed; price departed beyond the pullback-limit distance (waiting for a return)",
    "EXPIRED": "setup window ended before entry",
    "INVALIDATED": "setup invalidated (structure / contradiction)",
    "CONSUMED": "entry already consumed (single entry: no re-entry on the same setup)",
}


def reasons(plan: dict) -> dict:
    """Failed / not-evaluated checks, ordered by category priority (data, technical, execution, account)."""
    checks = plan.get("checks") or []
    binding_acct = plan.get("account_binding", False)
    failed, not_eval = [], []
    for c in checks:
        rec = {"filter": c["filter"], "category": c["category"], "value": c.get("value"), "threshold": c.get("threshold"),
               "binding": c["category"] != "account" or binding_acct}
        if c["status"] == "FAIL":
            failed.append(rec)
        elif c["status"] == "NOT_EVALUATED":
            not_eval.append(rec)
    key = (lambda r: (CATEGORY_PRIORITY.index(r["category"]) if r["category"] in CATEGORY_PRIORITY else 9,
                      not r["binding"]))
    failed.sort(key=key)
    not_eval.sort(key=key)
    return {"failed": failed, "not_evaluated": not_eval,
            "passed": [c["filter"] for c in checks if c["status"] == "PASS"]}


def classify(plan: dict) -> str:
    st = plan.get("lifecycle_state")
    cats = {c["category"] for c in plan.get("checks") or [] if c["status"] == "FAIL"}
    if st == "ENTRY_READY":
        return "TECHNICALLY_VALID_ACCOUNT_INELIGIBLE" if plan.get("account_eligibility") == "INELIGIBLE" else "ENTRY_READY"
    if st in ("CONSUMED", "EXPIRED", "INVALIDATED"):
        return st
    if st == "REJECTED":
        setup_state = plan.get("setup_state")
        if setup_state in ("CONSUMED", "EXPIRED", "INVALIDATED"):
            return setup_state
        if "data" in cats:
            return "INSUFFICIENT_DATA"
        if "technical" in cats:
            return "NO_VALID_SETUP"
        if "execution" in cats:
            return "TECHNICALLY_VALID_EXECUTION_INELIGIBLE"
        if "account" in cats:
            return "TECHNICALLY_VALID_ACCOUNT_INELIGIBLE"
        return "NO_VALID_SETUP"
    return _STATE_CLASS.get(st, "NO_VALID_SETUP")


def annotate(plan: dict) -> dict:
    """Adds opportunity_class, primary_reason, all_reasons, failed/not-evaluated checks and a flat candidate record."""
    r = reasons(plan)
    cls = classify(plan)
    binding = [f for f in r["failed"] if f["binding"]]
    if cls == "ENTRY_READY":
        primary = None
    elif cls in _STAGE_REASON:
        primary = _STAGE_REASON[cls]
    elif binding:
        primary = binding[0]["filter"]
    elif r["failed"]:
        primary = r["failed"][0]["filter"]
    else:
        primary = cls
    all_r = ([] if cls in ("ENTRY_READY",) or cls not in _STAGE_REASON else [_STAGE_REASON[cls]]) + \
        [f["filter"] + ("" if f["binding"] else " (advisory)") for f in r["failed"]] + \
        [f"{w} (warning)" for w in plan.get("account_warnings") or []]
    plan["opportunity_class"] = cls
    plan["primary_reason"] = primary
    plan["all_reasons"] = all_r
    plan["checks_failed"] = r["failed"]
    plan["checks_not_evaluated"] = r["not_evaluated"]
    plan["candidate"] = candidate(plan)
    return plan


def candidate(plan: dict) -> dict:
    """Flat diagnostic record (one row per candidate) used by reports, replay and ablation."""
    s = plan.get("setup") or {}
    e = plan.get("entry") or {}
    sl = plan.get("stop_loss") or {}
    c = plan.get("costs") or {}
    tps = plan.get("targets") or []
    sc = plan.get("score") or {}
    path = plan.get("lifecycle_path") or []
    return {
        "direction": plan.get("direction_hypothesis"), "side": plan.get("side"), "entry_type": plan.get("entry_type"),
        "profile": plan.get("profile"), "setup_id": plan.get("setup_id"), "zone_id": s.get("zone_id"),
        "group_id": plan.get("group_id"), "setup_state": plan.get("setup_state"), "lifecycle_state": plan.get("lifecycle_state"),
        "opportunity_class": plan.get("opportunity_class"), "technical_status": plan.get("technical_status"),
        "execution_feasibility": plan.get("execution_feasibility"), "account_eligibility": plan.get("account_eligibility"),
        "current_setup_score": sc.get("total"),
        "zone_formation_time_raw": s.get("zone_formation_time_raw"), "zone_available_time_raw": s.get("zone_available_time_raw"),
        "first_touch_time_raw": s.get("first_touch_time_raw"), "confirmation_time_raw": e.get("confirmation_time_raw"),
        "confirmation_latency_seconds": s.get("confirmation_latency_seconds"),
        "confirmation_age_seconds": s.get("confirmation_age_seconds"),
        "distinct_touch_count": s.get("distinct_touch_count"),
        "entry_range": [e.get("range_low"), e.get("range_high")], "order_type": e.get("type"),
        "proposed_entry": e.get("price"), "stop_loss": sl.get("price"), "take_profits": [t.get("price") for t in tps],
        "spread": c.get("reference_spread"), "commission_status": c.get("commission_status"),
        "slippage_entry": c.get("slippage_entry_est"), "total_cost_price": c.get("total_cost_price_est"),
        "gross_rr": [t.get("rr_gross") for t in tps], "net_rr": [t.get("rr_net_est") for t in tps],
        "primary_reason": plan.get("primary_reason"), "all_reasons": plan.get("all_reasons"),
        "expiry_time_raw": plan.get("expiry_time_raw"),
        "invalidation": plan.get("invalidation"), "consumption": s.get("consumption"),
        "last_transition_time_raw": path[-1]["time_raw"] if path else None,
    }


def explain_symbol(sym: dict) -> dict:
    """Why a symbol is (not) tradeable right now: decision, class counts and the leading reason."""
    plans = sym.get("plans") or []
    status = sym.get("status", "OK")
    if status != "OK":
        return {"tradeable": False, "symbol_class": "INSUFFICIENT_DATA",
                "explanation": f"no analysis: {status}" + (f" ({sym.get('reason')})" if sym.get("reason") else "")}
    if not plans:
        return {"tradeable": False, "symbol_class": "NO_VALID_SETUP",
                "explanation": "no active, near or recently ended setup on this symbol"}
    counts: dict[str, int] = {}
    for p in plans:
        counts[p["opportunity_class"]] = counts.get(p["opportunity_class"], 0) + 1
    best = min(plans, key=lambda p: (PROGRESS.index(p["opportunity_class"]), -((p.get("score") or {}).get("total") or 0)))
    tradeable = best["opportunity_class"] == "ENTRY_READY"
    if tradeable:
        text = f"{best['direction']} {best.get('entry_type')} entry ready ({best.get('setup_id') or best['group_id']})"
    else:
        text = (f"best candidate {best.get('setup_id') or best['group_id']} is {best['opportunity_class']}: "
                f"{best['primary_reason']}")
        others = [r for r in best.get("all_reasons", []) if r.split(" (")[0] != best["primary_reason"]]
        if others:
            text += "; also " + ", ".join(others[:4])
    return {"tradeable": tradeable, "symbol_class": best["opportunity_class"], "class_counts": counts,
            "explanation": text}


def funnel(summary: dict) -> dict:
    """Run-level funnel: candidates per class, per primary reason and per failed check (overlaps counted)."""
    by_class = {k: 0 for k in CLASSES}
    by_primary: dict[str, int] = {}
    by_check: dict[str, int] = {}
    not_eval: dict[str, int] = {}
    symbols_by_class = {k: 0 for k in CLASSES}
    for s in summary.get("symbols", []):
        symbols_by_class[(s.get("diagnostics") or {}).get("symbol_class", "INSUFFICIENT_DATA")] += 1
        for p in s.get("plans", []):
            by_class[p["opportunity_class"]] += 1
            if p.get("primary_reason"):
                by_primary[p["primary_reason"]] = by_primary.get(p["primary_reason"], 0) + 1
            for f in p.get("checks_failed", []):
                by_check[f["filter"]] = by_check.get(f["filter"], 0) + 1
            for f in p.get("checks_not_evaluated", []):
                not_eval[f["filter"]] = not_eval.get(f["filter"], 0) + 1
    return {"candidates_by_class": by_class, "symbols_by_class": symbols_by_class,
            "primary_reasons": dict(sorted(by_primary.items(), key=lambda kv: -kv[1])),
            "failed_checks": dict(sorted(by_check.items(), key=lambda kv: -kv[1])),
            "not_evaluated_checks": dict(sorted(not_eval.items(), key=lambda kv: -kv[1])),
            "note": "a candidate fails several checks at once; failed_checks counts every overlap"}
