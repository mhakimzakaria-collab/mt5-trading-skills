"""Test package. The shared research holdout registry is redirected to a per-run temporary file, so the test
suite never reads or writes the user's real registry (~/.masi/research/holdout_registry.json)."""

import os
import tempfile

os.environ.setdefault("MASI_HOLDOUT_REGISTRY",
                      os.path.join(tempfile.mkdtemp(prefix="masi-test-registry-"), "holdout_registry.json"))
