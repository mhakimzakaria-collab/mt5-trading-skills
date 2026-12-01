"""Market-data providers: the analysis engine works from any provider, offline providers need no MT5."""

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scalpkit.core.config import load_config
from scalpkit.demo import aggregate, synthetic_m5
from scalpkit.engines import plan_runner
from scalpkit.providers import (HistoricalCSVProvider, LiveMT5Provider, ProviderError, RemoteAPIProvider,
                                SavedSnapshotProvider, SyntheticProvider, make_provider)
from scalpkit.providers.csv_provider import write_frames
from tests.fakes import FakeMT5
from tests.helpers import make_config


def csv_dir(n=2094, seed=2):
    d = Path(tempfile.mkdtemp())
    m5 = synthetic_m5(seed=seed).iloc[:n].reset_index(drop=True)
    frames = {"M5": m5, **{tf: aggregate(m5, sec).drop(columns=["is_closed"]) for tf, sec in
                           (("M15", 900), ("M30", 1800), ("H1", 3600), ("D1", 86400))}}
    write_frames(d, "SYNTH", frames)
    (d / "symbols.yaml").write_text("SYNTH: {point: 0.01, tick_size: 0.01, tick_value: 1.0, contract_size: 100.0}\n",
                                    encoding="utf-8")
    return d, m5


class TestCSVProvider(unittest.TestCase):
    def test_snapshot_and_plans(self):
        d, _ = csv_dir()
        snap = HistoricalCSVProvider(d).snapshot()
        self.assertEqual(snap["provider"], "csv")
        self.assertEqual([s["canonical"] for s in snap["symbols"]], ["SYNTH"])
        res = plan_runner.run(snap, load_config())
        self.assertEqual(res["symbols"][0]["status"], "OK")
        self.assertIn(res["symbols"][0]["decision"], ("BUY", "SELL", "WAIT", "NO TRADE"))

    def test_asof_replay_equals_truncated_files(self):
        d, m5 = csv_dir(2140)
        T = int(m5["time_raw"].iloc[2093]) + 300
        a = HistoricalCSVProvider(d, asof=T).snapshot()
        d2, _ = csv_dir(2094)
        b = HistoricalCSVProvider(d2, asof=T).snapshot()
        self.assertEqual(a["candles"], b["candles"])
        pa = plan_runner.run(a, load_config())["symbols"][0]["plans"]
        pb = plan_runner.run(b, load_config())["symbols"][0]["plans"]
        self.assertEqual(pa, pb)

    def test_time_column_and_validation(self):
        d = Path(tempfile.mkdtemp())
        (d / "ABC_M5.csv").write_text("time,open,high,low,close\n2026-01-05 10:00,1,2,0.5,1.5\n", encoding="utf-8")
        snap = HistoricalCSVProvider(d).snapshot()
        self.assertEqual(snap["candles"]["ABC"]["M5"][0][0], 1767607200)
        (d / "BAD_M5.csv").write_text("time_raw,open,high,low,close\n0,1,0.5,0.4,1.5\n", encoding="utf-8")
        with self.assertRaises(ProviderError):
            HistoricalCSVProvider(d).snapshot()
        with self.assertRaises(ProviderError):
            HistoricalCSVProvider(Path(tempfile.mkdtemp())).snapshot()


class TestOtherProviders(unittest.TestCase):
    def test_synthetic_default_matches_demo(self):
        res = plan_runner.run(SyntheticProvider().snapshot(), load_config())
        self.assertTrue(any(p["lifecycle_state"] == "ENTRY_READY" for p in res["symbols"][0]["plans"]))

    def test_saved_snapshot_provider(self):
        from scalpkit.adapter.market import build_snapshot, write_snapshot
        from scalpkit.adapter.mt5_readonly import connect
        cfg = make_config()
        client, proxy = connect(cfg["engine"], module=FakeMT5())
        snap = build_snapshot(cfg, client, proxy, only=["XAUUSD"], sleep=lambda s: None)
        write_snapshot(snap, cfg["engine"]["output"]["runs_dir"])
        prov = SavedSnapshotProvider(cfg, "latest")
        self.assertEqual(prov.snapshot()["snapshot_hash"], snap["snapshot_hash"])
        self.assertIsNone(prov.calculator())

    def test_live_provider_with_fake_terminal(self):
        cfg = make_config()
        fake = FakeMT5()
        prov = LiveMT5Provider(cfg, module=fake)
        self.assertIsNone(prov.calculator())
        snap = prov.snapshot(["XAUUSD"])
        self.assertEqual(snap["provider"], "mt5")
        calc = prov.calculator()
        out = calc(1, "XAUUSD", 0.01, 4000.0, 3999.0, 4002.0)
        self.assertAlmostEqual(out["loss_at_sl"], -1.0)
        prov.close()
        self.assertEqual(fake.trading_calls, [])

    def test_remote_is_a_documented_stub(self):
        with self.assertRaises(ProviderError):
            RemoteAPIProvider("https://example.invalid").snapshot()

    def test_factory(self):
        cfg = load_config()
        self.assertIsInstance(make_provider("synthetic", cfg, "2:2094"), SyntheticProvider)
        with self.assertRaises(ProviderError):
            make_provider("csv", cfg)
        with self.assertRaises(ProviderError):
            make_provider("nope", cfg)


class TestOfflineWithoutMT5(unittest.TestCase):
    def test_offline_paths_never_import_metatrader5(self):
        code = ("import sys; sys.modules['MetaTrader5'] = None\n"   # any import attempt would raise ImportError
                "from scalpkit.core.config import load_config\n"
                "from scalpkit.providers import SyntheticProvider\n"
                "from scalpkit.engines import plan_runner\n"
                "r = plan_runner.run(SyntheticProvider().snapshot(), load_config())\n"
                "print(r['symbols'][0]['decision'])\n")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(out.stdout.strip(), ("BUY", "SELL", "WAIT", "NO TRADE"))

    def test_cli_offline_providers(self):
        from scalpkit import cli
        d, _ = csv_dir()
        home = tempfile.mkdtemp()
        import os
        old = os.environ.get("MASI_HOME")
        os.environ["MASI_HOME"] = home
        try:
            for args in (["scalp", "--provider", "synthetic"], ["analyze", "--provider", "csv", "--source", str(d)],
                         ["snd", "--provider", "synthetic", "--tf", "M15"]):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    self.assertEqual(cli.main(args), 0, args)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(["scalp", "--provider", "remote"]), 2)
        finally:
            if old is None:
                os.environ.pop("MASI_HOME", None)
            else:
                os.environ["MASI_HOME"] = old


if __name__ == "__main__":
    unittest.main()
