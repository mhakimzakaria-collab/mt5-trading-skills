import unittest

from scalpkit.adapter.mt5_readonly import ReadOnlyMT5Plus
from scalpkit.adapter.specs import calc_figures, formula_margin, normalise_lots, quote, symbol_spec
from tests.fakes import FakeMT5


class TestLots(unittest.TestCase):
    def test_exact(self):
        self.assertEqual(normalise_lots(0.01, 0.01, 0.01), {"lots": 0.01, "status": "OK", "requested": 0.01})

    def test_round_down_never_up(self):
        x = normalise_lots(0.019, 0.01, 0.01)
        self.assertEqual((x["lots"], x["status"]), (0.01, "ROUNDED_DOWN"))

    def test_float_step_precision(self):
        self.assertEqual(normalise_lots(0.07, 0.01, 0.01)["lots"], 0.07)

    def test_min_lot_above_config(self):
        x = normalise_lots(0.01, 0.1, 0.1)
        self.assertEqual((x["lots"], x["status"]), (0.1, "MIN_LOT_ABOVE_CONFIG"))

    def test_max_cap(self):
        self.assertEqual(normalise_lots(500, 0.01, 0.01, 100)["lots"], 100.0)


class TestSpecs(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMT5()
        self.p = ReadOnlyMT5Plus(self.fake)

    def test_spec_fields_and_enums(self):
        s = symbol_spec(self.fake.symbol_info("XAUUSD"))
        self.assertEqual((s["contract_size"], s["tick_size"], s["tick_value_loss"]), (100.0, 0.01, 1.0))
        self.assertEqual((s["trade_mode"], s["calc_mode"]), ("FULL", "CFD_LEVERAGE"))
        self.assertEqual(symbol_spec(self.fake.symbol_info("DE40"))["trade_mode"], "DISABLED")

    def test_quote_spread(self):
        s = symbol_spec(self.fake.symbol_info("XAUUSD"))
        q = quote(self.fake.symbol_info_tick("XAUUSD"), s["point"])
        self.assertEqual(q["spread_points"], 12)
        self.assertAlmostEqual(q["spread_price"], 0.12, places=9)

    def test_xau_figures(self):
        s = symbol_spec(self.fake.symbol_info("XAUUSD"))
        q = quote(self.fake.symbol_info_tick("XAUUSD"), s["point"])
        f = calc_figures(self.p, s, q, 0.01, 500, "USD")
        self.assertEqual(f["margin_source"], "order_calc_margin")
        self.assertAlmostEqual(f["margin_buy"], 0.01 * 100 * q["ask"] / 500)
        self.assertAlmostEqual(f["margin_formula"], f["margin_buy"])
        self.assertAlmostEqual(f["money_per_price_unit_loss"], 1.0)  # 0.01 lot gold: $1 per $1 move
        self.assertEqual(f["tick_value_check"]["deviation_pct"], 0.0)

    def test_forex_formula_conversion(self):
        s = symbol_spec(self.fake.symbol_info("EURUSD.m"))
        self.assertAlmostEqual(formula_margin(s, 0.01, 1.08, 500, "USD"), 0.01 * 100000 / 500 * 1.08)
        self.assertIsNone(formula_margin(s, 0.01, 1.08, 500, "JPY"))

    def test_plain_cfd_formula_not_guessed(self):
        s = symbol_spec(dict(self.fake.symbol_info("XAUUSD"), trade_calc_mode=2))
        self.assertIsNone(formula_margin(s, 0.01, 4000, 500, "USD"))

    def test_effective_leverage(self):
        s = symbol_spec(self.fake.symbol_info("XAUUSD"))
        q = quote(self.fake.symbol_info_tick("XAUUSD"), s["point"])
        self.assertEqual(calc_figures(self.p, s, q, 0.01, 500, "USD")["effective_leverage"], 500.0)

    def test_cfd_other_currency_not_converted(self):
        s = symbol_spec(self.fake.symbol_info("DE40"))
        self.assertIsNone(formula_margin(s, 0.01, 24000, 500, "USD"))


if __name__ == "__main__":
    unittest.main()
