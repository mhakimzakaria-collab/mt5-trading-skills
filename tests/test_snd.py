import unittest

import pandas as pd

from scalpkit.engines import snd
from tests.synth import Bars, pattern, random_walk


def zones(df, asof=None, params=None, symbol="SYN", tf="M15"):
    return snd.analyze(snd.prepare(df, symbol, tf, params), asof)


class TestPatternTypes(unittest.TestCase):
    def check(self, kind, side):
        b, ix = pattern(kind)
        z = zones(b.frame())
        self.assertEqual(len(z), 1, z)
        f = z[0]["formation"]
        self.assertEqual((f["pattern"], f["side"]), (kind, side))
        rows = b.rows
        base = [rows[i] for i in ix["base"]]
        first_out = rows[ix["leg_out"]]
        if side == "DEMAND":
            self.assertAlmostEqual(f["proximal"], max(max(r["open"], r["close"]) for r in base))
            self.assertAlmostEqual(f["distal"], min(min(r["low"] for r in base), first_out["low"]))
        else:
            self.assertAlmostEqual(f["proximal"], min(min(r["open"], r["close"]) for r in base))
            self.assertAlmostEqual(f["distal"], max(max(r["high"] for r in base), first_out["high"]))
        self.assertEqual(f["formation_time_raw"], rows[ix["base"][0]]["time_raw"])
        self.assertEqual(f["confirmation_time_raw"], first_out["time_raw"] + 900)
        roles = [c["role"] for c in f["source_candles"]]
        self.assertEqual(roles, ["leg_in", "base", "base", "leg_out"])
        self.assertGreaterEqual(f["departure_atr"], 2.0)
        self.assertLessEqual(f["width_atr"], 1.5)
        self.assertEqual(f["zone_id"], f"SYN-M15-{kind}-{rows[ix['base'][0]]['time_raw']}")

    def test_rbr(self):
        self.check("RBR", "DEMAND")

    def test_dbr(self):
        self.check("DBR", "DEMAND")

    def test_dbd(self):
        self.check("DBD", "SUPPLY")

    def test_rbd(self):
        self.check("RBD", "SUPPLY")


class TestRejections(unittest.TestCase):
    def test_base_too_long(self):
        self.assertEqual(zones(pattern("DBR", base_n=6)[0].frame()), [])

    def test_max_base_ok(self):
        self.assertEqual(len(zones(pattern("DBR", base_n=5)[0].frame())), 1)

    def test_weak_departure(self):
        self.assertEqual(zones(pattern("DBR", out_size=1.5)[0].frame()), [])

    def test_weak_leg_in(self):
        b = Bars()
        b.calm(40)
        b.leg(-1, 0.6)  # not a 1-ATR leg-in
        b.base(2)
        b.leg(1, 3.0)
        self.assertEqual(zones(b.frame()), [])

    def test_during_warmup(self):
        self.assertEqual(zones(pattern("DBR", warm=12)[0].frame()), [])

    def test_too_wide(self):
        b = Bars()
        b.calm(40)
        b.leg(-1, 2.0)
        b.base(1, rng=1.0, body=0.45)   # base candle (ratio .45)
        o = b.p
        b.bar(o, o + 3.1, o - 0.9, o + 3.0)  # leg-out with a deep low -> distal far below
        z = zones(b.frame())
        self.assertTrue(all(x["formation"]["width_atr"] <= 1.5 for x in z))


