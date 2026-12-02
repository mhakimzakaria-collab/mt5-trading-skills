"""Phase 4.1 P4: offline replay, simulated fills, intrabar ambiguity, splits / holdout lock, statistics, and
optimisation equivalence (parallel workers, checkpoint resume, frame reuse) without look-ahead."""

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from scalpkit.core.config import load_config
from scalpkit.decision import diagnostics
from scalpkit.demo import synthetic_snapshot
from scalpkit.engines import plan_runner
from scalpkit.research import ablation, evaluate, replay
from scalpkit.research import config as rconfig
from scalpkit.research.fills import Bars, simulate

FILL = {"ambiguity": "CONSERVATIVE", "max_hold_minutes": 60, "max_pending_minutes": 60}
BASE = {"name": "base", "spread_mult": 1.0, "slippage_mult": 1.0, "commission_per_lot": None}
SMALL = {"source": "2:800", "warmup_bars": 600, "stride_bars": 10, "checkpoint": False}


def bars(rows, sp=0.1, t0=1000 * 300):
    """rows: (o, h, l, c) on the BID axis, 5-minute candles from t0."""
    return Bars([t0 + 300 * i for i in range(len(rows))], [r[0] for r in rows], [r[1] for r in rows],
                [r[2] for r in rows], [r[3] for r in rows], [sp] * len(rows))


def mirror(rows, k=200.0):
    return [(k - o, k - l, k - h, k - c) for o, h, l, c in rows]


def sig(side, order, entry, sl, tp, T=1000 * 300, expiry=None):
    return {"side": side, "order": order, "entry": entry, "sl": sl, "tp": tp, "T": T, "expiry_time_raw": expiry,
            "lots": 0.01}


