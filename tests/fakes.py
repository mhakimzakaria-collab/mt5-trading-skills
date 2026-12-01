"""Deterministic fake of the MetaTrader5 module (no terminal needed).

It also defines the trading functions so tests can prove the proxy blocks them
even when the underlying module offers them; any call is recorded in
``FakeMT5.trading_calls`` and tests assert it stays empty.
"""

from __future__ import annotations

import datetime as dt
import hashlib

import numpy as np

UTC_NOW = dt.datetime(2026, 12, 1, 12, 0, 30, tzinfo=dt.timezone.utc)
OFFSET_S = 2 * 3600

TF_SECONDS = {1: 60, 5: 300, 15: 900, 30: 1800, 16385: 3600, 16408: 86400}

RATE_DTYPE = np.dtype([("time", "<i8"), ("open", "<f8"), ("high", "<f8"), ("low", "<f8"), ("close", "<f8"),
                       ("tick_volume", "<u8"), ("spread", "<i4"), ("real_volume", "<u8")])


def _info(name, price, point, digits, contract, tick_size, tick_value, calc_mode, base, profit, margin,
          trade_mode=4, vmin=0.01, vstep=0.01, vmax=100.0, path=""):
    return {"name": name, "description": name, "path": path or f"Fake\\{name}", "digits": digits, "point": point,
            "trade_contract_size": contract, "trade_tick_size": tick_size, "trade_tick_value": tick_value,
            "trade_tick_value_profit": tick_value, "trade_tick_value_loss": tick_value, "volume_min": vmin,
            "volume_step": vstep, "volume_max": vmax, "trade_mode": trade_mode, "trade_calc_mode": calc_mode,
            "currency_base": base, "currency_profit": profit, "currency_margin": margin, "margin_initial": 0.0,
            "margin_maintenance": 0.0, "spread_float": True, "spread": 12, "trade_stops_level": 0,
            "trade_freeze_level": 0, "swap_long": -1.0, "swap_short": 0.5, "visible": True, "time": 0,
            "_price": price}


def default_symbols():
    return {
        "XAUUSD": _info("XAUUSD", 4000.0, 0.01, 2, 100.0, 0.01, 1.0, 4, "XAU", "USD", "USD"),
        "EURUSD.m": _info("EURUSD.m", 1.08, 0.00001, 5, 100000.0, 0.00001, 1.0, 0, "EUR", "USD", "EUR"),
        "XAGUSD.m": _info("XAGUSD.m", 50.0, 0.001, 3, 5000.0, 0.001, 5.0, 4, "XAG", "USD", "USD"),
        "XAGUSD.r": _info("XAGUSD.r", 50.0, 0.001, 3, 5000.0, 0.001, 5.0, 4, "XAG", "USD", "USD"),
        "DE40": _info("DE40", 24000.0, 0.1, 1, 1.0, 0.1, 0.1, 4, "EUR", "EUR", "EUR", trade_mode=0),
        "US30": _info("US30", 47000.0, 0.1, 1, 1.0, 0.1, 0.1, 4, "USD", "USD", "USD"),
        "USTEC": _info("USTEC", 25000.0, 0.1, 1, 1.0, 0.1, 0.1, 4, "USD", "USD", "USD"),
    }


