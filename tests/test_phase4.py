"""Phase 4: entry / stop / targets / money / eligibility / lifecycle / score / modes / replay."""

import copy
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from scalpkit.core.config import load_config
from scalpkit.decision import account, lifecycle, score
from scalpkit.decision.plan import _round, build_plan
from scalpkit.engines import analysis, plan_runner, snd
from tests.synth import Bars

FAMS = ("zone_quality", "level_confluence", "htf_structure", "liquidity", "ltf_confirmation", "setup_structure", "volatility")


def make(side="DEMAND", core=(100.0, 101.0), distal=99.5, price=101.1, state="CONFIRMED_SETUP", atr=1.0,
         targets=((104.0, "RESISTANCE"),), spread=0.02, spec=None, quote_age=1, fam=0.8, mode="MARKET_INTELLIGENCE",
         cfg=None, account_ctx=None, swings=()):
    cfg = cfg or load_config()
    d = 1 if side == "DEMAND" else -1
    b = Bars(price=price)
    b.calm(60)
    P = {"M15": snd.prepare(b.frame(), "SYN", "M15")}
    T = int(P["M15"].t[-1]) + 900
    tap, conf = T - 1800, T - 1200
    prox = core[1] if d == 1 else core[0]
    zone = {"formation": {"zone_id": "Z1", "side": side, "proximal": prox, "distal": distal, "timeframe": "M15",
                          "pattern": "DBR" if d == 1 else "RBD", "width_atr": abs(prox - distal), "departure_atr": 3.0,
                          "confirmation_time_raw": T - 9000, "source_candles": []},
            "lifecycle": {"events": [{"visit_time_raw": tap}], "status": "ACTIVE_TESTED", "freshness": "TESTED"},
            "score": {"total": 70.0, "active": True}}
    g = {"group_id": "G1", "side": side, "envelope": {"low": min(core[0], distal), "high": max(core[1], distal)},
         "core": {"low": core[0], "high": core[1]}, "proximal": prox, "distal": distal, "anchor_zone_id": "Z1",
         "member_zone_ids": ["Z1"], "timeframes": ["M15"], "best_score": 70.0, "confluence_count": 1}
    levels = [{"level_id": f"L{i}", "source": "SWING_CLUSTER", "timeframe": tf,
               "formation": {"band_low": lv - 0.05, "band_high": lv + 0.05, "centre": lv},
               "lifecycle": {"role": role, "status": "INTACT", "retests": 0, "events": []},
               "strength": {"total": 70, "active": True}}
              for i, (lv, role, *rest) in enumerate(targets) for tf in [rest[0] if rest else "M15"]]
    res = {"analysis_time_raw": T, "zone_groups": [g], "zones": [zone], "levels": levels, "daily_levels": [],
           "session_levels": {"levels": []},
           "structure": {"M15": {"external": {"swings": list(swings), "last_break": None}}, "H1": {"external": {"swings": []}}},
           "volatility": {"M15": {"atr14": atr}}, "spread": {"status": "NORMAL", "group_key_now": None, "group_median": {}}}
    spec_ = {"broker_symbol": "SYN", "point": 0.01, "tick_size": 0.01, "tick_value": 1.0, "tick_value_loss": 1.0,
             "tick_value_profit": 1.0, "contract_size": 100.0, "volume_min": 0.01, "volume_step": 0.01, "volume_max": 100,
             "trade_mode": "FULL", "stops_level_points": 0, **(spec or {})}
    bid = price
    sym = {"spec": spec_, "quote": {"bid": bid, "ask": round(bid + spread, 5), "spread_price": spread,
                                    "tick_time_raw": T, "quote_age_seconds": quote_age},
           "availability": "AVAILABLE", "affordability_info": {"margin_buy": 2.0, "margin_sell": 2.0,
                                                               "lot_normalisation": {"lots": 0.01}}}
    conf_ev = {"timeframe": "M5", "degree": "external", "kind": "CHOCH_UP" if d == 1 else "CHOCH_DOWN",
               "level": price, "break_time_raw": conf, "acceptance": "ACCEPTED"}
    setup = {"group_id": "G1", "setup_state": state, "direction_hypothesis": "LONG" if d == 1 else "SHORT",
             "breakdown": {k: {"value": fam, "weight": 10, "points": fam * 10, "evidence": k} for k in FAMS},
             "conflicts": [], "confluence_score": 70.0, "distance_atr": d * (price - prox) / atr,
             "last_tap_time_raw": tap if state != "POTENTIAL_SETUP" else None,
             "ltf_confirmation_event": conf_ev if state in ("CONFIRMED_SETUP", "CONFIRMED_PRICE_DEPARTED") else None,
             "liquidity_event": None}
    return build_plan(setup, res, P, sym, plan_runner.apply_scenario(cfg, "default"), mode, account_ctx), res, P, sym, setup


