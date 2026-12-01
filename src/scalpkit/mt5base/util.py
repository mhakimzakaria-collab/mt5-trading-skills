# Derived from mt5-gdrive (same maintainer; MIT), commit b77e6f9, file src/mt5_gdrive/config.py.
# Modifications for MASI: kept only BROKER_TZ_PRESETS, expand_path and mask_account (no config loading, Drive or credential settings).
# See THIRD_PARTY_NOTICES.md.
"""Small helpers: broker clock presets, path expansion, account masking."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

BROKER_TZ_PRESETS: dict[str, tuple[str, float]] = {
    "NY_CLOSE": ("America/New_York", 7.0),
    "EET": ("Europe/Athens", 0.0),  # UTC+2/+3 switching on *EU* DST dates
    "UTC": ("UTC", 0.0),
}


def expand_path(value: str | os.PathLike) -> Path:
    """Expand %VAR%, $VAR, ${VAR} and ~ in a path, on any OS."""
    s = str(value)

    def repl(m: re.Match) -> str:
        name = m.group(1)
        if name.upper() == "USERPROFILE" and "USERPROFILE" not in os.environ:
            return str(Path.home())
        if name.upper() == "LOCALAPPDATA" and "LOCALAPPDATA" not in os.environ:
            return str(Path.home() / "AppData" / "Local")
        if name.upper() == "APPDATA" and "APPDATA" not in os.environ:
            return str(Path.home() / "AppData" / "Roaming")
        return os.environ.get(name, m.group(0))

    s = re.sub(r"%([A-Za-z_][A-Za-z0-9_]*)%", repl, s)
    s = os.path.expandvars(s)
    s = os.path.expanduser(s)
    return Path(s)


def mask_account(login: Any) -> str:
    s = str(login)
    if len(s) <= 3:
        return "***"
    return "*" * (len(s) - 3) + s[-3:]
