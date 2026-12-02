"""Hand-checkable Phase 4.1 setup-lifecycle scenarios (synthetic, deterministic).

A demand zone 100.0-101.0 (near edge 101.0) becomes available at the start of the M5 series. The builder
returns M5 candles, M15 candles aggregated from them, a zone group and a hand-made structure dict, so each
test controls exactly when the confirmation event happens. SELL scenarios are exact mirror images
(price -> 200 - price), so a supply zone 99.0-100.0 has near edge 99.0.
"""

from __future__ import annotations

import pandas as pd

from scalpkit.demo import aggregate
from scalpkit.engines import snd
from tests.synth import MONDAY

K = 200.0   # mirror constant


class Scenario:
    def __init__(self, d: int = 1):
        self.d = d
        self.rows: list[tuple] = []   # (o, h, l, c) on the BUY geometry
        self.t0 = MONDAY
        self.marks: dict[str, int] = {}
        self.events = {"M5": {"internal": {"events": []}, "external": {"events": []}},
                       "M15": {"internal": {"events": []}, "external": {"events": []}}}

    # ----- candles (BUY geometry; mirrored on output for SELL)
    def bar(self, o, h, l, c, mark=None):
        assert h >= max(o, c) and l <= min(o, c)
        self.rows.append((o, h, l, c))
        if mark:
            self.marks[mark] = len(self.rows) - 1
        return len(self.rows) - 1

    def calm(self, n, level):
        for i in range(n):
            o = level + (0.1 if i % 2 else -0.1)
            c = level - (0.1 if i % 2 else -0.1)
            self.bar(o, max(o, c) + 0.4, min(o, c) - 0.4, c)
        return self

    def walk(self, start, end, n):
        step = (end - start) / n
        p = start
        for _ in range(n):
            o, c = p, p + step
            self.bar(o, max(o, c) + 0.2, min(o, c) - 0.2, c)
            p = c
        return self

    def time(self, i):
        return self.t0 + 300 * i

    def close_time(self, i):
        return self.time(i) + 300

    # ----- structure events (BUY geometry kinds; mirrored for SELL)
    def m5_break(self, i, kind="CHOCH_UP", degree="internal", acceptance="PENDING", rejected_at=None, level=102.0):
        k = kind if self.d == 1 else kind.replace("UP", "DOWN") if "UP" in kind else kind.replace("DOWN", "UP")
        ev = {"kind": k, "degree": degree, "level": self.px(level), "break_time_raw": self.time(i),
              "confirmation": "CANDLE_CLOSE", "acceptance": "REJECTED" if rejected_at is not None else acceptance,
              "acceptance_time_raw": self.time(rejected_at) if rejected_at is not None else None, "displacement": False}
        self.events["M5"][degree]["events"].append(ev)
        return ev

    def m15_choch_against(self, m15_open_time, accepted_at_open):
        k = "CHOCH_DOWN" if self.d == 1 else "CHOCH_UP"
        self.events["M15"]["external"]["events"].append(
            {"kind": k, "degree": "external", "level": self.px(101.5), "break_time_raw": m15_open_time,
             "confirmation": "CANDLE_CLOSE", "acceptance": "ACCEPTED", "acceptance_time_raw": accepted_at_open,
             "significance": "SIGNIFICANT"})

    def px(self, p):
        return p if self.d == 1 else K - p

    # ----- outputs
    def m5_frame(self, upto: int | None = None) -> pd.DataFrame:
        rows = self.rows if upto is None else self.rows[:upto + 1]
        out = []
        for i, (o, h, l, c) in enumerate(rows):
            if self.d == -1:
                o, h, l, c = K - o, K - l, K - h, K - c
            out.append({"time_raw": self.time(i), "open": o, "high": h, "low": l, "close": c, "tick_volume": 100,
                        "spread": 10, "is_closed": True})
        return pd.DataFrame(out)

    def prepared(self, upto: int | None = None) -> dict:
        m5 = self.m5_frame(upto)
        m15 = aggregate(m5.drop(columns=["is_closed"]), 900)
        m15 = m15[m15["is_closed"]].reset_index(drop=True)
        return {"M5": snd.prepare(m5, "SCN", "M5"), "M15": snd.prepare(m15, "SCN", "M15")}

    def group(self, tf="M15", available_index=0, score=72.0, zid="Z1"):
        side = "DEMAND" if self.d == 1 else "SUPPLY"
        prox, dist = self.px(101.0), self.px(100.0)
        lo, hi = min(prox, dist), max(prox, dist)
        zone = {"formation": {"zone_id": zid, "side": side, "proximal": prox, "distal": dist, "timeframe": tf,
                              "pattern": "DBR" if self.d == 1 else "RBD", "width_atr": 0.7, "departure_atr": 3.0,
                              "confirmation_time_raw": self.time(available_index), "formation_time_raw": self.time(available_index) - 3600,
                              "source_candles": [], "atr_ref": 1.4},
                "lifecycle": {"events": [], "status": "ACTIVE_FRESH", "freshness": "FRESH"},
                "score": {"total": score, "active": True}}
        g = {"group_id": f"G-{side[0]}-test", "side": side, "envelope": {"low": lo, "high": hi},
             "core": {"low": lo, "high": hi, "basis": "intersection"}, "proximal": prox, "distal": dist,
             "anchor_zone_id": zid, "member_zone_ids": [zid], "timeframes": [tf], "best_score": score,
             "confluence_count": 1, "atr_ref_min": 1.4}
        return g, {zid: zone}


def second_touch(d: int = 1, confirm_offset: int = 2) -> Scenario:
    """first touch -> confirmation -> departure -> second touch (closes inside the range)."""
    s = Scenario(d)
    s.calm(60, 104.0)                       # zone available at index 0; price ~3 ATR above the near edge
    s.walk(104.0, 101.6, 4)
    s.bar(101.6, 101.8, 101.0, 101.3, mark="touch1")                       # first touch (low = near edge)
    s.bar(101.3, 101.9, 101.2, 101.8)
    s.bar(101.8, 102.6, 101.7, 102.5, mark="confirm")                     # M5 CHoCH up candle
    s.walk(102.5, 104.0, 3)
    s.calm(6, 104.0)                        # departed (> pullback-limit distance): AWAITING_PULLBACK
    s.bar(104.0, 104.1, 100.8, 100.9, mark="touch2")                      # second touch closes inside the range
    s.m5_break(s.marks["touch1"] + confirm_offset)
    return s
