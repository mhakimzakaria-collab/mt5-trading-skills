"""Phase 4.1 P1 execution convention: BUY/SELL bid/ask symmetry, spread paid once, order prices, separate
slippage and commission, advisory equity warning and risk-floor rejection. BUY and SELL scenarios are exact
mirror images (price -> 200 - price)."""

import unittest

from scalpkit.core.config import load_config
from tests.test_phase4 import make

K = 200.0


def pair(price=100.6, spread=0.02, **kw):
    """Mirrored BUY (demand 100-101) and SELL (supply 99-100) plans with a target 3 ATR away."""
    b = make(side="DEMAND", core=(100.0, 101.0), distal=99.5, price=price, targets=((104.0, "RESISTANCE"),),
             spread=spread, **kw)[0]
    s = make(side="SUPPLY", core=(K - 101.0, K - 100.0), distal=K - 99.5, price=K - price,
             targets=((K - 104.0, "SUPPORT"),), spread=spread, **kw)[0]
    return b, s


def check(p, name):
    return next((c for c in p["checks"] if c["filter"] == name), None)


class TestSymmetry(unittest.TestCase):
    def test_mirrored_geometry_and_rr(self):
        b, s = pair()
        self.assertEqual((b["direction"], s["direction"]), ("BUY", "SELL"))
        self.assertAlmostEqual(b["stop_loss"]["distance"], s["stop_loss"]["distance"], places=6)
        self.assertEqual([t["rr_gross"] for t in b["targets"]], [t["rr_gross"] for t in s["targets"]])
        self.assertEqual([t["rr_net_est"] for t in b["targets"]], [t["rr_net_est"] for t in s["targets"]])
        self.assertEqual(b["costs"]["cost_share_of_sl"], s["costs"]["cost_share_of_sl"])
        self.assertEqual(b["costs"]["total_cost_price_est"], s["costs"]["total_cost_price_est"])

    def test_spread_paid_exactly_once(self):
        sp = 0.1
        b, s = pair(spread=sp)
        # executable distances: risk = SL distance + s, reward = TP distance - s, for BOTH sides
        for p in (b, s):
            d = 1 if p["side"] == "DEMAND" else -1
            ex = p["execution"]
            risk_exec = d * (ex["entry_order_price"] - ex["sl_order_price"])
            reward_exec = d * (ex["tp_order_prices"][0] - ex["entry_order_price"])
            tp_dist = d * (p["targets"][0]["price"] - p["entry"]["price"])
            self.assertAlmostEqual(risk_exec, p["stop_loss"]["distance"] + sp, places=6)
            self.assertAlmostEqual(reward_exec, tp_dist - sp, places=6)
        # the SELL target LEVEL is not shifted by the spread (v0.4.0 added it here and again in the order price)
        self.assertAlmostEqual(K - b["targets"][0]["price"], s["targets"][0]["price"], places=6)

    def test_order_prices_market_and_limit(self):
        sp = 0.1
        b, s = pair(spread=sp)                                  # inside the range: MARKET
        self.assertEqual((b["entry"]["type"], s["entry"]["type"]), ("MARKET", "MARKET"))
        self.assertAlmostEqual(b["execution"]["entry_order_price"], b["entry"]["price"] + sp, places=6)    # ask
        self.assertAlmostEqual(s["execution"]["entry_order_price"], s["entry"]["price"], places=6)         # bid
        self.assertAlmostEqual(s["execution"]["sl_order_price"], s["stop_loss"]["price"] + sp, places=6)   # ask-triggered
        self.assertAlmostEqual(b["execution"]["sl_order_price"], b["stop_loss"]["price"], places=6)        # bid-triggered
        bl, sl_ = pair(price=101.6, spread=sp)                  # 0.6 ATR beyond the near edge: pending LIMIT
        self.assertEqual((bl["entry"]["type"], sl_["entry"]["type"]), ("LIMIT", "LIMIT"))
        self.assertAlmostEqual(bl["execution"]["entry_order_price"], 101.0 + sp, places=6)
        self.assertAlmostEqual(sl_["execution"]["entry_order_price"], K - 101.0, places=6)
        for p in (b, s, bl, sl_):
            self.assertIn("fills", p["execution"])

    def test_slippage_and_commission_are_separate(self):
        b, _ = pair(spread=0.1)
        c = b["costs"]
        self.assertEqual(c["slippage_status"], "ESTIMATED")
        self.assertAlmostEqual(c["slippage_entry_est"], 0.05, places=6)            # 0.5 x spread (market)
        self.assertEqual((c["commission_status"], c["commission_price_equiv"]), ("UNKNOWN", None))
        self.assertEqual(c["net_basis"], "EXCLUDES_UNKNOWN_COMMISSION")
        self.assertEqual(check(b, "COMMISSION")["status"], "NOT_EVALUATED")
        cfg = load_config()
        cfg["risk"]["costs"]["commission_per_lot_round_turn"] = 7.0
        b2, s2 = pair(spread=0.1, cfg=cfg)
        self.assertEqual(b2["costs"]["commission_status"], "CONFIGURED")
        self.assertEqual(check(b2, "COMMISSION")["status"], "PASS")
        self.assertLess(b2["targets"][0]["rr_net_est"], b["targets"][0]["rr_net_est"])
        self.assertEqual(b2["targets"][0]["rr_net_est"], s2["targets"][0]["rr_net_est"])

    def test_order_type_slippage_override(self):
        cfg = load_config()
        cfg["risk"]["costs"]["slippage_spread_fraction_by_order"] = {"market": 0.5, "limit": 0.0, "stop": 1.0,
                                                                     "take_profit": 0.0}
        bl, sl_ = pair(price=101.6, spread=0.1, cfg=cfg)
        self.assertEqual(bl["costs"]["slippage_entry_est"], 0.0)
        self.assertAlmostEqual(bl["costs"]["slippage_sl_est"], 0.1, places=6)
        self.assertEqual(bl["costs"]["total_cost_price_est"], sl_["costs"]["total_cost_price_est"])

    def test_spread_status_labels(self):
        b, _ = pair(spread=0.1)
        self.assertIn(b["costs"]["spread_status_basis"], ("VERIFIED_LIVE", "ESTIMATED_HISTORICAL", "UNKNOWN"))


