"""Synthetic candle builder for exact, hand-checkable SND scenarios (M15 by default)."""

from __future__ import annotations

import calendar
import datetime as dt

import numpy as np
import pandas as pd

MONDAY = calendar.timegm(dt.datetime(2026, 11, 2, 1, 0).timetuple())  # broker raw axis, a Monday


class Bars:
    def __init__(self, price=100.0, tf_seconds=900, start=MONDAY):
        self.p = float(price)
        self.tf = tf_seconds
        self.t = start
        self.rows: list[dict] = []
        self.flip = 1

    # --- primitives
    def bar(self, o, h, l, c, closed=True):
        assert h >= max(o, c) and l <= min(o, c), (o, h, l, c)
        self.rows.append({"time_raw": self.t, "open": o, "high": h, "low": l, "close": c, "tick_volume": 100,
                          "spread": 10, "is_closed": closed})
        self.t += self.tf
        self.p = c
        return len(self.rows) - 1

    def gap(self, seconds):
        self.t += seconds
        return self

    # --- building blocks (ATR settles near 1.0 with calm bars)
    def calm(self, n):
        """Range 1.0, body 0.2 (a base-like candle; long runs never form zones: > base_max_count)."""
        for _ in range(n):
            o = self.p
            c = o + 0.2 * self.flip
            self.flip *= -1
            mid = (o + c) / 2
            self.bar(o, mid + 0.5, mid - 0.5, c)
        return self

    def leg(self, direction, size=2.0):
        o = self.p
        c = o + direction * size
        return self.bar(o, max(o, c) + 0.1, min(o, c) - 0.1, c)

    def base(self, n=2, rng=0.6, body=0.1):
        idx = []
        for _ in range(n):
            o = self.p
            c = o + body * self.flip
            self.flip *= -1
            mid = (o + c) / 2
            idx.append(self.bar(o, mid + rng / 2, mid - rng / 2, c))
        return idx

    def move_to(self, target, step=0.8):
        """Walk with small candles (range ~1.0, not legs) until close is within one step of target."""
        while abs(target - self.p) > step:
            d = 1 if target > self.p else -1
            o = self.p
            c = o + d * step * 0.5
            self.bar(o, max(o, c) + 0.3, min(o, c) - 0.3, c)
        return self

    def touch_low(self, price):
        """One candle whose low is exactly ``price`` (closes 0.3 above it)."""
        o = self.p
        return self.bar(o, max(o, price + 0.3) + 0.1, price, price + 0.3)

    def touch_high(self, price):
        o = self.p
        return self.bar(o, price, min(o, price - 0.3) - 0.1, price - 0.3)

    def frame(self) -> pd.DataFrame:
        return pd.DataFrame(self.rows)


def pattern(kind: str, out_size=3.0, base_n=2, warm=40, price=100.0) -> tuple[Bars, dict]:
    """Build one clean pattern after a warm-up. Returns (bars, indices)."""
    b = Bars(price)
    b.calm(warm)
    legin = {"RBR": 1, "DBR": -1, "DBD": -1, "RBD": 1}[kind]
    legout = {"RBR": 1, "DBR": 1, "DBD": -1, "RBD": -1}[kind]
    li = b.leg(legin, 2.0)
    bases = b.base(base_n)
    lo = b.leg(legout, out_size)
    return b, {"leg_in": li, "base": bases, "leg_out": lo}


def random_walk(n=600, seed=7, price=1000.0) -> pd.DataFrame:
    """Deterministic random OHLC with volatility bursts and injected impulses (produces zones)."""
    rng = np.random.RandomState(seed)
    b = Bars(price)
    b.calm(35)
    for i in range(n):
        r = rng.rand()
        if r < 0.06:
            b.leg(rng.choice([-1, 1]), rng.uniform(2.0, 4.0))
        elif r < 0.30:
            b.base(1, rng=rng.uniform(0.3, 0.9), body=rng.uniform(0.02, 0.2))
        else:
            o = b.p
            c = o + rng.normal(0, 0.6)
            b.bar(o, max(o, c) + abs(rng.normal(0, 0.3)), min(o, c) - abs(rng.normal(0, 0.3)), c)
    return b.frame()


def zigzag(points, price=100.0, warm=40, step=0.8, start=MONDAY, tf_seconds=900) -> Bars:
    """Calm warm-up, then walk through the given turning-point prices with small candles."""
    b = Bars(price, tf_seconds=tf_seconds, start=start)
    b.calm(warm)
    for p in points:
        b.move_to(p, step=step)
    return b


def aggregate(df: pd.DataFrame, tf_seconds: int, base_seconds: int = 300) -> pd.DataFrame:
    """Aggregate base candles into a higher timeframe on the raw axis. The last bucket is marked
    is_closed=False when it does not yet contain its final base candle."""
    g = df.copy()
    g["bucket"] = (g["time_raw"] // tf_seconds) * tf_seconds
    out = g.groupby("bucket").agg(open=("open", "first"), high=("high", "max"), low=("low", "min"),
                                  close=("close", "last"), tick_volume=("tick_volume", "sum"),
                                  spread=("spread", "min"), last_t=("time_raw", "max")).reset_index()
    out = out.rename(columns={"bucket": "time_raw"})
    out["is_closed"] = (out["last_t"] + base_seconds) >= (out["time_raw"] + tf_seconds)
    return out.drop(columns=["last_t"])


def mtf_frames(n_m5=3000, seed=5, price=2000.0) -> dict:
    rng = np.random.RandomState(seed)
    b = Bars(price, tf_seconds=300)
    b.calm(40)
    for _ in range(n_m5):
        r = rng.rand()
        if r < 0.05:
            b.leg(rng.choice([-1, 1]), rng.uniform(2.0, 4.0))
        elif r < 0.25:
            b.base(1, rng=rng.uniform(0.3, 0.9), body=rng.uniform(0.02, 0.2))
        else:
            o = b.p
            c = o + rng.normal(0.02, 0.6)
            b.bar(o, max(o, c) + abs(rng.normal(0, 0.3)), min(o, c) - abs(rng.normal(0, 0.3)), c)
    m5 = b.frame()
    m5["tick_volume"] = rng.randint(50, 500, len(m5))
    frames = {"M5": m5}
    for tf, sec in (("M15", 900), ("M30", 1800), ("H1", 3600), ("D1", 86400)):
        frames[tf] = aggregate(m5, sec)
    return frames
