"""Single-factor ablation and profile / entry-type comparison on identical inputs.

Each variant changes exactly ONE factor relative to the base configuration (profile + entry types), replays
the same data and reports the change in candidates, signals, rejection attribution and simulated metrics.
Holdout data never enters these comparisons (they use train + validation only).
"""

from __future__ import annotations

import copy

from . import config as rconfig
from . import evaluate, replay

# name -> engine overrides (one factor each). Thresholds stay ATR-normalised.
FACTORS: dict[str, dict] = {
    "confirm_add_rejection": {"setup": {"confirmations": ["STRUCTURE", "REJECTION"]}},
    "confirm_add_sweep_reclaim": {"setup": {"confirmations": ["STRUCTURE", "SWEEP_RECLAIM"]}},
    "pullback_limit_unbounded": {"setup": {"pullback_limit_max_atr": None}},
    "require_reconfirmation": {"setup": {"require_reconfirmation": True}},
    "no_revoke_on_failed_break": {"setup": {"revoke_on_failed_break": False}},
    "confirmed_window_60m": {"setup": {"confirmed_valid_minutes": 60}},
    "confirmed_window_240m": {"setup": {"confirmed_valid_minutes": 240}},
    "rearm_0.3atr": {"setup": {"rearm_atr": 0.3}},
    "rearm_0.8atr": {"setup": {"rearm_atr": 0.8}},
    "target_first_meaningful": {"plan": {"target_policy": "FIRST_MEANINGFUL"}},
    "min_rr_net_1.2": {"plan": {"min_rr_net": 1.2}},
    "max_cost_share_0.25": {"plan": {"max_cost_share_of_sl": 0.25}},
    "max_cost_share_0.35": {"plan": {"max_cost_share_of_sl": 0.35}},
}


def _summary(rep: dict) -> dict:
    rc = rep["config"]
    sigs = evaluate.signals(rep)
    cost = rc["cost_scenarios"][0]
    tr = [t for t in evaluate.simulate_all(rep, sigs, cost) if t["split"] != "holdout"]
    att = evaluate.attribution(rep)
    return {"signals_excluding_holdout": sum(s["split"] != "holdout" for s in sigs),
            "metrics_" + cost["name"]: evaluate.metrics(tr), "by_class": att["by_class"],
            "sole_blocker": att["sole_blocker"]}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for sec, kv in over.items():
        out.setdefault(sec, {}).update(kv)
    return out


def ablate(rc: dict, factors: list[str] | None = None, snap: dict | None = None) -> dict:
    rc = rconfig.merged(rc)
    rc["checkpoint"] = False
    names = factors or list(FACTORS)
    bad = [n for n in names if n not in FACTORS]
    if bad:
        raise ValueError(f"unknown factor(s) {bad}; available: {', '.join(FACTORS)}")
    base = replay.run(rc, snap=snap)
    snap = base["snapshot"]
    out = {"base": {"profile": rc["profile"], "entry_types": rc["entry_types"], **_summary(base)}, "variants": {},
           "note": "single-factor changes relative to the base; train + validation only; synthetic data tests the "
                   "machinery, not the edge"}
    for n in names:
        v = {**rc, "engine_overrides": _merge(rc.get("engine_overrides") or {}, FACTORS[n])}
        out["variants"][n] = {"overrides": FACTORS[n], **_summary(replay.run(v, snap=snap))}
    return out


def compare(rc: dict, profiles_: list[str] | None = None, entry_types: list[str] | None = None,
            snap: dict | None = None) -> dict:
    """Profiles (each with its own entry types) and, separately, single entry types under the base profile."""
    rc = rconfig.merged(rc)
    rc["checkpoint"] = False
    out = {"profiles": {}, "entry_types": {}}
    for p in profiles_ or ["A1", "B", "C"]:
        rep = replay.run({**rc, "profile": p, "entry_types": None}, snap=snap)
        snap = rep["snapshot"]
        out["profiles"][p] = _summary(rep)
    for et in entry_types or ["SND_FRESH_FIRST_TOUCH", "SND_CONFIRMED_PULLBACK", "BREAKOUT_RETEST"]:
        rep = replay.run({**rc, "entry_types": [et]}, snap=snap)
        snap = rep["snapshot"]
        out["entry_types"][et] = _summary(rep)
    return out
