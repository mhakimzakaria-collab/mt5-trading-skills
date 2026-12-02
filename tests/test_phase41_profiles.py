"""Phase 4.1 P3: trading profiles and entry types are independent dimensions; isolation and safety invariants."""

import subprocess
import sys
import unittest

from scalpkit.core import profiles
from scalpkit.core.config import load_config
from scalpkit.demo import aggregate, synthetic_m1, synthetic_m5, synthetic_snapshot
from scalpkit.engines import plan_runner, setups
from tests.scenarios import second_touch
from tests.test_phase41_lifecycle import plan_for


def plans(res):
    return [p for s in res["symbols"] for p in s.get("plans", [])]


class TestProfileResolution(unittest.TestCase):
    def test_default_is_a1_conservative(self):
        cfg = profiles.resolve(load_config())
        e = cfg["engine"]
        self.assertEqual((e["profile"], e["entry_types"], e["profile_experimental"]), ("A1", ["SND_CONFIRMED_PULLBACK"], False))

    def test_profile_a_is_baseline_tag_only(self):
        with self.assertRaises(profiles.ProfileError):
            profiles.resolve(load_config(), "A")

    def test_unknown_profile_and_entry_type(self):
        with self.assertRaises(profiles.ProfileError):
            profiles.resolve(load_config(), "Z")
        with self.assertRaises(profiles.ProfileError):
            profiles.resolve(load_config(), "A1", ["NOT_A_TYPE"])

    def test_experimental_profiles_flagged(self):
        for name in ("B", "C"):
            self.assertTrue(profiles.resolve(load_config(), name)["engine"]["profile_experimental"])
        # an experimental entry type makes even A1 experimental
        self.assertTrue(profiles.resolve(load_config(), "A1", ["SND_CONFIRMED_PULLBACK", "BREAKOUT_RETEST"])
                        ["engine"]["profile_experimental"])

    def test_overrides_do_not_leak(self):
        base = load_config()
        b = profiles.resolve(base, "B")
        self.assertIsNone(b["engine"]["setup"]["pullback_limit_max_atr"])
        self.assertEqual(b["engine"]["plan"]["target_policy"], "FIRST_MEANINGFUL")
        a1 = profiles.resolve(base, "A1")
        self.assertEqual(a1["engine"]["setup"]["pullback_limit_max_atr"], 1.0)
        self.assertEqual(a1["engine"]["plan"]["target_policy"], "NEAREST")
        self.assertNotIn("profile", base["engine"])                    # input config untouched

    def test_entry_types_independent_of_profile(self):
        c = profiles.resolve(load_config(), "C", ["SND_CONFIRMED_PULLBACK"])
        self.assertEqual(c["engine"]["entry_types"], ["SND_CONFIRMED_PULLBACK"])
        self.assertEqual(c["engine"]["setup"]["walk_tf"], "M1")         # profile parameters still applied

    def test_safety_invariants_in_every_profile(self):
        """Profiles may not switch off the structural stop, target structure, cost checks or single entry."""
        for name in profiles.available(load_config()):
            cfg = profiles.resolve(load_config(), name)
            r = cfg["risk"]
            self.assertTrue(r["single_entry_only"])
            self.assertEqual(r["risk_cap_pct"], 2.0)
            q = {**cfg["engine"]["plan"]}
            self.assertGreaterEqual(q.get("min_rr_net", 1.5), 1.0)
            self.assertLessEqual(q.get("max_cost_share_of_sl", 0.15), 0.25)
            self.assertNotIn("risk", (load_config()["engine"]["profiles"][name] or {}))   # profiles never touch risk


class TestEntryTypeIsolation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snap = synthetic_snapshot(2, 2468)

    def test_only_selected_entry_types_appear(self):
        for ets in (["SND_CONFIRMED_PULLBACK"], ["BREAKOUT_RETEST"], ["SND_FRESH_FIRST_TOUCH"]):
            res = plan_runner.run(self.snap, load_config(), entry_types=ets)
            self.assertTrue(all(p["entry_type"] in ets for p in plans(res)), ets)

    def test_adding_a_type_does_not_change_another_types_plans(self):
        a = plan_runner.run(self.snap, load_config(), entry_types=["SND_CONFIRMED_PULLBACK"])
        b = plan_runner.run(self.snap, load_config(),
                            entry_types=["SND_CONFIRMED_PULLBACK", "BREAKOUT_RETEST", "SND_FRESH_FIRST_TOUCH"])
        key = lambda p: (str(p.get("setup_id") or p["group_id"]), p["setup_state"], str(p["entry"]["price"]), str(p["stop_loss"]["price"]))
        ka = sorted(key(p) for p in plans(a))
        kb = sorted(key(p) for p in plans(b) if p["entry_type"] == "SND_CONFIRMED_PULLBACK")
        self.assertEqual(ka, kb)

    def test_setup_ids_encode_entry_type(self):
        res = plan_runner.run(self.snap, load_config(),
                              entry_types=["SND_CONFIRMED_PULLBACK", "BREAKOUT_RETEST", "SND_FRESH_FIRST_TOUCH"])
        code = {"SND_FRESH_FIRST_TOUCH": "ST1", "SND_CONFIRMED_PULLBACK": "ST2", "BREAKOUT_RETEST": "ST3"}
        for p in plans(res):
            if p.get("setup_id"):
                self.assertTrue(p["setup_id"].startswith(code[p["entry_type"]]), p["setup_id"])

    def test_profiles_deterministic(self):
        for name in ("A1", "B"):
            a = plan_runner.run(self.snap, load_config(), profile=name)
            b = plan_runner.run(self.snap, load_config(), profile=name)
            self.assertEqual([s["result_hash"] for s in a["symbols"]], [s["result_hash"] for s in b["symbols"]])
            self.assertEqual(a["profile"], name)


