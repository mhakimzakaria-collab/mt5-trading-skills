"""Reproducible research configuration: one JSON-serialisable dict, hashed into every result."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from ..core.hashing import canonical_hash

DEFAULTS: dict = {
    "provider": "synthetic",          # synthetic | snapshot | csv
    "source": "2:2600",               # provider source (synthetic SEED:CUT[:m1], snapshot path, CSV directory)
    "symbols": None,                  # None = every symbol in the snapshot (the 14-instrument universe for CSV/MT5 data)
    "profile": "A1",
    "entry_types": None,              # None = the profile's entry types
    "mode": "MARKET_INTELLIGENCE",
    "risk_scenario": "default",
    "warmup_bars": 600,               # M5 candles before the first evaluation (indicator / structure history)
    "stride_bars": 3,                 # evaluate every N closed M5 candles (1 = every candle)
    "lookback": "live",               # live (default: the live provider's candle windows) | full | {"bars": {tf: n}}
    "start_time_raw": None,           # optional evaluation window (raw epoch), after warm-up
    "end_time_raw": None,
    "splits": [0.6, 0.2, 0.2],        # chronological train / validation / holdout by evaluation time
    "unlock_holdout": False,          # holdout metrics are withheld unless explicitly unlocked (see holdout lock)
    "fill": {
        "ambiguity": "CONSERVATIVE",  # CONSERVATIVE (SL first) | OPTIMISTIC (TP first) | OPEN_DISTANCE | M1
        "target_index": 0,            # exit at TP1 (0), TP2 (1) ...
        "max_hold_minutes": 240,      # time exit at the close after this long
        "max_pending_minutes": 120,   # a pending limit not filled by then (or by the setup expiry) is cancelled
        "max_concurrent_positions": 1,
    },
    "cost_scenarios": [
        {"name": "base", "spread_mult": 1.0, "slippage_mult": 1.0, "commission_per_lot": None},
        {"name": "stressed", "spread_mult": 1.5, "slippage_mult": 2.0, "commission_per_lot": 7.0},
    ],
    "slippage_spread_fraction": 0.5,  # per leg, as a fraction of the spread (matches the plan's default)
    "benchmark": {"random_reps": 20, "seed": 7},
    "bootstrap": {"reps": 1000, "seed": 11, "block": None},
    "workers": 1,                     # >1: evaluation steps run in parallel processes (results identical)
    "checkpoint": True,               # write per-step records to out_dir and resume from them
    "engine_overrides": {},           # {"setup": {...}, "plan": {...}} applied after the profile (ablation)
}


def merged(cfg: dict | None) -> dict:
    out = copy.deepcopy(DEFAULTS)
    for k, v in (cfg or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = {**out[k], **v}
        else:
            out[k] = v
    return out


def load(path: str | Path | None) -> dict:
    if path is None:
        return merged(None)
    return merged(json.loads(Path(path).read_text(encoding="utf-8")))


def evaluation_hash(cfg: dict) -> str:
    """Hash of everything that changes the per-step evaluation (not fills, benchmark or bootstrap settings)."""
    keys = ("provider", "source", "symbols", "profile", "entry_types", "mode", "risk_scenario", "warmup_bars",
            "stride_bars", "start_time_raw", "end_time_raw", "lookback", "engine_overrides")
    return canonical_hash({k: cfg.get(k) for k in keys})


def config_hash(cfg: dict) -> str:
    return canonical_hash({k: v for k, v in cfg.items() if k not in ("workers", "checkpoint", "unlock_holdout")})