class TestFills(unittest.TestCase):
    def test_market_buy_sell_mirrored_spread_paid_once(self):
        rows = [(100.0, 100.2, 99.9, 100.1), (100.1, 101.6, 100.0, 101.5)]
        b = simulate(sig(1, "MARKET", None, 99.0, 101.5), bars(rows), BASE, FILL, 0.0, None, 1.0)
        # SELL mirror: levels mirrored on the BID axis; SELL SL / TP are ASK levels = mirrored bid level + spread
        s = simulate(sig(-1, "MARKET", None, 101.0 + 0.1, 98.5 + 0.1), bars(mirror(rows)), BASE, FILL, 0.0, None, 1.0)
        self.assertEqual((b["exit_reason"], s["exit_reason"]), ("TP", "TP"))
        self.assertAlmostEqual(b["entry_price"], 100.1)          # BUY at ask = open + spread
        self.assertAlmostEqual(s["entry_price"], 100.0)          # SELL at bid = open
        self.assertAlmostEqual(b["pnl_price"], s["pnl_price"])   # identical P&L: the spread is paid exactly once
        self.assertAlmostEqual(b["pnl_price"], 1.4)

    def test_limit_fill_and_gap(self):
        rows = [(101.0, 101.1, 100.6, 100.7), (100.7, 100.8, 100.3, 100.5), (100.5, 102.2, 100.4, 102.0)]
        r = simulate(sig(1, "LIMIT", 100.5, 99.5, 101.9), bars(rows), BASE, FILL, 0.0, None, 1.0)
        self.assertEqual((r["status"], r["entry_time_raw"], r["entry_price"]), ("FILLED", 1001 * 300, 100.5))
        gap = [(101.0, 101.1, 100.6, 100.7), (99.9, 100.0, 99.8, 99.9)]           # gaps below the limit
        r2 = simulate(sig(1, "LIMIT", 100.5, 99.0, 103.0), bars(gap), BASE, FILL, 0.0, None, 1.0)
        self.assertAlmostEqual(r2["entry_price"], 100.0)          # better open (ask = 99.9 + 0.1)

    def test_pending_limit_cancelled_at_expiry(self):
        rows = [(101.0, 101.1, 100.9, 101.0)] * 30
        r = simulate(sig(1, "LIMIT", 100.0, 99.0, 103.0, expiry=1000 * 300 + 900), bars(rows), BASE, FILL, 0.0, None, 1.0)
        self.assertEqual(r["status"], "CANCELLED")

    def test_stop_gap_fills_at_worse_open(self):
        rows = [(100.0, 100.1, 99.9, 100.0), (98.0, 98.2, 97.9, 98.1)]
        r = simulate(sig(1, "MARKET", None, 99.0, 102.0), bars(rows), BASE, FILL, 0.0, None, 1.0)
        self.assertEqual(r["exit_reason"], "SL")
        self.assertAlmostEqual(r["exit_price"], 98.0)

    def test_sell_stop_triggered_by_ask(self):
        rows = [(100.0, 100.05, 99.9, 100.0), (100.0, 100.95, 99.95, 100.5)]   # bid high 100.95, ask high 101.05
        r = simulate(sig(-1, "MARKET", None, 101.0, 98.0), bars(rows), BASE, FILL, 0.0, None, 1.0)
        self.assertEqual(r["exit_reason"], "SL")

    def test_intrabar_ambiguity_policies(self):
        rows = [(100.0, 100.1, 99.9, 100.0), (100.0, 101.2, 98.8, 100.0)]      # both SL 99 and TP 101 inside
        got = {}
        for pol in ("CONSERVATIVE", "OPTIMISTIC", "OPEN_DISTANCE"):
            r = simulate(sig(1, "MARKET", None, 99.0, 101.0), bars(rows, sp=0.0), BASE, {**FILL, "ambiguity": pol},
                         0.0, None, 1.0)
            got[pol] = (r["exit_reason"], r["ambiguous_bar"])
        self.assertEqual(got["CONSERVATIVE"], ("SL", True))
        self.assertEqual(got["OPTIMISTIC"], ("TP", True))
        self.assertEqual(got["OPEN_DISTANCE"][0], "SL")           # equal distance -> stop (conservative tie)

    def test_m1_resolution(self):
        rows = [(100.0, 100.1, 99.9, 100.0), (100.0, 101.2, 98.8, 100.0)]
        t0 = 1000 * 300 + 300
        m1 = Bars([t0 + 60 * k for k in range(5)], [100.0, 101.1, 100.5, 99.5, 99.2], [101.1, 101.2, 100.6, 99.6, 99.3],
                  [100.0, 100.4, 99.4, 98.8, 99.0], [101.1, 100.5, 99.5, 99.2, 99.1], [0.0] * 5, 60)
        r = simulate(sig(1, "MARKET", None, 99.0, 101.0), bars(rows, sp=0.0), BASE, {**FILL, "ambiguity": "M1"}, 0.0, m1, 1.0)
        self.assertEqual(r["exit_reason"], "TP")                  # M1 shows the target first
        r2 = simulate(sig(1, "MARKET", None, 99.0, 101.0), bars(rows, sp=0.0), BASE, {**FILL, "ambiguity": "M1"}, 0.0, None, 1.0)
        self.assertEqual(r2["exit_reason"], "SL")                 # no M1: conservative

    def test_limit_fill_candle_target_not_counted_conservatively(self):
        rows = [(101.0, 101.1, 100.9, 101.0), (101.0, 102.5, 100.4, 100.8), (100.8, 100.9, 100.7, 100.8)]
        r = simulate(sig(1, "LIMIT", 100.5, 99.0, 102.0), bars(rows, sp=0.0), BASE, FILL, 0.0, None, 1.0)
        self.assertNotEqual(r.get("exit_reason"), "TP")
        self.assertEqual(r["entry_price"], 100.5)
        r2 = simulate(sig(1, "LIMIT", 100.5, 99.0, 102.0), bars(rows, sp=0.0), BASE, {**FILL, "ambiguity": "OPTIMISTIC"},
                      0.0, None, 1.0)
        self.assertEqual(r2["exit_reason"], "TP")

    def test_time_exit_and_costs(self):
        rows = [(100.0, 100.1, 99.9, 100.0)] * 20
        r = simulate(sig(1, "MARKET", None, 98.0, 103.0), bars(rows), BASE, FILL, 0.5, None, 1.0)
        self.assertEqual(r["exit_reason"], "TIME")
        self.assertEqual(r["commission_status"], "UNKNOWN_EXCLUDED")
        rc = simulate(sig(1, "MARKET", None, 98.0, 103.0), bars(rows), {**BASE, "commission_per_lot": 7.0}, FILL, 0.5,
                      None, 1.0)
        self.assertEqual(rc["commission_status"], "CONFIGURED")
        self.assertAlmostEqual(r["pnl_money"] - rc["pnl_money"], 0.07)            # 7 per lot x 0.01 lot


