"""Phase 4.1 corrective checkpoint: H-1 (no consumed-setup resurrection when zone-group membership changes)
and M-2 (one underlying opportunity = one executable entry across entry types). BUY and SELL mirrored.

Zones are hand-made (BUY geometry, mirrored with Scenario.px for SELL):
  Z1  H1   100.0 - 101.0   outer zone: defines the touch edge 101.0 and the anchor
  Z2  M15  100.2 - 100.8   nested: the group core is 100.2 - 100.8 (near edge 100.8)
Price: first touch at 101.0 -> M5 CHoCH confirmation -> pending LIMIT at 100.8 -> filled (CONSUMED).
Before the fix, removing Z1 from the CURRENT group (it expires after the fill) rebuilt the whole history from Z2
alone: the fill candle became a new first touch (TAPPED) and a second entry on the same move became possible.
"""

import unittest

from scalpkit.demo import aggregate
from scalpkit.engines import setups, snd, zone_groups
from tests.scenarios import Scenario

AGE = {"M15": 192, "H1": 240, "M5": 288}
T2 = ["SND_CONFIRMED_PULLBACK"]
TF_SEC = {"H1": 3600, "M15": 900, "M5": 300}


def zone(s: Scenario, zid, lo, hi, tf="M15", conf_i=0, end_i=None, why="max_age_bars", score=72.0):
    """A zone usable from the open of candle conf_i; ended at the open of candle end_i (BUY geometry lo-hi)."""
    side = "DEMAND" if s.d == 1 else "SUPPLY"
    prox, dist = s.px(hi), s.px(lo)              # mirrored for SELL: supply proximal = 200 - hi (its lower edge)
    ended = end_i is not None
    status = ("EXPIRED" if why == "max_age_bars" else "INVALIDATED") if ended else "ACTIVE_FRESH"
    return {"formation": {"zone_id": zid, "side": side, "proximal": prox, "distal": dist, "timeframe": tf,
                          "pattern": "DBR" if s.d == 1 else "RBD", "width_atr": 0.7, "departure_atr": 3.0,
                          "confirmation_time_raw": s.time(conf_i), "formation_time_raw": s.time(conf_i) - 3600,
                          "source_candles": [], "atr_ref": 1.4},
            "lifecycle": {"events": [], "status": status, "freshness": "FRESH",
                          "invalidation": {"invalidated": ended, "reason": why if ended else None,
                                           "time_raw": (s.time(end_i) - TF_SEC[tf]) if ended else None}},
            "score": {"total": score, "at_confirmation": score, "active": not ended}}


def zones_asof(zs: dict, T: int) -> dict:
    """Zone records as the zone engine reports them at T (a zone whose end is after T is still active at T)."""
    out = {}
    for zid, z in zs.items():
        inv = z["lifecycle"]["invalidation"]
        if inv["invalidated"] and inv["time_raw"] + TF_SEC[z["formation"]["timeframe"]] > T:
            z = {**z, "lifecycle": {**z["lifecycle"], "status": "ACTIVE_FRESH",
                                    "invalidation": {"invalidated": False, "reason": None, "time_raw": None}}}
        out[zid] = z
    return out


def prepared(s: Scenario, upto: int, start: int = 0) -> dict:
    """M5 walk window from ``start`` (rolling live window); M15 keeps its longer history, as live windows do
    (500 M15 candles = 5.2 days vs 500 M5 candles = 41.7 hours)."""
    full = s.m5_frame(upto)
    m15 = aggregate(full.drop(columns=["is_closed"]), 900)
    m15 = m15[m15["is_closed"]].reset_index(drop=True)
    m5 = full[full.index >= start].reset_index(drop=True)
    return {"M5": snd.prepare(m5, "SCN", "M5"), "M15": snd.prepare(m15, "SCN", "M15")}


def build(s: Scenario, zs: dict, i: int, types=T2, start: int = 0, q=None):
    T = s.close_time(i)
    zt = zones_asof(zs, T)
    groups = zone_groups.group_zones(list(zt.values()))["groups"]
    P = prepared(s, i, start)
    S = setups.build(groups, zt, P, s.events, T, q, types, AGE)
    return S, groups


