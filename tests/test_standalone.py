"""Standalone package: extracted read-only primitives, packaged configuration, no private dependency."""

import datetime as dt
import os
import re
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from scalpkit.core import config as C
from scalpkit.mt5base import frames, indicators, timeframes, timezones
from scalpkit.mt5base.client import ALLOWED_FUNCTIONS, MT5Client, ReadOnlyMT5
from scalpkit.mt5base.errors import MT5ConnectionError, ReadOnlyViolation
from tests.fakes import FakeMT5

SRC = Path(__file__).resolve().parents[1] / "src" / "scalpkit"


class TestNoPrivateDependency(unittest.TestCase):
    def test_no_import_of_the_private_pipeline(self):
        pat = re.compile(r"^\s*(from|import)\s+mt5_gdrive\b", re.M)
        offenders = [str(f.relative_to(SRC)) for f in SRC.rglob("*.py") if pat.search(f.read_text(encoding="utf-8"))]
        self.assertEqual(offenders, [])

    def test_no_drive_or_oauth_code_extracted(self):
        text = "\n".join(f.read_text(encoding="utf-8") for f in (SRC / "mt5base").glob("*.py"))
        for bad in ("googleapiclient", "google.oauth2", "InstalledAppFlow", "client_secret", "token.json", "upload"):
            self.assertNotIn(bad, text)

    def test_provenance_headers(self):
        for f in (SRC / "mt5base").glob("*.py"):
            if f.name != "__init__.py":
                self.assertIn("Derived from mt5-gdrive", f.read_text(encoding="utf-8").splitlines()[0], f.name)


class TestExtractedClient(unittest.TestCase):
    def test_base_allow_list_blocks_trading(self):
        p = ReadOnlyMT5(FakeMT5())
        for fn in ("order_send", "order_check", "positions_get", "orders_get", "order_calc_margin", "login"):
            with self.assertRaises(ReadOnlyViolation):
                getattr(p, fn)
        self.assertNotIn("order_send", ALLOWED_FUNCTIONS)

    def test_login_settings_refused(self):
        for bad in ({"login": 1}, {"password_env": "X"}, {"server": "S"}):
            with self.assertRaises(MT5ConnectionError):
                MT5Client(bad, module=FakeMT5()).connect()

    def test_connects_without_credentials(self):
        c = MT5Client({}, module=FakeMT5())
        c.connect()
        self.assertTrue(c.connected)
        self.assertEqual(c.server, "Fake-Demo")
        self.assertTrue(c.broker_info()["account"].startswith("*"))


class TestExtractedPrimitives(unittest.TestCase):
    def test_broker_clock_presets(self):
        ny = timezones.BrokerClock.from_name("NY_CLOSE")
        dec = dt.datetime(2026, 12, 1, 12, tzinfo=dt.timezone.utc)
        jul = dt.datetime(2026, 7, 1, 12, tzinfo=dt.timezone.utc)
        self.assertEqual(ny.utc_offset_seconds_at(dec), 7200)
        self.assertEqual(ny.utc_offset_seconds_at(jul), 10800)

    def test_observe_offset_freshness(self):
        now = dt.datetime(2026, 12, 1, 12, 0, 30, tzinfo=dt.timezone.utc)
        fresh = timezones.observe_offset(int(now.timestamp()) + 7200 - 2, now)
        stale = timezones.observe_offset(int(now.timestamp()) + 7200 - 400, now)
        self.assertTrue(fresh.fresh)
        self.assertEqual(fresh.offset_seconds, 7200)
        self.assertFalse(stale.fresh)

    def test_rates_to_frame(self):
        arr = np.zeros(2, dtype=[("time", "<i8"), ("open", "<f8"), ("high", "<f8"), ("low", "<f8"), ("close", "<f8"),
                                 ("tick_volume", "<u8"), ("spread", "<i4"), ("real_volume", "<u8")])
        df = frames.rates_to_frame(arr)
        self.assertEqual(list(df.columns), frames.RATE_COLUMNS)
        self.assertTrue(frames.rates_to_frame(None).empty)
        with self.assertRaises(ValueError):
            frames.rates_to_frame(np.zeros(1, dtype=[("time", "<i8")]))

    def test_atr_wilder_seed(self):
        h = pd.Series([2.0, 3.0, 4.0, 3.5, 5.0, 4.0])
        lo = pd.Series([1.0, 1.5, 2.5, 2.0, 3.0, 3.0])
        c = pd.Series([1.5, 2.5, 3.5, 3.0, 4.5, 3.5])
        fr = pd.DataFrame({"high": h, "low": lo, "close": c, "segment_id": 0, "usable": True})
        p = {"ema_fast": 2, "ema_slow": 3, "adx_period": 3, "atr_period": 3, "atr_long_period": 3, "bb_period": 2,
             "bb_std": 2.0, "slope_lookback": 1, "vol_percentile_window": 4}
        atr = indicators.compute_indicators(fr, p)["atr"]
        tr = [1.0, 1.5, 1.5]  # first three true ranges
        self.assertAlmostEqual(atr.iloc[2], sum(tr) / 3)
        self.assertTrue(np.isnan(atr.iloc[1]))

    def test_timeframes(self):
        self.assertEqual(timeframes.get_timeframe("m15").seconds, 900)
        with self.assertRaises(ValueError):
            timeframes.get_timeframe("H2")