class TestEntry(unittest.TestCase):
    def test_buy_market_inside_range(self):
        p = make(price=100.6)[0]
        self.assertEqual((p["entry"]["type"], p["entry"]["price"], p["direction"], p["lifecycle_state"]),
                         ("MARKET", 100.6, "BUY", "ENTRY_READY"))
        self.assertEqual(p["entry"]["acceptable_limit"], 101.25)  # range edge + 0.25 ATR
        self.assertEqual(p["technical_status"], "VALID")

    def test_buy_within_deviation_is_market(self):
        self.assertEqual(make(price=101.2)[0]["entry"]["type"], "MARKET")

    def test_buy_beyond_deviation_is_limit_at_edge(self):
        p = make(price=101.6)[0]
        self.assertEqual((p["entry"]["type"], p["entry"]["price"], p["lifecycle_state"]), ("LIMIT", 101.0, "ENTRY_READY"))

    def test_sell_mirrored(self):
        p = make(side="SUPPLY", core=(100.0, 101.0), distal=101.5, price=100.4, targets=((97.0, "SUPPORT"),))[0]
        self.assertEqual((p["direction"], p["entry"]["type"]), ("SELL", "MARKET"))
        self.assertGreater(p["stop_loss"]["price"], 101.5)
        self.assertLess(p["targets"][0]["price"], 97.0 + 0.05 + 0.1)

    def test_tapped_is_confirmation_based_wait(self):
        p = make(state="TAPPED_AWAITING_CONFIRMATION")[0]
        self.assertEqual((p["entry"]["type"], p["direction"], p["lifecycle_state"]), ("CONFIRMATION_BASED", "WAIT", "TAPPED"))
        self.assertIn("CHoCH/BOS up", p["entry"]["required_confirmation"])

    def test_departed_is_no_trade(self):
        """Phase 4.1 (verified bug fix, P1): v0.4.0 made CONFIRMED_PRICE_DEPARTED a terminal NO TRADE state, which
        destroyed the confirmation before the pullback could return. Departure is now a flag: the setup stays
        AWAITING_PULLBACK (WAIT, never actionable) until it expires. v0.4.0 expectation was
        (CONFIRMED_PRICE_DEPARTED, NO TRADE, INVALID); the "never actionable while departed" guarantee is kept."""
        p = make(price=103.0, state="CONFIRMED_PRICE_DEPARTED")[0]
        self.assertEqual((p["lifecycle_state"], p["direction"], p["technical_status"]), ("AWAITING_PULLBACK", "WAIT", "WAITING"))
        self.assertTrue(p["entry"]["price_departed"])
        self.assertNotIn(p["direction"], ("BUY", "SELL"))


