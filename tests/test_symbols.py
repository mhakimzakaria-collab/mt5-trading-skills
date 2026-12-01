import unittest

from scalpkit.adapter.symbols import AMBIGUOUS, NOT_FOUND, RESOLVED, resolve_one, resolve_universe

SFX = [".m", ".r", ".pro", "-ecn", "+", "m"]


def r(canon, names, aliases=(), overrides=None):
    return resolve_one({"canonical": canon, "aliases": list(aliases)}, names, SFX, overrides or {})


class TestResolution(unittest.TestCase):
    def test_exact(self):
        x = r("XAUUSD", ["XAUUSD", "XAUUSD.m"])
        self.assertEqual((x["status"], x["broker_symbol"], x["method"]), (RESOLVED, "XAUUSD", "exact"))

    def test_case_insensitive(self):
        self.assertEqual(r("EURUSD", ["eurusd"])["broker_symbol"], "eurusd")

    def test_alias(self):
        x = r("XAUUSD", ["GOLD", "SILVER"], aliases=["GOLD"])
        self.assertEqual((x["status"], x["broker_symbol"], x["method"]), (RESOLVED, "GOLD", "alias"))

    def test_alias_ambiguous(self):
        x = r("NAS100", ["USTEC", "US100"], aliases=["USTEC", "US100"])
        self.assertEqual(x["status"], AMBIGUOUS)
        self.assertEqual(x["candidates"], ["US100", "USTEC"])

    def test_suffix(self):
        x = r("EURUSD", ["EURUSD.m", "GBPUSD.m"])
        self.assertEqual((x["status"], x["broker_symbol"], x["method"]), (RESOLVED, "EURUSD.m", "suffix"))

    def test_suffix_on_alias(self):
        x = r("WTI", ["USOIL.pro"], aliases=["USOIL"])
        self.assertEqual(x["broker_symbol"], "USOIL.pro")

    def test_suffix_ambiguous(self):
        x = r("XAGUSD", ["XAGUSD.m", "XAGUSD.r"])
        self.assertEqual(x["status"], AMBIGUOUS)

    def test_unknown_suffix_not_matched(self):
        self.assertEqual(r("EURUSD", ["EURUSDX_weird"])["status"], NOT_FOUND)

    def test_prefix_not_confused(self):
        # US30 must not match US3000 or US30F (unknown suffix)
        self.assertEqual(r("US30", ["US3000", "US30F"])["status"], NOT_FOUND)

    def test_not_found(self):
        self.assertEqual(r("BRENT", ["EURUSD"])["status"], NOT_FOUND)

    def test_override(self):
        x = r("NAS100", ["USTEC", "US100"], aliases=["USTEC", "US100"], overrides={"NAS100": "USTEC"})
        self.assertEqual((x["status"], x["broker_symbol"], x["method"]), (RESOLVED, "USTEC", "override"))

    def test_override_missing_is_not_found(self):
        x = r("NAS100", ["USTEC"], overrides={"NAS100": "NAS100.cash"})
        self.assertEqual((x["status"], x["method"]), (NOT_FOUND, "override_not_found"))

    def test_universe_order_preserved(self):
        uni = {"known_suffixes": SFX, "symbols": [{"canonical": "B"}, {"canonical": "A"}]}
        self.assertEqual([x["canonical"] for x in resolve_universe(uni, ["A", "B"])], ["B", "A"])


if __name__ == "__main__":
    unittest.main()
