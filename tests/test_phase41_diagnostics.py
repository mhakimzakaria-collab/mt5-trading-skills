"""Phase 4.1 P2: opportunity classification, overlapping reasons, failed vs not-evaluated, symbol explanations."""

import unittest

from scalpkit.core.config import load_config
from scalpkit.decision import diagnostics
from scalpkit.demo import synthetic_snapshot
from scalpkit.engines import plan_runner
from tests.scenarios import second_touch
from tests.test_phase41_lifecycle import plan_for
from tests.test_phase4 import make


def ann(p):
    return diagnostics.annotate(p)


class TestClassification(unittest.TestCase):
    def test_entry_ready(self):
        for d in (1, -1):
            s = second_touch(d)
            p = ann(plan_for(s, s.marks["touch2"])[0])
            self.assertEqual(p["opportunity_class"], "ENTRY_READY")
            self.assertIsNone(p["primary_reason"])

    def test_account_ineligible_market_intelligence(self):
        cfg = load_config()
        cfg["risk"]["risk_cap_pct"] = 0.1
        s = second_touch(1)
        p = ann(plan_for(s, s.marks["touch2"], cfg=cfg)[0])
        self.assertEqual((p["lifecycle_state"], p["opportunity_class"]), ("ENTRY_READY", "TECHNICALLY_VALID_ACCOUNT_INELIGIBLE"))
        self.assertEqual(p["primary_reason"], "RISK_ABOVE_CAP")
        self.assertIn("RISK_ABOVE_CAP (advisory)", p["all_reasons"])
        pa = ann(plan_for(s, s.marks["touch2"], cfg=cfg, mode="ACCOUNT_AWARE")[0])
        self.assertEqual(pa["opportunity_class"], "TECHNICALLY_VALID_ACCOUNT_INELIGIBLE")
        self.assertIn("RISK_ABOVE_CAP", pa["all_reasons"])

    def test_execution_ineligible(self):
        s = second_touch(-1)
        p = ann(plan_for(s, s.marks["touch2"], spread=0.4)[0])
        self.assertEqual(p["opportunity_class"], "TECHNICALLY_VALID_EXECUTION_INELIGIBLE")
        self.assertEqual(p["primary_reason"], "COST_TOO_HIGH_VS_SL")

    def test_stage_classes(self):
        s = second_touch(1)
        self.assertEqual(ann(plan_for(s, s.marks["touch1"])[0])["opportunity_class"], "AWAITING_CONFIRMATION")
        p = ann(plan_for(s, s.marks["touch2"] - 1)[0])
        self.assertEqual(p["opportunity_class"], "PRICE_DEPARTED")
        self.assertIn("departed", p["primary_reason"])

    def test_terminal_classes(self):
        s = second_touch(1)
        s.bar(100.9, 101.2, 100.8, 101.1)
        self.assertEqual(ann(plan_for(s, len(s.rows) - 1)[0])["opportunity_class"], "CONSUMED")
        s = second_touch(1)
        p = ann(plan_for(s, s.marks["touch2"] - 1, q={"confirmed_valid_minutes": 20})[0])
        self.assertEqual((p["opportunity_class"], p["direction"]), ("EXPIRED", "NO TRADE"))

    def test_data_failure_is_insufficient_data(self):
        p = ann(make(price=100.6, quote_age=300)[0])
        self.assertEqual(p["opportunity_class"], "INSUFFICIENT_DATA")
        self.assertEqual(p["primary_reason"], "DATA_STALE_QUOTE")

    def test_technical_failure_is_no_valid_setup(self):
        p = ann(make(price=100.6, distal=95.0, core=(95.0, 101.0))[0])
        self.assertIn("SL_TOO_WIDE_FOR_SCALPING", [f["filter"] for f in p["checks_failed"]])
        self.assertEqual(p["opportunity_class"], "NO_VALID_SETUP")

    def test_overlapping_reasons_all_collected(self):
        cfg = load_config()
        cfg["risk"]["risk_cap_pct"] = 0.1
        s = second_touch(1)
        p = ann(plan_for(s, s.marks["touch2"], spread=0.4, cfg=cfg)[0])
        names = [f["filter"] for f in p["checks_failed"]]
        self.assertIn("COST_TOO_HIGH_VS_SL", names)
        self.assertIn("RISK_ABOVE_CAP", names)
        self.assertEqual(p["primary_reason"], "COST_TOO_HIGH_VS_SL")    # execution outranks advisory account
        self.assertLess(names.index("COST_TOO_HIGH_VS_SL"), names.index("RISK_ABOVE_CAP"))

    def test_failed_vs_not_evaluated(self):
        s = second_touch(1)
        p = ann(plan_for(s, s.marks["touch2"])[0])
        ne = [f["filter"] for f in p["checks_not_evaluated"]]
        self.assertIn("COMMISSION", ne)                      # unknown commission: not evaluated, not "passed"
        self.assertNotIn("COMMISSION", [f["filter"] for f in p["checks_failed"]])
        self.assertNotIn("COMMISSION", reasons_passed(p))
        cfg = load_config()
        cfg["risk"]["costs"]["commission_per_lot_round_turn"] = 7.0
        p2 = ann(plan_for(s, s.marks["touch2"], cfg=cfg)[0])
        self.assertNotIn("COMMISSION", [f["filter"] for f in p2["checks_not_evaluated"]])

    def test_candidate_record_fields(self):
        s = second_touch(-1)
        p = ann(plan_for(s, s.marks["touch2"])[0])
        c = p["candidate"]
        for k in ("direction", "entry_type", "setup_id", "zone_id", "setup_state", "lifecycle_state", "opportunity_class",
                  "current_setup_score", "zone_formation_time_raw", "zone_available_time_raw", "first_touch_time_raw",
                  "confirmation_time_raw", "confirmation_latency_seconds", "confirmation_age_seconds",
                  "distinct_touch_count", "entry_range", "proposed_entry", "stop_loss", "take_profits", "spread",
                  "commission_status", "gross_rr", "net_rr", "primary_reason", "all_reasons", "expiry_time_raw",
                  "invalidation", "consumption"):
            self.assertIn(k, c)
        self.assertEqual((c["direction"], c["distinct_touch_count"]), ("SHORT", 2))
        self.assertEqual(c["first_touch_time_raw"], s.time(s.marks["touch1"]))