class TestStopLoss(unittest.TestCase):
    def test_structural_atr_buffer_and_rounding(self):
        p = make(price=100.6, atr=1.0, spread=0.02)[0]
        self.assertEqual(p["stop_loss"]["price"], 99.35)  # 99.5 - max(0.15*1.0, 2*0.02), rounded down
        self.assertEqual(p["stop_loss"]["anchor"], 99.5)

    def test_spread_buffer_when_larger(self):
        p = make(price=100.6, atr=1.0, spread=0.2)[0]
        self.assertEqual(p["stop_loss"]["price"], 99.1)  # buffer = 2 * 0.2

    def test_tick_rounding_away_from_entry(self):
        self.assertEqual(_round(99.3456, 0.01, "down"), 99.34)
        self.assertEqual(_round(99.3411, 0.01, "up"), 99.35)
        self.assertEqual(_round(1.123456, 0.00001, "down"), 1.12345)
        self.assertEqual(_round(24000.07, 0.25, "down"), 24000.0)

    def test_broker_minimum_stop_widens_never_tightens(self):
        p = make(price=100.6, distal=100.5, core=(100.55, 101.0), spec={"stops_level_points": 200})[0]
        self.assertGreaterEqual(round(p["entry"]["price"] - p["stop_loss"]["price"], 5), 2.0)
        self.assertTrue(any("minimum stop" in b for b in p["stop_loss"]["basis"]))

    def test_swing_protection(self):
        sw = [{"type": "LOW", "price": 99.2, "pivot_time_raw": 0}]
        p = make(price=100.6, swings=sw)[0]
        self.assertEqual(p["stop_loss"]["anchor"], 99.2)

    def test_too_wide_is_technical_invalid(self):
        p = make(price=100.6, distal=96.0)[0]
        self.assertIn("SL_TOO_WIDE_FOR_SCALPING", p["technical_rejections"])
        self.assertEqual(p["direction"], "NO TRADE")

    def test_never_tightened_to_fit_risk(self):
        cfg = load_config()
        cfg["risk"]["risk_cap_pct"] = 0.1
        p = make(price=100.6, cfg=cfg, mode="ACCOUNT_AWARE")[0]
        self.assertEqual(p["stop_loss"]["price"], 99.35)
        self.assertIn("RISK_ABOVE_CAP", p["account_rejections"])
        self.assertEqual(p["technical_status"], "VALID")  # technical setup retained


class TestTargets(unittest.TestCase):
    def test_nearest_then_separated_and_htf_only_tp3(self):
        t = ((103.0, "RESISTANCE"), (103.1, "RESISTANCE"), (104.0, "RESISTANCE"), (105.0, "RESISTANCE"), (106.0, "RESISTANCE", "H1"))
        p = make(price=100.6, targets=t)[0]
        names = [(x["name"], x["structural_level"]) for x in p["targets"]]
        self.assertEqual(names[0], ("TP1", 102.95))          # 103.0/103.1 merged (within 0.25 ATR)
        self.assertEqual(names[1][1], 103.95)
        self.assertEqual(names[2][1], 105.95)                 # TP3 from the H1 level, skipping 105.0 (M15)
        self.assertEqual(len(p["targets"]), 3)

    def test_no_tp3_without_htf(self):
        p = make(price=100.6, targets=((103.0, "RESISTANCE"), (104.0, "RESISTANCE"), (105.0, "RESISTANCE")))[0]
        self.assertEqual(len(p["targets"]), 2)

    def test_no_structural_target_no_fabrication(self):
        p = make(price=100.6, targets=())[0]
        self.assertEqual(p["targets"], [])
        self.assertIn("NO_STRUCTURAL_TARGET", p["technical_rejections"])

    def test_wrong_role_and_behind_price_ignored(self):
        p = make(price=101.6, targets=((101.3, "RESISTANCE"), (103.0, "SUPPORT"), (104.0, "RESISTANCE")))[0]
        self.assertEqual(p["targets"][0]["structural_level"], 103.95)

    def test_net_rr_formula(self):
        p = make(price=100.6, spread=0.02)[0]
        e, sl, tp = p["entry"]["price"], p["stop_loss"]["price"], p["targets"][0]["price"]
        cost = 0.02 + 2 * 0.5 * 0.02
        self.assertAlmostEqual(p["targets"][0]["rr_gross"], round((tp - e) / (e - sl), 3))
        self.assertAlmostEqual(p["targets"][0]["rr_net_est"], round((tp - e - cost) / (e - sl + cost), 3))
        self.assertTrue(any("commission unknown" in u for u in p["costs"]["uncertainty"]))


