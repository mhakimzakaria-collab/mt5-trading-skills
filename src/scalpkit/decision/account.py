"""Account state and kill switches (approved rules, design doc section 10.3).

Quantities
  realized balance   account_info().balance (read-only; authorised) or the configured reference balance
  floating equity    account_info().equity
  NCF                net external cash flow = deposits - withdrawals since the ledger start, entered manually in
                     state/cashflows.yaml (MT5 deal history stays blocked by the read-only adapter)
  PB                 performance balance = realized balance - NCF (deposits are never profit, withdrawals
                     never losses)
Rules
  HWM is tracked on PB and persisted (state/account.json). Once HWM >= hwm_threshold (300) the flag
  ``threshold_reached`` is permanent.
  before threshold: halt if PB <= hard_stop_balance (50)
  after threshold : halt if PB <= HWM * (1 - trailing_drawdown_pct/100)   (even if PB < 300 later)
  floating equity never triggers the halt; equity - NCF at or below the active floor -> EQUITY_NEAR_FLOOR
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import yaml


def load_cashflows(path: Path | None) -> tuple[float, list]:
    if path is None or not Path(path).exists():
        return 0.0, []
    rows = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or []
    total = 0.0
    for r in rows:
        total += float(r.get("amount", 0))
    return total, rows


def evaluate(balance: float | None, equity: float | None, risk_cfg: dict, state_path: Path | None = None,
             cashflow_path: Path | None = None, persist: bool = False, now: dt.datetime | None = None) -> dict:
    ks = risk_cfg["kill_switch"]
    source = "ACCOUNT" if balance is not None else "CONFIG"
    bal = float(balance) if balance is not None else float(risk_cfg["start_balance"])
    eq = float(equity) if equity is not None else bal
    ncf, flows = load_cashflows(cashflow_path)
    pb = bal - ncf
    state = {}
    if state_path is not None and Path(state_path).exists():
        state = json.loads(Path(state_path).read_text(encoding="utf-8"))
    hwm_prev = float(state.get("hwm_performance_balance", float(risk_cfg["start_balance"])))
    hwm = max(hwm_prev, pb)
    reached = bool(state.get("threshold_reached", False)) or hwm >= float(ks["hwm_threshold"])
    if reached:
        floor = hwm * (1 - float(ks["trailing_drawdown_pct"]) / 100)
        rule = f"trailing {ks['trailing_drawdown_pct']}% from persistent HWM {hwm:.2f}"
    else:
        floor = float(ks["hard_stop_balance"])
        rule = f"hard stop {floor:.2f} (HWM below {ks['hwm_threshold']})"
    halted = pb <= floor
    near = (eq - ncf) <= floor and not halted
    if persist and state_path is not None and source == "ACCOUNT":
        hist = state.get("history", [])
        if hwm > hwm_prev or reached != bool(state.get("threshold_reached", False)):
            hist.append({"time_utc": (now or dt.datetime.now(dt.timezone.utc)).isoformat(timespec="seconds"),
                         "hwm_performance_balance": round(hwm, 2), "threshold_reached": reached})
        Path(state_path).parent.mkdir(parents=True, exist_ok=True)
        Path(state_path).write_text(json.dumps({"hwm_performance_balance": round(hwm, 2), "threshold_reached": reached,
                                                "history": hist[-200:]}, indent=2), encoding="utf-8")
    return {
        "balance_source": source, "realized_balance": round(bal, 2), "floating_equity": round(eq, 2),
        "net_cash_flow": round(ncf, 2), "cashflow_entries": len(flows), "performance_balance": round(pb, 2),
        "hwm_performance_balance": round(hwm, 2), "threshold_reached": reached, "active_floor": round(floor, 2),
        "floor_rule": rule, "halted": halted, "equity_near_floor": near,
        "note": "kill switches use realized balance net of deposits/withdrawals; equity only raises an advisory",
    }
