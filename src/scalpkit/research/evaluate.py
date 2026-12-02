"""From replay steps to trades and metrics: signals, simulated fills, splits, benchmark, bootstrap, attribution.

All randomness is seeded. Holdout metrics are withheld unless the run explicitly unlocks the holdout; the first
unlock is recorded in the shared holdout registry (research/integrity.py: keyed by data fingerprint and holdout
period, independent of output directories and configuration names), and a later unlock with a different frozen
configuration on overlapping data is refused, so the holdout cannot be used for tuning (it can be looked at once
per frozen configuration). The registry is a governance safeguard, not a tamper-proof boundary.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

from ..core.hashing import canonical_hash
from . import config as rconfig
from . import integrity
from .fills import Bars, simulate
from .replay import session_of

GROUPS = ("symbol", "zone_tf", "session", "regime", "profile", "entry_type", "split")


# ----------------------------------------------------------------------------- inputs
def bars_for(snap: dict, e: dict, tf: str = "M5") -> Bars | None:
    rows = snap["candles"][e["broker_symbol"]].get(tf) or []
    if not rows:
        return None
    point = (e.get("spec") or {}).get("point") or 0.0
    ref = (e.get("quote") or {}).get("spread_price") or 0.0
    sp = [(r[8] * point) if (len(r) > 8 and r[8] and point) else ref for r in rows]
    return Bars([int(r[0]) for r in rows], [float(r[3]) for r in rows], [float(r[4]) for r in rows],
                [float(r[5]) for r in rows], [float(r[6]) for r in rows], sp, 60 if tf == "M1" else 300)


def split_bounds(steps: list[dict], fr) -> list[tuple[str, int, int]]:
    ts = sorted({s["T"] for s in steps})
    if not ts:
        return []
    n = len(ts)
    a = int(round(n * fr[0]))
    b = int(round(n * (fr[0] + fr[1])))
    names = ("train", "validation", "holdout")
    cuts = [(0, a), (a, b), (b, n)]
    return [(nm, ts[i], ts[j - 1]) for nm, (i, j) in zip(names, cuts) if j > i]


def split_of(T: int, bounds) -> str:
    for nm, a, b in bounds:
        if a <= T <= b:
            return nm
    return "holdout" if bounds and T > bounds[-1][2] else "train"


def signals(rep: dict) -> list[dict]:
    """First ENTRY_READY occurrence per setup = one signal (single entry). Account-aware runs additionally
    require trade_eligibility ELIGIBLE."""
    rc = rep["config"]
    aware = rc.get("mode") == "ACCOUNT_AWARE"
    seen, out = set(), []
    bounds = split_bounds(rep["steps"], rc["splits"])
    off = rep["snapshot_meta"].get("offset_hours")
    for s in rep["steps"]:
        for p in s["plans"]:
            if p["lifecycle_state"] != "ENTRY_READY" or p["order"] not in ("MARKET", "LIMIT"):
                continue
            if aware and p.get("trade_eligibility") != "ELIGIBLE":
                continue
            if p.get("superseded_by") or p.get("duplicate_of"):
                continue          # single-entry rule: one executable trade per underlying opportunity (M-2)
            key = (s["symbol"], p["setup_id"])
            if key in seen:
                continue
            seen.add(key)
            out.append({"symbol": s["symbol"], "T": s["T"], "setup_id": p["setup_id"], "entry_type": p["entry_type"],
                        "side": 1 if p["side"] == "DEMAND" else -1, "order": p["order"], "entry": p["entry"],
                        "sl": p["sl"], "tps": p["tps"], "expiry_time_raw": p["expiry_time_raw"], "lots": p["lots"],
                        "zone_tf": p.get("zone_tf"), "regime": s.get("regime"), "session": session_of(s["T"], off),
                        "profile": rc.get("profile"), "split": split_of(s["T"], bounds), "score": p.get("score")})
    return out


def simulate_all(rep: dict, sigs: list[dict], cost: dict, fill_override: dict | None = None) -> list[dict]:
    """Simulate signals in time order with at most max_concurrent_positions open at once (single entry)."""
    rc, snap = rep["config"], rep["snapshot"]
    fill = {**rc["fill"], **(fill_override or {})}
    by_sym = {e["canonical"]: e for e in snap["symbols"]}
    bars = {k: bars_for(snap, by_sym[k]) for k in {s["symbol"] for s in sigs}}
    m1 = {k: bars_for(snap, by_sym[k], "M1") for k in bars} if fill.get("ambiguity") == "M1" else {}
    busy_until: list[int] = []
    trades = []
    for sg in sorted(sigs, key=lambda x: (x["T"], x["symbol"], x["setup_id"])):
        busy_until = [t for t in busy_until if t > sg["T"]]
        rec = {**sg, "cost_scenario": cost["name"]}
        if len(busy_until) >= int(fill.get("max_concurrent_positions", 1)):
            trades.append({**rec, "status": "SKIPPED_POSITION_LIMIT"})
            continue
        ti = int(fill.get("target_index", 0))
        if not sg["tps"] or sg["sl"] is None or sg["entry"] is None:
            trades.append({**rec, "status": "NO_TARGET"})
            continue
        tp = sg["tps"][min(ti, len(sg["tps"]) - 1)]
        e = by_sym[sg["symbol"]]
        spec = e.get("spec") or {}
        cpp = (float(spec.get("tick_value_loss") or spec.get("tick_value") or 1.0) / float(spec.get("tick_size") or 0.01)
               * float(sg["lots"] or 0.01))
        r = simulate({**sg, "tp": tp}, bars[sg["symbol"]], cost, fill, rc["slippage_spread_fraction"],
                     m1.get(sg["symbol"]), cpp)
        trades.append({**rec, **r})
        if r["status"] == "FILLED":
            busy_until.append(r["exit_time_raw"])
        elif r["status"] == "OPEN_AT_END":
            busy_until.append(2 ** 62)
    return trades


# ----------------------------------------------------------------------------- metrics
def metrics(trades: list[dict]) -> dict:
    sig = len(trades)
    f = [t for t in trades if t.get("status") == "FILLED"]
    rs = [t["r"] for t in f if t.get("r") is not None]
    wins = [x for x in rs if x > 0]
    losses = [x for x in rs if x <= 0]
    gp, gl = sum(wins), -sum(losses)
    eq, peak, dd = 0.0, 0.0, 0.0
    for x in rs:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return {"signals": sig, "filled": len(f), "fill_rate": round(len(f) / sig, 4) if sig else None,
            "cancelled": sum(t.get("status") == "CANCELLED" for t in trades),
            "skipped_position_limit": sum(t.get("status") == "SKIPPED_POSITION_LIMIT" for t in trades),
            "wins": len(wins), "losses": len(losses), "win_rate": round(len(wins) / len(rs), 4) if rs else None,
            "expectancy_r": round(sum(rs) / len(rs), 4) if rs else None, "total_r": round(sum(rs), 4),
            "profit_factor": (round(gp / gl, 4) if gl > 0 else (None if not gp else "inf")),
            "max_drawdown_r": round(dd, 4),
            "net_money": round(sum(t["pnl_money"] for t in f), 2),
            "avg_hold_minutes": round(sum(t["hold_minutes"] for t in f) / len(f), 1) if f else None,
            "exit_reasons": {k: sum(t.get("exit_reason") == k for t in f) for k in ("TP", "SL", "TIME")},
            "ambiguous_bars": sum(bool(t.get("ambiguous_bar")) for t in f),
            "sample_warning": "n < 30: not statistically meaningful" if len(rs) < 30 else None}


def grouped(trades: list[dict], keys=GROUPS) -> dict:
    out = {}
    for k in keys:
        vals = sorted({str(t.get(k)) for t in trades})
        out[k] = {v: metrics([t for t in trades if str(t.get(k)) == v]) for v in vals}
    return out


def block_bootstrap(rs: list[float], reps: int, seed: int, block: int | None = None) -> dict:
    """Moving-block bootstrap of the R series (keeps short-range dependence). Seeded."""
    n = len(rs)
    if n < 5:
        return {"n": n, "note": "too few trades for a bootstrap"}
    b = block or max(1, round(n ** (1 / 3)))
    rng = random.Random(seed)
    ex, pf = [], []
    for _ in range(reps):
        s = []
        while len(s) < n:
            i = rng.randrange(0, n - b + 1)
            s.extend(rs[i:i + b])
        s = s[:n]
        ex.append(sum(s) / n)
        gl = -sum(x for x in s if x <= 0)
        pf.append(sum(x for x in s if x > 0) / gl if gl > 0 else float("inf"))
    ex.sort()
    pf.sort()
    q = lambda a, p: a[min(len(a) - 1, max(0, int(p * len(a))))]
    return {"n": n, "block": b, "reps": reps, "seed": seed,
            "expectancy_r_ci90": [round(q(ex, 0.05), 4), round(q(ex, 0.95), 4)],
            "profit_factor_ci90": [round(q(pf, 0.05), 4), round(q(pf, 0.95), 4)],
            "p_expectancy_le_0": round(sum(x <= 0 for x in ex) / reps, 4)}


def random_benchmark(rep: dict, trades: list[dict], cost: dict, reps: int, seed: int) -> dict:
    """Seeded random-entry benchmark: for every filled trade, `reps` market entries at random evaluation times
    of the same split and symbol, random direction, the same stop and target distances, the same costs and
    the same intrabar policy. Answers: does the selection beat random timing with the same geometry?"""
    rng = random.Random(seed)
    steps_by = {}
    bounds = split_bounds(rep["steps"], rep["config"]["splits"])
    for s in rep["steps"]:
        steps_by.setdefault((s["symbol"], split_of(s["T"], bounds)), []).append(s["T"])
    fills = [t for t in trades if t.get("status") == "FILLED"]
    fake = []
    for t in fills:
        pool = steps_by.get((t["symbol"], t["split"])) or []
        if not pool:
            continue
        risk = abs(t["entry"] - t["sl"])
        reward = abs(t["tps"][min(int(rep["config"]["fill"].get("target_index", 0)), len(t["tps"]) - 1)] - t["entry"])
        for _ in range(reps):
            T = rng.choice(pool)
            d = rng.choice((1, -1))
            fake.append({"symbol": t["symbol"], "T": T, "side": d, "order": "MARKET", "risk": risk, "reward": reward,
                         "lots": t["lots"], "split": t["split"], "setup_id": f"RND{len(fake)}"})
    snap = rep["snapshot"]
    by_sym = {e["canonical"]: e for e in snap["symbols"]}
    bars = {k: bars_for(snap, by_sym[k]) for k in {f["symbol"] for f in fake}}
    res = []
    for f in fake:
        B = bars[f["symbol"]]
        i = B.index_after(f["T"])
        if i >= len(B.t):
            continue
        sp = B.sp[i]
        px = B.o[i] + (sp if f["side"] == 1 else 0.0)
        sg = {**f, "entry": px, "sl": px - f["side"] * f["risk"], "tp": px + f["side"] * f["reward"],
              "expiry_time_raw": None}
        spec = by_sym[f["symbol"]].get("spec") or {}
        cpp = float(spec.get("tick_value_loss") or 1.0) / float(spec.get("tick_size") or 0.01) * float(f["lots"] or 0.01)
        res.append(simulate(sg, B, cost, rep["config"]["fill"], rep["config"]["slippage_spread_fraction"], None, cpp))
    m = metrics(res)
    real = metrics(trades)
    rs = [r["r"] for r in res if r.get("status") == "FILLED" and r.get("r") is not None]
    pct = None
    if rs and real["expectancy_r"] is not None:
        pct = round(sum(x < real["expectancy_r"] for x in rs) / len(rs), 4)
    return {"seed": seed, "reps_per_trade": reps, "random": m,
            "real_expectancy_percentile_vs_random_trades": pct,
            "note": "percentile of the real expectancy among single random-trade outcomes (indicative only)"}


def attribution(rep: dict) -> dict:
    """Rejection attribution over all replay evaluations: class counts, every failed binding check (overlaps),
    sole blockers (candidates failing exactly one binding check) and not-evaluated checks."""
    cls, failed, sole, ne, adv = {}, {}, {}, {}, {}
    n = 0
    for s in rep["steps"]:
        for p in s["plans"]:
            n += 1
            cls[p["opportunity_class"]] = cls.get(p["opportunity_class"], 0) + 1
            for f in p["failed"]:
                failed[f] = failed.get(f, 0) + 1
            for f in p["advisory"]:
                adv[f] = adv.get(f, 0) + 1
            for f in p["not_evaluated"]:
                ne[f] = ne.get(f, 0) + 1
            if len(p["failed"]) == 1:
                sole[p["failed"][0]] = sole.get(p["failed"][0], 0) + 1
    srt = lambda d: dict(sorted(d.items(), key=lambda kv: (-kv[1], kv[0])))
    return {"candidate_evaluations": n, "by_class": srt(cls), "failed_binding_checks": srt(failed),
            "sole_blocker": srt(sole), "advisory_failures": srt(adv), "not_evaluated": srt(ne)}


# ----------------------------------------------------------------------------- holdout registry (H-2)
def _holdout_allowed(rc: dict, out_dir: Path | None = None, dataset: dict | None = None,
                     bounds: list | None = None) -> tuple[bool, str]:
    """Holdout metrics are released only with unlock_holdout AND the shared registry's consent
    (research/integrity.py). The output directory plays no part in the decision; when given, a receipt of the
    decision is written there for the record."""
    if not rc.get("unlock_holdout"):
        return False, "holdout locked (set unlock_holdout only once the configuration is frozen)"
    if dataset is None:              # no replay data at hand: identify the data by its declared source
        h = canonical_hash({k: rc.get(k) for k in ("provider", "source", "symbols")})
        dataset = {"content_hash": h, "symbols": {"*": {"hash": h, "timeframes": {}}}}
        bounds = [("holdout", 0, 2 ** 62)]
    ok, why, rec = integrity.holdout_unlock(rc, dataset, bounds or [])
    if out_dir is not None:
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "holdout_decision.json").write_text(
            json.dumps({"allowed": ok, "reason": why, "frozen_config_hash": integrity.frozen_config_hash(rc),
                        "note": "receipt only; the authoritative record is the shared holdout registry"}, indent=1),
            encoding="utf-8")
    return ok, why


def report(rep: dict, out_dir: str | Path | None = None) -> dict:
    rc = rep["config"]
    out_dir = Path(out_dir) if out_dir else None
    sigs = signals(rep)
    allowed, why = _holdout_allowed(rc, out_dir, rep.get("dataset"), split_bounds(rep["steps"], rc["splits"]))
    out = {"config_hash": rconfig.config_hash(rc), "evaluation_hash": rep["evaluation_hash"],
           "frozen_config_hash": integrity.frozen_config_hash(rc),
           "checkpoint_fingerprint": (rep.get("fingerprint") or {}).get("hash"),
           "dataset_content_hash": (rep.get("dataset") or {}).get("content_hash"),
           "holdout_registry": str(integrity.registry_path()),
           "snapshot": rep["snapshot_meta"], "profile": rc.get("profile"), "entry_types": rc.get("entry_types"),
           "steps": len(rep["steps"]), "signals": len(sigs), "splits": split_bounds(rep["steps"], rc["splits"]),
           "holdout": why, "attribution": attribution(rep), "scenarios": {},
           "disclaimer": ("Simulated, offline research. Synthetic data is not market data: results on it test the "
                          "machinery only and are not evidence of profitability. Scores are not probabilities.")}
    for cost in rc["cost_scenarios"]:
        tr = simulate_all(rep, sigs, cost)
        vis = [t for t in tr if t["split"] != "holdout" or allowed]
        sc = {"overall_excluding_holdout": metrics([t for t in tr if t["split"] != "holdout"]),
              "by": grouped(vis),
              "bootstrap_train_validation": block_bootstrap(
                  [t["r"] for t in tr if t.get("status") == "FILLED" and t["split"] != "holdout" and t.get("r") is not None],
                  int(rc["bootstrap"]["reps"]), int(rc["bootstrap"]["seed"]), rc["bootstrap"].get("block")),
              "random_benchmark": random_benchmark(rep, [t for t in tr if t["split"] != "holdout"], cost,
                                                   int(rc["benchmark"]["random_reps"]), int(rc["benchmark"]["seed"])),
              "commission": "configured" if cost.get("commission_per_lot") is not None else "UNKNOWN: excluded from net"}
        if allowed:
            sc["holdout"] = metrics([t for t in tr if t["split"] == "holdout"])
        out["scenarios"][cost["name"]] = sc
        out.setdefault("trades", {})[cost["name"]] = vis
    base = rc["cost_scenarios"][0]
    out["ambiguity_sensitivity"] = {
        pol: metrics([t for t in simulate_all(rep, sigs, base, {"ambiguity": pol}) if t["split"] != "holdout"])
        for pol in ("CONSERVATIVE", "OPEN_DISTANCE", "M1", "OPTIMISTIC")}
    out["ambiguity_sensitivity"]["note"] = ("same signals, cost scenario '" + base["name"] + "'; OPTIMISTIC is an "
                                            "upper bound only; M1 falls back to CONSERVATIVE without M1 candles")
    return out