class TestConfirmationTiming(unittest.TestCase):
    def test_not_available_before_confirmation_close(self):
        b, ix = pattern("DBR")
        P = snd.prepare(b.frame(), "SYN", "M15")
        c = ix["leg_out"]
        self.assertEqual(snd.analyze(P, asof=c - 1), [])
        self.assertEqual(len(snd.analyze(P, asof=c)), 1)

    def test_two_bar_departure(self):
        b = Bars()
        b.calm(40)
        b.leg(-1, 2.0)
        b.base(2)
        b.leg(1, 1.4)   # leg candle but departure < 2 ATR
        c2 = b.leg(1, 1.4)
        z = zones(b.frame())
        self.assertEqual(len(z), 1)
        self.assertEqual(z[0]["formation"]["departure_bars"], 2)
        self.assertEqual(z[0]["formation"]["confirmation_candle_open_raw"], b.rows[c2]["time_raw"])

    def test_forming_candle_ignored(self):
        b = Bars()
        b.calm(40)
        b.leg(-1, 2.0)
        b.base(2)
        o = b.p
        b.bar(o, o + 3.1, o - 0.1, o + 3.0, closed=False)  # huge leg-out, still forming
        P = snd.prepare(b.frame(), "SYN", "M15")
        self.assertEqual(P.dropped_forming, 1)
        self.assertEqual(snd.analyze(P), [])
        b.rows[-1]["is_closed"] = True
        self.assertEqual(len(zones(b.frame())), 1)

    def test_missing_candles_break_pattern(self):
        b = Bars()
        b.calm(40)
        b.leg(-1, 2.0)
        b.base(2)
        b.gap(2 * 86400)  # unexplained 2-day hole midweek before the leg-out
        b.leg(1, 3.0)
        self.assertEqual(zones(b.frame()), [])

    def test_weekend_gap_does_not_break(self):
        import calendar, datetime as dt
        fri = calendar.timegm(dt.datetime(2026, 11, 6, 11, 0).timetuple())  # Friday, broker raw axis
        b = Bars(start=fri)
        b.calm(40)                     # ends 21:00
        b.leg(-1, 2.0)                 # 21:00
        b.base(2)                      # 21:15, 21:30
        b.t = calendar.timegm(dt.datetime(2026, 11, 9, 1, 0).timetuple())  # Monday 01:00 (normal weekend)
        b.leg(1, 3.0)
        z = zones(b.frame())
        self.assertEqual(len(z), 1)
        self.assertEqual(z[0]["formation"]["pattern"], "DBR")


class TestLifecycle(unittest.TestCase):
    def build(self):
        b, ix = pattern("DBR")
        f = zones(b.frame())[0]["formation"]
        return b, ix, f

    def test_fresh_then_success_then_retest_then_invalidated(self):
        b, ix, f = self.build()
        prox, dist, atr = f["proximal"], f["distal"], f["atr_ref"]
        b.move_to(prox + 0.9)
        o = b.p
        v1 = b.bar(o, o + 0.1, prox - 0.05, o - 0.3)          # visit 1 (touch proximal)
        b.bar(b.p, b.p + 1.6 * atr, b.p - 0.1, b.p + 1.5 * atr)  # reaction: +1 ATR target hit
        b.move_to(prox + 1.0)                                  # re-armed (closes >= prox+0.5 ATR)
        o = b.p
        v2 = b.bar(o, o + 0.1, prox - 0.1, prox + 0.1)        # visit 2 (closes inside: stays un-armed)
        o = b.p
        inv = b.bar(o, o + 0.1, dist - 0.5, dist - 0.2 * atr)  # close beyond distal -> invalidated
        z = zones(b.frame())[0]
        lc = z["lifecycle"]
        self.assertEqual(lc["status"], "INVALIDATED")
        self.assertEqual(lc["invalidation"]["reason"], "close_beyond_distal")
        self.assertEqual(lc["invalidation"]["time_raw"], b.rows[inv]["time_raw"])
        self.assertEqual(lc["retest_count"], 2)
        e1, e2 = lc["events"]
        self.assertEqual((e1["visit_time_raw"], e1["outcome"], e1["fresh_visit"]), (b.rows[v1]["time_raw"], "SUCCESS", True))
        self.assertEqual(e1["time_to_reaction_bars"], 1)
        self.assertGreaterEqual(e1["mfe_atr"], 1.0)
        self.assertEqual((e2["visit_time_raw"], e2["outcome"], e2["fresh_visit"]), (b.rows[v2]["time_raw"], "FAIL", False))
        self.assertFalse(z["score"]["active"])
        # as of the bar before invalidation the zone was still active and tested
        P = snd.prepare(b.frame(), "SYN", "M15")
        lc_before = snd.analyze(P, asof=inv - 1)[0]["lifecycle"]
        self.assertEqual(lc_before["status"], "ACTIVE_TESTED")
        self.assertEqual(lc_before["events"][1]["outcome"], "PENDING")

    def test_touch_without_rearm_is_same_visit(self):
        b, ix, f = self.build()
        prox = f["proximal"]
        b.move_to(prox + 0.9)
        for _ in range(3):  # hover at the proximal line without moving 0.5 ATR away
            o = b.p
            b.bar(o, o + 0.2, prox - 0.05, prox + 0.1)
        self.assertEqual(zones(b.frame())[0]["lifecycle"]["retest_count"], 1)

    def test_sweep_not_invalidation(self):
        b, ix, f = self.build()
        prox, dist = f["proximal"], f["distal"]
        b.move_to(prox + 0.9)
        o = b.p
        b.bar(o, o + 0.1, dist - 0.3, prox + 0.05)  # wick through distal, close back inside
        lc = zones(b.frame())[0]["lifecycle"]
        self.assertEqual(lc["sweeps_beyond_distal"], 1)
        self.assertNotEqual(lc["status"], "INVALIDATED")

    def test_expiry(self):
        b, ix, f = self.build()
        b.move_to(f["proximal"] + 5.0)
        b.calm(30)
        lc = zones(b.frame(), params={"max_age_bars": {"M15": 10}})[0]["lifecycle"]
        self.assertEqual((lc["status"], lc["invalidation"]["reason"]), ("EXPIRED", "max_age_bars"))

    def test_ambiguous_same_bar_counts_as_failure(self):
        b, ix, f = self.build()
        prox, dist, atr = f["proximal"], f["distal"], f["atr_ref"]
        b.move_to(prox + 0.9)
        o = b.p
        b.bar(o, o + 0.1, prox - 0.05, prox + 0.05)  # visit
        o = b.p
        b.bar(o, prox + 1.2 * atr, dist - 0.5, dist - 0.3 * atr)  # hits target AND closes beyond distal
        e = zones(b.frame())[0]["lifecycle"]["events"][0]
        self.assertEqual((e["outcome"], e["counts_as"]), ("AMBIGUOUS_SAME_BAR", "failure"))

    def test_timeout(self):
        b, ix, f = self.build()
        prox = f["proximal"]
        b.move_to(prox + 0.9)
        o = b.p
        b.bar(o, o + 0.1, prox - 0.05, prox + 0.2)
        for _ in range(25):  # drift sideways inside +-0.5 ATR
            o = b.p
            b.bar(o, prox + 0.6, prox + 0.1, prox + 0.3)
        e = zones(b.frame())[0]["lifecycle"]["events"][0]
        self.assertEqual(e["outcome"], "TIMEOUT")


