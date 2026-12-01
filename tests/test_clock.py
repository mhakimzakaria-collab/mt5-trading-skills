import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from scalpkit.mt5base.timezones import BrokerClock

from scalpkit.adapter import clock as C
from scalpkit.adapter.mt5_readonly import connect
from tests.fakes import UTC_NOW, FakeMT5
from tests.helpers import make_config

NOSLEEP = lambda s: None  # noqa: E731


def run(fake, utc_now=UTC_NOW, state=None, probes=("XAUUSD",), window=30):
    cfg = make_config()
    client, _ = connect(cfg["engine"], module=fake)
    ccfg = dict(cfg["engine"]["clock"], session_window_days=window)
    st = Path(state) if state else Path(tempfile.mkdtemp()) / "clock.json"
    return C.verify_clock(client, list(probes), ccfg, st, utc_now=lambda: utc_now, sleep=NOSLEEP), st


class TestClock(unittest.TestCase):
    def test_verified_december(self):
        res, st = run(FakeMT5())
        self.assertEqual(res.status, C.VERIFIED)
        self.assertEqual(res.offset_seconds, 7200)
        desc = [c.describe() for c in res.candidates]
        self.assertIn(BrokerClock.from_name("NY_CLOSE").describe(), desc)
        self.assertIn(BrokerClock.from_name("EET").describe(), desc)
        self.assertIn(BrokerClock.fixed(2).describe(), desc)
        self.assertFalse(res.dst_calendar_confirmed)
        self.assertTrue(res.sessions_enabled)  # all candidates agree 2026-11-01 .. 2026-12-01
        d = res.to_dict()
        self.assertFalse(d["configured_timezone_used"])
        self.assertEqual(d["current_offset"]["status"], "VERIFIED")
        self.assertEqual(d["dst_calendar"]["status"], "UNVERIFIED")
        self.assertEqual(d["historical_conversion"]["status"], "VERIFIED_FOR_RANGE")
        # NY_CLOSE (+3h until 2026-11-01 06:00Z) vs EET/fixed: agreement starts then; US DST starts 2027-03-14 07:00Z
        self.assertEqual(d["historical_conversion"]["verified_from_utc"], "2026-11-01T06:00+00:00")
        self.assertEqual(d["historical_conversion"]["verified_until_utc"], "2027-03-14T06:00+00:00")
        self.assertEqual(len(json.loads(st.read_text())["Fake-Demo"]["observations"]), 1)

    def test_repeat_runs_do_not_flood_state(self):
        st = Path(tempfile.mkdtemp()) / "clock.json"
        for _ in range(4):
            run(FakeMT5(), state=st)
        self.assertEqual(len(json.loads(st.read_text())["Fake-Demo"]["observations"]), 1)

    def test_window_disagreement_disables_sessions(self):
        when = dt.datetime(2026, 11, 3, 12, 0, 30, tzinfo=dt.timezone.utc)
        res, _ = run(FakeMT5(utc_now=when), utc_now=when)
        self.assertEqual(res.status, C.VERIFIED)
        self.assertFalse(res.sessions_enabled)  # NY_CLOSE was +3h until 2026-11-01, EET +2h since 10-25
        self.assertIsNotNone(res.window_disagreement_utc)

    def test_single_candidate_confirms_dst_calendar(self):
        res = C.ClockResult(C.VERIFIED, "x")
        res.offset_seconds = 7200
        res.candidates = [BrokerClock.from_name("EET")]
        self.assertEqual(res.to_dict()["dst_calendar"]["status"], "VERIFIED")

    def test_no_live_tick(self):
        res, _ = run(FakeMT5(live=False))
        self.assertEqual(res.status, C.UNVERIFIED_NO_LIVE_TICK)
        self.assertFalse(res.sessions_enabled)
        self.assertIsNone(res.server_now_raw(UTC_NOW))

    def test_stale_tick_off_grid(self):
        res, _ = run(FakeMT5(tick_skew_s=-400))  # 6m40s behind: not on a 15-minute grid
        self.assertEqual(res.status, C.UNVERIFIED_STALE_TICK)

    def test_axis_mismatch(self):
        res, _ = run(FakeMT5(m1_lag_s=600))
        self.assertEqual(res.status, C.AXIS_MISMATCH)
        self.assertFalse(res.sessions_enabled)

    def test_stored_observations_narrow_candidates(self):
        st = Path(tempfile.mkdtemp()) / "clock.json"
        summer = dt.datetime(2026, 7, 1, 12, 0, 30, tzinfo=dt.timezone.utc)
        run(FakeMT5(utc_now=summer, offset_s=3 * 3600), utc_now=summer, state=st)
        res, _ = run(FakeMT5(), state=st)  # December +2h after July +3h
        desc = [c.describe() for c in res.candidates]
        self.assertNotIn(BrokerClock.fixed(2).describe(), desc)
        self.assertIn(BrokerClock.from_name("NY_CLOSE").describe(), desc)
        self.assertIn(BrokerClock.from_name("EET").describe(), desc)

    def test_contradiction(self):
        st = Path(tempfile.mkdtemp()) / "clock.json"
        run(FakeMT5(), state=st)  # +2h at this instant
        res, _ = run(FakeMT5(offset_s=5 * 3600), state=st)  # +5h at the same instant
        self.assertEqual(res.status, C.MISMATCH)

    def test_to_utc_only_where_candidates_agree(self):
        res, _ = run(FakeMT5())
        raw_dec = int(UTC_NOW.timestamp()) + 7200
        raw_jul = int(dt.datetime(2026, 7, 1, 12, tzinfo=dt.timezone.utc).timestamp()) + 3 * 3600
        utc, flags = res.to_utc(np.array([raw_dec, raw_jul]))
        self.assertEqual(utc[0].to_pydatetime(), UTC_NOW)
        self.assertTrue(str(utc[1]) == "NaT")
        self.assertEqual(list(flags), ["", "clock_unconfirmed"])

    def test_to_utc_unverified_gives_nothing(self):
        res, _ = run(FakeMT5(live=False))
        utc, flags = res.to_utc(np.array([1, 2]))
        self.assertTrue(all(str(u) == "NaT" for u in utc))
        self.assertEqual(list(flags), ["clock_unconfirmed"] * 2)


if __name__ == "__main__":
    unittest.main()
