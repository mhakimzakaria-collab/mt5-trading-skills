"""Provider interface and the offline snapshot builder shared by non-live providers."""

from __future__ import annotations

from typing import Callable, Protocol

import pandas as pd

from ..core.hashing import canonical_hash

CANDLE_COLUMNS = ["time_raw", "time_utc", "tz_flag", "open", "high", "low", "close", "tick_volume", "spread", "is_closed"]
TF_SECONDS = {"D1": 86400, "H1": 3600, "M30": 1800, "M15": 900, "M5": 300, "M1": 60}
DEFAULT_SPEC = {"digits": 2, "point": 0.01, "contract_size": 100.0, "tick_size": 0.01, "tick_value": 1.0,
                "tick_value_profit": 1.0, "tick_value_loss": 1.0, "volume_min": 0.01, "volume_step": 0.01,
                "volume_max": 100.0, "trade_mode": "FULL", "calc_mode": "CFD_LEVERAGE", "currency_profit": "USD",
                "currency_margin": "USD", "stops_level_points": 0}


class ProviderError(Exception):
    pass


class MarketDataProvider(Protocol):
    """A source of snapshot-shaped market data.

    ``snapshot(only)`` returns a dict with keys: run_id, snapshot_hash, clock, news_status, account,
    symbols[] (canonical, broker_symbol, availability, unavailable_reasons, spec, quote,
    affordability_info), candle_columns and candles{broker_symbol: {TF: [[...], ...]}}.
    ``calculator`` returns a broker-calculator callable (live only) or None.
    """

    name: str
    live: bool

    def snapshot(self, only: list[str] | None = None) -> dict: ...

    def calculator(self) -> Callable | None: ...

    def close(self) -> None: ...


def offline_snapshot(label: str, frames_by_symbol: dict[str, dict[str, pd.DataFrame]], specs: dict[str, dict],
                     asof: int | None = None, provider: str = "offline", leverage: float = 500.0) -> dict:
    """Build a snapshot from candle frames (columns: time_raw, open, high, low, close[, tick_volume, spread,
    time_utc]). Only candles CLOSED at ``asof`` are kept (open + tf <= asof); with asof=None all are closed.
    The quote is derived from the last closed M5 (else the smallest available) candle; there is no live
    broker clock, so ``time_utc`` comes only from the data itself."""
    symbols, candles = [], {}
    for sym, frames in frames_by_symbol.items():
        spec = {**DEFAULT_SPEC, **(specs.get(sym) or {}), "broker_symbol": sym}
        out = {}
        for tf, df in frames.items():
            d = df.sort_values("time_raw").reset_index(drop=True)
            if asof is not None:
                d = d[(d["time_raw"] + TF_SECONDS[tf]) <= asof]
            rows = []
            for r in d.itertuples(index=False):
                rows.append([int(r.time_raw), getattr(r, "time_utc", None) or None, provider, float(r.open), float(r.high),
                             float(r.low), float(r.close), int(getattr(r, "tick_volume", 0) or 0), int(getattr(r, "spread", 0) or 0), True])
            out[tf] = rows
        candles[sym] = out
        base_tf = next((tf for tf in ("M5", "M1", "M15", "M30", "H1", "D1") if out.get(tf)), None)
        if base_tf is None:
            symbols.append({"canonical": sym, "broker_symbol": sym, "availability": "UNAVAILABLE",
                            "unavailable_reasons": ["NO_CANDLES"], "prelim_eligibility_flags": [], "spec": spec, "quote": {}})
            continue
        last = out[base_tf][-1]
        t_close = last[0] + TF_SECONDS[base_tf]
        pt = spec["point"]
        spread_pts = last[8] or 0
        bid = last[6]
        ask = round(bid + spread_pts * pt, 10)
        quote = {"bid": bid, "ask": ask, "spread_price": spread_pts * pt or None, "spread_points": spread_pts,
                 "tick_time_raw": t_close, "quote_age_seconds": 0, "basis": f"last closed {base_tf} candle ({provider})"}
        margin_buy = 0.01 * spec["contract_size"] * ask / leverage
        symbols.append({"canonical": sym, "asset_class": None, "broker_symbol": sym, "availability": "AVAILABLE",
                        "unavailable_reasons": [], "prelim_eligibility_flags": [], "spec": spec, "quote": quote,
                        "affordability_info": {"margin_buy": margin_buy, "margin_sell": 0.01 * spec["contract_size"] * bid / leverage,
                                               "lot_normalisation": {"lots": 0.01, "status": "OK"},
                                               "note": "estimated (offline provider; no broker calculator)"}})
    clock = {"status": "NOT_APPLICABLE_OFFLINE", "current_offset": {"status": "NOT_APPLICABLE"},
             "dst_calendar": {"status": "NOT_APPLICABLE"}, "historical_conversion": {"status": "FROM_DATA_ONLY"},
             "current_offset_hours": None}
    snap = {"run_id": label, "provider": provider, "asof_raw": asof, "clock": clock, "news_status": "UNAVAILABLE",
            "account": {"balance_read": False}, "symbols": symbols, "candle_columns": CANDLE_COLUMNS, "candles": candles}
    snap["snapshot_hash"] = canonical_hash(snap)
    return snap
