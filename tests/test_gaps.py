import calendar
import datetime as dt
import unittest

from scalpkit.core.gaps import classify_gap, segment_ids


def raw(y, mo, d, h=0, mi=0):
    """Broker wall-clock time written as if UTC (the MT5 raw axis)."""
    return calendar.timegm(dt.datetime(y, mo, d, h, mi).timetuple())


D1, H1, M15, M5 = 86400, 3600, 900, 300


class TestGapClassification(unittest.TestCase):
    def test_wti_sync_hole_is_unexplained(self):
        # live finding 2026-12-01: WTI D1 jumped from Fri 13 Nov to Tue 1 Dec
        self.assertEqual(classify_gap(raw(2026, 11, 13), raw(2026, 12, 1), D1), "UNEXPLAINED")

    def test_normal_weekend(self):
        self.assertEqual(classify_gap(raw(2026, 11, 27, 21, 35), raw(2026, 11, 30, 1, 0), M5), "WEEKEND")
        self.assertEqual(classify_gap(raw(2026, 11, 27), raw(2026, 11, 30), D1), "WEEKEND")

    def test_good_friday(self):
        self.assertEqual(classify_gap(raw(2026, 4, 2, 23, 45), raw(2026, 4, 6, 1, 0), M15), "HOLIDAY_EXTENDED_WEEKEND")
        self.assertEqual(classify_gap(raw(2026, 4, 2), raw(2026, 4, 6), D1), "HOLIDAY_EXTENDED_WEEKEND")

    def test_daily_session_break(self):
        self.assertEqual(classify_gap(raw(2026, 11, 30, 23), raw(2026, 12, 1, 1), H1), "SESSION_BREAK")

    def test_midweek_holiday(self):
        self.assertEqual(classify_gap(raw(2025, 12, 24), raw(2025, 12, 26), D1), "POSSIBLE_HOLIDAY")

    def test_thanksgiving_early_close_keeps_continuity(self):
        from scalpkit.core.gaps import CONTINUOUS
        k = classify_gap(raw(2026, 11, 26, 21), raw(2026, 11, 27, 1), H1)  # live XAUUSD H1
        self.assertEqual(k, "SHORT_CLOSURE")
        self.assertIn(k, CONTINUOUS)
        self.assertEqual(classify_gap(raw(2026, 11, 26, 10), raw(2026, 11, 26, 22), H1), "POSSIBLE_HOLIDAY")  # 11 h

    def test_long_intraday_hole(self):
        self.assertEqual(classify_gap(raw(2026, 11, 23, 10), raw(2026, 11, 26, 10), M15), "UNEXPLAINED")

    def test_xetra_christmas_closures_are_holidays_not_holes(self):
        # live GER40 D1: 23 Dec 2025 -> 29 Dec 2025 and 30 Dec 2025 -> 2 Jan 2026
        self.assertEqual(classify_gap(raw(2025, 12, 23), raw(2025, 12, 29), D1), "HOLIDAY_EXTENDED_WEEKEND")
        self.assertEqual(classify_gap(raw(2025, 12, 30), raw(2026, 1, 2), D1), "POSSIBLE_HOLIDAY")

    def test_recurring_daily_pause_learned_causally(self):
        from scalpkit.core.gaps import classify_series
        t = []
        for day in (2, 3, 4, 5, 6):  # Mon..Fri, GER40-like: trading 02:00..22:00, daily pause 23:00-01:00
            t += [raw(2026, 11, day, h) for h in range(2, 23)]
        kinds = [k for k in classify_series(t, H1) if k not in ("NONE",)]
        self.assertEqual(kinds, ["SHORT_CLOSURE", "SHORT_CLOSURE", "RECURRING_SESSION_BREAK",
                                 "RECURRING_SESSION_BREAK"])
        # prefix invariance of labels
        full = classify_series(t, H1)
        for n in range(1, len(t) + 1):
            self.assertEqual(classify_series(t[:n], H1), full[:n])

    def test_contiguous(self):
        self.assertEqual(classify_gap(raw(2026, 12, 1, 10), raw(2026, 12, 1, 10, 15), M15), "NONE")

    def test_segments_break_only_on_non_continuous(self):
        t = [raw(2026, 11, 27, 21, 30), raw(2026, 11, 27, 21, 45), raw(2026, 11, 30, 1, 0),  # weekend: same segment
             raw(2026, 11, 30, 1, 15), raw(2026, 12, 2, 1, 15), raw(2026, 12, 2, 1, 30)]   # 2-day hole: new segment
        self.assertEqual(segment_ids(t, M15).tolist(), [0, 0, 0, 0, 1, 1])


if __name__ == "__main__":
    unittest.main()
