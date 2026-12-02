"""Phase 4.1 corrective checkpoint, low-severity items L-1 / L-2.

L-1  plan.max_chase_atr no longer affects entries (the pending-pullback limit is setup.pullback_limit_max_atr). It is
     formally deprecated: a user override that sets it produces a clear migration warning, and it is never mapped
     silently onto the new key.
L-2  A local <name>.example.yaml replaces the packaged defaults as the base. A copy made by an older version (another
     config_schema) is refused with actionable migration steps; user files are never modified."""

import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scalpkit.core.config import PACKAGE_CONFIG_DIR, ConfigError, load_config

ROOT = Path(__file__).resolve().parents[1]


def _v040_engine_example() -> str | None:
    try:
        return subprocess.run(["git", "show", "v0.4.0-alpha:src/scalpkit/data/config/engine.example.yaml"], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None


class ConfigDir(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)


class TestMaxChaseDeprecation(ConfigDir):
    def test_override_warns_and_is_not_mapped(self):
        (self.d / "engine.yaml").write_text("plan:\n  max_chase_atr: 0.4\n")
        cfg = load_config(self.d)
        self.assertEqual(len(cfg["_warnings"]), 1)
        w = cfg["_warnings"][0]
        for s in ("plan.max_chase_atr is deprecated", "setup.pullback_limit_max_atr", "engine.yaml"):
            self.assertIn(s, w)
        self.assertEqual(cfg["engine"]["setup"]["pullback_limit_max_atr"],
                         load_config(self.d / "empty")["engine"]["setup"]["pullback_limit_max_atr"])

    def test_no_warning_without_the_key(self):
        (self.d / "engine.yaml").write_text("setup:\n  pullback_limit_max_atr: 0.8\n")
        cfg = load_config(self.d)
        self.assertEqual(cfg["_warnings"], [])
        self.assertEqual(cfg["engine"]["setup"]["pullback_limit_max_atr"], 0.8)

    def test_packaged_defaults_do_not_set_the_deprecated_key(self):
        self.assertNotIn("max_chase_atr", load_config(self.d)["engine"]["plan"])
        self.assertIn("max_chase_atr", load_config(self.d)["engine"]["confluence"])     # entry_window label only

    def test_cli_prints_the_warning_to_stderr(self):
        from scalpkit import cli
        (self.d / "engine.yaml").write_text("plan:\n  max_chase_atr: 0.4\n")
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            try:
                cli.main(["--config-dir", str(self.d), "safety"])
            except SystemExit:
                pass
        self.assertIn("config warning:", err.getvalue())
        self.assertIn("plan.max_chase_atr", err.getvalue())


class TestStaleLocalExample(ConfigDir):
    def test_packaged_examples_carry_the_schema(self):
        cfg = load_config(self.d)
        for name in ("engine", "risk", "universe"):
            self.assertEqual(cfg[name]["config_schema"], 2, name)
            self.assertEqual(cfg["_sources"][name]["base"], "packaged")

    def test_current_local_copy_is_accepted(self):
        shutil.copy(PACKAGE_CONFIG_DIR / "engine.example.yaml", self.d / "engine.example.yaml")
        cfg = load_config(self.d)
        self.assertEqual(cfg["_sources"]["engine"]["base"], "local")

    def test_v040_local_copy_is_refused_with_migration_steps(self):
        old = _v040_engine_example()
        if old is None:
            self.skipTest("v0.4.0-alpha tag not available in this checkout")
        p = self.d / "engine.example.yaml"
        p.write_text(old)
        before = p.read_bytes()
        with self.assertRaises(ConfigError) as cm:
            load_config(self.d)
        msg = str(cm.exception)
        for s in ("out-of-date copy", "config_schema 1", "expects 2", "profiles", "setup", "Nothing was changed",
                  "engine.yaml", "engine.example.v1.yaml", "init-config --force"):
            self.assertIn(s, msg)
        self.assertEqual(p.read_bytes(), before)                               # never modified
        self.assertFalse((self.d / "engine.yaml").exists())                    # nothing written

    def test_copy_without_schema_is_refused(self):
        text = (PACKAGE_CONFIG_DIR / "risk.example.yaml").read_text()
        (self.d / "risk.example.yaml").write_text("\n".join(l for l in text.splitlines()
                                                             if not l.startswith("config_schema")
                                                             and not l.lstrip().startswith("# schema")))
        with self.assertRaises(ConfigError) as cm:
            load_config(self.d)
        self.assertIn("risk.example.yaml", str(cm.exception))

    def test_override_with_wrong_schema_is_refused(self):
        (self.d / "engine.yaml").write_text("config_schema: 1\n")
        with self.assertRaises(ConfigError):
            load_config(self.d)


if __name__ == "__main__":
    unittest.main()
