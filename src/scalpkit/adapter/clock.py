"""Runtime broker-clock verification (approved decision 8).

The configured broker timezone is NOT assumed. Evidence used:
  1. a live tick, proven live by watching ``time_msc`` advance;
  2. the PC's UTC clock (NTP-synchronised by Windows);
  3. the newest M1 candle (tick and candle times must share one axis);
  4. earlier fresh observations for the same server (scalpkit's own state file).

Every candidate clock (presets NY_CLOSE / EET / UTC + fixed whole-hour offsets)
consistent with all observations is kept, using the
``scalpkit.mt5base.timezones`` functions. A candle time is converted to UTC only where
ALL candidates agree; otherwise it gets ``tz_flag = clock_unconfirmed``.

Session-dependent features are enabled only when:
  status == VERIFIED (fresh live tick, axis consistent, >= 1 consistent clock)
  AND all candidates agree on the offset across ``session_window_days`` up to now.
"""

from __future__ import annotations

import datetime as dt
import time
from dataclasses import asdict
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

from scalpkit.mt5base.timeframes import get_timeframe
from scalpkit.mt5base.timezones import (
    BrokerClock,
    TimezoneState,
    axis_consistent,
    consistent_clocks,
    matching_presets,
    observe_offset,
)

VERIFIED = "VERIFIED"
UNVERIFIED_NO_LIVE_TICK = "UNVERIFIED_NO_LIVE_TICK"
UNVERIFIED_STALE_TICK = "UNVERIFIED_STALE_TICK"
AXIS_MISMATCH = "AXIS_MISMATCH"
MISMATCH = "MISMATCH_OBSERVATIONS_INCONSISTENT"


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class ClockResult:
    def __init__(self, status: str, server: str | None):
        self.status = status
        self.server = server
        self.probe_symbol: str | None = None
        self.offset_seconds: int | None = None
        self.candidates: list[BrokerClock] = []
        self.sessions_enabled = False
        self.window_disagreement_utc: str | None = None
        self.agreement_from_utc: str | None = None   # all candidates agree from here ...
        self.agreement_until_utc: str | None = None  # ... until here (None = beyond search horizon)
        self.evidence: list[dict] = []
        self.warnings: list[str] = []
        self.checked_at_utc: str | None = None

    @property
    def offset_verified(self) -> bool:
        return self.status == VERIFIED and self.offset_seconds is not None

    @property
    def dst_calendar_confirmed(self) -> bool:
        return self.status == VERIFIED and len(self.candidates) == 1

    def server_now_raw(self, utc_now: dt.datetime) -> int | None:
        if not self.offset_verified:
            return None
        return int(utc_now.timestamp()) + int(self.offset_seconds)

    def to_utc(self, raw) -> tuple[pd.DatetimeIndex, np.ndarray]:
        """UTC where every consistent candidate clock agrees; NaT + flag elsewhere."""
        raw = np.asarray(raw, dtype="int64")
        flags = np.full(raw.shape, "clock_unconfirmed", dtype=object)
        if self.status != VERIFIED or not self.candidates or raw.size == 0:
            return pd.DatetimeIndex([pd.NaT] * raw.size, dtype="datetime64[ns, UTC]"), flags
        conv = [c.raw_to_utc(raw) for c in self.candidates]
        base = conv[0][0]
        ok = ~np.asarray(base.isna())
        for idx, fl in conv:
            ok &= ~np.asarray(idx.isna()) & (np.asarray(idx.asi8) == np.asarray(base.asi8)) & (fl == "")
        utc = base.where(ok)
        flags[ok] = ""
        return pd.DatetimeIndex(utc), flags

    def to_dict(self) -> dict:
        """Three separate claims, never conflated:
        current_offset         - verified live right now (or not)
        dst_calendar           - VERIFIED only when exactly one candidate clock fits all observations
        historical_conversion  - raw->UTC verified ONLY inside [agreement_from, agreement_until]
        """
        return {
            "status": self.status,
            "server": self.server,
            "checked_at_utc": self.checked_at_utc,
            "probe_symbol": self.probe_symbol,
            "current_offset": {
                "status": "VERIFIED" if self.offset_verified else "UNVERIFIED",
                "utc_offset_hours": None if self.offset_seconds is None else self.offset_seconds / 3600,
            },
            "dst_calendar": {
                "status": "VERIFIED" if self.dst_calendar_confirmed else "UNVERIFIED",
                "consistent_clocks": [c.describe() for c in self.candidates],
                "note": "a verified current offset is NOT proof of the historical or future DST schedule",
            },
            "historical_conversion": {
                "status": ("VERIFIED_FOR_RANGE" if self.status == VERIFIED and self.candidates else "UNVERIFIED"),
                "verified_from_utc": self.agreement_from_utc,
                "verified_until_utc": self.agreement_until_utc,
                "outside_range": "time_utc left empty, tz_flag=clock_unconfirmed",
            },
            "current_offset_hours": None if self.offset_seconds is None else self.offset_seconds / 3600,
            "offset_verified": self.offset_verified,
            "consistent_clocks": [c.describe() for c in self.candidates],
            "dst_calendar_confirmed": self.dst_calendar_confirmed,
            "sessions_enabled": self.sessions_enabled,
            "window_disagreement_utc": self.window_disagreement_utc,
            "configured_timezone_used": False,
            "evidence": self.evidence,
            "warnings": self.warnings,
        }