def all_insts(S, et="SND_CONFIRMED_PULLBACK"):
    seen, out = set(), []
    for by in S["by_group"].values():
        for i in (by.get(et) or {}).get("instances", []):
            if i["setup_id"] not in seen:
                seen.add(i["setup_id"])
                out.append(i)
    return out


def consumed_scenario(d: int) -> Scenario:
    s = Scenario(d)
    s.calm(60, 104.0)
    s.walk(104.0, 101.6, 4)
    s.bar(101.6, 101.8, 101.0, 101.3, mark="touch1")                 # first touch of the outer edge 101.0
    s.bar(101.3, 102.0, 101.2, 101.9, mark="confirm")               # ~0.8 ATR away -> pending LIMIT at 100.8
    s.m5_break(s.marks["confirm"])
    s.bar(101.9, 102.0, 101.4, 101.6)
    s.bar(101.6, 101.7, 100.7, 101.1, mark="fill")                   # reaches the near edge 100.8: filled
    s.bar(101.1, 101.4, 100.75, 101.2)
    s.bar(101.2, 101.5, 100.8, 101.3, mark="after")
    s.bar(101.3, 101.4, 100.7, 100.9, mark="after2")                 # back inside: still the same touch cycle
    return s


class TestMembershipChangeAfterConsumption(unittest.TestCase):
    def check_consumed_kept(self, s, zs, i, msg):
        S, groups = build(s, zs, i)
        insts = all_insts(S)
        consumed = [x for x in insts if x["state"] == "CONSUMED"]
        self.assertEqual(len(consumed), 1, msg)
        self.assertFalse([x for x in insts if x["state"] not in setups.TERMINAL], msg)   # nothing re-opened
        return consumed[0], S, groups

    def test_member_zone_expires_after_consumption(self):
        for d in (1, -1):
            s = consumed_scenario(d)
            fill = s.marks["fill"]
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "H1", 0, end_i=fill + 2), "Z2": zone(s, "Z2", 100.2, 100.8, "M15", 0)}
            before, *_ = self.check_consumed_kept(s, zs, fill + 1, d)              # Z1 still active
            after, S, groups = self.check_consumed_kept(s, zs, s.marks["after2"], d)  # Z1 expired: group = {Z2}
            self.assertEqual([g["member_zone_ids"] for g in groups], [["Z2"]])
            self.assertEqual(before["setup_id"], after["setup_id"], d)
            self.assertEqual(after["consumption"]["time_raw"], s.time(fill))
            self.assertEqual(after["first_touch_time_raw"], s.time(s.marks["touch1"]))

    def test_member_zone_invalidated_after_consumption(self):
        for d in (1, -1):
            s = consumed_scenario(d)
            fill = s.marks["fill"]
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "H1", 0, end_i=fill + 2, why="close_beyond_distal"),
                  "Z2": zone(s, "Z2", 100.2, 100.8, "M15", 0)}
            a, *_ = self.check_consumed_kept(s, zs, fill + 1, d)
            b, *_ = self.check_consumed_kept(s, zs, s.marks["after2"], d)
            self.assertEqual(a["setup_id"], b["setup_id"])

    def test_new_zone_joins_after_consumption(self):
        for d in (1, -1):
            s = consumed_scenario(d)
            fill = s.marks["fill"]
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "H1", 0), "Z2": zone(s, "Z2", 100.2, 100.8, "M15", 0),
                  "Z3": zone(s, "Z3", 100.9, 101.5, "M5", fill + 2)}                 # new outer zone, after the fill
            a, *_ = self.check_consumed_kept(s, zs, fill + 1, d)
            b, S, groups = self.check_consumed_kept(s, zs, s.marks["after2"], d)
            self.assertEqual(groups[0]["member_zone_ids"], ["Z1", "Z2", "Z3"])        # group id changed
            self.assertEqual(a["setup_id"], b["setup_id"])
            self.assertEqual(b["current_group_id"], groups[0]["group_id"])

    def test_group_split_after_consumption(self):
        for d in (1, -1):
            s = consumed_scenario(d)
            fill = s.marks["fill"]
            # Z1 links Z2 (nested) and Z4 (0.2 above, within 0.25 x 1.4); when Z1 ends, Z2 and Z4 split
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "H1", 0, end_i=fill + 2), "Z2": zone(s, "Z2", 100.2, 100.8, "M15", 0),
                  "Z4": zone(s, "Z4", 101.2, 101.4, "M15", 0)}
            a, *_ = self.check_consumed_kept(s, zs, fill + 1, d)
            S, groups = build(s, zs, s.marks["after2"])
            self.assertEqual(sorted(g["member_zone_ids"] for g in groups), [["Z2"], ["Z4"]])
            insts = all_insts(S)
            self.assertEqual([x["setup_id"] for x in insts if x["state"] == "CONSUMED"], [a["setup_id"]])
            self.assertFalse([x for x in insts if x["state"] not in setups.TERMINAL])

    def test_groups_merge_after_consumption(self):
        for d in (1, -1):
            s = consumed_scenario(d)
            fill = s.marks["fill"]
            # Z5 sits 1.0 above Z1 (separate group); bridge Z6 appears after the fill and merges both groups
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "H1", 0), "Z2": zone(s, "Z2", 100.2, 100.8, "M15", 0),
                  "Z5": zone(s, "Z5", 102.0, 102.3, "M15", 0), "Z6": zone(s, "Z6", 101.1, 101.9, "M5", fill + 2)}
            a, *_ = self.check_consumed_kept(s, zs, fill + 1, d)
            S, groups = build(s, zs, s.marks["after2"])
            self.assertEqual([g["member_zone_ids"] for g in groups], [["Z1", "Z2", "Z5", "Z6"]])
            insts = all_insts(S)
            self.assertIn(a["setup_id"], [x["setup_id"] for x in insts if x["state"] == "CONSUMED"])
            self.assertFalse([x for x in insts if x["state"] not in setups.TERMINAL and x["setup_id"] != a["setup_id"]
                              and x.get("first_touch_time_raw", 0) <= s.time(s.marks["after2"])
                              and x.get("first_touch_time_raw") == s.time(fill)])

    def test_restart_and_snapshot_reconstruction_are_identical(self):
        for d in (1, -1):
            s = consumed_scenario(d)
            fill = s.marks["fill"]
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "H1", 0, end_i=fill + 2), "Z2": zone(s, "Z2", 100.2, 100.8, "M15", 0)}
            a = [setups.public(x) for x in all_insts(build(s, zs, s.marks["after2"])[0])]
            b = [setups.public(x) for x in all_insts(build(s, zs, s.marks["after2"])[0])]
            self.assertEqual(a, b)

    def test_rolling_window_never_reopens_consumed_range(self):
        """Windows that start at least one setup lifetime (evidence warm-up) before the first touch reproduce the
        setup exactly; windows that start later (the first touch may have left the window) never invent an
        actionable setup from the truncated candles, and the truncation is disclosed."""
        q = setups.params(None)
        warm_bars = (q["tapped_valid_minutes"] + q["confirmed_valid_minutes"]) * 60 // 300
        for d in (1, -1):
            s = consumed_scenario(d)
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "H1", 0), "Z2": zone(s, "Z2", 100.2, 100.8, "M15", 0)}
            full = all_insts(build(s, zs, s.marks["after2"])[0])
            for start in (1, 6, s.marks["touch1"] - warm_bars):
                S = build(s, zs, s.marks["after2"], start=start)[0]
                w = all_insts(S)
                self.assertEqual([setups.public(x) for x in w], [setups.public(x) for x in full], (d, start))
                self.assertIn("warm-up (complete at T)", S["walk_note"])
            for start in range(s.marks["touch1"] - warm_bars + 1, s.marks["after2"]):
                S = build(s, zs, s.marks["after2"], start=start)[0]
                self.assertFalse([x for x in all_insts(S) if x["state"] not in setups.TERMINAL], (d, start))
                self.assertIn("evidence warm-up", S["walk_note"])

    def test_truncated_zone_is_never_fresh(self):
        for d in (1, -1):
            s = consumed_scenario(d)
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "H1", 0, score=90.0)}
            types = ["SND_CONFIRMED_PULLBACK", "SND_FRESH_FIRST_TOUCH"]
            S = build(s, zs, s.marks["touch1"] - 1, types=types, start=2)[0]
            self.assertEqual(all_insts(S, "SND_FRESH_FIRST_TOUCH"), [])
            S0 = build(s, zs, s.marks["touch1"] - 1, types=types)[0]
            self.assertEqual(len(all_insts(S0, "SND_FRESH_FIRST_TOUCH")), 1)     # full history: fresh

    def test_legitimate_new_setup_after_rearm(self):
        """Not a global ban: after price departs >= rearm_atr and returns, a new first touch starts a new setup."""
        for d in (1, -1):
            s = consumed_scenario(d)
            fill = s.marks["fill"]
            s.walk(100.9, 104.0, 3)
            s.calm(6, 104.0)                                            # re-armed far above the zone
            s.walk(104.0, 101.6, 4)
            s.bar(101.6, 101.8, 100.95, 101.3, mark="touch_new")
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "H1", 0, end_i=fill + 2), "Z2": zone(s, "Z2", 100.2, 100.8, "M15", 0),
                  "Z3": zone(s, "Z3", 100.4, 101.0, "M15", fill + 3)}
            S, groups = build(s, zs, s.marks["touch_new"])
            insts = all_insts(S)
            self.assertEqual([x["state"] for x in insts], ["CONSUMED", "TAPPED"], d)
            self.assertEqual(insts[1]["first_touch_time_raw"], s.time(s.marks["touch_new"]))
            self.assertNotEqual(insts[0]["setup_id"], insts[1]["setup_id"])

    def test_no_rearm_blocks_new_setup_in_consumed_range(self):
        """A new zone in the consumed range does not by itself create a new opportunity."""
        for d in (1, -1):
            s = consumed_scenario(d)
            fill = s.marks["fill"]
            s.bar(100.9, 101.5, 100.85, 101.4)
            s.bar(101.4, 101.6, 101.0, 101.5)
            s.bar(101.5, 101.6, 100.9, 101.0, mark="touch_again")      # never closed >= 0.5 ATR away
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "H1", 0, end_i=fill + 2),
                  "Z2": zone(s, "Z2", 100.2, 100.8, "M15", 0),
                  "Z7": zone(s, "Z7", 100.5, 101.0, "M5", fill + 3)}
            S, _ = build(s, zs, s.marks["touch_again"])
            insts = all_insts(S)
            self.assertEqual([x["state"] for x in insts], ["CONSUMED"], d)

    def test_prefix_invariance_across_membership_changes(self):
        """Candle by candle, the setup history as of each T is a prefix of the history as of any later T."""
        for d in (1, -1):
            s = consumed_scenario(d)
            fill = s.marks["fill"]
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "H1", 0, end_i=fill + 2), "Z2": zone(s, "Z2", 100.2, 100.8, "M15", 0),
                  "Z3": zone(s, "Z3", 100.9, 101.5, "M5", fill + 1)}
            last = all_insts(build(s, zs, s.marks["after2"])[0])
            final_hist = {x["setup_id"]: x["history"] for x in last}
            for i in range(s.marks["touch1"], s.marks["after2"] + 1):
                for x in all_insts(build(s, zs, i)[0]):
                    self.assertIn(x["setup_id"], final_hist, (d, i))
                    h = x["history"]
                    self.assertEqual(final_hist[x["setup_id"]][:len(h) - 1], h[:-1], (d, i))


