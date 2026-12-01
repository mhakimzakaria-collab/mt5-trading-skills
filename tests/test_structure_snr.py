import copy
import unittest

import numpy as np
import pandas as pd

from scalpkit.mt5base.swings_ref import compute_swings
from scalpkit.engines import snd, snr, structure, swings, volatility, zone_groups
from tests.synth import Bars, random_walk, zigzag


def prep(b_or_df, tf="M15"):
    df = b_or_df.frame() if isinstance(b_or_df, Bars) else b_or_df
    return snd.prepare(df, "SYN", tf)


class TestSwings(unittest.TestCase):
    def test_matches_pipeline_rule_and_confirmation_row(self):
        df = random_walk(400, seed=21)
        P = prep(df)
        for k in (2, 3, 5):
            mine_h = {s["confirm_index"] for s in swings.confirmed_swings(P, k) if s["type"] == "HIGH"}
            mine_l = {s["confirm_index"] for s in swings.confirmed_swings(P, k) if s["type"] == "LOW"}
            fr = pd.DataFrame({"high": P.h, "low": P.l, "time_raw": P.t, "segment_id": P.seg, "usable": True})
            ref = compute_swings(fr, k)
            self.assertEqual(mine_h, set(np.where(ref["swing_high_confirmed"].astype(bool))[0]), k)
            self.assertEqual(mine_l, set(np.where(ref["swing_low_confirmed"].astype(bool))[0]), k)

    def test_not_available_before_k_candles_close(self):
        P = prep(random_walk(300, seed=4))
        for s in swings.confirmed_swings(P, 3):
            j = s["confirm_index"]
            self.assertNotIn((s["type"], s["pivot_index"]),
                             {(x["type"], x["pivot_index"]) for x in swings.confirmed_swings(P, 3, upto=j - 1)})
            self.assertEqual(s["confirmation_time_raw"], int(P.t[j]) + 900)


class TestStructure(unittest.TestCase):
    def uptrend(self):
        return zigzag([106, 102, 110, 106, 114, 110, 118])

    def test_hh_hl_bullish_with_bos(self):
        ext = structure.analyze_degree(prep(self.uptrend()), "external")
        self.assertEqual(ext["sequence_bias"], "BULLISH")
        self.assertEqual(ext["break_state"], "BULLISH")
        labels = [s.get("label") for s in ext["swings"]]
        self.assertIn("HH", labels)
        self.assertIn("HL", labels)
        self.assertGreaterEqual(ext["counts"]["BOS_UP"], 1)
        closes = [e for e in ext["events"] if e["confirmation"] == "CANDLE_CLOSE"]
        self.assertTrue(all(e["significance"] in ("SIGNIFICANT", "PROVISIONAL", "FAILED") for e in closes))
        self.assertTrue(all(e["significant"] == (e["significance"] == "SIGNIFICANT") for e in closes))
        inn = structure.analyze_degree(prep(self.uptrend()), "internal")
        self.assertTrue(all(e["significance"] in ("MINOR", "WICK_ONLY") for e in inn["events"]))

    def test_close_break_against_trend_is_choch(self):
        b = self.uptrend()
        b.move_to(100)
        ext = structure.analyze_degree(prep(b), "external")
        kinds = [e["kind"] for e in ext["events"] if e["confirmation"] == "CANDLE_CLOSE"]
        self.assertIn("CHOCH_DOWN", kinds)
        self.assertLess(kinds.index("BOS_UP"), kinds.index("CHOCH_DOWN"))
        self.assertEqual(ext["break_state"], "BEARISH")

    def test_wick_only_is_sweep_not_choch_then_close_breaks(self):
        b = self.uptrend()
        P = prep(b)
        ext = structure.analyze_degree(P, "external")
        last_low = [s for s in ext["swings"] if s["type"] == "LOW"][-1]["price"]
        o = b.p
        b.bar(o, o + 0.1, last_low - 0.5, last_low + 0.5)          # wick below swing low, close back above
        ext2 = structure.analyze_degree(prep(b), "external")
        new = [e for e in ext2["events"] if e not in ext["events"]]
        self.assertEqual([e["kind"] for e in new], ["LIQUIDITY_SWEEP_LOW"])
        self.assertEqual(new[0]["confirmation"], "WICK_ONLY")
        self.assertEqual(ext2["break_state"], "BULLISH")
        o = b.p
        b.bar(o, o + 0.1, last_low - 1.0, last_low - 0.6)          # close below by > 0.1 ATR
        ext3 = structure.analyze_degree(prep(b), "external")
        self.assertEqual(ext3["events"][-1]["kind"], "CHOCH_DOWN")
        self.assertEqual(ext3["events"][-1]["confirmation"], "CANDLE_CLOSE")

    def test_rejected_break_reverts_state(self):
        b = self.uptrend()
        ext = structure.analyze_degree(prep(b), "external")
        last_low = [s for s in ext["swings"] if s["type"] == "LOW"][-1]["price"]
        o = b.p
        b.bar(o, o + 0.1, last_low - 1.0, last_low - 0.6)          # CHoCH down
        o = b.p
        b.bar(o, last_low + 1.2, o - 0.1, last_low + 1.0)          # next close back above -> rejected
        ext2 = structure.analyze_degree(prep(b), "external")
        ch = [e for e in ext2["events"] if e["kind"] == "CHOCH_DOWN"][-1]
        self.assertEqual(ch["acceptance"], "REJECTED")
        self.assertEqual(ch["significance"], "FAILED")
        self.assertEqual(ext2["break_state"], "BULLISH")

    def test_minor_wiggles_not_significant(self):
        b = Bars()
        b.calm(40)
        for _ in range(12):
            b.move_to(b.p + 1.0, step=0.5)
            b.move_to(b.p - 1.0, step=0.5)
        res = structure.analyze(prep(b))
        sig = [e for e in res["external"]["events"] if e["confirmation"] == "CANDLE_CLOSE"]
        self.assertLessEqual(len(sig), 1)
        self.assertGreater(len(res["internal"]["swings"]), len(res["external"]["swings"]))