class TestMoney(unittest.TestCase):
    def test_broker_tick_value_risk(self):
        p = make(price=100.6, spec={"tick_value_loss": 0.1, "tick_value": 0.1, "tick_value_profit": 0.1})[0]
        dist = p["entry"]["price"] - p["stop_loss"]["price"]
        import math
        self.assertAlmostEqual(p["money"]["risk_money_gross"], math.ceil(round(dist / 0.01 * 0.1 * 0.01 * 100, 6)) / 100)

    def test_margin_estimate_and_calculator_override(self):
        p, res, P, sym, setup = make(price=100.6)
        self.assertTrue(p["money"]["margin_source"].startswith("ESTIMATED_CONSERVATIVE"))
        calc = lambda d, s, lots, e, sl, tp: {"loss_at_sl": -1.25, "margin": 3.21}
        p2 = build_plan(setup, res, P, sym, plan_runner.apply_scenario(load_config(), "default"), "ACCOUNT_AWARE", None, calc)
        self.assertEqual(p2["money"]["margin"], 3.21)
        self.assertTrue(p2["money"]["margin_source"].startswith("VERIFIED_BROKER_CALCULATOR"))
        self.assertEqual(p2["money"]["calculator_check"]["loss_at_sl"], -1.25)

    def test_half_cent_rounds_against_the_trader(self):
        # live finding: SPX500 0.445 was shown as 0.44 while the broker calculator returned 0.45
        from scalpkit.decision.plan import _ceil_cent, _floor_cent
        self.assertEqual(_ceil_cent(0.445), 0.45)
        self.assertEqual(_ceil_cent(0.695), 0.70)
        self.assertEqual(_ceil_cent(0.44), 0.44)
        self.assertEqual(_floor_cent(0.445), 0.44)

    def test_broker_calculator_is_authoritative(self):
        p, res, P, sym, setup = make(price=100.6)
        cfg = plan_runner.apply_scenario(load_config(), "default")
        est = p["money"]["risk_money_gross"]
        within = lambda *a: {"loss_at_sl": -(est * 1.01), "margin": 2.0}
        p2 = build_plan(setup, res, P, sym, cfg, "ACCOUNT_AWARE", None, within)
        self.assertEqual(p2["money"]["risk_money_source"], "VERIFIED_BROKER_CALCULATOR")
        self.assertEqual(p2["money"]["risk_money_basis"], round(est * 1.01 + 0.004999, 2))
        lower = lambda *a: {"loss_at_sl": -(est * 0.5), "margin": 2.0}   # implausible broker value: keep the larger
        p3 = build_plan(setup, res, P, sym, cfg, "ACCOUNT_AWARE", None, lower)
        self.assertEqual(p3["money"]["risk_money_source"], "CALCULATOR_MISMATCH_USING_MAX")
        self.assertGreaterEqual(p3["money"]["risk_money_basis"], est)

    def test_cross_currency_fallback_buffer(self):
        p = make(price=100.6, spec={"currency_profit": "JPY", "currency_margin": "JPY"})[0]
        self.assertIn("cross-currency buffer", p["money"]["risk_money_source"])
        self.assertGreaterEqual(p["money"]["risk_money_basis"], round(p["money"]["risk_money_gross"] * 1.02 - 0.005, 2))
        same = make(price=100.6, spec={"currency_profit": "USD"})[0]
        self.assertEqual(same["money"]["risk_money_source"], "ESTIMATED_CONSERVATIVE")

    def test_min_lot_and_lot_step(self):
        p = make(price=100.6, spec={"volume_min": 0.1, "volume_step": 0.1}, mode="ACCOUNT_AWARE")[0]
        self.assertEqual(p["money"]["lots"], 0.1)
        self.assertIn("MIN_LOT_ABOVE_CONFIG", p["account_rejections"])
        self.assertEqual(p["trade_eligibility"], "REJECTED")

    def test_margin_too_high(self):
        p = make(price=100.6, mode="ACCOUNT_AWARE", account_ctx={"realized_balance": 100.0, "free_margin": 2.0})[0]
        self.assertIn("MARGIN_TOO_HIGH", p["account_rejections"])