class TestOverlapAndDuplicates(unittest.TestCase):
    def test_overlapping_zones_distinct(self):
        b, _ = pattern("DBR")
        b.move_to(b.rows[-1]["close"] - 1.0)
        b.calm(8)
        b.leg(-1, 2.0)
        b.base(2)
        b.leg(1, 3.0)
        z = zones(b.frame())
        self.assertGreaterEqual(len(z), 2)
        ids = [x["formation"]["zone_id"] for x in z]
        self.assertEqual(len(ids), len(set(ids)))
        bases = [c["time_raw"] for x in z for c in x["formation"]["source_candles"] if c["role"] == "base"]
        self.assertEqual(len(bases), len(set(bases)))  # no base candle belongs to two zones

    def test_deterministic(self):
        df = random_walk(400)
        self.assertEqual(zones(df), zones(df))

    def test_scale_invariance_atr_normalised(self):
        df = random_walk(400)
        big = df.copy()
        for k in ("open", "high", "low", "close"):
            big[k] = df[k] * 1000.0 + 5000.0
        a, c = zones(df), zones(big)
        self.assertGreater(len(a), 0)
        strip = lambda zz: [(x["formation"]["pattern"], x["formation"]["formation_time_raw"],
                             round(x["formation"]["width_atr"], 3), round(x["formation"]["departure_atr"], 3),
                             x["lifecycle"]["status"], x["lifecycle"]["retest_count"], round(x["score"]["total"], 1))
                            for x in zz]
        self.assertEqual(strip(a), strip(c))


class TestScore(unittest.TestCase):
    def test_breakdown_sums_and_bounds(self):
        for z in zones(random_walk(500)):
            s = z["score"]
            self.assertAlmostEqual(sum(v["points"] for v in s["breakdown"].values()), s["total"], places=1)
            self.assertTrue(0 <= s["total"] <= 100)
            self.assertIn("NOT a win probability", s["note"])

    def test_flatten_events(self):
        rows = snd.flatten_events(zones(random_walk(600)))
        self.assertTrue(rows)
        for k in ("symbol", "timeframe", "pattern", "visit_number", "outcome", "mfe_atr", "mae_atr",
                  "time_to_reaction_bars", "reaction_distance_atr", "session", "regime", "fresh_visit"):
            self.assertIn(k, rows[0])


if __name__ == "__main__":
    unittest.main()
