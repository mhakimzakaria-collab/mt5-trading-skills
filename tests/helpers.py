import copy
import tempfile
from pathlib import Path

from scalpkit.core.config import load_config

_BASE = None


def make_config(tmp: str | Path | None = None) -> dict:
    """Example config with state/runs redirected into a temp dir."""
    global _BASE
    if _BASE is None:
        _BASE = load_config()
    cfg = copy.deepcopy(_BASE)
    tmp = Path(tmp or tempfile.mkdtemp(prefix="scalpkit_test_"))
    cfg["engine"]["clock"]["state_file"] = str(tmp / "state" / "clock.json")
    cfg["engine"]["output"]["runs_dir"] = str(tmp / "runs")
    cfg["engine"]["clock"]["tick_probe_seconds"] = 2
    cfg["engine"]["account"]["read_balance"] = False  # tests opt in explicitly
    return cfg
