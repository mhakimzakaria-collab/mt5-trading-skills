"""Deterministic synthetic provider (demo, tests, cloud environments). Not market data."""

from __future__ import annotations


class SyntheticProvider:
    name = "synthetic"
    live = False

    def __init__(self, seed: int | None = None, cut: int | None = None):
        from ..demo import PINNED

        self.seed = seed if seed is not None else PINNED[0]
        self.cut = cut if cut is not None else (PINNED[1] if seed is None else None)

    def snapshot(self, only: list[str] | None = None) -> dict:
        from ..demo import synthetic_snapshot

        snap = synthetic_snapshot(self.seed, self.cut)
        snap["provider"] = "synthetic"
        return snap

    def calculator(self):
        return None

    def close(self) -> None:
        pass