class TestStatistics(unittest.TestCase):
    def test_metrics(self):
        tr = [{"status": "FILLED", "r": x, "pnl_money": x, "hold_minutes": 10, "exit_reason": "TP" if x > 0 else "SL"}
              for x in (1.5, -1.0, 2.0, -1.0)] + [{"status": "CANCELLED"}]
        m = evaluate.metrics(tr)
        self.assertEqual((m["signals"], m["filled"], m["wins"], m["losses"]), (5, 4, 2, 2))
        self.assertEqual((m["expectancy_r"], m["profit_factor"], m["max_drawdown_r"]), (0.375, 1.75, 1.0))

    def test_bootstrap_seeded(self):
        rs = [1.5, -1, -1, 2, -1, 0.5, -1, 1.8, -1, 2.2, -1, -1]
        a = evaluate.block_bootstrap(rs, 200, 3)
        self.assertEqual(a, evaluate.block_bootstrap(rs, 200, 3))
        self.assertNotEqual(a, evaluate.block_bootstrap(rs, 200, 4))
        self.assertLessEqual(a["expectancy_r_ci90"][0], a["expectancy_r_ci90"][1])

    def test_splits_chronological(self):
        steps = [{"T": t} for t in range(100)]
        b = evaluate.split_bounds(steps, [0.6, 0.2, 0.2])
        self.assertEqual(b, [("train", 0, 59), ("validation", 60, 79), ("holdout", 80, 99)])
        self.assertEqual([evaluate.split_of(t, b) for t in (0, 59, 60, 80, 99)],
                         ["train", "train", "validation", "holdout", "holdout"])

    def test_holdout_lock(self):
        d = Path(tempfile.mkdtemp())
        try:
            rc = rconfig.merged({"unlock_holdout": False})
            self.assertFalse(evaluate._holdout_allowed(rc, d)[0])
            rc1 = rconfig.merged({"unlock_holdout": True})
            self.assertTrue(evaluate._holdout_allowed(rc1, d)[0])
            self.assertTrue(evaluate._holdout_allowed(rc1, d)[0])             # same frozen config: allowed
            rc2 = rconfig.merged({"unlock_holdout": True, "profile": "B"})
            ok, why = evaluate._holdout_allowed(rc2, d)
            self.assertFalse(ok)
            self.assertIn("refused", why)
        finally:
            shutil.rmtree(d)

    def test_signals_single_entry_per_setup(self):
        p = {"lifecycle_state": "ENTRY_READY", "order": "LIMIT", "setup_id": "ST2-D-x", "entry_type": "SND_CONFIRMED_PULLBACK",
             "side": "DEMAND", "entry": 1.0, "sl": 0.9, "tps": [1.2], "expiry_time_raw": None, "lots": 0.01}
        rep = {"config": rconfig.merged(None), "snapshot_meta": {"offset_hours": None},
               "steps": [{"symbol": "S", "T": t, "regime": None, "plans": [dict(p)]} for t in (100, 200, 300)]}
        self.assertEqual(len(evaluate.signals(rep)), 1)


class TestReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rep = replay.run(SMALL)

    def test_steps_and_records(self):
        self.assertEqual(len(self.rep["steps"]), 20)
        self.assertTrue(all(s["symbol"] == "SYNTH" for s in self.rep["steps"]))
        ts = [s["T"] for s in self.rep["steps"]]
        self.assertEqual(ts, sorted(ts))
        for s in self.rep["steps"]:
            for p in s["plans"]:
                self.assertIn(p["opportunity_class"], diagnostics.CLASSES)

    def test_deterministic(self):
        self.assertEqual(replay.run(SMALL)["steps"], self.rep["steps"])

    def test_frame_reuse_equals_truncated_snapshot(self):
        """Optimisation equivalence: replay (frames built once, sliced at T, no analysis hash) == the plain
        pipeline on a snapshot that physically ends at T."""
        for s in self.rep["steps"][::5]:
            cut = (s["T"] - synthetic_snapshot(2, 1)["candles"]["SYNTH"]["M5"][0][0]) // 300
            snap = synthetic_snapshot(2, int(cut))
            res = plan_runner.run(snap, load_config())
            plans = [replay._light(p) for p in res["symbols"][0]["plans"]]
            self.assertEqual(plans, s["plans"], f"T={s['T']}")

    def test_prefix_invariance(self):
        """Replay steps up to T do not depend on candles after T (no look-ahead, MTF included)."""
        T_end = self.rep["steps"][9]["T"]
        longer = replay.run({**SMALL, "source": "2:1400", "end_time_raw": T_end})
        self.assertEqual(longer["steps"], self.rep["steps"][:10])

    def test_checkpoint_resume_identical(self):
        d = Path(tempfile.mkdtemp())
        try:
            rc = {**SMALL, "checkpoint": True}
            replay.run(rc, d)
            ck = d / "replay_steps.jsonl"
            lines = ck.read_text(encoding="utf-8").splitlines()
            ck.write_text("\n".join(lines[:8]) + "\n", encoding="utf-8")       # interrupted run
            resumed = replay.run(rc, d)
            self.assertEqual(resumed["steps"], self.rep["steps"])
            with self.assertRaises(ValueError):
                replay.run({**rc, "profile": "B"}, d)                            # different evaluation config
        finally:
            shutil.rmtree(d)

    def test_parallel_workers_identical(self):
        par = replay.run({**SMALL, "workers": 2, "stride_bars": 5})
        ser = replay.run({**SMALL, "workers": 1, "stride_bars": 5})
        self.assertEqual(par["steps"], ser["steps"])

    def test_report_without_holdout_and_with_scenarios(self):
        r = evaluate.report(self.rep)
        self.assertIn("locked", r["holdout"])
        self.assertEqual(set(r["scenarios"]), {"base", "stressed"})
        for sc in r["scenarios"].values():
            self.assertNotIn("holdout", sc)
            self.assertNotIn("holdout", sc["by"]["split"])
        self.assertIn("not evidence of profitability", r["disclaimer"])
        json.dumps(r, default=str)

    def test_profiles_and_entry_types_isolated_in_replay(self):
        b = replay.run({**SMALL, "profile": "B"})
        self.assertTrue(all(p["entry_type"] in ("SND_CONFIRMED_PULLBACK", "BREAKOUT_RETEST")
                            for s in b["steps"] for p in s["plans"]))
        t2 = replay.run({**SMALL, "entry_types": ["SND_CONFIRMED_PULLBACK", "BREAKOUT_RETEST"]})
        only2 = [[p for p in s["plans"] if p["entry_type"] == "SND_CONFIRMED_PULLBACK"] for s in t2["steps"]]
        self.assertEqual(only2, [s["plans"] for s in self.rep["steps"]])

    def test_offline_only(self):
        rc = rconfig.merged({"provider": "mt5"})
        with self.assertRaises(Exception):
            replay.open_snapshot({**rc, "provider": "mt5"}, copy.deepcopy(load_config())).get("x")


class TestAblation(unittest.TestCase):
    def test_single_factor_changes_only_that_factor(self):
        r = ablation.ablate({**SMALL, "stride_bars": 20}, ["max_cost_share_0.35"])
        self.assertIn("max_cost_share_0.35", r["variants"])
        self.assertEqual(r["variants"]["max_cost_share_0.35"]["overrides"], {"plan": {"max_cost_share_of_sl": 0.35}})
        with self.assertRaises(ValueError):
            ablation.ablate(SMALL, ["nope"])


if __name__ == "__main__":
    unittest.main()