class TestLevels(unittest.TestCase):
    def double_bottom(self):
        b = zigzag([104, 100.8])
        b.touch_low(100.0)
        b.move_to(105)
        b.move_to(100.8)
        b.touch_low(100.05)
        b.move_to(106)
        return b

    def test_level_confirmed_only_at_second_pivot(self):
        b = self.double_bottom()
        P = prep(b)
        lv = [L for L in snr.detect_levels(P) if L["formation"]["origin"] == "SUPPORT_ORIGIN"]
        self.assertEqual(len(lv), 1)
        L = lv[0]
        m1, m2 = L["formation"]["member_pivots"]
        self.assertEqual(L["formation"]["confirmation_time_raw"], m2["confirmation_time_raw"])
        conf_idx = int(np.where(P.t == L["formation"]["confirmation_time_raw"] - 900)[0][0])
        ids_before = [x["level_id"] for x in snr.detect_levels(P, asof=conf_idx - 1)]
        self.assertNotIn(L["level_id"], ids_before)
        self.assertEqual(L["lifecycle"]["role"], "SUPPORT")
        self.assertIn("candle", m1)

    def _level(self, b):
        return [L for L in snr.detect_levels(prep(b)) if L["formation"]["origin"] == "SUPPORT_ORIGIN"][0]

    def test_break_retest_flip(self):
        b = self.double_bottom()
        lo = self._level(b)["formation"]["band_low"]
        b.move_to(lo - 2.0)
        b.move_to(lo - 0.5)
        o = b.p
        b.bar(o, lo + 0.05, o - 0.1, lo - 0.3)  # back up into the band from below, close below
        L = self._level(b)
        kinds = [e["kind"] for e in L["lifecycle"]["events"]]
        self.assertIn("BREAK", kinds)
        self.assertIn("RETEST", kinds)
        self.assertEqual(L["lifecycle"]["status"], "FLIPPED")
        self.assertEqual(L["lifecycle"]["role"], "RESISTANCE")

    def test_false_breakout(self):
        b = self.double_bottom()
        lo, hi = (lambda f: (f["band_low"], f["band_high"]))(self._level(b)["formation"])
        b.move_to(hi + 0.5)
        o = b.p
        b.bar(o, o + 0.1, lo - 0.8, lo - 0.6)    # close break
        o = b.p
        b.bar(o, hi + 0.5, o - 0.1, hi + 0.3)    # back above next candle
        L = self._level(b)
        kinds = [e["kind"] for e in L["lifecycle"]["events"]]
        self.assertIn("FALSE_BREAKOUT", kinds)
        self.assertEqual(L["lifecycle"]["status"], "INTACT")
        brk = [e for e in L["lifecycle"]["events"] if e["kind"] == "BREAK"][-1]
        self.assertEqual(brk["acceptance"], "REJECTED")

    def test_wick_sweep_is_not_break(self):
        b = self.double_bottom()
        lo, hi = (lambda f: (f["band_low"], f["band_high"]))(self._level(b)["formation"])
        b.move_to(hi + 0.5)
        o = b.p
        b.bar(o, o + 0.1, lo - 0.6, lo + 0.05)   # wick far below, close back inside
        L = self._level(b)
        kinds = [e["kind"] for e in L["lifecycle"]["events"]]
        self.assertIn("SWEEP_RECLAIM", kinds)
        self.assertNotIn("BREAK", kinds)
        self.assertEqual(L["lifecycle"]["status"], "INTACT")

    def test_daily_levels_use_only_closed_d1(self):
        from tests.synth import mtf_frames
        fr = mtf_frames(900, seed=8)
        m15 = fr["M15"][fr["M15"]["is_closed"]]
        P = prep(m15)
        T = int(P.t[-1]) + 900
        lv = snr.daily_levels(fr["D1"], P)
        src = lv[0]["formation"]["source_candle"]
        self.assertLessEqual(src["time_raw"] + 86400, T)
        d1 = fr["D1"].copy()
        d1.loc[d1.index[-1], "high"] += 999  # forming / later D1 candle must not matter
        if int(d1.iloc[-1]["time_raw"]) + 86400 > T:
            self.assertEqual(snr.daily_levels(d1, P), lv)

    def test_session_levels_require_verified_utc(self):
        self.assertEqual(snr.session_levels(prep(random_walk(200)))["status"], "UNAVAILABLE_CLOCK_UNVERIFIED")


