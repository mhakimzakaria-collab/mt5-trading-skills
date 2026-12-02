"""Phase 4.1 P1: persistent SND setup lifecycle (confirmed second-touch pullback entry), BUY and SELL."""

import unittest

from scalpkit.core.config import load_config
from scalpkit.decision import lifecycle
from scalpkit.decision.plan import build_plan
from scalpkit.engines import plan_runner, setups
from tests.scenarios import Scenario, second_touch

AGE = {"M15": 192, "H1": 240, "M5": 288}
T2 = ["SND_CONFIRMED_PULLBACK"]


def run(s: Scenario, i: int, q=None, tf="M15", available_index=0, types=T2, full=False):
    P = s.prepared(None if full else i)
    g, zs = s.group(tf=tf, available_index=available_index)
    out = setups.snd_setups(g, zs, P, s.events, s.close_time(i), setups.params(q), types, AGE)
    return out, g, zs, P


def cur(s, i, **kw):
    return run(s, i, **kw)[0]["SND_CONFIRMED_PULLBACK"]["current"]


def plan_for(s: Scenario, i: int, q=None, spread=0.02, mode="MARKET_INTELLIGENCE", account_ctx=None, cfg=None):
    out, g, zs, P = run(s, i, q)
    inst = out["SND_CONFIRMED_PULLBACK"]["current"]
    T = s.close_time(i)
    d = s.d
    lvl = s.px(107.0)
    levels = [{"level_id": "L1", "source": "SWING_CLUSTER", "timeframe": "H1",
               "formation": {"band_low": lvl - 0.05, "band_high": lvl + 0.05, "centre": lvl},
               "lifecycle": {"role": "RESISTANCE" if d == 1 else "SUPPORT", "status": "INTACT", "retests": 0, "events": []},
               "strength": {"total": 70}}]
    res = {"analysis_time_raw": T, "zone_groups": [g], "zones": list(zs.values()), "levels": levels, "daily_levels": [],
           "session_levels": {"levels": []},
           "structure": {"M15": {"external": {"swings": [], "last_break": None}}, "H1": {"external": {"swings": []}}},
           "volatility": {"M15": {"atr14": float(P["M15"].atr[-1])}},
           "spread": {"status": "NORMAL", "group_key_now": None, "group_median": {}}}
    bid = float(P["M5"].c[-1])
    sym = {"spec": {"broker_symbol": "SCN", "point": 0.01, "tick_size": 0.01, "tick_value": 1.0, "tick_value_loss": 1.0,
                    "tick_value_profit": 1.0, "contract_size": 100.0, "volume_min": 0.01, "volume_step": 0.01,
                    "volume_max": 100, "trade_mode": "FULL", "stops_level_points": 0},
           "quote": {"bid": bid, "ask": round(bid + spread, 5), "spread_price": spread, "tick_time_raw": T,
                     "quote_age_seconds": 1},
           "availability": "AVAILABLE",
           "affordability_info": {"margin_buy": 2.0, "margin_sell": 2.0, "lot_normalisation": {"lots": 0.01}}}
    fam = ("zone_quality", "level_confluence", "htf_structure", "liquidity", "ltf_confirmation", "setup_structure", "volatility")
    setup = {"group_id": g["group_id"], "setup_state": "X", "breakdown": {k: {"value": 0.8, "weight": 10, "points": 8,
                                                                               "evidence": k} for k in fam},
             "conflicts": [], "confluence_score": 56.0, "setup": setups.public(inst), "entry_type": "SND_CONFIRMED_PULLBACK"}
    cfg = cfg or load_config()
    return build_plan(setup, res, P, sym, plan_runner.apply_scenario(cfg, "default"), mode, account_ctx), inst


