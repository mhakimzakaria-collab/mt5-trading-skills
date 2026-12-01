# Derived from mt5-gdrive (same maintainer; MIT), commit b77e6f9, file src/mt5_gdrive/timeframes.py.
# Modifications for MASI: none (verbatim).
# See THIRD_PARTY_NOTICES.md.
"""Timeframe definitions.

All candle arithmetic in this project happens on the *raw MT5 time axis*:
integer seconds as returned by ``copy_rates_*`` (which MT5 encodes as the
broker server's wall clock, written as if it were a UTC epoch).  See
``timezones.py`` for how that axis is (or is not) converted to real UTC.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Timeframe:
    name: str
    seconds: int
    mt5_constant: str  # attribute name on the MetaTrader5 module
    partition: str  # "month" or "year"

    @property
    def minutes(self) -> int:
        return self.seconds // 60


_TF = [
    Timeframe("M1", 60, "TIMEFRAME_M1", "month"),
    Timeframe("M5", 300, "TIMEFRAME_M5", "month"),
    Timeframe("M15", 900, "TIMEFRAME_M15", "month"),
    Timeframe("M30", 1800, "TIMEFRAME_M30", "month"),
    Timeframe("H1", 3600, "TIMEFRAME_H1", "year"),
    Timeframe("H4", 14400, "TIMEFRAME_H4", "year"),
    Timeframe("D1", 86400, "TIMEFRAME_D1", "year"),
    Timeframe("W1", 604800, "TIMEFRAME_W1", "year"),
]

TIMEFRAMES: dict[str, Timeframe] = {tf.name: tf for tf in _TF}
SUPPORTED = tuple(TIMEFRAMES)


def get_timeframe(name: str) -> Timeframe:
    key = str(name).strip().upper()
    if key not in TIMEFRAMES:
        raise ValueError(f"Unsupported timeframe '{name}'. Supported: {', '.join(SUPPORTED)}")
    return TIMEFRAMES[key]


def is_aligned(raw_time: int, tf: Timeframe) -> bool:
    """True if a candle open time sits on the timeframe grid.

    W1 candles in MT5 open on Sunday 00:00 server time, which is not aligned to
    the Unix epoch week (Thursday), so W1 is checked against a Sunday anchor.
    D1 and intraday frames are checked against the epoch grid (server midnight).
    """
    if tf.name == "W1":
        # 1970-01-04 was a Sunday -> 3 days after epoch.
        return (raw_time - 3 * 86400) % tf.seconds == 0 or (raw_time - 4 * 86400) % tf.seconds == 0
    return raw_time % tf.seconds == 0


def aligned_mask(raw_times, tf: Timeframe):
    """Vectorised is_aligned for a numpy int64 array."""
    import numpy as np

    t = np.asarray(raw_times, dtype="int64")
    if tf.name == "W1":
        return ((t - 3 * 86400) % tf.seconds == 0) | ((t - 4 * 86400) % tf.seconds == 0)
    return t % tf.seconds == 0
