"""Offline SYNTHETIC demonstration (no MT5, no broker data, nothing redistributed).

Generates deterministic synthetic M5 candles, aggregates them to M15/M30/H1/D1, wraps them in a
snapshot-shaped object for a fictitious symbol "SYNTH" and runs the full Phase 1-4 pipeline
(zones, levels, structure, confluence, trade plans, charts). Seeds are scanned in a fixed order and the
first one that yields a plan with a stop loss and at least one structural target is used, so the output
is reproducible. Every artefact is labelled SYNTHETIC; it is not market data and not a live opportunity.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from .core.config import resolve_path

CANDLE_COLUMNS = ["time_raw", "time_utc", "tz_flag", "open", "high", "low", "close", "tick_volume", "spread", "is_closed"]
START = 1798416000  # synthetic raw clock origin (a Monday 00:00 on the raw axis)


def synthetic_m5(n=2600, seed=1, price=2000.0) -> pd.DataFrame:
    rng = np.random.RandomState(seed)
    t, p, rows, flip = START, price, [], 1
    def bar(o, h, l, c):
        nonlocal t, p
        rows.append((t, round(o, 2), round(h, 2), round(l, 2), round(c, 2), int(rng.randint(50, 500)), 12))
        t += 300
        p = round(c, 2)
    for _ in range(40):
        o = p; c = o + 0.2 * flip; flip *= -1; m = (o + c) / 2
        bar(o, m + 0.5, m - 0.5, c)
    for _ in range(n):
        r = rng.rand()
        o = p
        if r < 0.05:
            c = o + rng.choice([-1, 1]) * rng.uniform(2.0, 4.0)
            bar(o, max(o, c) + 0.1, min(o, c) - 0.1, c)
        elif r < 0.25:
            rg, bd = rng.uniform(0.3, 0.9), rng.uniform(0.02, 0.2) * flip
            flip *= -1
            c = o + bd; m = (o + c) / 2
            bar(o, m + rg / 2, m - rg / 2, c)
        else:
            c = o + rng.normal(0.02, 0.6)
            bar(o, max(o, c) + abs(rng.normal(0, 0.3)), min(o, c) - abs(rng.normal(0, 0.3)), c)
    return pd.DataFrame(rows, columns=["time_raw", "open", "high", "low", "close", "tick_volume", "spread"])


def aggregate(m5: pd.DataFrame, sec: int) -> pd.DataFrame:
    g = m5.copy()
    g["b"] = (g["time_raw"] // sec) * sec
    a = g.groupby("b").agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                           tick_volume=("tick_volume", "sum"), spread=("spread", "min"), last=("time_raw", "max")).reset_index()
    a["is_closed"] = (a["last"] + 300) >= (a["b"] + sec)
    return a.rename(columns={"b": "time_raw"}).drop(columns=["last"])


def synthetic_m1(m5: pd.DataFrame, seed: int = 0) -> pd.DataFrame:
    """Deterministic M1 candles consistent with the M5 candles (Phase 4.1, for the experimental M1 profile C).

    Each M5 candle is split into five M1 candles along a seeded path open -> ... -> close that visits the M5 high
    and low exactly once, so the M1 series aggregates back to the identical M5 OHLC. Synthetic, not market data."""
    rng = np.random.RandomState(10_000 + seed)
    rows = []
    for r in m5.itertuples(index=False):
        o, h, l, c = float(r.open), float(r.high), float(r.low), float(r.close)
        a, b = sorted(rng.choice([1, 2, 3, 4], 2, replace=False))
        lo_first = rng.rand() < (0.7 if c >= o else 0.3)
        pts = [o] + [float(rng.uniform(l, h)) for _ in range(4)] + [c]
        pts[a], pts[b] = (l, h) if lo_first else (h, l)
        vol = max(int(r.tick_volume) // 5, 1)
        for k in range(5):
            x, y = round(pts[k], 2), round(pts[k + 1], 2)
            rows.append((int(r.time_raw) + 60 * k, x, max(x, y), min(x, y), y, vol, int(r.spread)))
    return pd.DataFrame(rows, columns=["time_raw", "open", "high", "low", "close", "tick_volume", "spread"])


def synthetic_snapshot(seed: int, cut: int | None = None, m1: bool = False) -> dict:
    m5 = synthetic_m5(seed=seed)
    if cut:
        m5 = m5.iloc[:cut].reset_index(drop=True)
    m5["is_closed"] = True
    if m1:
        m1f = synthetic_m1(m5, seed)
        m1f["is_closed"] = True
    else:
        m1f = m5.iloc[0:0].assign(is_closed=pd.Series(dtype=bool))
    frames = {"M5": m5, "M1": m1f}
    for tf, sec in (("M15", 900), ("M30", 1800), ("H1", 3600), ("D1", 86400)):
        frames[tf] = aggregate(m5, sec)
    last = float(m5["close"].iloc[-1])
    T = int(m5["time_raw"].iloc[-1]) + 300
    candles = {tf: [[int(r.time_raw), None, "synthetic", float(r.open), float(r.high), float(r.low), float(r.close),
                     int(r.tick_volume), int(r.spread), bool(r.is_closed)] for r in f.itertuples(index=False)]
               for tf, f in frames.items()}
    spec = {"broker_symbol": "SYNTH", "digits": 2, "point": 0.01, "contract_size": 100.0, "tick_size": 0.01,
            "tick_value": 1.0, "tick_value_profit": 1.0, "tick_value_loss": 1.0, "volume_min": 0.01, "volume_step": 0.01,
            "volume_max": 100.0, "trade_mode": "FULL", "calc_mode": "CFD_LEVERAGE", "currency_profit": "USD",
            "currency_margin": "USD", "stops_level_points": 0}
    quote = {"bid": last, "ask": round(last + 0.12, 2), "spread_price": 0.12, "spread_points": 12, "tick_time_raw": T,
             "quote_age_seconds": 1}
    margin = 0.01 * 100 * quote["ask"] / 500
    sym = {"canonical": "SYNTH", "asset_class": "synthetic", "broker_symbol": "SYNTH", "availability": "AVAILABLE",
           "unavailable_reasons": [], "prelim_eligibility_flags": [], "spec": spec, "quote": quote,
           "affordability_info": {"margin_buy": margin, "margin_sell": 0.01 * 100 * last / 500,
                                  "lot_normalisation": {"lots": 0.01, "status": "OK"}}}
    clock = {"status": "SYNTHETIC", "current_offset": {"status": "NOT_APPLICABLE"}, "dst_calendar": {"status": "NOT_APPLICABLE"},
             "historical_conversion": {"status": "NOT_APPLICABLE"}, "current_offset_hours": None}
    return {"run_id": f"SYNTHETIC-DEMO-seed{seed}" + (f"-cut{cut}" if cut else "") + ("-m1" if m1 else ""), "snapshot_hash": "synthetic", "clock": clock, "news_status": "UNAVAILABLE",
            "account": {"balance_read": False, "currency": "USD"}, "symbols": [sym], "candle_columns": CANDLE_COLUMNS,
            "candles": {"SYNTH": candles}}


PINNED = (2, 2468)  # Phase 4.1 re-pin (was (2, 2094) in v0.4.0, see CHANGELOG); deterministic search; reproducible


def run_demo(cfg: dict, out: str | None = None, seeds=range(1, 60)) -> Path:
    from .engines import plan_runner

    out_dir = Path(out) if out else resolve_path("runs/demo")
    chosen = None
    pinned = synthetic_snapshot(*PINNED)
    if any(p["lifecycle_state"] == "ENTRY_READY" for p in plan_runner.run(pinned, cfg)["symbols"][0].get("plans", [])):
        chosen = (PINNED[0], pinned)
    for seed in ([] if chosen else seeds):
        snap = synthetic_snapshot(seed)
        res = plan_runner.run(snap, cfg)
        plans = res["symbols"][0].get("plans", [])
        if any(p.get("targets") and p["lifecycle_state"] == "ENTRY_READY" for p in plans):
            chosen = (seed, snap)
            break
        if chosen is None and any(p.get("targets") for p in plans):
            chosen = (seed, snap)
    if chosen is None:
        raise RuntimeError("no synthetic seed produced a plan with structural targets")
    seed, snap = chosen
    out_dir.mkdir(parents=True, exist_ok=True)
    res = plan_runner.run(snap, cfg, out_dir=out_dir, charts=True)
    for f in (out_dir / "charts4").glob("*"):
        f.rename(f.with_name("SYNTHETIC_" + f.name))
    from .report.plan_report import render_text
    (out_dir / "SYNTHETIC_plans.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    (out_dir / "SYNTHETIC_plans.txt").write_text("SYNTHETIC DATA - NOT MARKET DATA\n" + render_text(res), encoding="utf-8")
    return out_dir
