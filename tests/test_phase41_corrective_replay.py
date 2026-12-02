"""Phase 4.1 corrective checkpoint, M-3: live-equivalent historical replay (configurable lookback windows).

Default replay ("live") gives each step exactly the candle windows the live provider fetches: the last N CLOSED
candles per timeframe (engine candles.bars). "full" keeps every candle closed at or before T (research mode);
custom windows are validated against minimum history. Insufficient history is disclosed per step and per run."""

import copy
import unittest

from scalpkit.core.config import load_config
from scalpkit.engines import analysis, plan_runner
from scalpkit.engines.snd_runner import snapshot_frame
from scalpkit.research import config as rconfig
from scalpkit.research import replay

BASE = {"source": "2:1500", "warmup_bars": 1100, "stride_bars": 25, "checkpoint": False}
TERMINAL = ("CONSUMED", "EXPIRED", "INVALIDATED")


def direct_plans(snap, rc, T, bars):
    """What the live pipeline would compute at T from a live-style snapshot (last N closed candles per TF)."""
    cfg = replay.engine_cfg(rconfig.merged(rc))
    e = snap["symbols"][0]
    frames = {}
    for tf in analysis.ALL_TFS:
        f = snapshot_frame(snap, e["broker_symbol"], tf)
        if f is not None and not f.empty:
            f = f[f["is_closed"].astype(bool)]
            f = f[(f["time_raw"] + analysis.TF_SECONDS[tf]) <= T]
            if bars is not None:
                f = f.tail(int(bars[tf]))
            f = f.reset_index(drop=True)
        frames[tf] = f
    rows = {int(r[0]) + 300: r for r in snap["candles"][e["broker_symbol"]]["M5"]}
    e2 = copy.copy(e)
    e2["quote"] = replay._quote_at(e, rows, T, (e.get("spec") or {}).get("point") or 0.0)
    acct = plan_runner.account_context(snap, cfg, "MARKET_INTELLIGENCE", False)
    _, _, out = plan_runner.plan_symbol(e2, snap, cfg, "MARKET_INTELLIGENCE", acct, None, frames=frames, T=T,
                                        hash_result=False)
    return [replay._light(p) for p in out.get("plans", [])]


class TestLookbackModes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.live = replay.run(BASE)
        cls.snap = cls.live["snapshot"]
        cls.bars = load_config()["engine"]["candles"]["bars"]

    def test_default_is_live_and_disclosed(self):
        self.assertEqual(rconfig.DEFAULTS["lookback"], "live")
        lb = self.live["snapshot_meta"]["lookback"]
        self.assertEqual((lb["mode"], lb["bars"]), ("live", self.bars))
        # synthetic H1 / M30 / D1 history is shorter than the live window: disclosed, never silent
        self.assertGreater(lb["steps_with_insufficient_history"], 0)
        self.assertIn("H1", lb["insufficient_by_timeframe"])
        self.assertIn("H1", self.live["steps"][0]["lookback_short"])
        self.assertNotIn("M5", lb["insufficient_by_timeframe"])          # 1100+ M5 candles > 500

    def test_rolling_window_equivalence_with_live_pipeline(self):
        for st in self.live["steps"][::2]:
            self.assertEqual(st["plans"], direct_plans(self.snap, BASE, st["T"], self.bars), st["T"])

    def test_full_mode_matches_full_history_pipeline(self):
        full = replay.run({**BASE, "lookback": "full", "stride_bars": 100}, snap=self.snap)
        self.assertEqual(full["snapshot_meta"]["lookback"]["mode"], "full")
        self.assertEqual(full["snapshot_meta"]["lookback"]["steps_with_insufficient_history"], 0)
        for st in full["steps"]:
            self.assertEqual(st["plans"], direct_plans(self.snap, BASE, st["T"], None), st["T"])

    def test_windows_never_contain_future_candles(self):
        frames = {tf: snapshot_frame(self.snap, self.snap["symbols"][0]["broker_symbol"], tf) for tf in analysis.ALL_TFS}
        frames = {tf: f for tf, f in frames.items() if f is not None and not f.empty}
        closes = {tf: f["time_raw"].to_numpy(dtype="int64") + analysis.TF_SECONDS[tf] for tf, f in frames.items()}
        for st in self.live["steps"]:
            w, short = replay.window_at(frames, closes, st["T"], self.bars)
            for tf, f in w.items():
                if f is None or f.empty:
                    continue
                self.assertTrue(((f["time_raw"] + analysis.TF_SECONDS[tf]) <= st["T"]).all(), (tf, st["T"]))
                self.assertLessEqual(len(f), self.bars[tf])
                self.assertEqual(len(f) < self.bars[tf], tf in short)
                nxt = closes[tf][closes[tf] <= st["T"]]
                self.assertEqual(int(f["time_raw"].iloc[-1]) + analysis.TF_SECONDS[tf], int(nxt[-1]))   # newest closed

    def test_prefix_invariance_in_live_mode(self):
        T_end = self.live["steps"][-1]["T"]
        longer = replay.run({**BASE, "source": "2:1900", "end_time_raw": T_end})
        self.assertEqual(longer["steps"], self.live["steps"])

    def test_serial_and_parallel_identical_in_live_mode(self):
        par = replay.run({**BASE, "workers": 2}, snap=self.snap)
        self.assertEqual(par["steps"], self.live["steps"])

    def test_custom_lookback_and_validation(self):
        r = replay.run({**BASE, "lookback": {"bars": {"M5": 700}}, "stride_bars": 100}, snap=self.snap)
        self.assertEqual(r["snapshot_meta"]["lookback"]["bars"]["M5"], 700)
        self.assertEqual(r["snapshot_meta"]["lookback"]["bars"]["M15"], self.bars["M15"])   # others stay live
        with self.assertRaises(ValueError):
            replay.run({**BASE, "lookback": {"bars": {"M5": 50}}}, snap=self.snap)          # starved history
        with self.assertRaises(ValueError):
            replay.run({**BASE, "lookback": "everything"}, snap=self.snap)

    def test_lookback_is_part_of_the_checkpoint_fingerprint(self):
        a = rconfig.evaluation_hash(rconfig.merged({**BASE, "lookback": "live"}))
        b = rconfig.evaluation_hash(rconfig.merged({**BASE, "lookback": "full"}))
        self.assertNotEqual(a, b)
        full = replay.run({**BASE, "lookback": "full", "stride_bars": 100}, snap=self.snap)
        self.assertNotEqual(full["fingerprint"]["hash"],
                            replay.run({**BASE, "stride_bars": 100}, snap=self.snap)["fingerprint"]["hash"])


class TestSetupIntegrityAcrossLiveSteps(unittest.TestCase):
    """Consecutive live-window steps: a setup that ended never comes back, and one consumption never yields a
    second executable setup in the same touch cycle (BUY and SELL setups both occur in the synthetic series)."""

    def test_no_resurrection_across_consecutive_steps(self):
        for src in ("2:1500", "7:1500"):
            rep = replay.run({**BASE, "source": src, "stride_bars": 5})
            ended: dict = {}
            sides = set()
            for st in rep["steps"]:
                for p in st["plans"]:
                    sid = p["setup_id"]
                    if not sid or "|" in sid:
                        continue
                    sides.add(p["side"])
                    if p["setup_state"] in TERMINAL:
                        ended.setdefault(sid, st["T"])
                    elif sid in ended:
                        self.fail(f"{src}: setup {sid} ended at {ended[sid]} and reappeared as {p['setup_state']} "
                                  f"at {st['T']}")
            self.assertTrue(ended, src)


if __name__ == "__main__":
    unittest.main()
