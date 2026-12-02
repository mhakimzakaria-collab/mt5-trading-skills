"""Phase 4.1 corrective checkpoint: H-2 (shared holdout registry; the verified bypasses are closed) and M-1
(checkpoint fingerprint: stale / incompatible checkpoints are refused; serial, parallel and resumed runs agree)."""

import copy
import json
import multiprocessing as mp
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from scalpkit.core.config import load_config
from scalpkit.research import config as rconfig
from scalpkit.research import evaluate, integrity, replay

SMALL = {"source": "2:800", "warmup_bars": 600, "stride_bars": 10, "checkpoint": False}


class RegistryCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old = os.environ.get("MASI_HOLDOUT_REGISTRY")
        os.environ["MASI_HOLDOUT_REGISTRY"] = str(self.tmp / "registry" / "holdout_registry.json")

    def tearDown(self):
        if self.old is None:
            os.environ.pop("MASI_HOLDOUT_REGISTRY", None)
        else:
            os.environ["MASI_HOLDOUT_REGISTRY"] = self.old
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestHoldoutRegistry(RegistryCase):
    @classmethod
    def setUpClass(cls):
        cls.rep = replay.run(SMALL)

    def report(self, over: dict, out=None, rep=None):
        rep = rep or self.rep
        r2 = {**rep, "config": rconfig.merged({**rep["config"], **over, "unlock_holdout": True})}
        return evaluate.report(r2, out)

    def test_output_directory_change_does_not_unlock_again(self):
        a = self.report({}, self.tmp / "out-a")
        self.assertIn("first time", a["holdout"])
        b = self.report({"profile": "B"}, self.tmp / "out-b")                      # new dir, different config
        self.assertIn("refused", b["holdout"])
        self.assertNotIn("holdout", b["scenarios"]["base"])
        c = self.report({"profile": "B"}, None)                                   # no output directory at all
        self.assertIn("refused", c["holdout"])

    def test_cli_default_directory_per_config_hash_is_not_a_bypass(self):
        self.report({}, self.tmp / f"replay-{rconfig.config_hash(self.rep['config'])[:12]}")
        other = {"fill": {**self.rep["config"]["fill"], "ambiguity": "OPTIMISTIC"}}
        rc2 = rconfig.merged({**self.rep["config"], **other})
        r = self.report(other, self.tmp / f"replay-{rconfig.config_hash(rc2)[:12]}")
        self.assertIn("refused", r["holdout"])

    def test_checkpoint_location_does_not_unlock_again(self):
        self.report({}, self.tmp / "a")
        rep_b = replay.run({**SMALL, "checkpoint": True, "profile": "B"}, self.tmp / "elsewhere" / "ck")
        r = evaluate.report({**rep_b, "config": {**rep_b["config"], "unlock_holdout": True}}, self.tmp / "elsewhere" / "ck")
        self.assertIn("refused", r["holdout"])

    def test_experiment_name_does_not_matter(self):
        a = self.report({"name": "exp-1"}, self.tmp / "a")
        self.assertIn("first time", a["holdout"])
        same = self.report({"name": "renamed"}, self.tmp / "b")                   # same frozen config: may look again
        self.assertIn("again", same["holdout"])
        self.assertIn("holdout", same["scenarios"]["base"])
        diff = self.report({"name": "exp-2", "engine_overrides": {"plan": {"min_rr_net": 1.2}}}, self.tmp / "c")
        self.assertIn("refused", diff["holdout"])

    def test_shifted_split_overlapping_holdout_is_refused(self):
        self.report({}, self.tmp / "a")
        r = self.report({"splits": [0.5, 0.2, 0.3]}, self.tmp / "b")
        self.assertIn("refused", r["holdout"])

    def test_different_synthetic_data_is_independent(self):
        self.report({}, self.tmp / "a")
        rep4 = replay.run({**SMALL, "source": "4:800"})
        r = self.report({"profile": "B"}, self.tmp / "b", rep=rep4)
        self.assertIn("first time", r["holdout"])

    def test_registry_is_outside_the_repository_and_output_dirs(self):
        os.environ.pop("MASI_HOLDOUT_REGISTRY")
        p = integrity.registry_path()
        self.assertEqual(p, Path.home() / ".masi" / "research" / "holdout_registry.json")
        self.assertNotIn(str(Path(__file__).resolve().parents[1]), str(p))
        os.environ["MASI_HOLDOUT_REGISTRY"] = str(self.tmp / "registry" / "holdout_registry.json")

    def test_report_discloses_registry_and_fingerprints(self):
        r = self.report({}, self.tmp / "a")
        self.assertTrue(r["holdout_registry"].endswith("holdout_registry.json"))
        self.assertEqual(r["dataset_content_hash"], self.rep["dataset"]["content_hash"])
        self.assertEqual(r["checkpoint_fingerprint"], self.rep["fingerprint"]["hash"])
        receipt = json.loads((self.tmp / "a" / "holdout_decision.json").read_text())
        self.assertTrue(receipt["allowed"])


def _unlock_worker(args):
    reg, profile, dataset, bounds = args
    os.environ["MASI_HOLDOUT_REGISTRY"] = reg
    rc = rconfig.merged({"unlock_holdout": True, "profile": profile})
    return integrity.holdout_unlock(rc, dataset, bounds)[0]