class TestCrossTypeDeduplication(unittest.TestCase):
    def fresh_then_confirmed(self, d):
        s = Scenario(d)
        s.calm(60, 104.0)
        s.walk(104.0, 101.8, 4)                                         # within fresh_limit_max_atr: LIMIT presented
        s.bar(101.8, 101.9, 100.9, 101.3, mark="touch1")                 # first touch fills the fresh limit
        s.bar(101.3, 101.9, 101.2, 101.8, mark="confirm")
        s.m5_break(s.marks["confirm"])
        s.bar(101.8, 101.9, 101.1, 101.4)
        s.bar(101.4, 101.5, 100.9, 101.2, mark="entry2")
        return s

    def test_fresh_and_confirmed_pullback_same_touch_is_one_opportunity(self):
        for d in (1, -1):
            s = self.fresh_then_confirmed(d)
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "M15", 0, score=80.0)}
            types = ["SND_CONFIRMED_PULLBACK", "SND_FRESH_FIRST_TOUCH"]
            S, groups = build(s, zs, s.marks["entry2"], types=types)
            t1 = all_insts(S, "SND_FRESH_FIRST_TOUCH")
            t2 = all_insts(S, "SND_CONFIRMED_PULLBACK")
            self.assertEqual([x["state"] for x in t1], ["CONSUMED"], d)
            self.assertEqual(len(t2), 1)
            self.assertEqual(t2[0]["first_touch_time_raw"], t1[0]["consumption"]["time_raw"])
            self.assertEqual(t2[0]["duplicate_of"]["setup_id"], t1[0]["setup_id"])      # kept for statistics
            self.assertNotIn("duplicate_of", t1[0])

    def test_duplicate_is_not_executable_but_keeps_its_lifecycle(self):
        from scalpkit.core.config import load_config
        from scalpkit.decision.plan import build_plan
        from scalpkit.engines import plan_runner
        for d in (1, -1):
            s = self.fresh_then_confirmed(d)
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "M15", 0, score=80.0)}
            i = s.marks["entry2"]
            types = ["SND_CONFIRMED_PULLBACK", "SND_FRESH_FIRST_TOUCH"]
            S, groups = build(s, zs, i, types=types)
            t2 = all_insts(S)[0]
            P = prepared(s, i)
            T = s.close_time(i)
            g = groups[0]
            lvl = s.px(107.0)
            res = {"analysis_time_raw": T, "zone_groups": groups, "zones": list(zs.values()),
                   "levels": [{"level_id": "L1", "source": "SWING_CLUSTER", "timeframe": "H1",
                               "formation": {"band_low": lvl - 0.05, "band_high": lvl + 0.05, "centre": lvl},
                               "lifecycle": {"role": "RESISTANCE" if d == 1 else "SUPPORT", "status": "INTACT",
                                             "retests": 0, "events": []}, "strength": {"total": 70}}],
                   "daily_levels": [], "session_levels": {"levels": []},
                   "structure": {"M15": {"external": {"swings": [], "last_break": None}}, "H1": {"external": {"swings": []}}},
                   "volatility": {"M15": {"atr14": float(P["M15"].atr[-1])}},
                   "spread": {"status": "NORMAL", "group_key_now": None, "group_median": {}}}
            bid = float(P["M5"].c[-1])
            sym = {"spec": {"broker_symbol": "SCN", "point": 0.01, "tick_size": 0.01, "tick_value": 1.0,
                            "tick_value_loss": 1.0, "tick_value_profit": 1.0, "contract_size": 100.0, "volume_min": 0.01,
                            "volume_step": 0.01, "volume_max": 100, "trade_mode": "FULL", "stops_level_points": 0},
                   "quote": {"bid": bid, "ask": round(bid + 0.02, 5), "spread_price": 0.02, "tick_time_raw": T,
                             "quote_age_seconds": 1},
                   "availability": "AVAILABLE",
                   "affordability_info": {"margin_buy": 2.0, "margin_sell": 2.0, "lot_normalisation": {"lots": 0.01}}}
            fam = ("zone_quality", "level_confluence", "htf_structure", "liquidity", "ltf_confirmation",
                   "setup_structure", "volatility")
            setup = {"group_id": g["group_id"], "setup_state": "X", "conflicts": [], "confluence_score": 56.0,
                     "breakdown": {k: {"value": 0.8, "weight": 10, "points": 8, "evidence": k} for k in fam},
                     "setup": setups.public(t2), "entry_type": "SND_CONFIRMED_PULLBACK"}
            cfg = plan_runner.apply_scenario(load_config(), "default")
            plan = build_plan(setup, res, P, sym, cfg, "MARKET_INTELLIGENCE", None)
            self.assertIn("DUPLICATE_OPPORTUNITY", plan["technical_rejections"], d)
            self.assertNotEqual(plan["lifecycle_state"], "ENTRY_READY")
            self.assertEqual(plan["duplicate_of"]["entry_type"], "SND_FRESH_FIRST_TOUCH")
            alone = all_insts(build(s, zs, i, types=["SND_CONFIRMED_PULLBACK"])[0])[0]
            self.assertEqual((t2["state"], t2["history"]), (alone["state"], alone["history"]))   # lifecycle unchanged

    def test_single_type_profiles_are_never_deduplicated(self):
        for d in (1, -1):
            s = self.fresh_then_confirmed(d)
            zs = {"Z1": zone(s, "Z1", 100.0, 101.0, "M15", 0, score=80.0)}
            S, _ = build(s, zs, s.marks["entry2"], types=["SND_CONFIRMED_PULLBACK"])
            self.assertFalse(any("duplicate_of" in x for x in all_insts(S)))

    def test_dedupe_rules(self):
        def inst(sid, et, side, lo, hi, start, consumed=None):
            i = {"setup_id": sid, "entry_type": et, "side": side, "entry_range": {"low": lo, "high": hi},
                 "history": [{"time_raw": start}], "first_touch_time_raw": start,
                 "confirmation": {"visible_time_raw": start},
                 "consumption": {"consumed": consumed is not None, "time_raw": consumed}}
            return i
        a = inst("A", "BREAKOUT_RETEST", "DEMAND", 100, 101, 10, consumed=20)
        b = inst("B", "SND_CONFIRMED_PULLBACK", "DEMAND", 100.5, 101.5, 15)           # in progress at 20: duplicate
        c = inst("C", "SND_CONFIRMED_PULLBACK", "DEMAND", 100.5, 101.5, 25)           # starts later: new cycle
        e = inst("E", "SND_CONFIRMED_PULLBACK", "SUPPLY", 100.5, 101.5, 15)           # other side
        f = inst("F", "SND_CONFIRMED_PULLBACK", "DEMAND", 102.0, 103.0, 15)           # no overlap
        g = inst("G", "SND_CONFIRMED_PULLBACK", "DEMAND", 100.0, 101.0, 10, consumed=20)  # same time: priority wins
        setups.dedupe([a, b, c, e, f, g])
        self.assertEqual(b["duplicate_of"]["setup_id"], "G")
        self.assertEqual(a["duplicate_of"]["setup_id"], "G")
        for x in (c, e, f, g):
            self.assertNotIn("duplicate_of", x)