class TestProfileBehaviour(unittest.TestCase):
    def test_b_unbounded_pullback_limit_keeps_pending_limit(self):
        s = second_touch(1)
        i = s.marks["touch2"] - 1                    # departed ~2.6 ATR
        a1 = setups.params(profiles.resolve(load_config(), "A1")["engine"]["setup"])
        b = setups.params(profiles.resolve(load_config(), "B")["engine"]["setup"])
        from tests.test_phase41_lifecycle import run
        ca = run(s, i, q=a1)[0]["SND_CONFIRMED_PULLBACK"]["current"]
        cb = run(s, i, q=b)[0]["SND_CONFIRMED_PULLBACK"]["current"]
        self.assertEqual(ca["state"], "AWAITING_PULLBACK")
        self.assertEqual((cb["state"], cb["order"]), ("ENTRY_CANDIDATE", "LIMIT"))
        self.assertEqual(cb["order_price"], ca["entry_range"]["near_edge"])      # same frozen geometry

    def test_c_spread_gate(self):
        cfg = profiles.resolve(load_config(), "C")
        s = second_touch(1)
        p = plan_for(s, s.marks["touch2"], cfg=cfg)[0]
        names = {c["filter"]: c["status"] for c in p["checks"]}
        self.assertEqual(names.get("SPREAD_ABOVE_PROFILE_GATE"), "PASS")     # scenario spread status NORMAL
        a1 = plan_for(s, s.marks["touch2"])[0]
        self.assertNotIn("SPREAD_ABOVE_PROFILE_GATE", {c["filter"] for c in a1["checks"]})

    def test_c_walks_m1_when_available_else_m5_disclosed(self):
        from scalpkit.engines import analysis
        from scalpkit.engines.snd_runner import snapshot_frame
        cfg = profiles.resolve(load_config(), "C")
        for m1, tf in ((False, "M5"), (True, "M1")):
            snap = synthetic_snapshot(2, 1400, m1=m1)
            frames = {t: snapshot_frame(snap, "SYNTH", t) for t in analysis.ALL_TFS}
            res, _ = analysis.run_symbol("SYNTH", frames, cfg)
            self.assertEqual(res["setup_walk_tf"], tf)
            self.assertEqual("fell back to M5" in res["setup_lifecycle_note"], not m1)


class TestSyntheticM1(unittest.TestCase):
    def test_m1_aggregates_to_m5_exactly_and_is_deterministic(self):
        m5 = synthetic_m5(seed=3).iloc[:400].reset_index(drop=True)
        m1 = synthetic_m1(m5, 3)
        self.assertEqual(len(m1), 5 * len(m5))
        agg = aggregate(m1, 300)
        for col in ("open", "high", "low", "close"):
            self.assertEqual([round(x, 2) for x in agg[col]], [round(x, 2) for x in m5[col]], col)
        self.assertTrue(synthetic_m1(m5, 3).equals(m1))

    def test_default_synthetic_snapshot_unchanged(self):
        snap = synthetic_snapshot(2, 2468)
        self.assertEqual(snap["candles"]["SYNTH"]["M1"], [])
        self.assertEqual(snap["run_id"], "SYNTHETIC-DEMO-seed2-cut2468")


class TestCloudWithoutMetaTrader5(unittest.TestCase):
    def test_profiles_run_without_metatrader5_module(self):
        code = ("import sys; sys.modules['MetaTrader5'] = None\n"
                "from scalpkit.core.config import load_config\n"
                "from scalpkit.demo import synthetic_snapshot\n"
                "from scalpkit.engines import plan_runner\n"
                "for p in ('A1', 'B'):\n"
                "    r = plan_runner.run(synthetic_snapshot(2, 1600), load_config(), profile=p)\n"
                "    assert r['profile'] == p\n"
                "print('ok')\n")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        self.assertIn("ok", out.stdout)


if __name__ == "__main__":
    unittest.main()
