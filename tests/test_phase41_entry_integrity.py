"""Phase 4.1 SND entry-integrity correction (approved Option A + narrow Option B). BUY and SELL mirrored.

A type-2 (confirmed second-touch pullback) setup is anchored on the zone it ORIGINALLY touched:
  * its entry range is that zone, intersected only with zones that were members at the first touch, still usable,
    genuinely overlapping it and eligible; zones that join later (bridges, adjacent higher-timeframe zones) are
    context only, so a merge can neither move nor widen the entry;
  * an EXHAUSTED zone (max_retests visits visible) never anchors or narrows the default entry
    (setup.exhausted_entry_anchor, experimental, off by default);
  * if the touched zone ends (invalidated / expired) or becomes EXHAUSTED before the entry, the setup ends
    explicitly; another zone is never substituted;
  * only touches of the touched zone count as the setup's later touches (a return to an adjacent zone does not).

Hand-made zones (BUY geometry; Scenario.px mirrors SELL):
  ZB  M5   100.0 - 101.0   the touched zone (first touch at its near edge 101.0)
  ZA  H1   101.4 - 102.4   adjacent higher-timeframe zone (gap 0.4 > link 0.35); usable only after the first touch
  ZC  M5   100.8 - 101.5   bridge formed after the first touch: links ZA and ZB into one group
"""

import inspect
import unittest

from scalpkit.engines import setups
from tests.scenarios import Scenario, second_touch
from tests.test_phase41_corrective_lifecycle import all_insts, build, consumed_scenario, zone

T2 = ["SND_CONFIRMED_PULLBACK"]


def with_visits(z: dict, s: Scenario, idx: list[int]) -> dict:
    """Zone with recorded visits (visit candle opens at s.time(i)); 3 visits = EXHAUSTED (default max_retests)."""
    z = {**z, "lifecycle": {**z["lifecycle"], "events": [{"visit_time_raw": s.time(i)} for i in idx]}}
    if len(idx) >= 3:
        z["lifecycle"]["status"] = "EXHAUSTED"
    return z


def bridge_scenario(d: int) -> Scenario:
    s = Scenario(d)
    s.calm(60, 104.0)
    s.walk(104.0, 101.6, 4)
    s.bar(101.6, 101.8, 101.0, 101.3, mark="touch1")                 # first touch of ZB (near edge 101.0)
    s.bar(101.3, 101.9, 101.2, 101.8)
    s.bar(101.8, 102.6, 101.7, 102.5, mark="confirm")                # M5 CHoCH up
    s.m5_break(s.marks["confirm"])
    s.walk(102.5, 104.0, 3)
    s.calm(6, 104.0)                                                  # departed: awaiting the pullback
    s.bar(104.0, 104.1, 102.0, 102.3, mark="za_only")                # returns into ZA only (never reaches 101.0)
    s.bar(102.3, 102.8, 102.2, 102.6)
    s.bar(102.6, 102.7, 100.8, 100.9, mark="touch2")                 # genuine second touch of ZB, closes inside
    s.bar(100.9, 101.2, 100.7, 101.0, mark="after")                  # market fill at this open
    s.bar(101.0, 101.3, 100.8, 101.1, mark="after2")
    return s


def bridge_zones(s: Scenario, **over) -> dict:
    t = s.marks["touch1"]
    zs = {"ZB": zone(s, "ZB", 100.0, 101.0, "M5", 0),
          "ZA": zone(s, "ZA", 101.4, 102.4, "H1", t + 1, score=90.0),
          "ZC": zone(s, "ZC", 100.8, 101.5, "M5", t + 1)}
    zs.update(over)
    return zs


def t2(S) -> list[dict]:
    return all_insts(S)


def near_far(s: Scenario, lo, hi):
    a, b = s.px(lo), s.px(hi)
    return min(a, b), max(a, b)


