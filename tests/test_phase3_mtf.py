"""Phase 3 no-look-ahead: replay / prefix invariance per engine, multi-timeframe alignment, scaling,
insufficient & stale data, confluence semantics."""

import copy
import unittest

import pandas as pd

from scalpkit.core.config import load_config
from scalpkit.engines import analysis, confluence, snd, snr, structure, volatility
from tests.synth import aggregate, mtf_frames, random_walk

SYM, TF = "SYN", "M15"


class TestEngineReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.df = random_walk(380, seed=13)
        cls.full = snd.prepare(cls.df, SYM, TF)

    def test_structure_every_candle(self):
        for t in range(0, self.full.n):
            pre = structure.analyze(snd.prepare(self.df.iloc[: t + 1], SYM, TF))
            self.assertEqual(pre, structure.analyze(self.full, asof=t), f"structure look-ahead at {t}")

    def test_levels_every_third_candle(self):
        for t in range(0, self.full.n, 3):
            pre = snr.detect_levels(snd.prepare(self.df.iloc[: t + 1], SYM, TF))
            self.assertEqual(pre, snr.detect_levels(self.full, asof=t), f"level look-ahead at {t}")

    def test_volatility_regime(self):
        tv = self.df["tick_volume"].to_numpy()
        for t in range(150, self.full.n, 7):
            pre = volatility.analyze(snd.prepare(self.df.iloc[: t + 1], SYM, TF), tv[: t + 1])
            self.assertEqual(pre, volatility.analyze(self.full, tv, asof=t))

    def test_level_formation_immutable(self):
        seen = {}
        for t in range(0, self.full.n, 4):
            for L in snr.detect_levels(self.full, asof=t):
                if L["level_id"] in seen:
                    self.assertEqual(seen[L["level_id"]], L["formation"])
                else:
                    seen[L["level_id"]] = L["formation"]
        self.assertTrue(seen)

    def test_structure_events_never_rewritten_once_final(self):
        final = {}
        for t in range(0, self.full.n, 5):
            for e in structure.analyze_degree(self.full, "external", asof=t)["events"]:
                key = (e["kind"], e["break_time_raw"])
                if e.get("acceptance", "FINAL") != "PENDING":
                    if key in final:
                        self.assertEqual(final[key], e)
                    else:
                        final[key] = e


def prefix_frames(full: dict, n_m5: int) -> dict:
    m5 = full["M5"].iloc[:n_m5].reset_index(drop=True)
    fr = {"M5": m5}
    for tf, sec in (("M15", 900), ("M30", 1800), ("H1", 3600), ("D1", 86400)):
        fr[tf] = aggregate(m5, sec)
    return fr


class TestMultiTimeframe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = load_config()
        cls.fr = mtf_frames(2600, seed=9)

    def test_cutoff_and_alignment_exclude_forming_htf(self):
        fr = prefix_frames(self.fr, 1203)  # ends mid-hour / mid-day
        T = analysis.cutoff_time(fr)
        A = analysis.align(fr, T)
        for tf, sec in analysis.TF_SECONDS.items():
            if tf in A and A[tf] is not None and not A[tf].empty:
                self.assertTrue(((A[tf]["time_raw"] + sec) <= T).all(), tf)
        self.assertLess(len(A["H1"]), len(fr["H1"]))  # the forming H1 candle was dropped

    def test_future_htf_values_do_not_change_result(self):
        fr = prefix_frames(self.fr, 1203)
        T = analysis.cutoff_time(fr)
        a, _ = analysis.run_symbol(SYM, fr, self.cfg, T=T)
        fr2 = copy.deepcopy(fr)
        for tf in ("H1", "D1", "M30"):
            fr2[tf].loc[fr2[tf].index[-1], "high"] += 500.0  # forming candle (not closed at T)
            fr2[tf].loc[fr2[tf].index[-1], "close"] += 400.0
        b, _ = analysis.run_symbol(SYM, fr2, self.cfg, T=T)
        self.assertEqual(a["result_hash"], b["result_hash"])

    def test_full_analysis_prefix_invariance(self):
        for n in (900, 1400, 2001, 2600):
            pre = prefix_frames(self.fr, n)
            T = analysis.cutoff_time(pre)
            a, _ = analysis.run_symbol(SYM, pre, self.cfg, T=T)
            b, _ = analysis.run_symbol(SYM, self.fr, self.cfg, T=T)  # full data, same analysis time
            self.assertEqual(a, b, f"multi-timeframe look-ahead with {n} M5 candles")

    def test_scaling_invariance(self):
        fr = prefix_frames(self.fr, 1800)
        big = {}
        for tf, f in fr.items():
            g = f.copy()
            for k in ("open", "high", "low", "close"):
                g[k] = f[k] * 1000.0 + 7000.0
            big[tf] = g
        a, _ = analysis.run_symbol(SYM, fr, self.cfg)
        b, _ = analysis.run_symbol(SYM, big, self.cfg)
        sig = lambda r: (r["mtf"]["structure_by_tf"], r["mtf"]["regime_by_tf"],
                         [(L["level_id"], L["lifecycle"]["status"], L["lifecycle"]["reaction_count"]) for L in r["levels"]],
                         [(z["formation"]["zone_id"], z["lifecycle"]["status"]) for z in r["zones"]],
                         [(g["group_id"], len(g["member_zone_ids"])) for g in r["zone_groups"]],
                         [(s["group_id"], s["setup_state"], round(s["confluence_score"], 1)) for s in r["setups"]],
                         {tf: [e["kind"] for e in r["structure"][tf]["external"]["events"]] for tf in r["structure"]})
        self.assertEqual(sig(a), sig(b))

    def test_conflicts_reported_not_forced(self):
        s = analysis.mtf_summary({"D1": {"structure": "BEARISH"}, "H1": {"structure": "BULLISH"},
                                  "M15": {"structure": "BULLISH"}, "M5": {"structure": "BEARISH"}}, {})
        self.assertIn("D1 BEARISH vs H1 BULLISH", s["conflicts"])
        self.assertEqual(s["alignment"], "CONFLICTING")

    def test_insufficient_and_stale(self):
        fr = prefix_frames(self.fr, 1500)
        empty = dict(fr, M5=fr["M5"].iloc[0:0])
        res, _ = analysis.run_symbol(SYM, empty, self.cfg)
        self.assertEqual(res["status"], "INSUFFICIENT_DATA")
        stale = dict(fr)
        stale["H1"] = fr["H1"].iloc[:40]  # H1 history stops days before T
        res2, _ = analysis.run_symbol(SYM, stale, self.cfg)
        self.assertTrue(res2["data_quality"]["H1"]["stale"])
        self.assertFalse(res2["data_quality"]["M15"]["stale"])

    def test_result_shape_for_future_phases(self):
        res, _ = analysis.run_symbol(SYM, prefix_frames(self.fr, 2000), self.cfg)
        self.assertEqual(res["mode"], "MARKET_INTELLIGENCE")
        for s in res["setups"]:
            self.assertIsNone(s["recommendation"])
            self.assertIn("references_for_phase4", s)
            self.assertIn("NOT a win probability", s["note"])
        self.assertIn("Asset Behaviour Score", res["scores_note"])


