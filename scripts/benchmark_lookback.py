#!/usr/bin/env python3
"""Replay cost per step vs history length: live-window lookback (default) vs full history, and optionally the
previous full-history implementation from a git ref (offline, synthetic data, one process per measurement).

    python scripts/benchmark_lookback.py [--lengths 2000,4000,8000,16000] [--tail 12] [--stride 6]
                                         [--profile A1] [--previous-ref c663230]

For each history length L the last `tail` evaluation steps (every `stride` M5 candles) are timed, so every mode
evaluates the same analysis times. Peak RSS is the measuring process's maximum resident set size. Results are
measurements on THIS machine; 12-month figures derived from them are estimates, reported separately.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def one(mode: str, length: int, tail: int, stride: int, profile: str) -> dict:
    import resource

    import scalpkit.demo as demo
    from scalpkit.research import replay

    orig = demo.synthetic_m5                       # longer synthetic series than the default 2600 candles
    demo.synthetic_m5 = lambda n=None, seed=1, price=2000.0: orig(n=length, seed=seed, price=price)
    try:
        snap = demo.synthetic_snapshot(2)
    finally:
        demo.synthetic_m5 = orig
    bars = len(snap["candles"]["SYNTH"]["M5"])
    rc = {"source": f"2:{bars}", "warmup_bars": bars - tail * stride, "stride_bars": stride, "checkpoint": False,
          "profile": profile, "lookback": mode}
    t = time.perf_counter()
    rep = replay.run(rc, snap=snap)
    dt = time.perf_counter() - t
    n = len(rep["steps"])
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {"m5_bars": bars, "steps": n, "total_s": round(dt, 3), "ms_per_step": round(1000 * dt / max(n, 1), 1),
            "peak_rss_mb": round(rss / (1024 * 1024 if sys.platform == "darwin" else 1024), 1),
            "plans_hash": __import__("hashlib").sha256(json.dumps([s["plans"] for s in rep["steps"]],
                                                                  sort_keys=True).encode()).hexdigest()[:16]}


def measure(src: Path, mode: str, length: int, tail: int, stride: int, profile: str) -> dict:
    env = {**os.environ, "PYTHONPATH": str(src / "src")}
    cmd = [sys.executable, str(Path(__file__).resolve()), "--one", mode, "--length", str(length), "--tail", str(tail),
           "--stride", str(stride), "--profile", profile]
    out = subprocess.run(cmd, env=env, capture_output=True, text=True, check=True, cwd=tempfile.gettempdir())
    return json.loads(out.stdout.strip().splitlines()[-1])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lengths", default="2000,4000,8000,16000")
    ap.add_argument("--tail", type=int, default=12)
    ap.add_argument("--stride", type=int, default=6)
    ap.add_argument("--profile", default="A1")
    ap.add_argument("--previous-ref", default=None, help="git ref of the previous implementation (full history)")
    ap.add_argument("--one", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--length", type=int, default=None, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.one:
        print(json.dumps(one(a.one, a.length, a.tail, a.stride, a.profile)))
        return 0
    prev = None
    if a.previous_ref:
        prev = Path(tempfile.mkdtemp(prefix="masi-prev-"))
        subprocess.run(["git", "-C", str(ROOT), "worktree", "add", "--detach", str(prev), a.previous_ref],
                       check=True, capture_output=True)
    rows = []
    try:
        for L in [int(x) for x in a.lengths.split(",")]:
            r = {"history_m5_bars": L, "live": measure(ROOT, "live", L, a.tail, a.stride, a.profile),
                 "full": measure(ROOT, "full", L, a.tail, a.stride, a.profile)}
            if prev:
                r["previous_full"] = measure(prev, "full", L, a.tail, a.stride, a.profile)
            rows.append(r)
            print(json.dumps(r), file=sys.stderr)
    finally:
        if prev:
            subprocess.run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(prev)], capture_output=True)
    print(json.dumps({"machine": {"python": platform.python_version(), "platform": platform.platform(),
                                  "cpu_count": os.cpu_count()},
                      "workload": {"source": "synthetic seed 2", "profile": a.profile, "tail_steps": a.tail,
                                   "stride_bars": a.stride, "workers": 1},
                      "rows": rows}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
