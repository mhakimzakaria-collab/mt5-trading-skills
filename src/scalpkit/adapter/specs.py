"""Contract specifications, live quotes, and calculator-based margin/profit figures."""

from __future__ import annotations

from decimal import ROUND_FLOOR, Decimal

TRADE_MODE = {0: "DISABLED", 1: "LONG_ONLY", 2: "SHORT_ONLY", 3: "CLOSE_ONLY", 4: "FULL"}
CALC_MODE = {0: "FOREX", 1: "FUTURES", 2: "CFD", 3: "CFD_INDEX", 4: "CFD_LEVERAGE", 5: "FOREX_NO_LEVERAGE",
             32: "EXCH_STOCKS", 33: "EXCH_FUTURES", 34: "EXCH_FUTURES_FORTS", 35: "EXCH_BONDS",
             36: "EXCH_STOCKS_MOEX", 37: "EXCH_BONDS_MOEX", 38: "SERV_COLLATERAL"}


def asdict(obj) -> dict:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return dict(obj)
    if hasattr(obj, "_asdict"):
        return dict(obj._asdict())
    return {k: getattr(obj, k) for k in dir(obj) if not k.startswith("_") and not callable(getattr(obj, k))}


def symbol_spec(info: dict) -> dict:
    g = info.get
    return {
        "broker_symbol": g("name"),
        "description": g("description", ""),
        "path": g("path", ""),
        "digits": g("digits"),
        "point": g("point"),
        "contract_size": g("trade_contract_size"),
        "tick_size": g("trade_tick_size"),
        "tick_value": g("trade_tick_value"),
        "tick_value_profit": g("trade_tick_value_profit"),
        "tick_value_loss": g("trade_tick_value_loss"),
        "volume_min": g("volume_min"),
        "volume_step": g("volume_step"),
        "volume_max": g("volume_max"),
        "trade_mode": TRADE_MODE.get(g("trade_mode"), f"UNKNOWN({g('trade_mode')})"),
        "calc_mode": CALC_MODE.get(g("trade_calc_mode"), f"UNKNOWN({g('trade_calc_mode')})"),
        "currency_base": g("currency_base"),
        "currency_profit": g("currency_profit"),
        "currency_margin": g("currency_margin"),
        "margin_initial": g("margin_initial"),
        "margin_maintenance": g("margin_maintenance"),
        "spread_float": g("spread_float"),
        "spread_points_info": g("spread"),
        "stops_level_points": g("trade_stops_level"),
        "freeze_level_points": g("trade_freeze_level"),
        "swap_long": g("swap_long"),
        "swap_short": g("swap_short"),
        "visible": g("visible"),
        "last_quote_time_raw": g("time"),
    }


def quote(tick: dict, point: float | None) -> dict:
    bid, ask = tick.get("bid") or None, tick.get("ask") or None  # 0.0 = no quote synced yet
    spread_price = (ask - bid) if (bid is not None and ask is not None) else None
    spread_points = round(spread_price / point) if (spread_price is not None and point) else None
    return {
        "bid": bid,
        "ask": ask,
        "spread_price": spread_price,
        "spread_points": spread_points,
        "tick_time_raw": tick.get("time"),
        "tick_time_msc_raw": tick.get("time_msc"),
    }


def normalise_lots(requested: float, vmin: float, step: float, vmax: float | None = None) -> dict:
    """Round DOWN to the volume step. Never rounds up to make a trade possible."""
    req, mn, st = Decimal(str(requested)), Decimal(str(vmin)), Decimal(str(step or vmin))
    if req < mn:
        return {"lots": float(mn), "status": "MIN_LOT_ABOVE_CONFIG", "requested": requested}
    n = ((req - mn) / st).to_integral_value(rounding=ROUND_FLOOR)
    lots = mn + n * st
    if vmax and lots > Decimal(str(vmax)):
        lots = Decimal(str(vmax))
    return {"lots": float(lots), "status": "OK" if lots == req else "ROUNDED_DOWN", "requested": requested}