def _group(side="DEMAND", lo=100.0, hi=101.0, score=60.0, zid="Z1"):
    return {"group_id": "G1", "side": side, "envelope": {"low": lo, "high": hi},
            "proximal": hi if side == "DEMAND" else lo, "distal": lo if side == "DEMAND" else hi,
            "member_zone_ids": [zid], "best_score": score, "confluence_count": 1}


def _zone(visit_times):
    return {"lifecycle": {"events": [{"visit_time_raw": v} for v in visit_times]}}


class TestConfluence(unittest.TestCase):
    T = 1_000_000 * 900

    def test_zone_alone_is_never_a_trade(self):
        s = confluence.assess([_group()], [], {"Z1": _zone([])}, [], {}, {}, price=102.0, asof_raw=self.T,
                              atr_setup=1.0, spread_status=None)[0]
        self.assertEqual(s["setup_state"], "POTENTIAL_SETUP")
        self.assertIsNone(s["recommendation"])
        far = confluence.assess([_group()], [], {"Z1": _zone([])}, [], {}, {}, price=110.0, asof_raw=self.T,
                                atr_setup=1.0, spread_status=None)[0]
        self.assertEqual(far["setup_state"], "NOT_NEAR")

    def test_tap_then_ltf_confirmation(self):
        tap = self.T - 2 * 900
        st_none = {}
        a = confluence.assess([_group()], [], {"Z1": _zone([tap])}, [], st_none, {}, 101.2, self.T, 1.0, None)[0]
        self.assertEqual(a["setup_state"], "TAPPED_AWAITING_CONFIRMATION")
        st = {"M5": {"external": {"events": [{"kind": "CHOCH_UP", "break_time_raw": tap + 600, "acceptance": "ACCEPTED"}]},
                     "internal": {"events": []}}}
        b = confluence.assess([_group()], [], {"Z1": _zone([tap])}, [], st, {}, 101.2, self.T, 1.0, None)[0]
        self.assertEqual(b["setup_state"], "CONFIRMED_SETUP")
        self.assertEqual(b["breakdown"]["ltf_confirmation"]["value"], 1.0)
        rej = copy.deepcopy(st)
        rej["M5"]["external"]["events"][0]["acceptance"] = "REJECTED"
        c = confluence.assess([_group()], [], {"Z1": _zone([tap])}, [], rej, {}, 101.2, self.T, 1.0, None)[0]
        self.assertEqual(c["setup_state"], "TAPPED_AWAITING_CONFIRMATION")
        late = confluence.assess([_group()], [], {"Z1": _zone([tap])}, [], st, {}, 103.5, self.T, 1.0, None)[0]
        self.assertEqual((late["setup_state"], late["entry_window"]), ("CONFIRMED_PRICE_DEPARTED", "DEPARTED"))

    def test_levels_not_double_counted(self):
        L = lambda i, s: {"level_id": f"L{i}", "source": "SWING_CLUSTER", "strength": {"total": s},
                          "formation": {"band_low": 100.8, "band_high": 101.0},
                          "lifecycle": {"role": "SUPPORT", "status": "INTACT", "retests": 0, "events": []}}
        one = confluence.assess([_group()], [], {"Z1": _zone([])}, [L(1, 80)], {}, {}, 102.0, self.T, 1.0, None)[0]
        many = confluence.assess([_group()], [], {"Z1": _zone([])}, [L(1, 80), L(2, 80), L(3, 80)], {}, {},
                                 102.0, self.T, 1.0, None)[0]
        self.assertEqual(one["breakdown"]["level_confluence"], many["breakdown"]["level_confluence"])
        self.assertLessEqual(many["breakdown"]["level_confluence"]["value"], 1.0)

    def test_htf_opposite_is_a_conflict(self):
        st = {"H1": {"structure": "BEARISH"}, "D1": {"structure": "BEARISH"}}
        s = confluence.assess([_group()], [], {"Z1": _zone([])}, [], st, {}, 102.0, self.T, 1.0, None)[0]
        self.assertEqual(s["breakdown"]["htf_structure"]["value"], 0.0)
        self.assertTrue(any("H1 structure opposite" in c for c in s["conflicts"]))
        self.assertTrue(any("D1 structure opposite" in c for c in s["conflicts"]))


if __name__ == "__main__":
    unittest.main()