class TestGapAssistedDeparture(unittest.TestCase):
    def build(self, gap_price):
        import calendar
        import datetime as dt
        b = Bars(start=calendar.timegm(dt.datetime(2026, 11, 6, 11, 0).timetuple()))
        b.calm(40)
        b.leg(-1, 2.0)
        b.base(2)
        b.t = calendar.timegm(dt.datetime(2026, 11, 9, 1, 0).timetuple())  # Monday open after the weekend
        p = b.p
        b.bar(p + gap_price, p + gap_price + 1.2, p + gap_price - 0.1, p + gap_price + 1.0)
        return b

    def zone(self, b, policy="discount"):
        z = snd.analyze(snd.prepare(b.frame(), "SYN", "M15", {"gap_assisted_departure": policy}))
        return z[0] if z else None

    def test_weekend_gap_assisted_is_classified_and_discounted(self):
        z = self.zone(self.build(2.0))
        g = z["formation"]["departure_gap"]
        self.assertEqual(g["classification"], "WEEKEND_GAP_ASSISTED")
        self.assertGreater(g["gap_contribution_atr"], 1.5)
        self.assertFalse(g["meets_min_without_gap"])
        allow = self.zone(self.build(2.0), "allow")
        self.assertLess(z["score"]["breakdown"]["departure"]["points"], allow["score"]["breakdown"]["departure"]["points"])
        self.assertEqual(z["formation"]["departure_atr"], allow["formation"]["departure_atr"])

    def test_reject_policy(self):
        self.assertIsNone(self.zone(self.build(2.0), "reject"))

    def test_weekend_without_price_gap(self):
        z = self.zone(self.build(0.0))
        if z is not None:
            self.assertEqual(z["formation"]["departure_gap"]["classification"], "WEEKEND_GAP_NO_PRICE_GAP")

    def test_every_gap_kind_has_a_departure_label(self):
        from scalpkit.core.gaps import CONTINUOUS
        P = snd.prepare(random_walk(60), "SYN", "M15")
        for kind in sorted(CONTINUOUS | {"POSSIBLE_HOLIDAY", "UNEXPLAINED"}):
            if kind == "NONE":
                continue
            P.gap_kind[45] = kind
            g = snd._departure_gap(P, 44, 46, 1, 1.0)
            self.assertTrue(g["classification"].endswith(("_ASSISTED", "_NO_PRICE_GAP")), kind)
            P.gap_kind[45] = "NONE"

    def test_continuous_departure(self):
        from tests.synth import pattern
        b, _ = pattern("DBR")
        z = snd.analyze(snd.prepare(b.frame(), "SYN", "M15"))[0]
        self.assertEqual(z["formation"]["departure_gap"]["classification"], "CONTINUOUS")


def _z(zid, side, lo, hi, tf="M15", status="ACTIVE_FRESH", score=60.0, atr=1.0, t=0):
    prox, dist = (hi, lo) if side == "DEMAND" else (lo, hi)
    return {"formation": {"zone_id": zid, "side": side, "proximal": prox, "distal": dist, "timeframe": tf,
                          "pattern": "DBR" if side == "DEMAND" else "RBD", "atr_ref": atr, "confirmation_time_raw": t},
            "lifecycle": {"status": status, "freshness": "FRESH" if status == "ACTIVE_FRESH" else "TESTED", "events": []},
            "score": {"total": score}}


