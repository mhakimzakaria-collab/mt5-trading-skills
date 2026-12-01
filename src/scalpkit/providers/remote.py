"""Placeholder for a future read-only remote market-data provider (NOT implemented).

Intended contract (see docs/FUTURE_DEPLOYMENT.md): an authenticated HTTPS endpoint operated by the user
(e.g. a Windows VPS running MT5 + a read-only MASI service) returns the same snapshot-shaped JSON that
LiveMT5Provider produces, without account credentials ever leaving that host. No network code exists yet.
"""

from __future__ import annotations

from .base import ProviderError


class RemoteAPIProvider:
    name = "remote"
    live = True

    def __init__(self, endpoint: str | None = None):
        self.endpoint = endpoint

    def snapshot(self, only: list[str] | None = None) -> dict:
        raise ProviderError("the remote API provider is planned but not implemented (see docs/FUTURE_DEPLOYMENT.md)")

    def calculator(self):
        return None

    def close(self) -> None:
        pass