def reasons_passed(p):
    return [c["filter"] for c in p["checks"] if c["status"] == "PASS"]


class TestSymbolAndFunnel(unittest.TestCase):
    def test_pipeline_annotates_every_plan_and_symbol(self):
        r = plan_runner.run(synthetic_snapshot(2, 2468), load_config())
        sym = r["symbols"][0]
        self.assertIn("diagnostics", sym)
        for p in sym["plans"]:
            self.assertIn(p["opportunity_class"], diagnostics.CLASSES)
            self.assertIn("candidate", p)
            self.assertEqual(p["profile"], "A1")
        fn = r["funnel"]
        self.assertEqual(sum(fn["candidates_by_class"].values()), len(sym["plans"]))
        self.assertEqual(sum(fn["symbols_by_class"].values()), len(r["symbols"]))

    def test_explanations(self):
        self.assertEqual(diagnostics.explain_symbol({"status": "NO_DATA", "plans": []})["symbol_class"], "INSUFFICIENT_DATA")
        e = diagnostics.explain_symbol({"status": "OK", "plans": []})
        self.assertEqual((e["symbol_class"], e["tradeable"]), ("NO_VALID_SETUP", False))
        s = second_touch(1)
        ready = ann(plan_for(s, s.marks["touch2"])[0])
        waiting = ann(plan_for(s, s.marks["touch1"])[0])
        e = diagnostics.explain_symbol({"status": "OK", "plans": [waiting, ready]})
        self.assertTrue(e["tradeable"])
        e = diagnostics.explain_symbol({"status": "OK", "plans": [waiting]})
        self.assertFalse(e["tradeable"])
        self.assertIn("AWAITING_CONFIRMATION", e["explanation"])

    def test_deterministic(self):
        a = plan_runner.run(synthetic_snapshot(2, 2468), load_config())
        b = plan_runner.run(synthetic_snapshot(2, 2468), load_config())
        self.assertEqual(a["funnel"], b["funnel"])
        self.assertEqual(a["symbols"][0]["result_hash"], b["symbols"][0]["result_hash"])


if __name__ == "__main__":
    unittest.main()
