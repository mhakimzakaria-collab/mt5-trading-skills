import unittest

import pandas as pd

from scalpkit.adapter.candles import basic_checks, mark_closed


def frame(times, o=1.0, h=2.0, l=0.5, c=1.5):
    n = len(times)
    return pd.DataFrame({"time_raw": times, "open": [o] * n, "high": [h] * n, "low": [l] * n, "close": [c] * n,
                         "tick_volume": [1] * n, "spread": [1] * n, "real_volume": [0] * n})


class TestClosedFlags(unittest.TestCase):
    def test_forming_bar_with_server_time(self):
        df = mark_closed(frame([0, 60, 120]), "M1", server_now_raw=150)
        self.assertEqual(df["is_closed"].tolist(), [True, True, False])
        self.assertEqual(df.attrs["closed_basis"], "server_now")

    def test_boundary_is_closed(self):
        df = mark_closed(frame([0, 60, 120]), "M1", server_now_raw=180)
        self.assertEqual(df["is_closed"].tolist(), [True, True, True])

    def test_unknown_server_time_assumes_forming(self):
        df = mark_closed(frame([0, 60, 120]), "M1", server_now_raw=None)
        self.assertEqual(df["is_closed"].tolist(), [True, True, False])
        self.assertEqual(df.attrs["closed_basis"], "assumed_forming")

    def test_sorts(self):
        df = mark_closed(frame([120, 0, 60]), "M1", server_now_raw=1000)
        self.assertEqual(df["time_raw"].tolist(), [0, 60, 120])


class TestChecks(unittest.TestCase):
    def test_clean(self):
        c = basic_checks(mark_closed(frame([0, 60, 120]), "M1", 1000), "M1")
        self.assertEqual((c["issues"], c["closed_bars"], c["largest_gap_bars"]), ([], 3, 0))

    def test_invalid_ohlc(self):
        df = mark_closed(frame([0, 60], h=1.0, c=1.5), "M1", 1000)  # high < close
        self.assertIn("invalid_ohlc:2", basic_checks(df, "M1")["issues"])

    def test_gap_and_misaligned(self):
        df = mark_closed(frame([0, 300, 330]), "M1", 1000)
        c = basic_checks(df, "M1")
        self.assertEqual(c["largest_gap_bars"], 4)
        self.assertIn("misaligned_time", c["issues"])


if __name__ == "__main__":
    unittest.main()
