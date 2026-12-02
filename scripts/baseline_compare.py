#!/usr/bin/env python3
"""Compare the current tree against the frozen Profile A baseline (git tag v0.4.0-alpha).

Profile A is NOT a live code path in Phase 4.1: it is reproduced by checking the release tag out into a temporary
git worktree and running the *same* inputs through both versions in separate interpreters. Inputs are synthetic
snapshots (seed:cut pairs) or saved snapshot.json files, so this runs offline, without MetaTrader 5.

    python scripts/baseline_compare.py                         # default synthetic grid
    python scripts/baseline_compare.py --cases 2:2094 2:2468   # explicit synthetic cases
    python scripts/baseline_compare.py --snapshot path/to/snapshot.json
    python scripts/baseline_compare.py --json out.json

Output: per case and symbol, the plans of each version (setup state, direction, entry type, entry, stop, first
target, net RR) and a summary of differences. Synthetic data is not market data: no profitability is implied.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE_REF = "v0.4.0-alpha"

RUNNER = r'''
import json, sys
from scalpkit.core.config import load_config
from scalpkit.demo import synthetic_snapshot
from scalpkit.engines import plan_runner
cases = json.loads(sys.argv[1])
cfg = load_config()
out = {}
for c in cases:
    if c["kind"] == "synthetic":
        snap = synthetic_snapshot(c["seed"], c["cut"])
    else:
        snap = json.load(open(c["path"], encoding="utf-8"))
    r = plan_runner.run(snap, cfg)
    syms = {}
    for s in r["symbols"]:
        ps = []
        for p in s["plans"]:
            tg = (p.get("targets") or [{}])[0] if p.get("targets") else {}
            ps.append({"side": p.get("side"), "lifecycle_state": p.get("lifecycle_state"), "direction": p.get("direction"),
                       "entry_type": p.get("entry_type"), "order": (p.get("entry") or {}).get("type"),
                       "entry": (p.get("entry") or {}).get("price"), "stop": (p.get("stop_loss") or {}).get("price"),
                       "tp1": tg.get("price"), "net_rr": tg.get("rr_net_est"),
                       "rejections": sorted(set((p.get("technical_rejections") or []) + (p.get("execution_rejections") or [])
                                                + (p.get("data_rejections") or [])))})
        syms[s["canonical"]] = {"decision": s.get("decision"), "plans": ps}
    out[c["label"]] = syms
print(json.dumps(out))
'''


def _cases(args) -> list[dict]:
    cs = []
    for c in args.cases or []:
        seed, cut = (int(x) for x in c.split(":"))
        cs.append({"kind": "synthetic", "seed": seed, "cut": cut, "label": f"synthetic {seed}:{cut}"})
    for p in args.snapshot or []:
        cs.append({"kind": "snapshot", "path": str(Path(p).resolve()), "label": f"snapshot {Path(p).name}"})
    if not cs:
        for seed in (1, 2, 3, 4):
            for cut in (1800, 2094, 2300, 2468, 2600):
                cs.append({"kind": "synthetic", "seed": seed, "cut": cut, "label": f"synthetic {seed}:{cut}"})
    return cs


def _run(src: Path, cases: list[dict]) -> dict:
    env = {**os.environ, "PYTHONPATH": str(src)}
    env.pop("SCALPKIT_CONFIG_DIR", None)
    with tempfile.TemporaryDirectory() as cwd:          # no local config/ overrides: packaged defaults only
        r = subprocess.run([sys.executable, "-c", RUNNER, json.dumps(cases)], cwd=cwd, env=env,
                           capture_output=True, text=True, check=False)
    if r.returncode:
        raise SystemExit(f"run failed for {src}:\n{r.stderr[-4000:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cases", nargs="*", help="synthetic seed:cut pairs")
    ap.add_argument("--snapshot", nargs="*", help="saved snapshot.json files")
    ap.add_argument("--ref", default=BASELINE_REF, help="baseline git ref (default v0.4.0-alpha)")
    ap.add_argument("--json", help="write the full comparison here")
    args = ap.parse_args(argv)
    cases = _cases(args)
    with tempfile.TemporaryDirectory() as tmp:
        wt = Path(tmp) / "baseline"
        subprocess.run(["git", "-C", str(ROOT), "worktree", "add", "--detach", str(wt), args.ref], check=True,
                       capture_output=True)
        try:
            base = _run(wt / "src", cases)
        finally:
            subprocess.run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(wt)], check=False,
                           capture_output=True)
    cur = _run(ROOT / "src", cases)
    summary = {"cases": len(cases), "identical": 0, "different": 0, "baseline_entry_ready": 0, "current_entry_ready": 0}
    rows = []
    for label in base:
        for sym in sorted(set(base[label]) | set(cur[label])):
            a, b = base[label].get(sym, {}), cur[label].get(sym, {})
            ka = [(p["side"], p["lifecycle_state"], p["entry"], p["stop"], p["tp1"]) for p in a.get("plans", [])]
            kb = [(p["side"], p["lifecycle_state"], p["entry"], p["stop"], p["tp1"]) for p in b.get("plans", [])]
            same = ka == kb
            summary["identical" if same else "different"] += 1
            summary["baseline_entry_ready"] += sum(p["lifecycle_state"] == "ENTRY_READY" for p in a.get("plans", []))
            summary["current_entry_ready"] += sum(p["lifecycle_state"] == "ENTRY_READY" for p in b.get("plans", []))
            rows.append({"case": label, "symbol": sym, "identical": same, "baseline": a, "current": b})
            print(f"{label:22s} {sym:10s} {'SAME' if same else 'DIFF'}  A: {a.get('decision')} "
                  f"{[p['lifecycle_state'] for p in a.get('plans', [])]}  |  A1: {b.get('decision')} "
                  f"{[p['lifecycle_state'] for p in b.get('plans', [])]}")
    print(json.dumps(summary))
    if args.json:
        Path(args.json).write_text(json.dumps({"baseline_ref": args.ref, "summary": summary, "rows": rows}, indent=1),
                                   encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
