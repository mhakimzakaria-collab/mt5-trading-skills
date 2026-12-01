import copy
import json
import tempfile
import unittest
from pathlib import Path

from scalpkit.adapter.market import build_snapshot, verify_snapshot_file, write_snapshot
from scalpkit.adapter.mt5_readonly import connect
from scalpkit.core.config import ConfigError, load_config, validate
from scalpkit.report.render_text import render_market
from tests.fakes import UTC_NOW, FakeMT5
from tests.helpers import make_config

NOSLEEP = lambda s: None  # noqa: E731


def snap(fake=None, cfg=None, only=None):
    cfg = cfg or make_config()
    fake = fake or FakeMT5()
    client, proxy = connect(cfg["engine"], module=fake)
    return build_snapshot(cfg, client, proxy, only=only, utc_now=lambda: UTC_NOW, sleep=NOSLEEP), cfg, fake


class TestSnapshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s, cls.cfg, cls.fake = snap()
        cls.by = {e["canonical"]: e for e in cls.s["symbols"]}

    def test_no_trading_calls(self):
        self.assertEqual(self.fake.trading_calls, [])

    def test_resolution_outcomes(self):
        b = self.by
        self.assertEqual(b["XAUUSD"]["broker_symbol"], "XAUUSD")
        self.assertEqual(b["EURUSD"]["broker_symbol"], "EURUSD.m")
        self.assertEqual(b["XAGUSD"]["unavailable_reasons"], ["AMBIGUOUS"])
        self.assertEqual(b["NAS100"]["broker_symbol"], "USTEC")
        self.assertEqual(b["GBPUSD"]["unavailable_reasons"], ["NOT_FOUND"])
        self.assertEqual(len(self.s["symbols"]), 14)

    def test_availability(self):
        b = self.by
        self.assertEqual(b["XAUUSD"]["availability"], "AVAILABLE", b["XAUUSD"]["unavailable_reasons"])
        self.assertIn("TRADE_DISABLED", b["GER40"]["prelim_eligibility_flags"])
        self.assertEqual(b["GER40"]["availability"], "AVAILABLE")  # still analysable (market intelligence)
        self.assertIn("STALE_QUOTE_OR_MARKET_CLOSED", b["US30"]["unavailable_reasons"])
        self.assertEqual(b["XAUUSD"]["quote"]["quote_age_basis"], "verified_server_time_at_read")

    def test_closed_and_forming_bars(self):
        cols = self.s["candle_columns"]
        for tf, rows in self.s["candles"]["XAUUSD"].items():
            closed = [r[cols.index("is_closed")] for r in rows]
            self.assertFalse(closed[-1], tf)  # forming bar flagged
            self.assertTrue(all(closed[:-1]), tf)
            self.assertEqual(self.by["XAUUSD"]["timeframes"][tf]["closed_basis"], "server_now")

    def test_utc_column_where_clock_agrees(self):
        cols = self.s["candle_columns"]
        m5 = self.s["candles"]["XAUUSD"]["M5"]
        self.assertIsNotNone(m5[-1][cols.index("time_utc")])
        self.assertIsNone(m5[-1][cols.index("tz_flag")])

    def test_affordability_is_informational_and_no_balance(self):
        af = self.by["XAUUSD"]["affordability_info"]
        self.assertEqual(af["balance_source"], "CONFIG")
        self.assertAlmostEqual(af["risk_cap_money"], 2.0)  # 2% of 100
        self.assertAlmostEqual(af["money_per_price_unit_loss"], 1.0)
        self.assertNotIn("balance", self.s["account"])
        self.assertNotIn("12345678", json.dumps(self.s))  # login is masked

    def test_balance_read_when_authorised(self):
        cfg = make_config()
        cfg["engine"]["account"]["read_balance"] = True
        s2, _, _ = snap(cfg=cfg, only=["XAUUSD"])
        self.assertEqual(s2["account"]["balance"], 100.0)
        self.assertEqual(s2["symbols"][0]["affordability_info"]["balance_source"], "ACCOUNT")

    def test_prelim_flags_never_remove_symbol(self):
        syms = dict(FakeMT5().syms)
        syms["XAUUSD"] = dict(syms["XAUUSD"], volume_min=0.1, volume_step=0.1)
        s2, _, _ = snap(FakeMT5(symbols=syms), only=["XAUUSD"])
        e = s2["symbols"][0]
        self.assertIn("MIN_LOT_ABOVE_CONFIG", e["prelim_eligibility_flags"])
        self.assertEqual(e["availability"], "AVAILABLE")

    def test_spread_suitability(self):
        ss = self.by["XAUUSD"]["spread_suitability"]
        self.assertIsNotNone(ss["spread_to_atr_m5"])
        self.assertIsInstance(ss["m1_timing_allowed"], bool)

    def test_news_unavailable(self):
        self.assertEqual(self.s["news_status"], "UNAVAILABLE")

    def test_deterministic_hash(self):
        s2, _, _ = snap()
        self.assertEqual(self.s["snapshot_hash"], s2["snapshot_hash"])

    def test_hash_changes_with_data(self):
        syms = dict(FakeMT5().syms)
        syms["XAUUSD"] = dict(syms["XAUUSD"], _price=4001.0)
        s2, _, _ = snap(FakeMT5(symbols=syms))
        self.assertNotEqual(self.s["snapshot_hash"], s2["snapshot_hash"])

    def test_write_and_verify(self):
        d = write_snapshot(self.s, self.cfg["engine"]["output"]["runs_dir"])
        r = verify_snapshot_file(d / "snapshot.json")
        self.assertTrue(r["match"])
        self.assertTrue((d / "market.json").exists())

    def test_tamper_detected(self):
        d = Path(tempfile.mkdtemp())
        s = copy.deepcopy(self.s)
        s["run_id"] = "tamper"
        wd = write_snapshot(s, d)
        p = wd / "snapshot.json"
        data = json.loads(p.read_text())
        data["candles"]["XAUUSD"]["M5"][0][3] += 1.0
        p.write_text(json.dumps(data))
        self.assertFalse(verify_snapshot_file(p)["match"])

    def test_filter_symbols(self):
        s2, _, _ = snap(only=["XAUUSD", "EURUSD"])
        self.assertEqual([e["canonical"] for e in s2["symbols"]], ["XAUUSD", "EURUSD"])

    def test_render(self):
        txt = render_market(self.s)
        self.assertIn("XAUUSD", txt)
        self.assertIn("Broker clock: VERIFIED", txt)

    def test_unverified_clock_assumes_forming(self):
        s2, _, _ = snap(FakeMT5(live=False), only=["XAUUSD"])
        e = s2["symbols"][0]
        self.assertEqual(e["timeframes"]["M5"]["closed_basis"], "assumed_forming")
        self.assertEqual(s2["clock"]["sessions_enabled"], False)