class TestOriginalTouchedZone(unittest.TestCase):
    def test_bridge_and_htf_join_do_not_move_the_entry(self):
        for d in (1, -1):
            s = bridge_scenario(d)
            zs = bridge_zones(s)
            at_touch = t2(build(s, zs, s.marks["touch1"])[0])
            S, groups = build(s, zs, s.marks["za_only"] - 1)
            insts = t2(S)
            self.assertEqual(len(insts), 1, d)
            x = insts[0]
            self.assertEqual(x["setup_id"], at_touch[0]["setup_id"], d)                 # identity kept through the merge
            self.assertEqual(x["touched_zone_id"], "ZB")
            self.assertEqual(x["member_zone_ids"], ["ZB"])                               # touch evidence: ZB only
            self.assertEqual(x["anchor"]["zone_id"], "ZB")                               # structural stop anchor
            self.assertEqual([g["member_zone_ids"] for g in groups], [["ZA", "ZB", "ZC"]])  # ZA / ZC: context
            self.assertEqual(groups[0]["anchor_zone_id"], "ZA")                          # TF priority picks ZA ...
            er = x["entry_range"]
            self.assertEqual((er["low"], er["high"]), near_far(s, 100.0, 101.0), d)     # ... but the entry stays ZB
            self.assertEqual((er["touched_zone_id"], er["zone_ids"]), ("ZB", ["ZB"]))
            self.assertIn("original touched zone", er["basis"])
            self.assertIn(x["state"], ("AWAITING_PULLBACK", "ENTRY_CANDIDATE", "CONFIRMED"))
            self.assertEqual(x["confirmation"]["type"], "STRUCTURE")

    def test_return_only_to_adjacent_zone_is_not_the_second_touch(self):
        for d in (1, -1):
            s = bridge_scenario(d)
            zs = bridge_zones(s)
            x = t2(build(s, zs, s.marks["za_only"] + 1)[0])[0]
            self.assertEqual(x["touch_times_raw"], [s.time(s.marks["touch1"])], d)       # ZA-only visit not counted
            self.assertFalse(x["consumption"]["consumed"], d)
            self.assertNotEqual(x["state"], "CONSUMED")

    def test_genuine_second_touch_of_the_original_zone(self):
        for d in (1, -1):
            s = bridge_scenario(d)
            insts = t2(build(s, bridge_zones(s), s.marks["after2"])[0])
            self.assertEqual(len(insts), 1, d)                                           # no duplicate / new setup
            x = insts[0]
            self.assertEqual(x["state"], "CONSUMED", d)
            self.assertEqual(x["consumption"]["time_raw"], s.time(s.marks["after"]))
            self.assertEqual(x["touch_times_raw"], [s.time(s.marks["touch1"]), s.time(s.marks["touch2"])])

    def test_valid_overlap_at_first_touch_is_used_and_never_widened(self):
        for d in (1, -1):
            s = consumed_scenario(d)                                                     # Z1 touched, Z2 nested (both at touch)
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "H1", 0), "Z2": zone(s, "Z2", 100.2, 100.8, "M15", 0)}
            x = t2(build(s, zs, s.marks["fill"] - 1)[0])[0]
            er = x["entry_range"]
            self.assertEqual((er["low"], er["high"]), near_far(s, 100.2, 100.8), d)     # qualifying overlap
            self.assertEqual(er["zone_ids"], ["Z1", "Z2"])
            # a zone overlapping the touched zone that appears AFTER the touch neither narrows nor widens it
            zs2 = {"Z1": zone(s, "Z1", 100.0, 101.0, "H1", 0),
                   "Z9": zone(s, "Z9", 100.5, 101.6, "M5", s.marks["touch1"] + 1)}
            y = t2(build(s, zs2, s.marks["fill"] - 1)[0])[0]
            self.assertEqual((y["entry_range"]["low"], y["entry_range"]["high"]), near_far(s, 100.0, 101.0), d)
            self.assertEqual(y["entry_range"]["zone_ids"], ["Z1"])

    def test_rolling_window_and_restart_consistency(self):
        q = setups.params(None)
        warm = (q["tapped_valid_minutes"] + q["confirmed_valid_minutes"]) * 60 // 300
        for d in (1, -1):
            s = bridge_scenario(d)
            zs = bridge_zones(s)
            full = [setups.public(x) for x in t2(build(s, zs, s.marks["after2"])[0])]
            again = [setups.public(x) for x in t2(build(s, zs, s.marks["after2"])[0])]
            self.assertEqual(full, again)                                                # restart / saved snapshot
            for start in (1, s.marks["touch1"] - warm):
                w = [setups.public(x) for x in t2(build(s, zs, s.marks["after2"], start=start)[0])]
                self.assertEqual(w, full, (d, start))
            for start in range(s.marks["touch1"] - warm + 1, s.marks["after2"], 3):     # truncated: never invents
                live = [x for x in t2(build(s, zs, s.marks["after2"], start=start)[0]) if x["state"] not in setups.TERMINAL]
                self.assertEqual(live, [], (d, start))

    def test_prefix_invariance_through_the_merge(self):
        """Candle by candle, each setup's history as of T is a prefix of its history as of any later T."""
        for d in (1, -1):
            s = bridge_scenario(d)
            zs = bridge_zones(s)
            final = {x["setup_id"]: x for x in t2(build(s, zs, s.marks["after2"])[0])}
            for i in range(s.marks["touch1"], s.marks["after2"] + 1):
                for x in t2(build(s, zs, i)[0]):
                    self.assertIn(x["setup_id"], final, (d, i))
                    h = x["history"]
                    self.assertEqual(final[x["setup_id"]]["history"][:len(h) - 1], h[:-1], (d, i))
                    if x["entry_range"]:
                        self.assertEqual(x["entry_range"], final[x["setup_id"]]["entry_range"], (d, i))   # frozen

    def test_no_duplicate_or_resurrected_setup_candle_by_candle(self):
        for d in (1, -1):
            s = bridge_scenario(d)
            zs = bridge_zones(s)
            ended = {}
            for i in range(s.marks["touch1"], s.marks["after2"] + 1):
                insts = t2(build(s, zs, i)[0])
                live = [x for x in insts if x["state"] not in setups.TERMINAL]
                self.assertLessEqual(len(live), 1, (d, i))
                for x in insts:
                    if x["state"] in setups.TERMINAL:
                        ended.setdefault(x["setup_id"], i)
                    else:
                        self.assertNotIn(x["setup_id"], ended, (d, i))


