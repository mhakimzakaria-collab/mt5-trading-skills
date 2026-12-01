"""Saved snapshot provider: re-analyse runs/<run_id>/snapshot.json (or any snapshot file) offline."""

from __future__ import annotations

import json
from pathlib import Path

from ..core.config import resolve_path
from .base import ProviderError


class SavedSnapshotProvider:
    name = "snapshot"
    live = False

    def __init__(self, cfg: dict, source: str = "latest"):
        runs = resolve_path(cfg["engine"]["output"]["runs_dir"])
        p = Path(source)
        if p.is_file():
            self.path = p
        else:
            run_id = (runs / "LATEST").read_text(encoding="utf-8").strip() if source == "latest" else source
            self.path = runs / run_id / "snapshot.json"
        if not self.path.exists():
            raise ProviderError(f"snapshot not found: {self.path}")
        self.run_dir = self.path.parent

    def snapshot(self, only: list[str] | None = None) -> dict:
        snap = json.loads(self.path.read_text(encoding="utf-8"))
        snap.setdefault("provider", "snapshot")
        return snap

    def calculator(self):
        return None  # offline: money/margin use labelled conservative estimates

    def close(self) -> None:
        pass