class TestLiveRunRegressions(unittest.TestCase):
    def test_zero_tick_is_no_quote_not_spread_zero(self):
        s2, _, _ = snap(FakeMT5(zero_quote={"XAUUSD"}), only=["XAUUSD"])
        e = s2["symbols"][0]
        self.assertIn("NO_QUOTE", e["unavailable_reasons"])
        self.assertIsNone(e["quote"]["spread_price"])
        self.assertFalse(e["spread_suitability"]["m1_timing_allowed"])
        self.assertGreater(e["quote"]["quote_wait_seconds"], 0)

    def test_newly_selected_symbol_waits_for_history(self):
        fake = FakeMT5(unsynced={"XAUUSD": 1})
        s2, _, _ = snap(fake, only=["XAUUSD"])
        e = s2["symbols"][0]
        self.assertTrue(e["newly_added_to_market_watch"])
        self.assertEqual(e["unavailable_reasons"], [])
        self.assertGreater(e["timeframes"]["M5"]["history_sync_wait_seconds"], 0)

    def test_persistent_hole_is_flagged_not_filled(self):
        fake = FakeMT5(unsynced={"XAUUSD": 999})  # never syncs
        s2, _, _ = snap(fake, only=["XAUUSD"])
        e = s2["symbols"][0]
        self.assertIn("DATA_GAP_UNEXPLAINED_D1", e["unavailable_reasons"])
        self.assertEqual(len(s2["candles"]["XAUUSD"]["D1"]), 301 - 11)  # missing bars are not synthesised

    def test_quote_age_uses_read_time(self):
        # clock advances 30 s per call: a fixed run-start reference would give negative ages
        import datetime as dt
        t = [UTC_NOW]
        def clock():
            t[0] = t[0] + dt.timedelta(seconds=30)
            return t[0]
        cfg = make_config()
        fake = FakeMT5()
        client, proxy = connect(cfg["engine"], module=fake)
        s2 = build_snapshot(cfg, client, proxy, only=["XAUUSD", "EURUSD"], utc_now=clock, sleep=NOSLEEP)
        for e in s2["symbols"]:
            self.assertGreaterEqual(e["quote"]["quote_age_seconds"], 0, e["canonical"])


class TestConfig(unittest.TestCase):
    def test_examples_load(self):
        c = load_config()
        self.assertEqual(c["risk"]["risk_cap_pct"], 2.0)
        self.assertEqual(c["engine"]["account"]["read_balance"], True)  # approved 2026-12-01
        self.assertEqual(len(c["universe"]["symbols"]), 14)

    def test_duplicate_canonical(self):
        c = load_config()
        c["universe"]["symbols"].append({"canonical": "xauusd"})
        with self.assertRaises(ConfigError):
            validate(c)


if __name__ == "__main__":
    unittest.main()