class TestRiskPolicy(unittest.TestCase):
    def test_equity_near_floor_is_advisory(self):
        ctx = {"realized_balance": 100.0, "free_margin": 100.0, "performance_balance": 100.0, "active_floor": 50.0,
               "equity_near_floor": True}
        p = make(price=100.6, mode="ACCOUNT_AWARE", account_ctx=ctx)[0]
        self.assertIn("EQUITY_NEAR_FLOOR", p["account_warnings"])
        self.assertNotIn("EQUITY_NEAR_FLOOR", p["account_rejections"])
        self.assertEqual(p["lifecycle_state"], "ENTRY_READY")

    def test_trade_that_would_breach_floor_is_rejected(self):
        ctx = {"realized_balance": 100.0, "free_margin": 100.0, "performance_balance": 50.5, "active_floor": 50.0}
        p = make(price=100.6, mode="ACCOUNT_AWARE", account_ctx=ctx)[0]
        self.assertIn("RISK_WOULD_BREACH_FLOOR", p["account_rejections"])
        self.assertEqual((p["lifecycle_state"], p["direction"]), ("REJECTED", "NO TRADE"))
        mi = make(price=100.6, account_ctx=ctx)[0]                        # Market Intelligence: visible, flagged
        self.assertIn("RISK_WOULD_BREACH_FLOOR", mi["account_limitations"])

    def test_actual_floor_breach_still_blocks(self):
        ctx = {"realized_balance": 49.0, "free_margin": 49.0, "performance_balance": 49.0, "active_floor": 50.0,
               "halted": True}
        p = make(price=100.6, mode="ACCOUNT_AWARE", account_ctx=ctx)[0]
        self.assertIn("ACCOUNT_HALTED", p["account_rejections"])
        self.assertEqual(p["direction"], "NO TRADE")

    def test_stop_never_tightened_to_fit_cap(self):
        cfg = load_config()
        cfg["risk"]["risk_cap_pct"] = 0.1
        a = make(price=100.6)[0]
        b = make(price=100.6, cfg=cfg, mode="ACCOUNT_AWARE")[0]
        self.assertEqual(a["stop_loss"]["price"], b["stop_loss"]["price"])
        self.assertIn("RISK_ABOVE_CAP", b["account_rejections"])


if __name__ == "__main__":
    unittest.main()
