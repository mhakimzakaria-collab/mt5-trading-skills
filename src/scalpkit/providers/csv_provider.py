"""Historical CSV provider (offline research, replay and backtesting; no MT5 required).

Directory layout:  <dir>/<SYMBOL>_<TF>.csv   (TF in D1, H1, M30, M15, M5, M1)
Required columns:  time_raw (epoch seconds on the broker clock axis) OR time (ISO, read as broker wall
                   clock), open, high, low, close. Optional: tick_volume, spread (points), time_utc.
Optional:          <dir>/symbols.yaml  ->  {SYMBOL: {point, tick_size, tick_value, contract_size, volume_min,
                   volume_step, digits, currency_profit, currency_margin, stops_level_points}}
``asof`` (epoch seconds, broker axis) keeps only candles closed at that time, which gives look-ahead-free
replay: provider(asof=T) equals reading files truncated at T (tested).
"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
import yaml

from .base import TF_SECONDS, ProviderError, offline_snapshot

_NAME = re.compile(r"^(?P<sym>[A-Za-z0-9._+-]+?)_(?P<tf>D1|H1|M30|M15|M5|M1)\.csv$", re.I)


class HistoricalCSVProvider:
    name = "csv"
    live = False

    def __init__(self, directory: str | Path, asof: int | None = None):
        self.dir = Path(directory)
        if not self.dir.is_dir():
            raise ProviderError(f"CSV directory not found: {self.dir}")
        self.asof = asof

    def _read(self, path: Path) -> pd.DataFrame:
        df = pd.read_csv(path)
        cols = {c.lower(): c for c in df.columns}
        if "time_raw" not in cols:
            if "time" not in cols:
                raise ProviderError(f"{path.name}: needs a time_raw or time column")
            t = pd.to_datetime(df[cols["time"]], utc=False)
            if getattr(t.dt, "tz", None) is not None:
                t = t.dt.tz_localize(None)
            df["time_raw"] = (t - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1)
        else:
            df = df.rename(columns={cols["time_raw"]: "time_raw"})
        for c in ("open", "high", "low", "close", "tick_volume", "spread", "time_utc"):
            if c in cols and cols[c] != c:
                df = df.rename(columns={cols[c]: c})
        missing = [c for c in ("open", "high", "low", "close") if c not in df]
        if missing:
            raise ProviderError(f"{path.name}: missing columns {missing}")
        if (df["high"] < df[["open", "close"]].max(axis=1)).any() or (df["low"] > df[["open", "close"]].min(axis=1)).any():
            raise ProviderError(f"{path.name}: invalid OHLC rows")
        df["time_raw"] = df["time_raw"].astype("int64")
        return df

    def snapshot(self, only: list[str] | None = None) -> dict:
        want = {o.upper() for o in only} if only else None
        frames: dict[str, dict[str, pd.DataFrame]] = {}
        for f in sorted(self.dir.glob("*.csv")):
            m = _NAME.match(f.name)
            if not m:
                continue
            sym, tf = m.group("sym").upper(), m.group("tf").upper()
            if want and sym not in want:
                continue
            frames.setdefault(sym, {})[tf] = self._read(f)
        if not frames:
            raise ProviderError(f"no <SYMBOL>_<TF>.csv files found in {self.dir}")
        specs = {}
        sp = self.dir / "symbols.yaml"
        if sp.exists():
            specs = {k.upper(): v for k, v in (yaml.safe_load(sp.read_text(encoding="utf-8")) or {}).items()}
        label = f"CSV-{self.dir.name}" + (f"-asof{self.asof}" if self.asof else "")
        return offline_snapshot(label, frames, specs, asof=self.asof, provider="csv")

    def calculator(self):
        return None

    def close(self) -> None:
        pass


def write_frames(directory: str | Path, symbol: str, frames: dict[str, pd.DataFrame]) -> None:
    """Helper (tests/tools): write candle frames as <SYMBOL>_<TF>.csv."""
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    for tf, df in frames.items():
        if tf not in TF_SECONDS:
            continue
        cols = [c for c in ("time_raw", "open", "high", "low", "close", "tick_volume", "spread") if c in df]
        df[cols].to_csv(d / f"{symbol}_{tf}.csv", index=False)