class TestZoneGroups(unittest.TestCase):
    def setUp(self):
        self.zs = [_z("A", "DEMAND", 100.0, 101.0, "H1", score=55), _z("B", "DEMAND", 100.5, 100.8, "M15", score=70),
                   _z("C", "DEMAND", 101.2, 101.5, "M5"), _z("D", "DEMAND", 105.0, 106.0),
                   _z("E", "SUPPLY", 100.6, 101.2), _z("X", "DEMAND", 90, 91, status="INVALIDATED")]

    def test_grouping_nested_adjacent_and_congestion(self):
        before = copy.deepcopy(self.zs)
        g = zone_groups.group_zones(self.zs)
        self.assertEqual(self.zs, before)  # non-destructive
        dem = [x for x in g["groups"] if x["side"] == "DEMAND"]
        self.assertEqual(sorted(len(x["member_zone_ids"]) for x in dem), [1, 3])
        big = [x for x in dem if len(x["member_zone_ids"]) == 3][0]
        self.assertEqual(big["anchor_zone_id"], "A")  # highest timeframe
        self.assertEqual(big["confluence_count"], 3)
        rel = {(r["a"], r["b"]): r["relation"] for r in big["relations"]}
        self.assertEqual(rel[("A", "B")], "NESTED")
        self.assertEqual(rel[("A", "C")], "ADJACENT")
        self.assertEqual(len(g["congestion"]), 1)
        self.assertNotIn("X", [i for x in g["groups"] for i in x["member_zone_ids"]])
        self.assertTrue(all(x["side"] in ("DEMAND", "SUPPLY") for x in g["groups"]))
        sup = [x for x in g["groups"] if x["side"] == "SUPPLY"]
        self.assertEqual(sup[0]["member_zone_ids"], ["E"])  # opposing zones never merged

    def test_deterministic_ids(self):
        a = zone_groups.group_zones(self.zs)
        b = zone_groups.group_zones(list(reversed(self.zs)))
        self.assertEqual([x["group_id"] for x in a["groups"]], [x["group_id"] for x in b["groups"]])


class TestVolatility(unittest.TestCase):
    q = volatility.DEFAULTS

    def row(self, atr=1.0, ratio=1.0, adx=22.0, bbp=0.5):
        return {"atr": atr, "atr_ratio": ratio, "adx": adx, "bbw_percentile": bbp}

    def test_regimes(self):
        c = lambda **k: volatility.classify_row(self.row(**{x: v for x, v in k.items() if x != "rng"}), k.get("rng", 1.0), self.q)["regime"]
        self.assertEqual(c(ratio=2.2), "EXCESSIVE_VOLATILITY")
        self.assertEqual(c(rng=3.5), "EXCESSIVE_VOLATILITY")
        self.assertEqual(c(ratio=0.7, bbp=0.1), "COMPRESSION")
        self.assertEqual(c(ratio=1.4), "EXPANSION")
        self.assertEqual(c(adx=30), "TRENDING")
        self.assertEqual(c(adx=15), "RANGING")
        self.assertEqual(c(adx=22), "TRANSITION")
        self.assertEqual(c(adx=float("nan")), "INSUFFICIENT_DATA")

    def test_tick_volume_anomaly_and_insufficient(self):
        tv = np.full(200, 100.0) * (1 + 0.1 * np.sin(np.arange(200)))
        tv[150] = 5000
        seg = np.zeros(200, dtype=int)
        self.assertGreater(volatility.tick_volume_z(tv, seg, 150, 96), 3)
        self.assertIsNone(volatility.tick_volume_z(tv, seg, 50, 96))
        seg[120:] = 1
        self.assertIsNone(volatility.tick_volume_z(tv, seg, 150, 96))  # window would span a break

    def test_spread_assessment(self):
        t = np.arange(0, 3600 * 24 * 3, 900) + 1796000000 // 86400 * 86400
        sp = np.full(len(t), 10)
        a = volatility.spread_assessment(sp, t, [], 0.01, 0.30, int(t[-1]), {"M5": 1.0})
        self.assertEqual(a["status"], "INSUFFICIENT_DATA")  # 12 obs per hour < 20
        t2 = np.arange(0, 3600 * 24 * 6, 900) + 1796000000 // 86400 * 86400
        a2 = volatility.spread_assessment(np.full(len(t2), 10), t2, [], 0.01, 0.30, int(t2[-1]), {"M5": 1.0})
        self.assertEqual(a2["status"], "SPIKE")
        a3 = volatility.spread_assessment(np.full(len(t2), 10), t2, [], 0.01, 0.11, int(t2[-1]), {"M5": 1.0})
        self.assertEqual(a3["status"], "NORMAL")
        a4 = volatility.spread_assessment(np.full(len(t2), 10), t2, [], 0.01, None, int(t2[-1]), {"M5": 1.0})
        self.assertEqual(a4["status"], "NO_LIVE_QUOTE")


if __name__ == "__main__":
    unittest.main()
