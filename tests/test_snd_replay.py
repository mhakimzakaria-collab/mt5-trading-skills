"""Strict no-look-ahead tests: candle-by-candle replay and prefix invariance."""

import unittest

from scalpkit.engines import snd
from tests.synth import random_walk

SYM, TF = "SYN", "M15"


class TestPrefixInvariance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.df = random_walk(420, seed=11)
        cls.full = snd.prepare(cls.df, SYM, TF)
        cls.n = cls.full.n

    def test_series_produces_zones_and_events(self):
        z = snd.analyze(self.full)
        self.assertGreater(len(z), 3)
        self.assertGreater(sum(len(x["lifecycle"]["events"]) for x in z), 3)

    def test_atr_is_causal(self):
        for t in range(40, self.n, 37):
            pre = snd.prepare(self.df.iloc[: t + 1], SYM, TF)
            self.assertEqual(list(pre.atr[-5:]), list(self.full.atr[t - 4: t + 1]))

    def test_replay_every_candle_matches_prefix(self):
        """At every candle t: analysis on data[:t+1] == analysis on the full series as of t."""
        for t in range(0, self.n):
            pre = snd.analyze(snd.prepare(self.df.iloc[: t + 1], SYM, TF))
            full = snd.analyze(self.full, asof=t)
            self.assertEqual(pre, full, f"look-ahead difference at candle {t}")

    def test_no_zone_before_confirmation_close(self):
        for z in snd.analyze(self.full):
            c_open = z["formation"]["confirmation_candle_open_raw"]
            c_idx = int((self.full.t == c_open).nonzero()[0][0])
            ids_before = [x["formation"]["zone_id"] for x in snd.analyze(self.full, asof=c_idx - 1)]
            self.assertNotIn(z["formation"]["zone_id"], ids_before)
            ids_at = [x["formation"]["zone_id"] for x in snd.analyze(self.full, asof=c_idx)]
            self.assertIn(z["formation"]["zone_id"], ids_at)

    def test_formation_properties_immutable(self):
        """Once confirmed, a zone's formation record is identical at every later analysis time."""
        first_seen = {}
        for t in range(0, self.n, 3):
            for z in snd.analyze(self.full, asof=t):
                zid = z["formation"]["zone_id"]
                if zid in first_seen:
                    self.assertEqual(first_seen[zid], z["formation"], f"{zid} changed at {t}")
                else:
                    first_seen[zid] = z["formation"]

    def test_resolved_events_never_change(self):
        resolved = {}
        for t in range(0, self.n, 2):
            for z in snd.analyze(self.full, asof=t):
                for e in z["lifecycle"]["events"]:
                    key = (e["zone_id"], e["visit_number"])
                    if e["outcome"] != "PENDING":
                        if key in resolved:
                            self.assertEqual(resolved[key], e)
                        else:
                            resolved[key] = e
        self.assertTrue(resolved)

    def test_appending_future_candles_keeps_past_results(self):
        cut = self.n // 2
        before = snd.analyze(snd.prepare(self.df.iloc[: cut + 1], SYM, TF))
        after_asof_cut = snd.analyze(snd.prepare(self.df, SYM, TF), asof=cut)
        self.assertEqual(before, after_asof_cut)


if __name__ == "__main__":
    unittest.main()