class TestAccountPolicy(unittest.TestCase):
    def setUp(self):
        self.r = load_config()["risk"]
        self.d = Path(tempfile.mkdtemp())

    def test_hard_stop_before_threshold(self):
        self.assertTrue(account.evaluate(50.0, 50.0, self.r)["halted"])
        self.assertFalse(account.evaluate(51.0, 51.0, self.r)["halted"])

    def test_persistent_hwm_trailing_drawdown(self):
        st = self.d / "account.json"
        a = account.evaluate(320.0, 320.0, self.r, st, persist=True)
        self.assertTrue(a["threshold_reached"])
        b = account.evaluate(230.0, 230.0, self.r, st, persist=True)   # floor 320*0.75 = 240, still applies below 300
        self.assertTrue(b["halted"])
        self.assertEqual(b["active_floor"], 240.0)
        c = account.evaluate(250.0, 250.0, self.r, st, persist=True)
        self.assertFalse(c["halted"])
        self.assertTrue(c["threshold_reached"])  # permanent

    def test_deposits_are_not_profit(self):
        cf = self.d / "cashflows.yaml"
        cf.write_text("- {date: '2026-12-01', amount: 250}\n", encoding="utf-8")
        a = account.evaluate(320.0, 320.0, self.r, None, cf)
        self.assertEqual(a["performance_balance"], 70.0)
        self.assertFalse(a["threshold_reached"])

    def test_equity_advisory_only(self):
        a = account.evaluate(60.0, 45.0, self.r)
        self.assertFalse(a["halted"])
        self.assertTrue(a["equity_near_floor"])

    def test_halt_blocks_plans(self):
        p = make(price=100.6, mode="ACCOUNT_AWARE", account_ctx={"realized_balance": 50.0, "free_margin": 50, "halted": True})[0]
        self.assertIn("ACCOUNT_HALTED", p["account_rejections"])
        self.assertEqual(p["direction"], "NO TRADE")


