# Derived from mt5-gdrive (same maintainer; MIT), commit b77e6f9, file src/mt5_gdrive/storage.py.
# Modifications for MASI: kept only the rate-frame conversion and atomic text writes (no partition layout, checksums, manifests or merge logic).
# See THIRD_PARTY_NOTICES.md.
"""MT5 rate arrays -> DataFrames, and atomic file writes."""

from __future__ import annotations

import contextlib
import os
import tempfile
from pathlib import Path

import pandas as pd

RATE_COLUMNS = ["time_raw", "open", "high", "low", "close", "tick_volume", "spread", "real_volume"]
INT_COLUMNS = ["time_raw", "tick_volume", "spread", "real_volume"]
FLOAT_COLUMNS = ["open", "high", "low", "close"]


def _fsync_dir(path: Path) -> None:
    if os.name == "nt":
        return  # directory fsync is not supported on Windows; os.replace is atomic on NTFS
    with contextlib.suppress(OSError):
        fd = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write to a temp file in the same directory, fsync, then os.replace.

    A crash at any point leaves either the old file or the new file, never a
    partially written one.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        # Windows: os.replace can fail transiently if another process (AV, Drive client) holds the file
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                import time

                time.sleep(0.2 * (attempt + 1))
        _fsync_dir(path.parent)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def rates_to_frame(rates) -> pd.DataFrame:
    """Convert the numpy structured array from MT5 copy_rates_* into a frame.

    Values are kept exactly as returned (float64 prices, int64 volumes).
    """
    if rates is None or len(rates) == 0:
        return empty_rates()
    df = pd.DataFrame(rates)
    missing = [c for c in ("time", "open", "high", "low", "close", "tick_volume", "spread", "real_volume") if c not in df]
    if missing:
        raise ValueError(f"MT5 rates missing fields: {missing}")
    df = df.rename(columns={"time": "time_raw"})[RATE_COLUMNS]
    return normalise_dtypes(df)


def empty_rates() -> pd.DataFrame:
    df = pd.DataFrame({c: pd.Series(dtype="int64" if c in INT_COLUMNS else "float64") for c in RATE_COLUMNS})
    return df


def normalise_dtypes(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in INT_COLUMNS:
        if c in df:
            df[c] = df[c].astype("int64")
    for c in FLOAT_COLUMNS:
        if c in df:
            df[c] = df[c].astype("float64")
    return df