def window_agreement(candidates: list[BrokerClock], end_utc: dt.datetime, days: int,
                     step_hours: int = 1) -> tuple[bool, str | None]:
    """All candidates give the same UTC offset at every step in [end - days, end]."""
    if not candidates:
        return False, None
    t = end_utc - dt.timedelta(days=days)
    while t <= end_utc:
        offs = {c.utc_offset_seconds_at(t) for c in candidates}
        if len(offs) > 1:
            return False, t.isoformat(timespec="minutes")
        t += dt.timedelta(hours=step_hours)
    return True, None


def agreement_range(candidates: list[BrokerClock], at_utc: dt.datetime, horizon_days: int = 400,
                    step_hours: int = 1) -> tuple[str | None, str | None]:
    """Contiguous interval around ``at_utc`` in which every candidate gives the same offset.

    Returns ISO strings (from, until); an end is None when no disagreement occurs within the horizon.
    Resolution: ``step_hours`` (the true switch instant lies within one step before the reported bound).
    """
    if not candidates:
        return None, None

    def agree(t):
        return len({c.utc_offset_seconds_at(t) for c in candidates}) == 1

    if not agree(at_utc):
        return None, None
    step = dt.timedelta(hours=step_hours)
    lo, hi = at_utc, at_utc
    lo_end = hi_end = None
    for _ in range(int(horizon_days * 24 / step_hours)):
        if lo_end is None:
            if agree(lo - step):
                lo -= step
            else:
                lo_end = lo
        if hi_end is None:
            if agree(hi + step):
                hi += step
            else:
                hi_end = hi
        if lo_end is not None and hi_end is not None:
            break
    f = (lambda t: t.astimezone(dt.timezone.utc).isoformat(timespec="minutes") if t is not None else None)
    return f(lo_end), f(hi_end)


def _redundant(stored: list[dict], obs) -> bool:
    day = obs.observed_at_utc[:10]
    return any(int(o.get("offset_seconds", -1)) == obs.offset_seconds and str(o.get("observed_at_utc", ""))[:10] == day
               for o in stored)


def _tick(proxy_client, symbol):
    from .specs import asdict as _ad

    return _ad(proxy_client.mt5.symbol_info_tick(symbol))