class TestTouchedZoneEligibility(unittest.TestCase):
    def assert_no_substitution(self, s, ended, insts, d):
        """Another zone never inherits the ended setup's touch or confirmation. A later setup on a different zone
        is a NEW opportunity: its own identity, its own first touch (after the end) and no inherited evidence."""
        for o in insts:
            if o is ended:
                continue
            self.assertNotEqual(o["setup_id"], ended["setup_id"], d)
            self.assertNotEqual(o["touched_zone_id"], "ZB", d)
            self.assertGreater(o["first_touch_time_raw"], ended["state_time_raw"], d)
            self.assertNotIn("ZB", o["member_zone_ids"], d)
            if o["confirmation"]:
                self.assertGreaterEqual(o["confirmation"]["visible_time_raw"], o["first_touch_time_raw"], d)

    def test_touched_zone_invalidated_before_confirmation(self):
        for d in (1, -1):
            s = bridge_scenario(d)
            t = s.marks["touch1"]
            zs = bridge_zones(s, ZB=zone(s, "ZB", 100.0, 101.0, "M5", 0, end_i=t + 2, why="close_beyond_distal"))
            insts = t2(build(s, zs, s.marks["za_only"] + 1)[0])
            x = next(i for i in insts if i["touched_zone_id"] == "ZB")
            self.assertEqual(x["state"], "INVALIDATED", d)
            self.assertIn("original touched zone ZB ended", x["terminal_reason"])
            self.assertIsNone(x["confirmation"])
            self.assertEqual(x["state_time_raw"], s.time(t + 2))
            self.assert_no_substitution(s, x, insts, d)

    def test_touched_zone_ineligible_before_the_pullback(self):
        for d in (1, -1):
            s = bridge_scenario(d)
            end = s.marks["confirm"] + 5
            zs = bridge_zones(s, ZB=zone(s, "ZB", 100.0, 101.0, "M5", 0, end_i=end))
            before = t2(build(s, zs, end - 1)[0])[0]
            self.assertIn(before["state"], setups.CONFIRMED_FAMILY, d)
            insts = t2(build(s, zs, s.marks["after2"])[0])
            x = next(i for i in insts if i["touched_zone_id"] == "ZB")
            self.assertEqual(x["setup_id"], before["setup_id"])
            self.assertEqual(x["state"], "EXPIRED", d)                                   # explicit end
            self.assertIn("original touched zone ZB ended", x["terminal_reason"])
            self.assertFalse(x["consumption"]["consumed"])
            self.assert_no_substitution(s, x, insts, d)