class TestRegistryConcurrency(RegistryCase):
    def test_concurrent_unlocks_cannot_both_succeed(self):
        reg = os.environ["MASI_HOLDOUT_REGISTRY"]
        ds = {"content_hash": "x", "symbols": {"SYNTH": {"hash": "h", "timeframes": {"M5": {}}}}}
        bounds = [("train", 0, 10), ("validation", 11, 20), ("holdout", 21, 30)]
        ctx = mp.get_context("spawn")
        for _ in range(3):
            Path(reg).unlink(missing_ok=True)
            with ctx.Pool(6) as pool:
                res = pool.map(_unlock_worker, [(reg, p, ds, bounds) for p in ("A1", "B", "C", "A1", "B", "C")])
            winners = {p for p, ok in zip(("A1", "B", "C", "A1", "B", "C"), res) if ok}
            self.assertEqual(len(winners), 1, res)                   # one frozen config wins (it may look twice)
            data = json.loads(Path(reg).read_text())
            self.assertEqual(len(data["entries"]), 1)
            self.assertFalse(Path(reg + ".lock").exists())

    def test_stale_lock_is_broken(self):
        reg = Path(os.environ["MASI_HOLDOUT_REGISTRY"])
        reg.parent.mkdir(parents=True, exist_ok=True)
        lock = reg.with_name(reg.name + ".lock")
        lock.write_text("999999")
        os.utime(lock, (1, 1))                                       # very old: a crashed process
        ds = {"content_hash": "x", "symbols": {"S": {"hash": "h", "timeframes": {}}}}
        ok, why, _ = integrity.holdout_unlock(rconfig.merged({"unlock_holdout": True}), ds, [("holdout", 1, 2)])
        self.assertTrue(ok, why)


class TestCheckpointIntegrity(RegistryCase):
    def run_ck(self, out, **over):
        return replay.run({**SMALL, "checkpoint": True, **over}, out)

    def test_fingerprint_components(self):
        rep = replay.run(SMALL)
        c = rep["fingerprint"]["components"]
        for k in ("schema_version", "dataset_content_hash", "code", "effective_config_hash", "profile", "entry_types",
                  "execution", "replay", "splits"):
            self.assertIn(k, c)
        self.assertIn("source_hash", c["code"])
        self.assertEqual(c["schema_version"], integrity.CHECKPOINT_SCHEMA)

    def test_refuses_changed_configuration_execution_and_splits(self):
        out = self.tmp / "ck"
        self.run_ck(out)
        cases = {"effective_config_hash": {"engine_overrides": {"plan": {"min_rr_net": 1.2}}},
                 "execution": {"fill": {"ambiguity": "OPTIMISTIC"}},
                 "splits": {"splits": [0.5, 0.25, 0.25]},
                 "profile": {"profile": "B"}}
        for comp, over in cases.items():
            with self.assertRaises(ValueError) as cm:
                self.run_ck(out, **over)
            self.assertIn(comp, str(cm.exception), comp)

    def test_refuses_changed_data_content(self):
        out = self.tmp / "ck"
        snap = replay.open_snapshot(rconfig.merged(SMALL), load_config())
        replay.run({**SMALL, "checkpoint": True}, out, snap=snap)
        snap2 = copy.deepcopy(snap)
        b = snap2["symbols"][0]["broker_symbol"]
        row = list(snap2["candles"][b]["M5"][700])
        row[6] = float(row[6]) + 0.01                                 # one close changed, same source name
        snap2["candles"][b]["M5"][700] = row
        with self.assertRaises(ValueError) as cm:
            replay.run({**SMALL, "checkpoint": True}, out, snap=snap2)
        self.assertIn("dataset_content_hash", str(cm.exception))

    def test_refuses_changed_code_and_old_schema(self):
        out = self.tmp / "ck"
        self.run_ck(out)
        ck = out / "replay_steps.jsonl"
        lines = ck.read_text().splitlines()
        head = json.loads(lines[0])
        head["fingerprint"]["components"]["code"]["source_hash"] = "0" * 64       # produced by other code
        ck.write_text("\n".join([json.dumps(head)] + lines[1:]) + "\n")
        with self.assertRaises(ValueError) as cm:
            self.run_ck(out)
        self.assertIn("code", str(cm.exception))
        old = {"evaluation_hash": "abc", "config": head["config"]}                # pre-fingerprint checkpoint
        ck.write_text("\n".join([json.dumps(old)] + lines[1:]) + "\n")
        with self.assertRaises(ValueError) as cm:
            self.run_ck(out)
        self.assertIn("no fingerprint", str(cm.exception))

    def test_serial_parallel_and_resumed_runs_are_identical(self):
        ser = replay.run({**SMALL, "stride_bars": 5})
        par = replay.run({**SMALL, "stride_bars": 5, "workers": 2})
        self.assertEqual(ser["steps"], par["steps"])
        self.assertEqual(ser["fingerprint"], par["fingerprint"])
        out = self.tmp / "ck"
        full = self.run_ck(out, stride_bars=5)
        ck = out / "replay_steps.jsonl"
        lines = ck.read_text().splitlines()
        ck.write_text("\n".join(lines[:len(lines) // 2]) + "\n" + lines[len(lines) // 2][:25])   # interrupted + torn
        resumed = self.run_ck(out, stride_bars=5, workers=2)
        self.assertEqual(resumed["steps"], full["steps"])
        self.assertEqual(resumed["steps"], ser["steps"])


if __name__ == "__main__":
    unittest.main()
