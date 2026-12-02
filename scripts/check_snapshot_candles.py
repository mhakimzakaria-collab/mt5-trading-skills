"""Read-only closed-candle validation for a saved MASI snapshot (live-validation evidence).

Usage:  python scripts/check_snapshot_candles.py <snapshot.json> [<dir-with-scalp_*.json>] [--out report.txt]
                                                 [--fetch-tolerance-seconds 120]
Exit code: 0 = PASS, 1 = FAIL (a validation blocker), 2 = usage / unreadable input.

What it verifies, per symbol and timeframe, against the snapshot's OBSERVATION TIME (the broker server time at
which the candles were read), not against timestamp arithmetic alone:
  * every candle flagged closed (is_closed = true) had closed by the observation time:
        open_time_raw + timeframe_seconds <= observation time (+ fetch tolerance, see below)  -> else FAIL;
  * at most one candle is flagged forming, and only the newest one -> else FAIL;
  * a forming candle whose close was already before the snapshot start is reported (conservative, not a
    look-ahead risk) as a WARNING;
  * with scalp_*.json outputs: each symbol's analysis_time_raw equals the close of the newest CLOSED M5 candle
    in the snapshot, is not later than the observation time, and every output carries the snapshot's hash
    -> else FAIL.

Observation time: the per-symbol quote read time (quote.read_server_now_raw, verified server clock) or the
snapshot's server_now_raw; without a verified clock, the newest tick time (weaker; reported). Candles are fetched
just after the quote is read, so a candle that closed between the quote read and the candle fetch is legitimately
closed; up to --fetch-tolerance-seconds this is reported as a NOTE, beyond it as a FAIL.

Privacy: prints canonical symbol names, timeframes, counts and server timestamps only. It never prints account,
balance, broker server / company or login data, and never imports MetaTrader5.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

TF_SECONDS = {"D1": 86400, "H1": 3600, "M30": 1800, "M15": 900, "M5": 300, "M1": 60}


def _obs(snap: dict, e: dict) -> tuple[int | None, str]:
    q = e.get("quote") or {}
    if q.get("read_server_now_raw"):
        return int(q["read_server_now_raw"]), "quote read time (verified server clock)"
    if snap.get("server_now_raw"):
        return int(snap["server_now_raw"]), "snapshot server time (verified server clock)"
    if q.get("tick_time_raw"):
        return int(q["tick_time_raw"]), "newest tick time (clock not verified: weaker basis)"
    return None, "unknown"


def check(snap: dict, scalps: dict | None = None, tol: int = 120) -> tuple[bool, list[str]]:
    cols = snap.get("candle_columns") or []
    it, ic = cols.index("time_raw"), cols.index("is_closed")
    fails, warns, notes, lines = [], [], [], []
    last_closed_m5: dict[str, int] = {}
    obs_by: dict[str, int] = {}
    start = snap.get("server_now_raw")
    for e in snap.get("symbols", []):
        sym, b = e["canonical"], e.get("broker_symbol")
        rows_by_tf = (snap.get("candles") or {}).get(b) if b else None
        if not rows_by_tf:
            lines.append(f"{sym}: no candles in the snapshot ({', '.join(e.get('unavailable_reasons') or []) or 'unavailable'})")
            continue
        obs, basis = _obs(snap, e)
        if obs is None:
            fails.append(f"{sym}: no observation time in the snapshot; closure cannot be verified")
            continue
        obs_by[sym] = obs
        if "not verified" in basis:
            warns.append(f"{sym}: broker clock not verified; closure judged against the newest tick time (weaker basis)")
        lines.append(f"{sym}: observation time {obs} ({basis})")
        for tf, rows in sorted(rows_by_tf.items()):
            if not rows:
                continue
            sec = TF_SECONDS.get(tf)
            closed = [r for r in rows if r[ic]]
            forming = [k for k, r in enumerate(rows) if not r[ic]]
            late = [int(r[it]) + sec - obs for r in closed if int(r[it]) + sec > obs]
            bad = [x for x in late if x > tol]
            if bad:
                fails.append(f"{sym} {tf}: {len(bad)} candle(s) flagged closed but closing up to {max(bad)} s AFTER the "
                             f"observation time (future / incomplete candle)")
            elif late:
                notes.append(f"{sym} {tf}: {len(late)} candle(s) closed {max(late)} s after the quote read, during the "
                             f"candle fetch (within the {tol} s tolerance)")
            if len(forming) > 1 or (forming and forming[-1] != len(rows) - 1):
                fails.append(f"{sym} {tf}: forming candle(s) not limited to the newest row (rows {forming[:5]})")
            if forming and start and int(rows[forming[-1]][it]) + sec <= int(start):
                warns.append(f"{sym} {tf}: newest candle flagged forming although it closed before the snapshot start "
                             f"(conservative: excluded from analysis)")
            if tf == "M5" and closed:
                last_closed_m5[sym] = int(closed[-1][it]) + sec
            lines.append(f"  {tf}: {len(rows)} rows, {len(closed)} closed, {len(forming)} forming, newest closed candle "
                         f"closes at {int(closed[-1][it]) + sec if closed else None}")
    for name, out in sorted((scalps or {}).items()):
        if out.get("snapshot_hash") != snap.get("snapshot_hash"):
            fails.append(f"{name}: snapshot_hash {str(out.get('snapshot_hash'))[:16]} does not match the snapshot")
        for s in out.get("symbols") or []:
            sym, at = s.get("canonical"), s.get("analysis_time_raw")
            if at is None:
                continue
            want = last_closed_m5.get(sym)
            if want is None or int(at) != want:
                fails.append(f"{name} {sym}: analysis time {at} is not the close of the newest closed M5 candle ({want})")
            elif sym in obs_by and int(at) > obs_by[sym]:
                fails.append(f"{name} {sym}: analysis time {at} is after the observation time {obs_by[sym]}")
        lines.append(f"{name}: analysis times checked for {len(out.get('symbols') or [])} symbol(s)")
    ok = not fails
    head = [f"CLOSED-CANDLE VALIDATION: {'PASS' if ok else 'FAIL'}",
            f"snapshot {str(snap.get('snapshot_hash'))[:16]}, {len(snap.get('symbols', []))} symbols, "
            f"fetch tolerance {tol} s", ""]
    body = ([f"FAIL: {x}" for x in fails] + [f"WARNING: {x}" for x in warns] + [f"NOTE: {x}" for x in notes]
            + ([""] if (fails or warns or notes) else []) + lines)
    return ok, head + body


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="read-only closed-candle validation of a saved MASI snapshot")
    ap.add_argument("snapshot")
    ap.add_argument("scalp_dir", nargs="?")
    ap.add_argument("--out")
    ap.add_argument("--fetch-tolerance-seconds", type=int, default=120)
    a = ap.parse_args(argv)
    try:
        snap = json.loads(Path(a.snapshot).read_text(encoding="utf-8-sig"))
        scalps = {}
        if a.scalp_dir:
            for f in sorted(Path(a.scalp_dir).glob("scalp_*_*.json")):
                scalps[f.stem] = json.loads(f.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        print(f"cannot read input: {exc}")
        return 2
    ok, lines = check(snap, scalps, a.fetch_tolerance_seconds)
    text = "\n".join(lines) + "\n"
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