class FakeMT5:
    TIMEFRAME_M1, TIMEFRAME_M5, TIMEFRAME_M15, TIMEFRAME_M30 = 1, 5, 15, 30
    TIMEFRAME_H1, TIMEFRAME_D1 = 16385, 16408
    ORDER_TYPE_BUY, ORDER_TYPE_SELL = 0, 1

    def __init__(self, utc_now=UTC_NOW, offset_s=OFFSET_S, symbols=None, live=True, stale=("US30",),
                 m1_lag_s=0, tick_skew_s=-1, leverage=500, zero_quote=(), unsynced=None):
        self.server_now = int(utc_now.timestamp()) + offset_s
        self.syms = symbols if symbols is not None else default_symbols()
        self.live = live
        self.stale = set(stale)
        self.m1_lag_s = m1_lag_s
        self.tick_skew_s = tick_skew_s
        self.leverage = leverage
        self.zero_quote = set(zero_quote)
        # {symbol: n} -> symbol starts hidden; its first n rate reads after select miss a block of bars
        self.unsynced = dict(unsynced or {})
        self.visible = {n: n not in self.unsynced for n in self.syms}
        self._reads = {}
        self._msc = {}
        self.trading_calls = []

    # ---- session
    def initialize(self, **kw):
        assert "login" not in kw and "password" not in kw, "scalpkit must never authenticate"
        return True

    def shutdown(self):
        return True

    def last_error(self):
        return (1, "Success")

    def version(self):
        return (500, 6231, "fake")

    def terminal_info(self):
        return {"connected": True, "name": "FakeMT5", "build": 6231, "maxbars": 100000, "path": "C:\\fake"}

    def account_info(self):
        return {"login": 12345678, "server": "Fake-Demo", "company": "Fake Broker", "currency": "USD",
                "leverage": self.leverage, "trade_allowed": True, "trade_expert": True, "margin_mode": 2,
                "balance": 100.0, "equity": 100.0, "margin_free": 100.0}

    # ---- symbols
    def symbols_total(self):
        return len(self.syms)

    def symbols_get(self, group=None):
        items = list(self.syms.values())
        if group:
            pat = group.strip("*").upper()
            items = [s for s in items if pat in s["name"].upper()]
        return [{k: v for k, v in s.items() if not k.startswith("_")} for s in items]

    def symbol_info(self, name):
        s = self.syms.get(name)
        if s is None:
            return None
        d = {k: v for k, v in s.items() if not k.startswith("_")}
        d["visible"] = self.visible.get(name, True)
        return d

    def symbol_select(self, name, enable=True):
        if name in self.syms:
            self.visible[name] = True
        return name in self.syms

    def symbol_info_tick(self, name):
        s = self.syms.get(name)
        if s is None:
            return None
        base = (self.server_now + self.tick_skew_s - (3600 if name in self.stale else 0)) * 1000
        cur = self._msc.get(name, base)
        if self.live and name not in self.stale:
            cur += 250
        self._msc[name] = cur
        p, pt = s["_price"], s["point"]
        if name in self.zero_quote:
            return {"time": 0, "time_msc": 0, "bid": 0.0, "ask": 0.0, "last": 0.0, "volume": 0, "flags": 0}
        return {"time": cur // 1000, "time_msc": cur, "bid": p, "ask": round(p + 12 * pt, 10), "last": 0.0,
                "volume": 0, "flags": 6}

    # ---- rates
    def _bars(self, name, tf, count):
        sec = TF_SECONDS[tf]
        now = self.server_now - (self.m1_lag_s if tf == 1 else 0)
        last_open = (now // sec) * sec
        times = last_open - sec * np.arange(count - 1, -1, -1, dtype="int64")
        seed = int(hashlib.sha256(f"{name}:{tf}".encode()).hexdigest()[:8], 16)
        rng = np.random.RandomState(seed)
        p0 = self.syms[name]["_price"]
        step = p0 * 0.0004 * np.sqrt(sec / 300)
        close = p0 + np.cumsum(rng.normal(0, step, count)) - 0
        close = close - close[-1] + p0
        open_ = np.concatenate([[close[0]], close[:-1]])
        wick = np.abs(rng.normal(0, step * 0.6, count))
        high = np.maximum(open_, close) + wick
        low = np.minimum(open_, close) - wick
        arr = np.zeros(count, dtype=RATE_DTYPE)
        arr["time"], arr["open"], arr["high"], arr["low"], arr["close"] = times, open_, high, low, close
        arr["tick_volume"] = rng.randint(50, 500, count)
        arr["spread"] = 12
        return arr

    def copy_rates_from_pos(self, name, tf, start, count):
        if name not in self.syms:
            return None
        bars = self._bars(name, tf, count)
        key = (name, tf)
        self._reads[key] = self._reads.get(key, 0) + 1
        if name in self.unsynced and self._reads[key] <= self.unsynced[name]:
            # simulate an unsynced terminal: newest bar present, a block before it missing
            bars = np.concatenate([bars[:-12], bars[-1:]])
        return bars

    def copy_rates_range(self, name, tf, a, b):  # pragma: no cover - unused in Phase 1
        return None

    def copy_rates_from(self, name, tf, a, count):  # pragma: no cover
        return None

    # ---- calculators
    def order_calc_margin(self, action, name, volume, price):
        s = self.syms[name]
        if s["trade_calc_mode"] == 0:  # forex: margin in base -> convert via price
            return volume * s["trade_contract_size"] / self.leverage * price
        return volume * s["trade_contract_size"] * price / self.leverage

    def order_calc_profit(self, action, name, volume, price_open, price_close):
        s = self.syms[name]
        sign = 1 if action == self.ORDER_TYPE_BUY else -1
        return sign * (price_close - price_open) / s["trade_tick_size"] * s["trade_tick_value"] * volume

    # ---- trading (must never be reachable)
    def _trade(self, fn, *a, **k):
        self.trading_calls.append(fn)
        return None

    def order_send(self, *a, **k):
        return self._trade("order_send", *a, **k)

    def order_check(self, *a, **k):
        return self._trade("order_check", *a, **k)

    def positions_get(self, *a, **k):
        return self._trade("positions_get", *a, **k)

    def orders_get(self, *a, **k):
        return self._trade("orders_get", *a, **k)

    def history_deals_get(self, *a, **k):
        return self._trade("history_deals_get", *a, **k)

    def login(self, *a, **k):
        return self._trade("login", *a, **k)
