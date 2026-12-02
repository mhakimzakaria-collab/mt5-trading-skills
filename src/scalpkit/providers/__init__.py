"""Interchangeable market-data providers.

The deterministic analysis engine (engines/, decision/) consumes a **snapshot-shaped dict** and never talks
to a data source directly. Providers produce that dict:

  LiveMT5Provider         live, read-only MetaTrader 5 (Windows; optional extra ``live``)
  SavedSnapshotProvider   a snapshot previously written to runs/<run_id>/snapshot.json
  HistoricalCSVProvider   CSV candle files (offline research, replay, backtesting); optional ``asof`` cut-off
  SyntheticProvider       deterministic synthetic data (demo, tests, cloud environments)
  RemoteAPIProvider       placeholder for a future read-only remote service (not implemented)

Only LiveMT5Provider imports MetaTrader5, and only when ``snapshot()`` is called, so everything else runs on
Linux or in cloud environments without MT5 installed.
"""

from .base import MarketDataProvider, ProviderError
from .csv_provider import HistoricalCSVProvider
from .mt5_provider import LiveMT5Provider
from .remote import RemoteAPIProvider
from .snapshot import SavedSnapshotProvider
from .synthetic import SyntheticProvider

__all__ = ["MarketDataProvider", "ProviderError", "LiveMT5Provider", "SavedSnapshotProvider",
           "HistoricalCSVProvider", "SyntheticProvider", "RemoteAPIProvider", "make_provider"]


def make_provider(kind: str, cfg: dict, source: str | None = None, asof: int | None = None) -> MarketDataProvider:
    kind = (kind or "mt5").lower()
    if kind == "mt5":
        return LiveMT5Provider(cfg)
    if kind == "snapshot":
        return SavedSnapshotProvider(cfg, source or "latest")
    if kind == "csv":
        if not source:
            raise ProviderError("--source DIR is required for the csv provider")
        return HistoricalCSVProvider(source, asof=asof)
    if kind == "synthetic":
        parts = (source or "").split(":")             # "seed:cut[:m1]"
        seed = parts[0] if parts else ""
        cut = parts[1] if len(parts) > 1 else ""
        return SyntheticProvider(int(seed) if seed else None, int(cut) if cut else None, m1="m1" in parts[2:])
    if kind == "remote":
        return RemoteAPIProvider(source)
    raise ProviderError(f"unknown provider {kind!r} (mt5, snapshot, csv, synthetic, remote)")