class TestExhaustedZonePolicy(unittest.TestCase):
    def test_exhausted_overlap_cannot_define_the_entry(self):
        for d in (1, -1):
            s = consumed_scenario(d)
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "H1", 0),
                  "Z2": with_visits(zone(s, "Z2", 100.2, 100.8, "M15", 0), s, [10, 20, 30])}  # EXHAUSTED early
            x = t2(build(s, zs, s.marks["fill"] - 1)[0])[0]
            er = x["entry_range"]
            self.assertEqual((er["low"], er["high"]), near_far(s, 100.0, 101.0), d)
            self.assertEqual(er["excluded_exhausted_zone_ids"], ["Z2"])
            self.assertNotIn("exhausted_entry_anchor", x)
            # experimental option (off by default): identifiable when enabled
            y = t2(build(s, zs, s.marks["fill"] - 1, q={"exhausted_entry_anchor": True})[0])[0]
            self.assertEqual((y["entry_range"]["low"], y["entry_range"]["high"]), near_far(s, 100.2, 100.8), d)
            self.assertTrue(y["exhausted_entry_anchor"])
            self.assertIn("EXPERIMENTAL", y["entry_range"]["basis"])
            self.assertFalse(setups.DEFAULTS["exhausted_entry_anchor"])

    def test_exhausted_touched_zone_does_not_open_a_setup(self):
        for d in (1, -1):
            s = consumed_scenario(d)
            zs = {"Z1": with_visits(zone(s, "Z1", 100.0, 101.0, "H1", 0), s, [5, 15, 25])}
            S, groups = build(s, zs, s.marks["after2"])
            self.assertEqual(t2(S), [], d)
            self.assertEqual(groups[0]["member_zone_ids"], ["Z1"])                       # still used as context
            self.assertTrue(t2(build(s, zs, s.marks["after2"], q={"exhausted_entry_anchor": True})[0]))

    def test_touched_zone_becoming_exhausted_before_confirmation(self):
        for d in (1, -1):
            s = second_touch(d, confirm_offset=20)
            t = s.marks["touch1"]
            zs = {"Z1": with_visits(zone(s, "Z1", 100.0, 101.0, "H1", 0), s, [10, 20, t])}   # 3rd visit = first touch
            x = t2(build(s, zs, t + 20)[0])[0]
            self.assertEqual(x["state"], "EXPIRED", d)
            self.assertIn("became EXHAUSTED", x["terminal_reason"])
            self.assertIsNone(x["confirmation"])
            self.assertEqual(x["state_time_raw"], s.time(t) + 3600)                     # when it became visible


class TestOtherEntryTypesUnaffected(unittest.TestCase):
    def test_type3_breakout_retest_is_independent_of_zones(self):
        self.assertNotIn("zones_by_id", inspect.signature(setups.retest_setups).parameters)
        for d in (1, -1):
            s = bridge_scenario(d)
            m15_open = s.time(s.marks["confirm"]) - (s.time(s.marks["confirm"]) % 900)
            s.events["M15"]["external"]["events"].append(
                {"kind": "BOS_UP" if d == 1 else "BOS_DOWN", "degree": "external", "level": s.px(102.0),
                 "break_time_raw": m15_open, "confirmation": "CANDLE_CLOSE", "acceptance": "ACCEPTED",
                 "acceptance_time_raw": m15_open + 900, "displacement": True})
            types = ["SND_CONFIRMED_PULLBACK", "BREAKOUT_RETEST"]
            a = build(s, bridge_zones(s), s.marks["after2"], types=types)[0]["retests"]
            b = build(s, {"ZB": zone(s, "ZB", 100.0, 101.0, "M5", 0)}, s.marks["after2"], types=types)[0]["retests"]
            self.assertEqual([setups.public(x) for x in a], [setups.public(x) for x in b], d)
            for x in a:
                self.assertNotIn("touched_zone_id", x)
                self.assertIn("broken M15 level", x["entry_range"]["basis"])

    def test_type1_fresh_zone_rules_unchanged(self):
        for d in (1, -1):
            s = consumed_scenario(d)
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "M15", 0, score=80.0)}
            S, _ = build(s, zs, s.marks["touch1"] - 1, types=["SND_FRESH_FIRST_TOUCH"])
            t1 = all_insts(S, "SND_FRESH_FIRST_TOUCH")
            self.assertEqual(len(t1), 1, d)
            self.assertNotIn("touched_zone_id", t1[0])
            self.assertEqual(t1[0]["entry_range"]["basis"], "group core of the member zones usable at confirmation (frozen)")