class TestRestrictions(unittest.TestCase):
    def test_single_entry_per_symbol(self):
        """ACCOUNT_AWARE: identical to v0.4.0 (the lower-ranked ENTRY_READY plan is REJECTED / NO TRADE)."""
        p1, p2 = make(price=100.6, mode="ACCOUNT_AWARE")[0], make(price=100.6, mode="ACCOUNT_AWARE")[0]
        p2["group_id"] = "G2"
        p2["score"]["total"] = p1["score"]["total"] - 5
        plan_runner.single_entry([p1, p2])
        self.assertEqual(p1["lifecycle_state"], "ENTRY_READY")
        self.assertEqual((p2["lifecycle_state"], p2["direction"]), ("REJECTED", "NO TRADE"))
        self.assertIn("SINGLE_ENTRY_SUPERSEDED", p2["account_rejections"])

    def test_single_entry_market_intelligence_flags_only(self):
        """Phase 4.1 (P1, separation of technical validity and account eligibility): in MARKET_INTELLIGENCE the
        single-entry rule is an account restriction, so the superseded plan keeps its technical state and is
        flagged (v0.4.0 rejected it there too). Only the top-ranked plan drives the symbol decision."""
        p1, p2 = make(price=100.6)[0], make(price=100.6)[0]
        p2["group_id"] = "G2"
        p2["score"]["total"] = p1["score"]["total"] - 5
        plan_runner.single_entry([p1, p2])
        self.assertEqual(p1["lifecycle_state"], "ENTRY_READY")
        self.assertIn("SINGLE_ENTRY_SUPERSEDED", p2["account_limitations"])
        self.assertEqual(p2["account_eligibility"], "INELIGIBLE")
        self.assertEqual(p2["single_entry_superseded_by"], p1.get("setup_id") or p1["group_id"])

    def test_position_limit(self):
        cfg = load_config()
        cfg["risk"]["open_positions"] = 1
        p = make(price=100.6, cfg=cfg, mode="ACCOUNT_AWARE")[0]
        self.assertIn("POSITION_LIMIT", p["account_rejections"])

    def test_stale_quote_blocks_both_modes(self):
        for mode in ("MARKET_INTELLIGENCE", "ACCOUNT_AWARE"):
            p = make(price=100.6, quote_age=300, mode=mode)[0]
            self.assertIn("DATA_STALE_QUOTE", p["data_rejections"])
            self.assertEqual((p["lifecycle_state"], p["direction"]), ("REJECTED", "NO TRADE"))

    def test_modes(self):
        cfg = load_config()
        cfg["risk"]["risk_cap_pct"] = 0.1
        mi = make(price=100.6, cfg=cfg)[0]
        aa = make(price=100.6, cfg=cfg, mode="ACCOUNT_AWARE")[0]
        self.assertEqual((mi["lifecycle_state"], mi["trade_eligibility"].split(" ")[0]), ("ENTRY_READY", "NOT_EVALUATED"))
        self.assertIn("RISK_ABOVE_CAP", mi["account_limitations"])
        self.assertEqual((aa["lifecycle_state"], aa["trade_eligibility"]), ("REJECTED", "REJECTED"))

    def test_risk_scenarios_explicit_only(self):
        cfg = load_config()
        self.assertEqual(plan_runner.apply_scenario(cfg, "default")["risk"]["active_risk_cap_pct"], 2.0)
        self.assertEqual(plan_runner.apply_scenario(cfg, "moderate")["risk"]["active_risk_cap_pct"], 3.0)
        self.assertEqual(plan_runner.apply_scenario(cfg, "wide")["risk"]["active_risk_cap_pct"], 5.0)
        with self.assertRaises(ValueError):
            plan_runner.apply_scenario(cfg, "aggressive")


class TestLifecycleAndScore(unittest.TestCase):
    def test_valid_and_illegal_transitions(self):
        lc = lifecycle.Lifecycle().go("TAPPED", 1, "t").go("CONFIRMED", 2, "c").go("RISK_VALIDATED", 3, "r").go("ENTRY_READY", 3, "e")
        self.assertTrue(lifecycle.validate_path(lc.path))
        with self.assertRaises(ValueError):
            lifecycle.Lifecycle().go("POTENTIAL", 1, "p").go("ENTRY_READY", 2, "skip")
        with self.assertRaises(ValueError):
            lifecycle.Lifecycle().go("TAPPED", 1, "t").go("REJECTED", 2, "r").go("CONFIRMED", 3, "no")
        self.assertFalse(lifecycle.validate_path([{"state": "CONFIRMED"}]))

    def test_plan_paths_are_valid_with_timestamps(self):
        for kw in ({"price": 100.6}, {"state": "TAPPED_AWAITING_CONFIRMATION"}, {"price": 103.0, "state": "CONFIRMED_PRICE_DEPARTED"},
                   {"state": "POTENTIAL_SETUP", "price": 102.0}, {"price": 100.6, "targets": ()}):
            p = make(**kw)[0]
            self.assertTrue(lifecycle.validate_path(p["lifecycle_path"]), kw)
            self.assertTrue(all(x["time_raw"] is not None and x["reason"] for x in p["lifecycle_path"]))

    def test_expiry(self):
        cfg = load_config()
        cfg["engine"]["plan"]["confirmed_valid_bars_m5"] = 0
        p = make(price=100.6, cfg=cfg)[0]
        self.assertEqual((p["lifecycle_state"], p["direction"]), ("EXPIRED", "NO TRADE"))

    def test_score_weights_max_merge_and_spike(self):
        self.assertEqual(sum(score.WEIGHTS.values()), 100)
        st = {"breakdown": {k: {"value": 0.0} for k in FAMS}}
        st["breakdown"]["setup_structure"]["value"] = 1.0
        st["breakdown"]["liquidity"]["value"] = 1.0
        s1 = score.current_setup_score(st, 0.01, 1.0, 3.0, "NORMAL")
        self.assertEqual(s1["breakdown"]["market_structure"]["points"], 15)  # max, not 30
        s2 = score.current_setup_score(st, 0.01, 1.0, 3.0, "SPIKE")
        self.assertEqual(s2["breakdown"]["execution"]["points"], 0)
        self.assertTrue(s1["provisional"])
        self.assertIn("NOT a win probability", s1["note"])

    def test_hard_rejection_beats_high_score(self):
        cfg = load_config()
        cfg["risk"]["risk_cap_pct"] = 0.1
        p = make(price=100.6, fam=1.0, cfg=cfg, mode="ACCOUNT_AWARE")[0]
        self.assertGreater(p["score"]["total"], 80)
        self.assertEqual((p["direction"], p["trade_eligibility"]), ("NO TRADE", "REJECTED"))


class TestReplayAndPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from scalpkit.demo import synthetic_snapshot
        cls.cfg = load_config()
        cls.snap = synthetic_snapshot(2, 2094)

    def _plans_at(self, snap, T, quote, sym):
        """Same symbol metadata (spec, quote, calculator margin) for both runs: only candles differ."""
        from scalpkit.engines.snd_runner import snapshot_frame
        e = copy.deepcopy(sym)
        e["quote"] = quote
        frames = {tf: snapshot_frame(snap, "SYNTH", tf) for tf in analysis.ALL_TFS}
        res, P = analysis.run_symbol("SYNTH", frames, self.cfg, quote=quote, point=0.01, T=T)
        cfg = plan_runner.apply_scenario(self.cfg, "default")
        return [build_plan(s, res, P, e, cfg, "MARKET_INTELLIGENCE", None) for s in res["setups"]]

    def test_plan_prefix_invariance_candle_by_candle(self):
        from scalpkit.demo import synthetic_snapshot
        full = synthetic_snapshot(2, 2140)
        for cut in range(2080, 2100):
            pre = synthetic_snapshot(2, cut)
            T = int(pre["candles"]["SYNTH"]["M5"][-1][0]) + 300
            q = dict(pre["symbols"][0]["quote"])
            sym = pre["symbols"][0]
            a, b = self._plans_at(pre, T, q, sym), self._plans_at(full, T, q, sym)
            self.assertTrue(a)
            self.assertEqual(a, b, f"plan look-ahead at cut {cut}")

    def test_demo_entry_ready_and_labelled(self):
        from scalpkit.demo import run_demo
        out = Path(tempfile.mkdtemp())
        run_demo(self.cfg, str(out))
        res = json.loads((out / "SYNTHETIC_plans.json").read_text(encoding="utf-8"))
        self.assertTrue(res["run_id"].startswith("SYNTHETIC"))
        self.assertTrue(any(p["lifecycle_state"] == "ENTRY_READY" for p in res["symbols"][0]["plans"]))
        html = (out / "charts4" / "SYNTHETIC_SYNTH_M15.html").read_text(encoding="utf-8")
        self.assertIn('data-layer="plan"', html)
        self.assertIn("SYNTHETIC", html)
        ET.parse(out / "charts4" / "SYNTHETIC_SYNTH_M15.svg")

    def test_fake_mt5_snapshot_both_modes(self):
        from tests.test_snapshot import snap as fake_snap
        s, cfg, fake = fake_snap(only=["XAUUSD", "EURUSD"])
        for mode in plan_runner.MODES:
            res = plan_runner.run(s, cfg, mode)
            self.assertEqual(res["mode"], mode)
            for sym in res["symbols"]:
                self.assertIn(sym["decision"], ("BUY", "SELL", "WAIT", "NO TRADE"))
                for p in sym["plans"]:
                    self.assertIn("lifecycle_path", p)
        self.assertEqual(fake.trading_calls, [])


if __name__ == "__main__":
    unittest.main()