class TestProfilesBAndCPipeline(unittest.TestCase):
    """Replay invariants for the experimental multi-type profiles on synthetic data (machinery, not edge)."""

    def test_no_duplicate_executable_entries_or_signals(self):
        from scalpkit.research import evaluate, replay
        for prof, src in (("B", "2:1000"), ("C", "4:800:m1")):
            rep = replay.run({"source": src, "warmup_bars": 600, "stride_bars": 8, "checkpoint": False, "profile": prof})
            for st in rep["steps"]:
                ready = [p for p in st["plans"] if p["lifecycle_state"] == "ENTRY_READY" and not p.get("superseded_by")]
                self.assertLessEqual(len(ready), 1, (prof, st["T"]))
                self.assertFalse([p for p in ready if p.get("duplicate_of")], (prof, st["T"]))
            sigs = evaluate.signals(rep)
            self.assertEqual(len({(x["symbol"], x["setup_id"]) for x in sigs}), len(sigs))
            self.assertFalse([x for x in sigs if x.get("duplicate_of")])
            trades = evaluate.simulate_all(rep, sigs, rep["config"]["cost_scenarios"][0])
            filled = [t for t in trades if t["status"] == "FILLED"]
            self.assertEqual(len({t["setup_id"] for t in filled}), len(filled), prof)   # no duplicate fills


if __name__ == "__main__":
    unittest.main()
