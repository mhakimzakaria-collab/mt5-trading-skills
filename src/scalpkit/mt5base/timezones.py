# Derived from mt5-gdrive (same maintainer; MIT), commit b77e6f9, file src/mt5_gdrive/timezones.py.
# Modifications for MASI: removed resolve_policy and the CSV time-column helpers (unused); import paths.
# See THIRD_PARTY_NOTICES.md.
"""Timestamp interpretation for MT5 candle and tick times.

What the MetaTrader5 Python API returns
---------------------------------------
``copy_rates_range``, ``copy_rates_from``, ``copy_rates_from_pos`` (``time``)
and ``symbol_info_tick`` (``time`` / ``time_msc``) return integer seconds
(milliseconds) since 1970-01-01, with no timezone attached.

The official Python API documentation's note says that MetaTrader 5 stores
bar and tick times "in UTC time zone (without the shift)" and that datetime
arguments should be created in UTC.  In MQL5 the same bar/tick ``datetime``
values are documented as *trade server* time (``TimeCurrent()`` = last known
server time, ``TimeGMT()`` = GMT derived from the PC clock); bar ``datetime``
values follow the server clock.  Practitioners consistently observe that the
Python integers equal the broker server's **wall clock** written as if it were
a UTC epoch ("UTC without the shift"): e.g. D1 candles open at 00:00 on the
raw axis even when the server runs at UTC+2/+3, and a live tick's ``time`` is
2-3 hours ahead of real UTC.

This module therefore does NOT assume either reading.  It treats ``time_raw``
as "seconds on the broker clock axis" and establishes, at run time, how that
axis relates to real UTC:

* A live tick (proven live by watching it advance) is compared with the PC's
  NTP-synchronised UTC clock.  If the API returned true UTC epochs, the
  observed offset is 0, the ``UTC`` clock is the only match, and conversion is
  the identity - so a true UTC epoch is never shifted a second time.
* The tick axis is cross-checked against the candle axis (the newest M1 bar
  must contain the live tick); if they disagree the tick can't verify candles
  and UTC output is disabled.
* A single observation only fixes the offset *at one instant*.  Every
  candidate broker clock that is consistent with all observations so far
  (US-DST "NY_CLOSE", EU-DST "EET", UTC, fixed whole-hour offsets) is kept;
  rows where those candidates disagree (e.g. the ~3 weeks in March between
  US and EU DST starts, or the other season entirely) get no UTC value and
  ``tz_flag = clock_unconfirmed`` instead of a guess.

Rules
-----
* ``time_raw`` (the integer MT5 returned) is always preserved unchanged.
* ``time_broker`` renders ``time_raw`` as a naive wall clock (no conversion).
* ``time_utc`` / ``time_myt`` are written only where the broker clock is
  established.  Broker-local timestamps are never relabelled as UTC.
* DST-ambiguous / non-existent wall times and unconfirmed rows are flagged
  (``tz_flag``) and left without a UTC value.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .util import BROKER_TZ_PRESETS

log = logging.getLogger(__name__)

MYT = "Asia/Kuala_Lumpur"
FRESH_TICK_RESIDUAL_S = 90  # tick must be within 90 s of a 15-minute offset grid
OFFSET_GRID_S = 900
AXIS_TOLERANCE_S = 180  # live tick must fall inside (or just after) the newest M1 bar

STATUS_VERIFIED = "VERIFIED"  # live observation matches configured broker clock
STATUS_PREVIOUSLY_VERIFIED = "PREVIOUSLY_VERIFIED"  # verified on an earlier run, no contradiction now
STATUS_CONFIGURED = "CONFIGURED_UNVERIFIED"  # user asserted the clock; not live-verified
STATUS_UNVERIFIED = "UNVERIFIED"  # could not establish -> no UTC
STATUS_MISMATCH = "MISMATCH"  # observations contradict configuration -> no UTC
STATUS_AXIS_MISMATCH = "AXIS_MISMATCH"  # tick and candle times are on different axes -> no UTC
STATUS_RAW_ONLY = "RAW_ONLY"  # user disabled conversion

UTC_ENABLED_STATUSES = {STATUS_VERIFIED, STATUS_PREVIOUSLY_VERIFIED, STATUS_CONFIGURED}

FLAG_UNVERIFIED = "utc_unverified"
FLAG_RAW_ONLY = "raw_only"
FLAG_AMBIGUOUS = "ambiguous_dst"
FLAG_NONEXISTENT = "nonexistent_dst"
FLAG_UNCONFIRMED = "clock_unconfirmed"


@dataclass(frozen=True)
class BrokerClock:
    """Describes how a broker wall clock relates to UTC."""

    kind: str  # "zone" | "fixed"
    zone: str | None = None
    shift_hours: float = 0.0
    fixed_offset_hours: float | None = None

    @classmethod
    def from_name(cls, name: str) -> "BrokerClock":
        if name in BROKER_TZ_PRESETS:
            zone, shift = BROKER_TZ_PRESETS[name]
            return cls(kind="zone", zone=zone, shift_hours=shift)
        ZoneInfo(name)  # validate
        return cls(kind="zone", zone=name, shift_hours=0.0)

    @classmethod
    def fixed(cls, hours: float) -> "BrokerClock":
        return cls(kind="fixed", fixed_offset_hours=float(hours))

    def describe(self) -> str:
        if self.kind == "fixed":
            return f"fixed UTC{self.fixed_offset_hours:+g}h (no DST)"
        if self.shift_hours:
            return f"{self.zone} wall clock {self.shift_hours:+g}h (DST per {self.zone})"
        return f"{self.zone} (DST per tz database)"

    def utc_offset_seconds_at(self, utc_instant: dt.datetime) -> int:
        """Broker clock offset from UTC at a given real UTC instant."""
        if self.kind == "fixed":
            return int(round(self.fixed_offset_hours * 3600))
        local = utc_instant.astimezone(ZoneInfo(self.zone))
        return int(local.utcoffset().total_seconds() + self.shift_hours * 3600)

    def raw_to_utc(self, raw: np.ndarray) -> tuple[pd.DatetimeIndex, np.ndarray]:
        """Convert raw MT5 seconds to UTC.

        Returns (utc_index with NaT where unresolvable, flags array of str).
        """
        raw = np.asarray(raw, dtype="int64")
        flags = np.full(raw.shape, "", dtype=object)
        if self.kind == "fixed":
            off = int(round(self.fixed_offset_hours * 3600))
            utc = pd.to_datetime(raw - off, unit="s", utc=True)
            return pd.DatetimeIndex(utc), flags
        wall = pd.DatetimeIndex(pd.to_datetime(raw - int(round(self.shift_hours * 3600)), unit="s"))
        tz = self.zone
        primary = wall.tz_localize(tz, ambiguous="NaT", nonexistent="NaT")
        if primary.isna().any():
            dst_guess = wall.tz_localize(tz, ambiguous=np.ones(len(wall), dtype=bool), nonexistent="NaT")
            na_p = np.asarray(primary.isna())
            na_d = np.asarray(dst_guess.isna())
            flags[na_p & ~na_d] = "ambiguous_dst"
            flags[na_p & na_d] = "nonexistent_dst"
        return pd.DatetimeIndex(primary.tz_convert("UTC")), flags


@dataclass
class OffsetObservation:
    tick_time_raw: int
    observed_at_utc: str
    offset_seconds: int
    residual_seconds: float
    fresh: bool

    @property
    def offset_hours(self) -> float:
        return self.offset_seconds / 3600


def observe_offset(tick_time_raw: int, utc_now: dt.datetime) -> OffsetObservation:
    """Estimate the broker clock offset from a live tick.

    ``tick_time_raw`` is on the broker wall-clock axis; ``utc_now`` is the PC's
    clock (which should be NTP-synchronised; Windows does this by default).
    The tick is considered *fresh* only if the difference is within
    FRESH_TICK_RESIDUAL_S of a 15-minute grid offset; stale ticks (market
    closed) produce an unreliable observation and are rejected.
    """
    now_s = utc_now.timestamp()
    delta = tick_time_raw - now_s
    offset = int(round(delta / OFFSET_GRID_S) * OFFSET_GRID_S)
    residual = abs(delta - offset)
    fresh = residual <= FRESH_TICK_RESIDUAL_S and abs(offset) <= 14 * 3600
    return OffsetObservation(
        tick_time_raw=int(tick_time_raw),
        observed_at_utc=utc_now.astimezone(dt.timezone.utc).isoformat(timespec="seconds"),
        offset_seconds=offset,
        residual_seconds=round(residual, 1),
        fresh=fresh,
    )


def matching_presets(offset_seconds: int, at_utc: dt.datetime) -> list[str]:
    out = []
    for name in BROKER_TZ_PRESETS:
        if BrokerClock.from_name(name).utc_offset_seconds_at(at_utc) == offset_seconds:
            out.append(name)
    return out


def candidate_clocks() -> list[BrokerClock]:
    """Broker clocks considered plausible before any evidence."""
    c = [BrokerClock.from_name(n) for n in BROKER_TZ_PRESETS]
    c += [BrokerClock.fixed(h) for h in range(-12, 15) if h != 0]
    return c


def _obs_fields(o) -> tuple[dt.datetime, int]:
    if isinstance(o, OffsetObservation):
        return dt.datetime.fromisoformat(o.observed_at_utc), o.offset_seconds
    return dt.datetime.fromisoformat(o["observed_at_utc"]), int(o["offset_seconds"])


def clock_consistent(clock: BrokerClock, observations: list) -> bool:
    for o in observations:
        at, off = _obs_fields(o)
        if clock.utc_offset_seconds_at(at) != off:
            return False
    return True


def consistent_clocks(observations: list, extra: list[BrokerClock] | None = None) -> list[BrokerClock]:
    pool = candidate_clocks() + [c for c in (extra or []) if c not in candidate_clocks()]
    return [c for c in pool if clock_consistent(c, observations)]


def axis_consistent(tick_time_raw: int, newest_m1_bar_raw: int | None) -> bool | None:
    """Tick and candle times must share one axis: the live tick lies in the newest M1 bar."""
    if newest_m1_bar_raw is None:
        return None
    return 0 <= tick_time_raw - newest_m1_bar_raw < AXIS_TOLERANCE_S


@dataclass
class TimestampPolicy:
    policy: str
    status: str
    clock: BrokerClock | None = None
    server: str | None = None
    competitors: list[BrokerClock] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def utc_enabled(self) -> bool:
        return self.clock is not None and self.status in UTC_ENABLED_STATUSES

    @property
    def dst_calendar_confirmed(self) -> bool:
        return self.utc_enabled and not self.competitors

    def to_metadata(self) -> dict:
        return {
            "policy": self.policy,
            "status": self.status,
            "utc_columns_populated": self.utc_enabled,
            "dst_calendar_confirmed": self.dst_calendar_confirmed,
            "unresolved_alternative_clocks": [c.describe() for c in self.competitors],
            "broker_clock": self.clock.describe() if self.clock else None,
            "broker_clock_spec": asdict(self.clock) if self.clock else None,
            "server": self.server,
            "raw_time_semantics": (
                "time_raw = integer seconds exactly as returned by MT5 copy_rates_*; it is on the broker "
                "server clock axis ('UTC without the shift'), NOT a true UTC epoch unless the server clock is UTC. "
                "time_utc is derived only through the verified broker clock."
            ),
            "evidence": self.evidence[-8:],
            "warnings": self.warnings,
        }


class TimezoneState:
    """Persists fresh offset observations per broker server between runs.

    Observations are facts about the server clock (independent of which clock
    is configured), so they are kept even if the configuration changes.
    """

    MAX_OBS = 50

    def __init__(self, path: Path):
        self.path = path
        self.data: dict = {}
        if path.is_file():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                log.warning("Timezone state file %s unreadable; ignoring", path)
                self.data = {}

    def get(self, server: str) -> dict:
        return self.data.get(server or "unknown", {})

    def observations(self, server: str) -> list[dict]:
        return list(self.get(server).get("observations", []))

    def record(self, server: str, entry: dict) -> None:
        self.data[server or "unknown"] = entry
        from .frames import atomic_write_text  # local import to avoid cycle

        atomic_write_text(self.path, json.dumps(self.data, indent=2, sort_keys=True))

    def add_observation(self, server: str, obs: "OffsetObservation", verified_clock: BrokerClock | None) -> None:
        entry = dict(self.get(server))
        obs_list = entry.get("observations", [])
        obs_list.append(asdict(obs))
        entry["observations"] = obs_list[-self.MAX_OBS:]
        if verified_clock is not None:
            entry["clock"] = asdict(verified_clock)
            entry["verified"] = True
        self.record(server, entry)
