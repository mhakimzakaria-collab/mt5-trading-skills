"""Deterministic gap classification on the raw broker-clock axis. Candles are never filled.

Gap between consecutive bars a -> b (open times), missing = (b - a) - tf:
  NONE                      missing == 0
  SESSION_BREAK             0 < missing <= session_break_minutes (daily maintenance / session pauses)
  WEEKEND                   interval spans a broker Saturday and missing <= weekend_max_hours
                            (normal FX/CFD weekend: ~49-52 h missing intraday, exactly 48 h on D1)
  HOLIDAY_EXTENDED_WEEKEND  spans a Saturday and weekend_max_hours < missing <= holiday_weekend_max_hours
                            (Good Friday / Easter Monday: ~72-76 h missing)
  SHORT_CLOSURE             no Saturday, missing <= short_closure_max_hours (early closes such as US
                            Thanksgiving, or a daily pause seen for the first time). Market closed, not
                            missing data: continuity kept (added in Phase 3 after live H1 data showed a
                            3-hour Thanksgiving early close breaking every indicator window).
  POSSIBLE_HOLIDAY          no Saturday, short_closure_max_hours < missing <= holiday_max_hours (25 Dec ...)
  RECURRING_SESSION_BREAK   a POSSIBLE_HOLIDAY-sized gap (missing <= recurring_max_hours) whose exact
                            signature (time of day of the last bar before it, missing seconds) already
                            occurred on >= recurring_min_prior EARLIER occasions in the series
                            (e.g. GER40 / Brent daily 3-hour pause). Learned causally: only past gaps count.
  UNEXPLAINED               anything else (missing history, sync holes, outages)

No holiday calendar is used: holiday-sized closures are labelled by duration only.

Segment rule: NONE / SESSION_BREAK / RECURRING_SESSION_BREAK / WEEKEND / HOLIDAY_EXTENDED_WEEKEND keep
a segment continuous. POSSIBLE_HOLIDAY and UNEXPLAINED start a new segment, so no pattern or
indicator window spans them.
"""

from __future__ import annotations

import numpy as np

CONTINUOUS = {"NONE", "SESSION_BREAK", "SHORT_CLOSURE", "RECURRING_SESSION_BREAK", "WEEKEND", "HOLIDAY_EXTENDED_WEEKEND"}

DEFAULTS = {"session_break_minutes": 90, "weekend_max_hours": 56, "holiday_weekend_max_hours": 124,
            "holiday_max_hours": 50, "recurring_max_hours": 6, "recurring_min_prior": 2,
            "short_closure_max_hours": 8}


def _spans_saturday(a: int, b: int) -> bool:
    """True if the open interval (a, b) on the raw axis contains any part of a Saturday (Mon=0..Sun=6)."""
    d0, d1 = a // 86400, (b - 1) // 86400
    for d in range(int(d0), int(d1) + 1):
        if (d + 3) % 7 == 5:  # 1970-01-01 was a Thursday
            return True
    return False


def classify_gap(a: int, b: int, tf_seconds: int, p: dict | None = None) -> str:
    p = {**DEFAULTS, **(p or {})}
    span = int(b) - int(a)
    missing = span - tf_seconds
    if missing <= 0:
        return "NONE"
    if missing <= p["session_break_minutes"] * 60:
        return "SESSION_BREAK"
    if _spans_saturday(int(a) + tf_seconds, int(b)):
        if missing <= p["weekend_max_hours"] * 3600:
            return "WEEKEND"
        if missing <= p["holiday_weekend_max_hours"] * 3600:
            return "HOLIDAY_EXTENDED_WEEKEND"
        return "UNEXPLAINED"
    if missing <= p["short_closure_max_hours"] * 3600:
        return "SHORT_CLOSURE"
    if missing <= p["holiday_max_hours"] * 3600:
        return "POSSIBLE_HOLIDAY"
    return "UNEXPLAINED"


def classify_series(times, tf_seconds: int, p: dict | None = None) -> list[str]:
    """Kind of the gap BEFORE each bar (index 0 -> 'NONE'). Causal: bar i's label uses gaps <= i only."""
    q = {**DEFAULTS, **(p or {})}
    t = np.asarray(times, dtype="int64")
    kinds = ["NONE"] * len(t)
    seen: dict[tuple[int, int], int] = {}
    for i in range(1, len(t)):
        a, b = int(t[i - 1]), int(t[i])
        kind = classify_gap(a, b, tf_seconds, q)
        missing = (b - a) - tf_seconds
        if kind in ("POSSIBLE_HOLIDAY", "SHORT_CLOSURE") and missing <= q["recurring_max_hours"] * 3600:
            sig = (a % 86400, missing)
            if seen.get(sig, 0) >= q["recurring_min_prior"]:
                kind = "RECURRING_SESSION_BREAK"
            seen[sig] = seen.get(sig, 0) + 1
        kinds[i] = kind
    return kinds


def classify_all(times, tf_seconds: int, p: dict | None = None) -> list[dict]:
    t = np.asarray(times, dtype="int64")
    out = []
    for i, kind in enumerate(classify_series(t, tf_seconds, p)):
        if i and kind != "NONE":
            out.append({"after_index": i - 1, "from_raw": int(t[i - 1]), "to_raw": int(t[i]),
                        "missing_bars": int((t[i] - t[i - 1]) // tf_seconds - 1), "kind": kind})
    return out


def segment_ids(times, tf_seconds: int, p: dict | None = None) -> np.ndarray:
    seg = np.zeros(len(times), dtype="int64")
    cur = 0
    for i, kind in enumerate(classify_series(times, tf_seconds, p)):
        if i and kind not in CONTINUOUS:
            cur += 1
        seg[i] = cur
    return seg