def verify_clock(client, probe_symbols: list[str], cfg: dict, state_path: Path | None,
                 utc_now: Callable[[], dt.datetime] = _utc_now,
                 sleep: Callable[[float], None] = time.sleep) -> ClockResult:
    server = client.server
    res = ClockResult(UNVERIFIED_NO_LIVE_TICK, server)
    probe_s = float(cfg.get("tick_probe_seconds", 8))
    window_days = int(cfg.get("session_window_days", 30))

    live_sym, tick = None, None
    for sym in probe_symbols:
        t0 = _tick(client, sym)
        if not t0 or not t0.get("time_msc"):
            res.evidence.append({"kind": "probe", "symbol": sym, "result": "no_tick"})
            continue
        waited = 0.0
        while waited < probe_s:
            sleep(0.5)
            waited += 0.5
            t1 = _tick(client, sym)
            if t1 and t1.get("time_msc", 0) > t0["time_msc"]:
                live_sym, tick = sym, t1
                break
        res.evidence.append({"kind": "probe", "symbol": sym,
                             "result": "advanced" if live_sym == sym else f"no_advance_in_{probe_s:g}s"})
        if live_sym:
            break

    now = utc_now()
    res.checked_at_utc = now.isoformat(timespec="seconds")
    state = TimezoneState(state_path) if state_path else None
    stored = state.observations(server) if state else []

    if not live_sym:
        res.warnings.append("No live tick (market closed or terminal not receiving quotes). "
                            "Session features disabled; no UTC conversion.")
        res.evidence.append({"kind": "stored_observations", "count": len(stored)})
        return res

    res.probe_symbol = live_sym
    obs = observe_offset(int(tick["time"]), now)
    newest_m1 = client.latest_bar_time(live_sym, get_timeframe("M1"))
    axis = axis_consistent(obs.tick_time_raw, newest_m1)
    ev = asdict(obs)
    ev.update(kind="live_tick", symbol=live_sym, newest_m1_bar_raw=newest_m1, axis_consistent=axis,
              matching_presets_now=matching_presets(obs.offset_seconds, now) if obs.fresh else [])
    res.evidence.append(ev)

    if not obs.fresh:
        res.status = UNVERIFIED_STALE_TICK
        res.warnings.append(f"Tick offset residual {obs.residual_seconds}s is not on a 15-minute grid "
                            "(stale or PC clock off). Session features disabled.")
        return res
    if axis is False or axis is None:
        res.status = AXIS_MISMATCH
        res.warnings.append("Live tick does not fall inside the newest M1 candle; tick and candle times "
                            "cannot be tied together. Session features disabled.")
        return res

    all_obs = stored + [asdict(obs)]
    cands = consistent_clocks(all_obs)
    res.evidence.append({"kind": "stored_observations", "count": len(stored)})
    if not cands:
        res.status = MISMATCH
        res.warnings.append("Stored and live observations contradict every candidate clock (broker may have "
                            "changed its server clock). Review state file. Session features disabled.")
        return res

    res.status = VERIFIED
    res.offset_seconds = obs.offset_seconds
    res.candidates = cands
    if state is not None and not _redundant(stored, obs):
        # at most one stored observation per (offset, UTC date), so repeated runs cannot push
        # older other-season evidence out of the 50-entry observation history
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state.add_observation(server, obs, cands[0] if len(cands) == 1 else None)
    agree, first_bad = window_agreement(cands, now, window_days)
    res.sessions_enabled = agree
    res.window_disagreement_utc = first_bad
    res.agreement_from_utc, res.agreement_until_utc = agreement_range(cands, now)
    if len(cands) > 1:
        res.warnings.append(
            f"Current offset UTC{obs.offset_seconds / 3600:+g}h verified live, but {len(cands)} clocks fit all "
            f"observations ({', '.join(c.describe() for c in cands[:4])}). Candles where they disagree get no "
            "UTC. Observe again in another DST season or a US/EU DST divergence window to narrow this down.")
    if not agree:
        res.warnings.append(f"Candidate clocks disagree inside the last {window_days} days (at {first_bad}); "
                            "session features stay disabled.")
    return res
