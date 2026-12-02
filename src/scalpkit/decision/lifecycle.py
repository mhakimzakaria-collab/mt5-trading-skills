"""Setup lifecycle: states, allowed transitions, and the evidence behind each transition.

Technical setup states (engines/setups.py, reconstructed from closed candles)
    POTENTIAL -> TAPPED -> CONFIRMED -> AWAITING_PULLBACK <-> ENTRY_CANDIDATE -> CONSUMED
    (TAPPED, CONFIRMED, AWAITING_PULLBACK, ENTRY_CANDIDATE) -> EXPIRED | INVALIDATED
    a failed (rejected) confirming break revokes the confirmation: CONFIRMED-family -> TAPPED
Plan states (decision/plan.py, evaluated at the analysis time only)
    ENTRY_CANDIDATE -> RISK_VALIDATED -> ENTRY_READY      (technical + execution [+ account] checks pass)
    ENTRY_CANDIDATE -> REJECTED                           (a hard check fails at this analysis time)
Terminal states: CONSUMED, EXPIRED, INVALIDATED (persistent, never resurrected) and REJECTED (plan-level:
re-evaluated at the next analysis time, because spreads, quotes and account state change).

Only ENTRY_READY carries BUY/SELL; every other state is WAIT or NO TRADE, so a stale, consumed or superseded
setup can never be presented as actionable. PRICE_DEPARTED is a flag, not a state: a confirmed setup whose
price moved away stays AWAITING_PULLBACK (or ENTRY_CANDIDATE with a pending limit) until it expires.
The legacy v0.4.0 path CONFIRMED -> RISK_VALIDATED is still accepted for confluence-only setups.
"""

from __future__ import annotations

STATES = ["POTENTIAL", "TAPPED", "CONFIRMED", "AWAITING_PULLBACK", "ENTRY_CANDIDATE", "RISK_VALIDATED",
          "ENTRY_READY", "CONSUMED", "REJECTED", "EXPIRED", "INVALIDATED"]
TERMINAL = {"REJECTED", "EXPIRED", "INVALIDATED", "CONSUMED"}
_END = {"EXPIRED", "INVALIDATED"}
ALLOWED = {
    None: {"POTENTIAL", "TAPPED"},
    "POTENTIAL": {"TAPPED", "CONFIRMED", "ENTRY_CANDIDATE", "REJECTED"} | _END,
    "TAPPED": {"CONFIRMED", "REJECTED"} | _END,
    "CONFIRMED": {"TAPPED", "AWAITING_PULLBACK", "ENTRY_CANDIDATE", "RISK_VALIDATED", "REJECTED"} | _END,
    "AWAITING_PULLBACK": {"TAPPED", "CONFIRMED", "ENTRY_CANDIDATE", "REJECTED"} | _END,
    "ENTRY_CANDIDATE": {"TAPPED", "CONFIRMED", "AWAITING_PULLBACK", "POTENTIAL", "RISK_VALIDATED", "REJECTED",
                        "CONSUMED"} | _END,
    "RISK_VALIDATED": {"ENTRY_READY", "REJECTED"} | _END,
    "ENTRY_READY": {"CONSUMED", "REJECTED"} | _END,
    "CONSUMED": set(),
    "REJECTED": set(),
    "EXPIRED": set(),
    "INVALIDATED": set(),
}
DIRECTION_BY_STATE = {"ENTRY_READY": "TRADE", "RISK_VALIDATED": "WAIT", "ENTRY_CANDIDATE": "WAIT",
                      "AWAITING_PULLBACK": "WAIT", "CONFIRMED": "WAIT", "TAPPED": "WAIT", "POTENTIAL": "WAIT",
                      "CONSUMED": "NO TRADE", "REJECTED": "NO TRADE", "EXPIRED": "NO TRADE", "INVALIDATED": "NO TRADE"}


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
