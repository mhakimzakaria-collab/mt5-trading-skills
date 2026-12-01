import re
import unittest
from pathlib import Path

from scalpkit.mt5base.errors import ReadOnlyViolation
from scalpkit.mt5base.client import ReadOnlyMT5

from scalpkit.adapter.mt5_readonly import ALLOWED, CALC_ONLY, EXPLICITLY_DENIED, ReadOnlyMT5Plus, connect
from tests.fakes import FakeMT5
from tests.helpers import make_config

SRC = Path(__file__).resolve().parents[1] / "src" / "scalpkit"


class TestReadOnlyProxy(unittest.TestCase):
    def test_execution_functions_blocked_even_if_module_has_them(self):
        fake = FakeMT5()
        p = ReadOnlyMT5Plus(fake)
        for fn in ("order_send", "order_check", "positions_get", "orders_get", "history_deals_get", "login"):
            with self.assertRaises(ReadOnlyViolation, msg=fn):
                getattr(p, fn)
        self.assertEqual(fake.trading_calls, [])

    def test_unknown_function_blocked(self):
        with self.assertRaises(ReadOnlyViolation):
            ReadOnlyMT5Plus(FakeMT5()).some_new_function

    def test_calculators_allowed(self):
        p = ReadOnlyMT5Plus(FakeMT5())
        self.assertGreater(p.order_calc_margin(p.ORDER_TYPE_BUY, "XAUUSD", 0.01, 4000.12), 0)
        self.assertAlmostEqual(p.order_calc_profit(p.ORDER_TYPE_BUY, "XAUUSD", 0.01, 4000.0, 4001.0), 1.0)

    def test_lists_disjoint_and_calc_only_minimal(self):
        self.assertFalse(ALLOWED & EXPLICITLY_DENIED)
        self.assertEqual(CALC_ONLY, {"order_calc_margin", "order_calc_profit"})
        self.assertTrue({"order_send", "order_check", "positions_get", "orders_get"} <= EXPLICITLY_DENIED)

    def test_immutable(self):
        with self.assertRaises(ReadOnlyViolation):
            ReadOnlyMT5Plus(FakeMT5()).order_send = lambda *a: None

    def test_pipeline_layer_still_blocks_calculators(self):
        # data calls go through the pipeline's ReadOnlyMT5 as a second allow-list
        with self.assertRaises(ReadOnlyViolation):
            ReadOnlyMT5(ReadOnlyMT5Plus(FakeMT5())).order_calc_margin

    def test_connect_never_authenticates_and_client_blocks_trading(self):
        fake = FakeMT5()
        client, proxy = connect(make_config()["engine"], module=fake)  # FakeMT5.initialize asserts no login
        with self.assertRaises(ReadOnlyViolation):
            client.mt5.order_send
        with self.assertRaises(ReadOnlyViolation):
            proxy.positions_get
        self.assertEqual(fake.trading_calls, [])


class TestSourceHasNoTradingCalls(unittest.TestCase):
    PATTERN = re.compile(r"\.(order_send|order_check|positions_get|positions_total|orders_get|orders_total|"
                         r"history_deals_get|history_orders_get|login)\s*\(")

    def test_grep(self):
        offenders = []
        for f in SRC.rglob("*.py"):
            for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                if self.PATTERN.search(line):
                    offenders.append(f"{f.name}:{i}: {line.strip()}")
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
