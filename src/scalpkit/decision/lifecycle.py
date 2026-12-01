"""Setup lifecycle: states, allowed transitions, and the evidence behind each transition.

Technical states   POTENTIAL -> TAPPED -> CONFIRMED -> (CONFIRMED_PRICE_DEPARTED)
Plan states        CONFIRMED -> RISK_VALIDATED -> ENTRY_READY
Terminal states    REJECTED, EXPIRED, INVALIDATED

The lifecycle is recomputed from timestamped evidence at every analysis time (stateless and
replay-safe): each transition records the candle/analysis time that justified it and the reason.
Only ENTRY_READY can carry a BUY/SELL direction; every other state is WAIT or NO TRADE, so a stale or
superseded setup can never be presented as actionable.
"""

from __future__ import annotations

STATES = ["POTENTIAL", "TAPPED", "CONFIRMED", "CONFIRMED_PRICE_DEPARTED", "RISK_VALIDATED", "ENTRY_READY",
          "REJECTED", "EXPIRED", "INVALIDATED"]
TERMINAL = {"REJECTED", "EXPIRED", "INVALIDATED", "CONFIRMED_PRICE_DEPARTED"}
ALLOWED = {
    None: {"POTENTIAL", "TAPPED"},
    "POTENTIAL": {"TAPPED", "REJECTED", "EXPIRED", "INVALIDATED"},
    "TAPPED": {"CONFIRMED", "REJECTED", "EXPIRED", "INVALIDATED"},
    "CONFIRMED": {"CONFIRMED_PRICE_DEPARTED", "RISK_VALIDATED", "REJECTED", "EXPIRED", "INVALIDATED"},
    "RISK_VALIDATED": {"ENTRY_READY", "REJECTED", "EXPIRED", "INVALIDATED"},
    "ENTRY_READY": {"REJECTED", "EXPIRED", "INVALIDATED"},
    "CONFIRMED_PRICE_DEPARTED": set(),
    "REJECTED": set(),
    "EXPIRED": set(),
    "INVALIDATED": set(),
}
DIRECTION_BY_STATE = {"ENTRY_READY": "TRADE", "RISK_VALIDATED": "WAIT", "CONFIRMED": "WAIT", "TAPPED": "WAIT",
                      "POTENTIAL": "WAIT", "CONFIRMED_PRICE_DEPARTED": "NO TRADE", "REJECTED": "NO TRADE",
                      "EXPIRED": "NO TRADE", "INVALIDATED": "NO TRADE"}


class Lifecycle:
    def __init__(self):
        self.path: list[dict] = []

    @property
    def state(self):
        return self.path[-1]["state"] if self.path else None

    def go(self, state: str, time_raw: int | None, reason: str, evidence: dict | None = None):
        if state not in ALLOWED.get(self.state, set()):
            raise ValueError(f"illegal transition {self.state} -> {state}")
        self.path.append({"state": state, "time_raw": time_raw, "reason": reason, "evidence": evidence or {}})
        return self


def validate_path(path: list[dict]) -> bool:
    prev = None
    for p in path:
        if p["state"] not in ALLOWED.get(prev, set()):
            return False
        prev = p["state"]
    return True