class TestPackagedConfiguration(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old = {k: os.environ.get(k) for k in ("MASI_CONFIG_DIR", "MASI_HOME")}

    def tearDown(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_packaged_defaults_without_any_local_files(self):
        cfg = C.load_config(self.tmp / "nothing-here")
        self.assertTrue(all(v["base"] == "packaged" and not v["override"] for v in cfg["_sources"].values()))

    def test_universe_and_risk_defaults(self):
        cfg = C.load_config(self.tmp)
        canon = [s["canonical"] for s in cfg["universe"]["symbols"]]
        self.assertEqual(canon, ["XAUUSD", "XAGUSD", "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCHF", "USDCAD",
                                 "NAS100", "US30", "SPX500", "GER40", "WTI", "BRENT"])
        r = cfg["risk"]
        self.assertEqual((r["start_balance"], r["leverage"], r["fixed_lot"], r["risk_cap_pct"]), (100.0, 500, 0.01, 2.0))
        self.assertEqual(r["research_scenarios"], {"moderate": 3.0, "wide": 5.0})
        ks = r["kill_switch"]
        self.assertEqual((ks["hard_stop_balance"], ks["hwm_threshold"], ks["trailing_drawdown_pct"]), (50.0, 300.0, 25.0))
        self.assertTrue(r["single_entry_only"])
        self.assertEqual(r["max_open_positions"], 1)

    def test_init_config_and_override(self):
        written = C.init_config(self.tmp)
        self.assertEqual(len(written), 3)
        self.assertEqual(C.init_config(self.tmp), [])  # no overwrite without force
        (self.tmp / "risk.yaml").write_text("risk_cap_pct: 1.5\n", encoding="utf-8")
        cfg = C.load_config(self.tmp)
        self.assertEqual(cfg["risk"]["risk_cap_pct"], 1.5)
        self.assertEqual(cfg["risk"]["fixed_lot"], 0.01)
        self.assertTrue(cfg["_sources"]["risk"]["override"])

    def test_env_config_dir_and_home(self):
        (self.tmp / "risk.yaml").write_text("risk_cap_pct: 1.0\n", encoding="utf-8")
        os.environ["MASI_CONFIG_DIR"] = str(self.tmp)
        os.environ["MASI_HOME"] = str(self.tmp / "home")
        self.assertEqual(C.load_config()["risk"]["risk_cap_pct"], 1.0)
        self.assertEqual(C.resolve_path("runs"), self.tmp / "home" / "runs")
        self.assertEqual(C.resolve_path(self.tmp / "abs"), self.tmp / "abs")


if __name__ == "__main__":
    unittest.main()


class TestCommandLine(unittest.TestCase):
    """The CLI must import and run offline commands (regression: a broken literal once escaped the suite)."""

    def run_cli(self, *args):
        import contextlib
        import io
        from scalpkit import cli
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.main(list(args))
        return code, buf.getvalue()

    def test_safety(self):
        code, out = self.run_cli("safety")
        self.assertEqual(code, 0)
        self.assertIn("order_send", out)
        self.assertIn("explicitly_denied", out)

    def test_init_config(self):
        d = tempfile.mkdtemp()
        code, out = self.run_cli("init-config", "--dir", d)
        self.assertEqual(code, 0)
        self.assertEqual(len(list(Path(d).glob("*.example.yaml"))), 3)
        code, out = self.run_cli("init-config", "--dir", d)
        self.assertIn("nothing written", out)

    def test_demo(self):
        d = tempfile.mkdtemp()
        code, out = self.run_cli("demo", "--out", d)
        self.assertEqual(code, 0)
        self.assertIn("SYNTHETIC", out)
        self.assertTrue((Path(d) / "SYNTHETIC_plans.json").exists())

    def test_live_commands_fail_cleanly_without_mt5(self):
        import sys
        if sys.platform == "win32":
            self.skipTest("on Windows a real terminal may be installed; covered by live validation")
        code, _ = self.run_cli("market", "--no-write")
        self.assertEqual(code, 3)  # MT5 unavailable, never a crash