class TestSecondTouch(unittest.TestCase):
    def test_first_touch_buy_and_sell(self):
        for d in (1, -1):
            s = second_touch(d)
            c = cur(s, s.marks["touch1"])
            self.assertEqual((c["state"], c["distinct_touch_count"], c["side"]), ("TAPPED", 1, "DEMAND" if d == 1 else "SUPPLY"))
            self.assertEqual(c["first_touch_time_raw"], s.time(s.marks["touch1"]))

    def test_directional_confirmation(self):
        for d in (1, -1):
            s = second_touch(d)
            c = cur(s, s.marks["confirm"])
            self.assertIn(c["state"], setups.CONFIRMED_FAMILY)
            self.assertEqual(c["confirmation"]["kind"], "CHOCH_UP" if d == 1 else "CHOCH_DOWN")
            self.assertEqual(c["confirmation"]["visible_time_raw"], s.close_time(s.marks["confirm"]))
            self.assertEqual(c["confirmation_latency_seconds"], s.close_time(s.marks["confirm"]) - s.time(s.marks["touch1"]))

    def test_first_touch_confirmation_departure_second_touch_entry_candidate(self):
        """The core Phase 4.1 requirement, BUY and SELL: no new BOS is needed on the second touch."""
        for d in (1, -1):
            s = second_touch(d)
            i = s.marks["touch2"]
            c = cur(s, i)
            self.assertEqual((c["state"], c["order"]), ("ENTRY_CANDIDATE", "MARKET"), d)
            self.assertEqual(c["distinct_touch_count"], 2)
            self.assertEqual(c["confirmation"]["time_raw"], s.time(s.marks["confirm"]))   # the ORIGINAL confirmation
            self.assertTrue(c["departure"]["departed"])
            self.assertTrue(c["departure"]["returned_to_range"])
            self.assertEqual(len(s.events["M5"]["internal"]["events"]), 1)                  # no second BOS exists
            states = [h["state"] for h in c["history"]]
            self.assertEqual(states, ["TAPPED", "CONFIRMED", "AWAITING_PULLBACK", "ENTRY_CANDIDATE"])
            self.assertTrue(lifecycle.validate_path(c["history"]))

    def test_second_touch_plan_is_entry_ready_buy_and_sell(self):
        for d in (1, -1):
            s = second_touch(d)
            p, inst = plan_for(s, s.marks["touch2"])
            self.assertEqual((p["setup_state"], p["lifecycle_state"], p["entry"]["type"]), ("ENTRY_CANDIDATE", "ENTRY_READY", "MARKET"), d)
            self.assertEqual(p["direction"], "BUY" if d == 1 else "SELL")
            self.assertEqual(p["entry_type"], "SND_CONFIRMED_PULLBACK")
            self.assertEqual(p["setup"]["distinct_touch_count"], 2)
            self.assertTrue(lifecycle.validate_path(p["lifecycle_path"]))

    def test_reconfirmation_only_when_configured(self):
        s = second_touch(1)
        c = cur(s, s.marks["touch2"], q={"require_reconfirmation": True})
        self.assertEqual(c["state"], "TAPPED")
        self.assertEqual(c["revocations"][0]["reason"], "reconfirmation required")

    def test_awaiting_pullback_while_departed(self):
        s = second_touch(1)
        c = cur(s, s.marks["touch2"] - 1)
        self.assertEqual((c["state"], c["order"]), ("AWAITING_PULLBACK", None))
        p, _ = plan_for(s, s.marks["touch2"] - 1)
        self.assertEqual((p["lifecycle_state"], p["direction"]), ("AWAITING_PULLBACK", "WAIT"))
        self.assertTrue(p["entry"]["price_departed"])

    def test_consecutive_inside_candles_are_one_touch(self):
        s = Scenario(1)
        s.calm(60, 104.0)
        s.walk(104.0, 101.6, 4)
        s.bar(101.6, 101.8, 101.0, 101.3, mark="touch1")
        for _ in range(4):                               # stays at the zone: never re-armed
            s.bar(101.3, 101.5, 100.9, 101.2)
        c = cur(s, len(s.rows) - 1)
        self.assertEqual((c["state"], c["distinct_touch_count"]), ("TAPPED", 1))

    def test_third_and_subsequent_touches(self):
        s = Scenario(1)
        s.calm(60, 104.0)
        s.walk(104.0, 101.6, 4)
        s.bar(101.6, 101.8, 101.0, 101.3, mark="touch1")
        for k in range(2):                               # leave (re-arm) and come back twice
            s.walk(101.3, 102.5, 2)
            s.bar(102.5, 102.6, 100.95, 101.3)
        c = cur(s, len(s.rows) - 1)
        self.assertEqual(c["distinct_touch_count"], 3)
        self.assertEqual(c["first_touch_time_raw"], s.time(s.marks["touch1"]))          # identity unchanged
        self.assertEqual(c["expiry_time_raw"], s.time(s.marks["touch1"]) + 120 * 60)     # no extension by touches

    def test_pending_limit_fill_consumes_and_no_duplicate(self):
        s = Scenario(1)
        s.calm(60, 104.0)
        s.walk(104.0, 101.6, 4)
        s.bar(101.6, 101.8, 101.0, 101.3, mark="touch1")
        s.bar(101.3, 102.0, 101.2, 101.9, mark="confirm")   # closes ~0.8 ATR away -> pending LIMIT
        s.m5_break(s.marks["confirm"])
        s.bar(101.9, 102.0, 101.4, 101.6)
        s.bar(101.6, 101.7, 100.9, 101.1, mark="fill")       # reaches the near edge: limit fills
        s.bar(101.1, 101.4, 100.9, 101.2)
        s.bar(101.2, 101.5, 100.95, 101.3)
        c_before = cur(s, s.marks["fill"] - 1)
        self.assertEqual((c_before["state"], c_before["order"]), ("ENTRY_CANDIDATE", "LIMIT"))
        c = cur(s, len(s.rows) - 1)
        self.assertEqual(c["state"], "CONSUMED")
        self.assertEqual((c["consumption"]["order"], c["consumption"]["time_raw"]), ("LIMIT", s.time(s.marks["fill"])))
        out, *_ = run(s, len(s.rows) - 1)
        self.assertEqual(len(out["SND_CONFIRMED_PULLBACK"]["instances"]), 1)   # no new setup without a re-armed touch
        p, _ = plan_for(s, len(s.rows) - 1)
        self.assertEqual((p["lifecycle_state"], p["direction"]), ("CONSUMED", "NO TRADE"))

    def test_market_entry_consumed_next_candle(self):
        s = second_touch(1)
        s.bar(100.9, 101.2, 100.8, 101.1)
        c = cur(s, len(s.rows) - 1)
        self.assertEqual((c["state"], c["consumption"]["order"]), ("CONSUMED", "MARKET"))

    def test_expiry_before_pullback_and_no_resurrection(self):
        s = second_touch(1)
        q = {"confirmed_valid_minutes": 20}
        out, *_ = run(s, s.marks["touch2"] - 1, q=q)
        c = out["SND_CONFIRMED_PULLBACK"]["instances"][0]
        self.assertEqual(c["state"], "EXPIRED")                     # the confirmation window ended while departed
        self.assertEqual(c["history"][-1]["time_raw"], c["expiry_time_raw"])
        old_id = c["setup_id"]
        nxt = cur(s, s.marks["touch2"], q=q)                       # the later touch starts a NEW setup (TAPPED)
        self.assertNotEqual(nxt["setup_id"], old_id)
        self.assertEqual((nxt["state"], nxt["distinct_touch_count"]), ("TAPPED", 1))
        s.walk(100.9, 102.6, 2)                          # re-arm, then a new touch: a NEW setup, old stays expired
        s.bar(102.6, 102.7, 100.95, 101.2)
        out, *_ = run(s, len(s.rows) - 1, q=q)
        insts = out["SND_CONFIRMED_PULLBACK"]["instances"]
        self.assertEqual(insts[0]["state"], "EXPIRED")
        self.assertEqual(insts[0]["setup_id"], old_id)
        self.assertNotEqual(insts[-1]["setup_id"], old_id)
        self.assertEqual(insts[-1]["state"], "TAPPED")

    def test_tapped_expiry_is_explicit(self):
        s = Scenario(1)
        s.calm(60, 104.0)
        s.walk(104.0, 101.6, 4)
        s.bar(101.6, 101.8, 101.0, 101.3, mark="touch1")
        s.walk(101.3, 102.0, 30)                          # 2.5 h without confirmation
        c = cur(s, len(s.rows) - 1, q={"terminal_display_minutes": 600})
        self.assertEqual(c["state"], "EXPIRED")
        self.assertEqual(c["history"][-1]["time_raw"], s.time(s.marks["touch1"]) + 120 * 60)

    def test_structural_invalidation_before_pullback(self):
        for d in (1, -1):
            s = second_touch(d)
            s.rows = s.rows[:s.marks["touch2"]]
            s.bar(104.0, 104.1, 98.9, 99.0)              # gaps through the zone; closes far beyond the distal
            s.calm(4, 99.0)
            c = cur(s, len(s.rows) - 1)
            self.assertEqual(c["state"], "INVALIDATED", d)
            s.walk(99.0, 103.0, 6)
            s.bar(103.0, 103.1, 100.9, 101.2)            # later touch: no new setup on a failed zone
            out, *_ = run(s, len(s.rows) - 1)
            self.assertEqual(len(out["SND_CONFIRMED_PULLBACK"]["instances"]), 1)
            self.assertTrue(out["SND_CONFIRMED_PULLBACK"]["zone_dead"])

    def test_contradictory_event_invalidates(self):
        s = second_touch(1)
        i = s.marks["touch2"] - 3
        m15_open = (s.time(i) // 900) * 900 - 900
        s.m15_choch_against(m15_open, m15_open)          # accepted opposite M15 CHoCH visible at m15_open + 900
        out, *_ = run(s, s.marks["touch2"])
        first, nxt = out["SND_CONFIRMED_PULLBACK"]["instances"]
        self.assertEqual(first["state"], "INVALIDATED")
        self.assertIn("contradictory", first["terminal_reason"])
        # the contradiction ends the SETUP (not the zone): the later touch is a new, unconfirmed setup
        self.assertEqual((nxt["state"], nxt["distinct_touch_count"]), ("TAPPED", 1))
        self.assertNotEqual(nxt["setup_id"], first["setup_id"])

    def test_failed_confirming_break_revokes(self):
        s = second_touch(1)
        s.events["M5"]["internal"]["events"].clear()
        s.m5_break(s.marks["confirm"], rejected_at=s.marks["confirm"] + 2)
        c = cur(s, s.marks["confirm"] + 3)
        self.assertEqual(c["state"], "TAPPED")
        self.assertEqual(len(c["revocations"]), 1)
        self.assertEqual(c["first_touch_time_raw"], s.time(s.marks["touch1"]))
        before = cur(s, s.marks["confirm"])                # before the rejection was visible: still confirmed
        self.assertIn(before["state"], setups.CONFIRMED_FAMILY)

    def test_persistent_identity_across_replay_windows(self):
        s = second_touch(1)
        ids = {cur(s, i)["setup_id"] for i in range(s.marks["touch1"], s.marks["touch2"] + 1)}
        self.assertEqual(len(ids), 1)

    def test_prefix_invariance_candle_by_candle(self):
        for d in (1, -1):
            s = second_touch(d)
            s.bar(100.9, 101.2, 100.8, 101.1)
            s.walk(101.1, 104.0, 5)
            for i in range(s.marks["touch1"] - 2, len(s.rows) - 1):
                a = run(s, i)[0]
                b = run(s, i, full=True)[0]
                self.assertEqual(a, b, f"look-ahead at {i} (d={d})")

    def test_htf_zone_confirmation_not_born_expired(self):
        """An H1 zone's touch is measured on M5 candles as soon as the zone exists (no H1 visibility delay)."""
        s = second_touch(1)
        c = cur(s, s.marks["confirm"], tf="H1")
        self.assertIn(c["state"], setups.CONFIRMED_FAMILY)
        self.assertGreater(c["expiry_time_raw"], s.close_time(s.marks["confirm"]))

    def test_zone_not_usable_before_availability(self):
        s = second_touch(1)
        # zone confirmed only after the first touch candle: the first touch cannot count
        c = cur(s, s.marks["touch1"], available_index=s.marks["touch1"] + 1)
        self.assertIsNone(c)

    def test_lifecycle_states_documented(self):
        for st in ("POTENTIAL", "TAPPED", "CONFIRMED", "AWAITING_PULLBACK", "ENTRY_CANDIDATE", "ENTRY_READY",
                   "CONSUMED", "EXPIRED", "INVALIDATED"):
            self.assertIn(st, lifecycle.STATES)
        self.assertNotIn("CONFIRMED_PRICE_DEPARTED", lifecycle.STATES)   # departure is a flag, not a terminal state


class TestPlanClassification(unittest.TestCase):
    def test_execution_infeasible_is_not_entry_ready_in_market_intelligence(self):
        s = second_touch(1)
        p, _ = plan_for(s, s.marks["touch2"], spread=0.4)    # cost share far above 15%
        self.assertEqual(p["technical_status"], "VALID")
        self.assertEqual(p["execution_feasibility"], "INFEASIBLE")
        self.assertIn("COST_TOO_HIGH_VS_SL", p["execution_rejections"])
        self.assertEqual((p["lifecycle_state"], p["direction"]), ("REJECTED", "NO TRADE"))

    def test_account_ineligible_stays_visible_in_market_intelligence(self):
        cfg = load_config()
        cfg["risk"]["risk_cap_pct"] = 0.1
        s = second_touch(1)
        p, _ = plan_for(s, s.marks["touch2"], cfg=cfg)
        self.assertEqual((p["lifecycle_state"], p["account_eligibility"]), ("ENTRY_READY", "INELIGIBLE"))
        self.assertIn("RISK_ABOVE_CAP", p["account_limitations"])
        pa, _ = plan_for(s, s.marks["touch2"], cfg=cfg, mode="ACCOUNT_AWARE")
        self.assertEqual((pa["lifecycle_state"], pa["trade_eligibility"]), ("REJECTED", "REJECTED"))
        self.assertEqual(pa["technical_status"], "VALID")


if __name__ == "__main__":
    unittest.main()
