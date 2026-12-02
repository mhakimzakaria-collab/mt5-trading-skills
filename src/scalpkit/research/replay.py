"""Chronological replay: evaluate the full pipeline at successive closed M5 candles, as of each time T.

At every step T only candles closed at or before T are used (analysis.align); the quote is rebuilt from the
last closed M5 candle (bid = close, ask = close + spread). Each step records every candidate's diagnostics and
every ENTRY_READY plan becomes a signal (first occurrence per setup: single entry). Steps are independent, so
they can run in parallel processes and be checkpointed; results are sorted by (symbol, T) and are identical for
any worker count or resume point (tests/test_phase41_research.py).
"""

from __future__ import annotations

import copy
import json
import multiprocessing as mp
from pathlib import Path

from ..core import profiles
from ..core.config import load_config
from ..engines import analysis, plan_runner
from ..engines.snd_runner import snapshot_frame
from . import config as rconfig
from . import integrity

SESSIONS = (("ASIA", 0, 7), ("LONDON", 7, 12), ("NEW_YORK", 12, 17), ("LATE", 17, 24))


def session_of(T: int, offset_hours: float | None) -> str:
    h = ((T - int((offset_hours or 0) * 3600)) // 3600) % 24
    for name, a, b in SESSIONS:
        if a <= h < b:
            return name
    return "LATE"


def open_snapshot(rc: dict, cfg: dict) -> dict:
    from ..providers import make_provider

    prov = make_provider(rc["provider"], cfg, rc["source"])
    try:
        return prov.snapshot(rc.get("symbols"))
    finally:
        prov.close()


def engine_cfg(rc: dict, cfg: dict | None = None) -> dict:
    cfg = profiles.resolve(cfg or load_config(), rc.get("profile"), rc.get("entry_types"))
    for sec, over in (rc.get("engine_overrides") or {}).items():
        base = dict(cfg["engine"].get(sec) or {})
        base.update(over or {})
        cfg["engine"][sec] = base
    return plan_runner.apply_scenario(cfg, rc.get("risk_scenario", "default"))


def step_times(snap: dict, e: dict, rc: dict) -> list[int]:
    m5 = snap["candles"][e["broker_symbol"]].get("M5") or []
    closes = [int(r[0]) + 300 for r in m5 if r[9] in (True, None, 1)]
    closes = closes[int(rc["warmup_bars"]):]
    if rc.get("start_time_raw"):
        closes = [t for t in closes if t >= rc["start_time_raw"]]
    if rc.get("end_time_raw"):
        closes = [t for t in closes if t <= rc["end_time_raw"]]
    return closes[::max(1, int(rc["stride_bars"]))]


def _quote_at(e: dict, m5_rows_by_close: dict, T: int, point: float) -> dict:
    r = m5_rows_by_close[T]
    bid = float(r[6])
    sp_pts = r[8] if len(r) > 8 and r[8] else None
    sp = (sp_pts * point) if (sp_pts and point) else (e.get("quote") or {}).get("spread_price")
    q = {"bid": bid, "ask": round(bid + sp, 10) if sp else None, "spread_price": sp,
         "spread_points": sp_pts, "tick_time_raw": T, "quote_age_seconds": 0}
    return q


def _light(p: dict) -> dict:
    """Per-step record of one plan (diagnostics + what the fill simulator needs)."""
    ex = p.get("execution") or {}
    tgts = p.get("targets") or []
    return {"setup_id": p.get("setup_id") or f"{p['group_id']}|{p.get('entry_type')}", "entry_type": p.get("entry_type"),
            "side": p.get("side"), "lifecycle_state": p.get("lifecycle_state"), "setup_state": p.get("setup_state"),
            "opportunity_class": p.get("opportunity_class"), "primary_reason": p.get("primary_reason"),
            "failed": [f["filter"] for f in p.get("checks_failed", []) if f["binding"]],
            "advisory": [f["filter"] for f in p.get("checks_failed", []) if not f["binding"]],
            "not_evaluated": [f["filter"] for f in p.get("checks_not_evaluated", [])],
            "order": ex.get("order_type"), "entry": ex.get("entry_order_price"), "sl": ex.get("sl_order_price"),
            "tps": ex.get("tp_order_prices") or [], "tp_names": [t["name"] for t in tgts],
            "expiry_time_raw": p.get("expiry_time_raw"), "lots": (p.get("money") or {}).get("lots"),
            "zone_tf": ((p.get("zones") or {}).get("anchor_zone") or {}).get("timeframe"),
            "score": (p.get("score") or {}).get("total"), "trade_eligibility": p.get("trade_eligibility"),
            "superseded_by": p.get("single_entry_superseded_by"),
            "duplicate_of": (p.get("duplicate_of") or {}).get("setup_id")}


# ----------------------------------------------------------------------------- worker
_W: dict = {}


MIN_LOOKBACK = {"D1": 30, "H1": 100, "M30": 100, "M15": 100, "M5": 100, "M1": 100}


def lookback_bars(rc: dict, cfg: dict) -> dict | None:
    """Closed candles per timeframe visible at each replay step (M-3).

    "live" (default): the live provider's window, engine candles.bars (the last N CLOSED candles per timeframe,
    exactly what `masi market` fetches: N + 1 bars minus the forming one). "full": every candle closed at or
    before T (research mode; per-step cost grows with history). {"bars": {tf: n}} or {tf: n}: custom; a
    timeframe left out keeps the live count; each count must be at least MIN_LOOKBACK so indicators and zone /
    structure history are never silently starved."""
    lb = rc.get("lookback", "live")
    if lb in (None, "full"):
        return None
    live = {tf: int(n) for tf, n in (cfg["engine"].get("candles") or {}).get("bars", {}).items()}
    if lb == "live":
        return live
    if isinstance(lb, dict):
        custom = lb.get("bars", lb)
        out = {**live, **{tf: int(n) for tf, n in custom.items()}}
        low = {tf: n for tf, n in out.items() if n < MIN_LOOKBACK.get(tf, 100)}
        if low:
            raise ValueError(f"lookback too short for {low}: minimum {MIN_LOOKBACK} closed candles per timeframe "
                             "(indicator warm-up, zone and structure history)")
        return out
    raise ValueError(f"lookback must be 'live', 'full' or {{'bars': {{tf: n}}}}, not {lb!r}")


def _init(snap: dict, rc: dict):
    _W.clear()
    cfg = engine_cfg(rc)
    _W.update(snap=snap, rc=rc, cfg=cfg, frames={}, rows={}, closes={}, lookback=lookback_bars(rc, cfg))
    mode = rc.get("mode", "MARKET_INTELLIGENCE")
    _W["acct"] = plan_runner.account_context(snap, cfg, mode, False)


def _frames(e):
    b = e["broker_symbol"]
    if b not in _W["frames"]:                    # reuse: frames built once per symbol, sliced at T
        fr = {}
        for tf in analysis.ALL_TFS:
            f = snapshot_frame(_W["snap"], b, tf)
            if f is not None and not f.empty and "is_closed" in f:
                f = f[f["is_closed"].astype(bool)].reset_index(drop=True)
            fr[tf] = f
        _W["frames"][b] = fr
        _W["closes"][b] = {tf: (f["time_raw"].to_numpy(dtype="int64") + analysis.TF_SECONDS[tf])
                           for tf, f in fr.items() if f is not None and not f.empty}
        _W["rows"][b] = {int(r[0]) + 300: r for r in _W["snap"]["candles"][b].get("M5") or []}
    return _W["frames"][b], _W["rows"][b]


def window_at(frames: dict, closes: dict, T: int, bars: dict | None) -> tuple[dict, dict]:
    """Frames limited to candles closed at or before T and, with a lookback, to the last N of them per
    timeframe. Returns (frames, short) where short = {tf: available} for timeframes with fewer than N closed
    candles at T (disclosed: the replay then sees less history than the live provider would)."""
    if bars is None:
        return frames, {}
    out, short = {}, {}
    for tf, f in frames.items():
        if f is None or f.empty or tf not in closes:
            out[tf] = f
            continue
        k = int(closes[tf].searchsorted(T, side="right"))
        n = int(bars.get(tf, k))
        out[tf] = f.iloc[max(0, k - n):k]
        if k < n:
            short[tf] = k
    return out, short


def evaluate(e: dict, T: int) -> dict:
    """One replay step for one symbol (worker-side)."""
    frames, rows = _frames(e)
    frames, short = window_at(frames, _W["closes"][e["broker_symbol"]], T, _W["lookback"])
    point = (e.get("spec") or {}).get("point") or 0.0
    e2 = copy.copy(e)
    e2["quote"] = _quote_at(e, rows, T, point)
    mode = _W["rc"].get("mode", "MARKET_INTELLIGENCE")
    res, _P, out = plan_runner.plan_symbol(e2, _W["snap"], _W["cfg"], mode, _W["acct"], None, frames=frames, T=T,
                                           hash_result=False)
    regime = ((res.get("mtf") or {}).get("regime_by_tf") or {}).get("M15") if isinstance(res, dict) else None
    return {"symbol": e["canonical"], "T": T, "status": out.get("status"), "regime": regime,
            "spread": e2["quote"]["spread_price"], **({"lookback_short": short} if short else {}),
            "plans": [_light(p) for p in out.get("plans", [])]}


def _task(args):
    idx, T = args
    return evaluate(_W["snap"]["symbols"][idx], T)


# ----------------------------------------------------------------------------- driver
def run(rc: dict, out_dir: str | Path | None = None, snap: dict | None = None, progress=None) -> dict:
    """Replay every symbol. Returns {"config", "evaluation_hash", "steps": [...], "snapshot_meta"}."""
    rc = rconfig.merged(rc)
    base_cfg = load_config()
    snap = snap if snap is not None else open_snapshot(rc, base_cfg)
    dataset = integrity.dataset_fingerprint(snap, rc.get("symbols"))
    fp = integrity.checkpoint_fingerprint(rc, engine_cfg(rc, copy.deepcopy(base_cfg)), dataset)
    ehash = fp["hash"]
    want = {s.upper() for s in rc["symbols"]} if rc.get("symbols") else None
    tasks = []
    for idx, e in enumerate(snap["symbols"]):
        if want and e["canonical"].upper() not in want:
            continue
        if not e.get("broker_symbol") or e["broker_symbol"] not in snap["candles"]:
            continue
        tasks += [(idx, T) for T in step_times(snap, e, rc)]
    done: dict = {}
    ck = None
    if out_dir is not None and rc.get("checkpoint", True):
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        ck = out_dir / "replay_steps.jsonl"
        if ck.exists():
            lines = ck.read_text(encoding="utf-8").splitlines()
            head = json.loads(lines[0]) if lines else {}
            diff = integrity.fingerprint_diff(head.get("fingerprint"), fp)
            if diff:
                raise ValueError(f"checkpoint {ck} is incompatible with this run (differs in: {', '.join(diff)}); "
                                 "results produced by different code, data or configuration are never reused: "
                                 "use a new output directory or delete the checkpoint")
            good = [lines[0]]
            for ln in lines[1:]:
                if ln.strip():
                    try:
                        r = json.loads(ln)
                    except json.JSONDecodeError:
                        break                       # a torn last line (interrupted write) is recomputed
                    done[(r["symbol"], r["T"])] = r
                    good.append(ln)
            if len(good) != len([x for x in lines if x.strip()]):
                ck.write_text("\n".join(good) + "\n", encoding="utf-8")
        else:
            ck.write_text(json.dumps({"evaluation_hash": ehash, "fingerprint": fp, "config": rc}) + "\n",
                          encoding="utf-8")
    name = {i: snap["symbols"][i]["canonical"] for i, _ in tasks}
    todo = [t for t in tasks if (name[t[0]], t[1]) not in done]
    fh = ck.open("a", encoding="utf-8") if ck else None
    try:
        workers = max(1, int(rc.get("workers") or 1))
        if workers == 1 or len(todo) < 2 * workers:
            _init(snap, rc)
            it = map(_task, todo)
            pool = None
        else:
            ctx = mp.get_context("spawn")
            pool = ctx.Pool(workers, initializer=_init, initargs=(snap, rc))
            it = pool.imap(_task, todo, chunksize=max(1, len(todo) // (workers * 8)))
        for k, r in enumerate(it):
            done[(r["symbol"], r["T"])] = r
            if fh:
                fh.write(json.dumps(r) + "\n")
            if progress and k % 50 == 0:
                progress(k, len(todo))
        if pool:
            pool.close()
            pool.join()
    finally:
        if fh:
            fh.close()
    wanted = {(name[i], T) for i, T in tasks}
    steps = [done[k] for k in sorted(wanted)]
    meta = {"run_id": snap.get("run_id"), "symbols": sorted({s["symbol"] for s in steps}),
            "offset_hours": (snap.get("clock") or {}).get("current_offset_hours")}
    lb = lookback_bars(rc, engine_cfg(rc, copy.deepcopy(base_cfg)))
    short_tf: dict = {}
    for s in steps:
        for tf in s.get("lookback_short") or {}:
            short_tf[tf] = short_tf.get(tf, 0) + 1
    meta["lookback"] = {"mode": rc.get("lookback", "live") if not isinstance(rc.get("lookback"), dict) else "custom",
                        "bars": lb, "steps": len(steps),
                        "steps_with_insufficient_history": sum(1 for s in steps if s.get("lookback_short")),
                        "insufficient_by_timeframe": short_tf,
                        "note": ("live-equivalent rolling windows (the last N closed candles per timeframe, as the live "
                                 "provider fetches)" if rc.get("lookback", "live") == "live" else
                                 "full history up to T (research mode)" if lb is None else "custom lookback")
                                + ("; some steps had less history than the window (see insufficient_by_timeframe): "
                                   "those steps see less context than live would" if short_tf else "")}
    return {"config": rc, "evaluation_hash": ehash, "fingerprint": fp, "dataset": dataset, "steps": steps,
            "snapshot_meta": meta, "snapshot": snap}
