"""Read-only closed-candle validation script (scripts/check_snapshot_candles.py, live-validation evidence)."""

import contextlib
import copy
import io
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from scalpkit.adapter.market import build_snapshot
from scalpkit.adapter.mt5_readonly import connect
from scalpkit.engines import plan_runner
from tests.fakes import UTC_NOW, FakeMT5
from tests.helpers import make_config

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_snapshot_candles", ROOT / "scripts" / "check_snapshot_candles.py")
chk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(chk)


class TestClosedCandleCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg = make_config()
        fake = FakeMT5()
        client, proxy = connect(cfg["engine"], module=fake)
        cls.snap = build_snapshot(cfg, client, proxy, only=["XAUUSD", "EURUSD"], utc_now=lambda: UTC_NOW,
                                  sleep=lambda s: None)
        cls.scalp = plan_runner.run(cls.snap, cfg)
        cls.cols = cls.snap["candle_columns"]
        assert fake.trading_calls == []

    def _rows(self, s, tf="M5"):
        return s["candles"]["XAUUSD"][tf]

    def test_clean_snapshot_and_scalp_pass(self):
        ok, lines = chk.check(self.snap, {"scalp_A1_intelligence": self.scalp})
        self.assertTrue(ok, "\n".join(lines))
        self.assertTrue(lines[0].endswith("PASS"))
        self.assertTrue(any("verified server clock" in x for x in lines))

    def test_timestamp_on_300_boundary_is_not_proof_of_closure(self):
        # the forming M5 candle opens on a 300 s boundary; flagging it closed must FAIL against the observation time
        s = copy.deepcopy(self.snap)
        ic, it = self.cols.index("is_closed"), self.cols.index("time_raw")
        last = self._rows(s)[-1]
        self.assertEqual(int(last[it]) % 300, 0)
        last[ic] = True
        ok, lines = chk.check(s, None, tol=0)
        self.assertFalse(ok)
        self.assertTrue(any(x.startswith("FAIL: XAUUSD M5") and "AFTER the observation time" in x for x in lines))

    def test_future_candle_fails(self):
        s = copy.deepcopy(self.snap)
        ic, it = self.cols.index("is_closed"), self.cols.index("time_raw")
        rows = self._rows(s, "H1")
        future = list(rows[-1])
        future[it] = int(rows[-1][it]) + 3 * 3600
        future[ic] = True
        rows[-1][ic] = True
        rows.append(future)
        ok, lines = chk.check(s, None)
        self.assertFalse(ok)
        self.assertTrue(any("XAUUSD H1" in x and x.startswith("FAIL") for x in lines))

    def test_forming_candle_not_newest_fails(self):
        s = copy.deepcopy(self.snap)
        ic = self.cols.index("is_closed")
        self._rows(s)[-3][ic] = False
        ok, lines = chk.check(s, None)
        self.assertFalse(ok)
        self.assertTrue(any("forming candle(s) not limited to the newest row" in x for x in lines))

    def test_close_during_fetch_is_note_within_tolerance(self):
        s = copy.deepcopy(self.snap)
        e = next(x for x in s["symbols"] if x["canonical"] == "XAUUSD")
        ic, it = self.cols.index("is_closed"), self.cols.index("time_raw")
        newest_closed = [r for r in self._rows(s) if r[ic]][-1]
        e["quote"]["read_server_now_raw"] = int(newest_closed[it]) + 300 - 30  # quote read 30 s before that close
        ok, lines = chk.check(s, None, tol=120)
        self.assertTrue(ok, "\n".join(lines))
        self.assertTrue(any(x.startswith("NOTE: XAUUSD M5") for x in lines))
        ok2, _ = chk.check(s, None, tol=10)
        self.assertFalse(ok2)

    def test_analysis_time_mismatch_and_hash_mismatch_fail(self):
        sc = copy.deepcopy(self.scalp)
        sym = next(x for x in sc["symbols"] if x.get("analysis_time_raw"))
        sym["analysis_time_raw"] += 300
        ok, lines = chk.check(self.snap, {"scalp_A1_intelligence": sc})
        self.assertFalse(ok)
        self.assertTrue(any("is not the close of the newest closed M5 candle" in x for x in lines))
        sc2 = copy.deepcopy(self.scalp)
        sc2["snapshot_hash"] = "0" * 64
        ok2, lines2 = chk.check(self.snap, {"scalp_B_intelligence": sc2})
        self.assertFalse(ok2)
        self.assertTrue(any("does not match the snapshot" in x for x in lines2))

    def test_unverified_clock_is_warned(self):
        s = copy.deepcopy(self.snap)
        s.pop("server_now_raw", None)
        for e in s["symbols"]:
            (e.get("quote") or {}).pop("read_server_now_raw", None)
        ok, lines = chk.check(s, None, tol=300)
        self.assertTrue(any(x.startswith("WARNING: XAUUSD: broker clock not verified") for x in lines), "\n".join(lines))

    def test_missing_observation_time_fails(self):
        s = copy.deepcopy(self.snap)
        s.pop("server_now_raw", None)
        for e in s["symbols"]:
            (e.get("quote") or {}).pop("read_server_now_raw", None)
            (e.get("quote") or {}).pop("tick_time_raw", None)
        ok, lines = chk.check(s, None)
        self.assertFalse(ok)
        self.assertTrue(any("closure cannot be verified" in x for x in lines))

    def test_cli_exit_codes_and_privacy(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()):
            p = Path(d)
            (p / "snapshot.json").write_text(json.dumps(self.snap), encoding="utf-8")
            (p / "scalp_A1_intelligence.json").write_text(json.dumps(self.scalp), encoding="utf-8")
            out = p / "closed_candles.txt"
            self.assertEqual(chk.main([str(p / "snapshot.json"), d, "--out", str(out)]), 0)
            text = out.read_text(encoding="utf-8")
            self.assertIn("PASS", text)
            for secret in ("12345678", "balance", "equity", "company", "server_name", "login"):
                self.assertNotIn(secret, text.lower())
            self.assertEqual(chk.main([str(p / "missing.json")]), 2)
            bad = copy.deepcopy(self.snap)
            bad["candles"]["XAUUSD"]["M5"][-1][self.cols.index("is_closed")] = True
            (p / "bad.json").write_text(json.dumps(bad), encoding="utf-8")
            self.assertEqual(chk.main([str(p / "bad.json"), "--fetch-tolerance-seconds", "0"]), 1)

    def test_script_is_read_only(self):
        src = (ROOT / "scripts" / "check_snapshot_candles.py").read_text(encoding="utf-8")
        for banned in ("import MetaTrader5", "order_send", "import scalpkit", "from scalpkit"):
            self.assertNotIn(banned, src)


if __name__ == "__main__":
    unittest.main()
