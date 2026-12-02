"""scripts/live_compare.py: the sanitized live-validation comparison (docs/live-validation-runbook.md).

Verified on synthetic data only: the report contains no private fields, refuses to write if private-looking data
slips through, marks cross-entry-type duplicates, and the consecutive-scan check flags a resurrected setup."""

import contextlib
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from scalpkit import cli

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("live_compare", ROOT / "scripts" / "live_compare.py")
lc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lc)


def scalp(out: Path, source: str, profile: str, mode: str):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            cli.main(["scalp", "--provider", "synthetic", "--source", source, "--profile", profile, "--mode", mode,
                      "--json"])
        except SystemExit:
            pass
    (out / f"scalp_{profile}_{mode}.json").write_text(buf.getvalue(), encoding="utf-8")


class TestLiveCompare(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.a, cls.b = cls.tmp / "scan1", cls.tmp / "scan2"
        for d, src in ((cls.a, "2:1990:m1"), (cls.b, "2:2000:m1")):
            d.mkdir()
            for p in ("A1", "B"):
                for m in ("intelligence", "account"):
                    scalp(d, src, p, m)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_lc(self, *args) -> tuple[int, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = lc.main([str(x) for x in args])
        return rc, buf.getvalue()

    def test_report_is_sanitized_and_complete(self):
        out = self.tmp / "r.md"
        rc, _ = self.run_lc(self.b, out, "--previous", self.a)
        self.assertEqual(rc, 0)
        text = out.read_text()
        self.assertEqual(lc.scan(text), [])
        for s in ("## Totals per run", "dup of", "cross-entry-type duplicates", "Setup-walk disclosures",
                  "technical setups identical between modes", "## Consecutive-scan continuity",
                  "Resurrections (must be none):\n\n- none"):
            self.assertIn(s, text)
        raw = json.loads((self.b / "scalp_A1_account.json").read_text())
        for k in ("balance_source", "performance_balance", "active_floor"):
            self.assertIn(k, json.dumps(raw))                       # present in the raw output ...
            self.assertNotIn(k, text)                               # ... never copied into the report
        self.assertNotIn("money", text)

    def test_refuses_private_looking_data(self):
        d = self.tmp / "leak"
        shutil.copytree(self.b, d)
        f = d / "scalp_A1_intelligence.json"
        raw = json.loads(f.read_text())
        raw["symbols"][0]["plans"][0]["primary_reason"] = "contact someone@example.com"
        f.write_text(json.dumps(raw))
        out = self.tmp / "leak.md"
        rc, msg = self.run_lc(d, out)
        self.assertEqual(rc, 1)
        self.assertIn("REFUSED", msg)
        self.assertFalse(out.exists())

    def test_continuity_flags_a_resurrected_setup(self):
        prev, cur = lc._load(self.a), lc._load(self.b)
        k = ("A1", "intelligence")
        p = next(p for e in cur[k]["symbols"] for p in e["plans"] if p.get("setup_id"))
        sym = next(e["canonical"] for e in cur[k]["symbols"] if p in e["plans"])
        ended = dict(p, setup_state="CONSUMED")
        prev[k]["symbols"] = [{"canonical": sym, "plans": [ended]}]
        live = dict(p, setup_state="ENTRY_CANDIDATE")
        cur[k]["symbols"] = [{"canonical": sym, "plans": [live]}]
        text = "\n".join(lc.continuity(prev, cur))
        self.assertIn("was CONSUMED and is now ENTRY_CANDIDATE", text)

    def test_never_imports_metatrader(self):
        src = (ROOT / "scripts" / "live_compare.py").read_text()
        self.assertNotIn("MetaTrader5", src.replace("never imports MetaTrader5", ""))


if __name__ == "__main__":
    unittest.main()
