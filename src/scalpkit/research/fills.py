"""Simulated fills on BID candles (research only; nothing is ever sent to a broker).

Convention (same as decision/plan.py): candles are BID prices; ask = bid + spread.
  BUY : enters at ask; its stop and target are triggered by the bid.
  SELL: enters at bid; its stop and target are triggered by the ask (bid + spread).
  MARKET : fills at the open of the first candle after the signal (+ adverse slippage).
  LIMIT  : BUY fills when ask low (bid low + spread) <= order; SELL when bid high >= order. A gap through the
           order fills at the better open; adverse limit slippage is applied as configured.
  STOP LOSS : stop order; a gap fills at the worse open; adverse slippage.
  TAKE PROFIT: limit order at the target; adverse slippage as configured (conservative), never positive.
Intrabar ambiguity (stop and target both inside one candle; the order inside a candle is unknown):
  CONSERVATIVE  stop first (default)          OPTIMISTIC     target first (sensitivity only)
  OPEN_DISTANCE the level nearer the open     M1             resolve on M1 candles when present, else CONSERVATIVE
On the candle that fills a LIMIT, a target hit is not counted under CONSERVATIVE / OPEN_DISTANCE (the target may
have traded before the fill); a stop hit on that candle is counted.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass

AMBIGUITY = ("CONSERVATIVE", "OPTIMISTIC", "OPEN_DISTANCE", "M1")


@dataclass
class Bars:
    t: list
    o: list
    h: list
    l: list
    c: list
    sp: list          # spread in price units per candle (reference spread when the candle has none)
    sec: int = 300

    def index_after(self, T: int) -> int:
        """First candle opening at or after T."""
        return bisect.bisect_left(self.t, T)


def _ambiguous(policy, d, o, sl, tp, m1: Bars | None, t_open, sec, spread):
    """Both levels inside one candle: return 'SL' or 'TP'."""
    if policy == "OPTIMISTIC":
        return "TP"
    if policy == "OPEN_DISTANCE":
        return "SL" if abs(o - sl) <= abs(o - tp) else "TP"
    if policy == "M1" and m1 is not None:
        i = m1.index_after(t_open)
        while i < len(m1.t) and m1.t[i] < t_open + sec:
            hit_sl = (m1.l[i] <= sl) if d == 1 else (m1.h[i] + spread >= sl)
            hit_tp = (m1.h[i] >= tp) if d == 1 else (m1.l[i] + spread <= tp)
            if hit_sl and hit_tp:
                return "SL"                       # still ambiguous at M1: conservative
            if hit_sl:
                return "SL"
            if hit_tp:
                return "TP"
            i += 1
    return "SL"


def simulate(sig: dict, bars: Bars, cost: dict, fill: dict, slip_frac: float, m1: Bars | None = None,
             contract_value_per_price: float | None = None) -> dict:
    """Simulate one signal. sig: side (1/-1), order (MARKET/LIMIT), entry (executable order price), sl / tp
    (executable trigger levels: BUY bid levels, SELL ask levels), T (signal time = close of the last candle),
    expiry_time_raw, lots. Returns a trade record (status FILLED / CANCELLED / NO_DATA)."""
    d, order = sig["side"], sig["order"]
    smult, slmult = float(cost.get("spread_mult", 1.0)), float(cost.get("slippage_mult", 1.0))
    policy = fill.get("ambiguity", "CONSERVATIVE")
    i0 = bars.index_after(sig["T"])
    if i0 >= len(bars.t):
        return {"status": "NO_DATA"}
    pend_end = min(x for x in (sig.get("expiry_time_raw"), sig["T"] + 60 * int(fill.get("max_pending_minutes", 120)))
                   if x is not None)
    sl, tp = sig["sl"], sig["tp"]
    # ---- entry
    i, entry_px, filled_limit = i0, None, False
    while i < len(bars.t):
        sp = bars.sp[i] * smult
        slip = slip_frac * sp * slmult
        if order == "MARKET":
            entry_px = (bars.o[i] + sp + slip) if d == 1 else (bars.o[i] - slip)
            break
        if bars.t[i] >= pend_end:
            return {"status": "CANCELLED", "reason": "pending limit not filled before expiry", "cancel_time_raw": bars.t[i]}
        L = sig["entry"]
        if d == 1 and bars.l[i] + sp <= L:
            entry_px, filled_limit = min(L, bars.o[i] + sp) + slip, True
            break
        if d == -1 and bars.h[i] >= L:
            entry_px, filled_limit = max(L, bars.o[i]) - slip, True
            break
        i += 1
    if entry_px is None:
        return {"status": "NO_DATA"}
    fill_i = i
    # ---- exit
    max_end = bars.t[fill_i] + 60 * int(fill.get("max_hold_minutes", 240))
    exit_px, why, j = None, None, fill_i
    while j < len(bars.t):
        sp = bars.sp[j] * smult
        slip = slip_frac * sp * slmult
        o, h, l, c = bars.o[j], bars.h[j], bars.l[j], bars.c[j]
        hit_sl = (l <= sl) if d == 1 else (h + sp >= sl)
        hit_tp = (h >= tp) if d == 1 else (l + sp <= tp)
        if j == fill_i and filled_limit and policy in ("CONSERVATIVE", "OPEN_DISTANCE"):
            hit_tp = False
        if hit_sl and hit_tp:
            why = _ambiguous(policy, d, o if d == 1 else o + sp, sl, tp, m1, bars.t[j], bars.sec, sp)
            ambiguous = True
        else:
            why = "SL" if hit_sl else ("TP" if hit_tp else None)
            ambiguous = False
        if why == "SL":
            gap = (o < sl) if d == 1 else (o + sp > sl)
            base = (o if gap else sl) if d == 1 else ((o + sp) if gap else sl)
            exit_px = base - slip if d == 1 else base + slip
            break
        if why == "TP":
            exit_px = tp - slip if d == 1 else tp + slip
            break
        if bars.t[j] + bars.sec >= max_end:
            why, ambiguous = "TIME", False
            exit_px = c if d == 1 else c + sp
            break
        j += 1
    if exit_px is None:
        return {"status": "OPEN_AT_END", "entry_time_raw": bars.t[fill_i], "entry_price": round(entry_px, 6),
                "fill_type": order}
    lots = float(sig.get("lots") or 0.01)
    cpp = contract_value_per_price if contract_value_per_price is not None else 100.0 * lots / 0.01
    comm = cost.get("commission_per_lot")
    comm_money = float(comm) * lots if comm is not None else 0.0
    pnl_price = d * (exit_px - entry_px)
    risk_price = abs(entry_px - sl) if d == 1 else abs(sl - entry_px)
    pnl_money = pnl_price * cpp - comm_money
    risk_money = risk_price * cpp + comm_money
    return {"status": "FILLED", "entry_time_raw": bars.t[fill_i], "entry_price": round(entry_px, 6),
            "exit_time_raw": bars.t[j] + (bars.sec if why == "TIME" else 0), "exit_price": round(exit_px, 6),
            "exit_reason": why, "ambiguous_bar": ambiguous, "fill_type": order,
            "pnl_price": round(pnl_price, 6), "pnl_money": round(pnl_money, 4),
            "risk_money": round(risk_money, 4), "r": round(pnl_money / risk_money, 4) if risk_money > 0 else None,
            "commission_status": "CONFIGURED" if comm is not None else "UNKNOWN_EXCLUDED",
            "hold_minutes": (bars.t[j] - bars.t[fill_i]) // 60}
