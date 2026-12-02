#!/usr/bin/env python3
"""Before / after benchmark of the replay optimisations (offline, synthetic data).

Runs with lookback "full" (every candle up to T), because the "before" path below is the full-history pipeline;
the live-window lookback is benchmarked by scripts/benchmark_lookback.py.

before : the plain pipeline per step: build a snapshot that ends at T, rebuild frames, full result hashes
after-1: research.replay with frames built once per symbol and sliced at T, analysis hash skipped (1 process)
after-N: the same with N worker processes
Every variant produces identical per-step records (asserted here and in tests/test_phase41_research.py).

    python scripts/benchmark_replay.py [--source 2:1200] [--stride 6] [--workers 4]
"""

from __future__ import annotations

import argparse
import json
import platform
import time

from scalpkit.core.config import load_config
from scalpkit.demo import synthetic_snapshot
from scalpkit.engines import plan_runner
from scalpkit.research import replay


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="2:1200")
    ap.add_argument("--stride", type=int, default=6)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--profile", default="A1")
    a = ap.parse_args()
    seed, cut = (int(x) for x in a.source.split(":"))
    rc = {"source": a.source, "stride_bars": a.stride, "checkpoint": False, "profile": a.profile, "lookback": "full"}
    t = time.perf_counter()
    r1 = replay.run({**rc, "workers": 1})
    after1 = time.perf_counter() - t
    t = time.perf_counter()
    rn = replay.run({**rc, "workers": a.workers})
    aftern = time.perf_counter() - t
    t0 = synthetic_snapshot(seed, 1)["candles"]["SYNTH"]["M5"][0][0]
    t = time.perf_counter()
    before_steps = []
    cfg = load_config()
    for s in r1["steps"]:
        snap = synthetic_snapshot(seed, (s["T"] - t0) // 300)
        res = plan_runner.run(snap, cfg, profile=a.profile)
        before_steps.append([replay._light(p) for p in res["symbols"][0]["plans"]])
    before = time.perf_counter() - t
    same = before_steps == [s["plans"] for s in r1["steps"]] and r1["steps"] == rn["steps"]
    n = len(r1["steps"])
    out = {"steps": n, "profile": a.profile, "source": a.source, "stride": a.stride, "workers": a.workers,
           "python": platform.python_version(), "cpu_count": __import__("os").cpu_count(),
           "before_s": round(before, 2), "after_serial_s": round(after1, 2), "after_parallel_s": round(aftern, 2),
           "before_ms_per_step": round(1000 * before / n, 1), "after_serial_ms_per_step": round(1000 * after1 / n, 1),
           "after_parallel_ms_per_step": round(1000 * aftern / n, 1),
           "speedup_serial": round(before / after1, 2), "speedup_parallel": round(before / aftern, 2),
           "identical_results": same}
    print(json.dumps(out, indent=1))
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(main())