class TestSeed4Regression(unittest.TestCase):
    """The exact synthetic seed-4 case from the corrective-checkpoint review (A1, Market Intelligence)."""

    ZA, ZB, ZC = "SYNTH-M15-DBR-1799015400", "SYNTH-M5-RBR-1798985400", "SYNTH-M5-DBR-1799032200"
    SID = "ST2-D-76d6f98411a6"

    @classmethod
    def setUpClass(cls):
        import copy

        from scalpkit.core import profiles
        from scalpkit.core.config import load_config
        from scalpkit.demo import synthetic_snapshot
        from scalpkit.engines import analysis, plan_runner
        from scalpkit.engines.snd_runner import snapshot_frame
        from scalpkit.research import replay

        snap = synthetic_snapshot(4, 2600)
        e = snap["symbols"][0]
        cfg = plan_runner.apply_scenario(profiles.resolve(load_config(), "A1"), "default")
        rows = {int(r[0]) + 300: r for r in snap["candles"]["SYNTH"]["M5"]}

        def ev(T):
            frames = {}
            for tf in analysis.ALL_TFS:
                f = snapshot_frame(snap, "SYNTH", tf)
                if f is not None and not f.empty:
                    f = f[(f["time_raw"] + analysis.TF_SECONDS[tf]) <= T].reset_index(drop=True)
                frames[tf] = f
            e2 = copy.copy(e)
            e2["quote"] = replay._quote_at(e, rows, T, 0.01)
            acct = plan_runner.account_context(snap, cfg, "MARKET_INTELLIGENCE", False)
            return plan_runner.plan_symbol(e2, snap, cfg, "MARKET_INTELLIGENCE", acct, None, frames=frames, T=T,
                                           hash_result=False)

        cls.ev = staticmethod(ev)
        cls.decision = ev(1799036700)                 # the scan that was ENTRY_READY before the correction
        cls.final = ev(1799040000)

    def plan(self, out, sid=None):
        return next(p for p in out[2]["plans"] if p.get("setup_id") == (sid or self.SID))

    def test_touched_zone_entry_and_stop(self):
        res, _, out = self.decision
        p = self.plan(self.decision)
        self.assertEqual(p["setup"]["touched_zone_id"], self.ZB)
        self.assertEqual(p["setup"]["member_zone_ids"], [self.ZB])
        self.assertEqual((p["entry"]["range_low"], p["entry"]["range_high"]), (1969.13, 1969.55))   # ZB
        self.assertIn("original touched zone", p["entry"]["range_basis"])
        self.assertIn(self.ZB, " ".join(p["stop_loss"]["basis"]))                    # stop anchored to ZB distal
        self.assertLess(p["stop_loss"]["price"], 1969.13)
        conf = p["entry"]["confirmation_event"]
        self.assertEqual((conf["kind"], conf["visible_time_raw"], conf["acceptance"]), ("CHOCH_UP", 1799034300, "ACCEPTED"))
        group = next(g for g in res["zone_groups"] if self.ZB in g["member_zone_ids"])
        self.assertEqual(sorted(group["member_zone_ids"]), sorted([self.ZA, self.ZB, self.ZC]))  # ZC bridged; ZA context
        za = next(z for z in res["zones"] if z["formation"]["zone_id"] == self.ZA)
        self.assertEqual(za["lifecycle"]["status"], "EXHAUSTED")

    def test_no_longer_entry_ready_and_za_return_not_a_touch(self):
        p = self.plan(self.decision)
        self.assertEqual(p["lifecycle_state"], "AWAITING_PULLBACK")                 # was ENTRY_READY (LIMIT 1970.72)
        self.assertEqual(p["setup"]["touch_times_raw"], [1799032200])
        mid = self.plan(self.ev(1799038200))                                         # after the 04:45 return to ZA only
        self.assertEqual(mid["setup"]["touch_times_raw"], [1799032200])
        self.assertFalse(mid["setup"]["consumption"]["consumed"])

    def test_final_state_single_setup_no_resurrection(self):
        p = self.plan(self.final)
        self.assertEqual(p["setup_state"], "CONSUMED")
        self.assertEqual(p["setup"]["touch_times_raw"], [1799032200, 1799039700])    # genuine second touch of ZB
        near = [x for x in self.final[2]["plans"] if x["side"] == "DEMAND" and x.get("setup_id")
                and x["entry"]["range_high"] and 1968.5 < x["entry"]["range_high"] < 1971.5]
        self.assertFalse([x for x in near if x["setup_state"] not in setups.TERMINAL])   # nothing live re-opened
        self.assertEqual(len({x["setup_id"] for x in near}), len(near))

    def test_previous_za_setup_ends_explicitly(self):
        out = self.ev(1799033100)
        old = self.plan(out, "ST2-D-c98aad1c0251")
        self.assertEqual(old["setup_state"], "EXPIRED")
        self.assertIn("became EXHAUSTED", old["setup"]["terminal_reason"])


if __name__ == "__main__":
    unittest.main()