def money_per_price_unit(spec: dict, lots: float, side: str = "loss") -> float | None:
    tv = spec.get("tick_value_loss" if side == "loss" else "tick_value_profit") or spec.get("tick_value")
    ts = spec.get("tick_size")
    if not tv or not ts:
        return None
    return tv / ts * lots


def formula_margin(spec: dict, lots: float, price: float, leverage: float, account_ccy: str) -> float | None:
    """Fallback margin (rate 1.0 assumed; brokers may apply per-symbol rates). None if not convertible."""
    cs, mode = spec.get("contract_size"), spec.get("calc_mode")
    if not cs or not price or not leverage:
        return None
    mccy, pccy = spec.get("currency_margin"), spec.get("currency_profit")
    if mode == "FOREX":
        amt = lots * cs / leverage  # in margin currency
        if mccy == account_ccy:
            return amt
        if pccy == account_ccy and mccy == spec.get("currency_base"):
            return amt * price
        return None
    if mode == "CFD_LEVERAGE":
        amt = lots * cs * price / leverage
        return amt if mccy == account_ccy or (mccy is None and pccy == account_ccy) else None
    # CFD / CFD_INDEX use a per-symbol margin rate that the Python API does not expose
    # (live broker check 2026-12-01: silver ~1:100, indices ~1:200). No guess is made.
    return None


def calc_figures(mt5, spec: dict, q: dict, lots: float, leverage: float | None, account_ccy: str) -> dict:
    """Margin (BUY at ask / SELL at bid) via order_calc_margin, profit cross-check via order_calc_profit."""
    sym = spec["broker_symbol"]
    out = {"lots": lots, "margin_buy": None, "margin_sell": None, "margin_source": None,
           "margin_formula": None, "tick_value_check": None, "money_per_price_unit_loss": None}
    ask, bid = q.get("ask"), q.get("bid")
    if ask and bid:
        try:
            out["margin_buy"] = mt5.order_calc_margin(mt5.ORDER_TYPE_BUY, sym, lots, ask)
            out["margin_sell"] = mt5.order_calc_margin(mt5.ORDER_TYPE_SELL, sym, lots, bid)
            if out["margin_buy"] is not None:
                out["margin_source"] = "order_calc_margin"
        except Exception as e:  # calculator unavailable -> formula only
            out["margin_error"] = str(e)
        if leverage:
            out["margin_formula"] = formula_margin(spec, lots, ask, leverage, account_ccy)
        if out["margin_source"] is None and out["margin_formula"] is not None:
            out["margin_buy"] = out["margin_formula"]
            out["margin_source"] = "formula"
        ts, tvp = spec.get("tick_size"), spec.get("tick_value_profit") or spec.get("tick_value")
        if ts and tvp:
            try:
                calc = mt5.order_calc_profit(mt5.ORDER_TYPE_BUY, sym, lots, ask, ask + 100 * ts)
            except Exception:
                calc = None
            expected = 100 * tvp * lots
            if calc is not None and expected:
                out["tick_value_check"] = {
                    "order_calc_profit_100_ticks": calc, "tick_value_x_100": expected,
                    "deviation_pct": round(abs(calc - expected) / abs(expected) * 100, 3),
                }
    out["money_per_price_unit_loss"] = money_per_price_unit(spec, lots, "loss")
    # Effective leverage the broker applies = notional (in profit ccy) / calculator margin.
    cs = spec.get("contract_size")
    if out.get("margin_source") == "order_calc_margin" and out.get("margin_buy") and cs and ask and \
            spec.get("currency_profit") == account_ccy and spec.get("currency_margin") in (account_ccy, spec.get("currency_base")):
        out["effective_leverage"] = round(lots * cs * ask / out["margin_buy"], 1)
    else:
        out["effective_leverage"] = None
    return out
