"""Live, read-only MetaTrader 5 provider (Windows, optional extra ``live``).

MetaTrader5 is imported lazily inside ``snapshot()`` (via the read-only adapter), so importing this module
never requires the MT5 package. The broker calculators (order_calc_profit / order_calc_margin) are exposed
through ``calculator()`` for authoritative money and margin; trading functions stay blocked.
"""

from __future__ import annotations


class LiveMT5Provider:
    name = "mt5"
    live = True

    def __init__(self, cfg: dict, module=None):
        self.cfg = cfg
        self._module = module
        self._client = None
        self._proxy = None

    def snapshot(self, only: list[str] | None = None) -> dict:
        from ..adapter.market import build_snapshot
        from ..adapter.mt5_readonly import connect

        if self._client is None:
            self._client, self._proxy = connect(self.cfg["engine"], module=self._module)
        snap = build_snapshot(self.cfg, self._client, self._proxy, only=only)
        snap["provider"] = "mt5"
        return snap

    def calculator(self):
        if self._proxy is None:
            return None
        proxy = self._proxy

        def calc(d, symbol, lots, entry, sl, tp1):
            t = proxy.ORDER_TYPE_BUY if d == 1 else proxy.ORDER_TYPE_SELL
            out = {"loss_at_sl": proxy.order_calc_profit(t, symbol, lots, entry, sl),
                   "margin": proxy.order_calc_margin(t, symbol, lots, entry)}
            if tp1 is not None:
                out["profit_at_tp1"] = proxy.order_calc_profit(t, symbol, lots, entry, tp1)
            out["source"] = "order_calc_profit / order_calc_margin (verified, calculation only)"
            return out

        return calc

    def close(self) -> None:
        if self._client is not None:
            self._client.shutdown()
            self._client = self._proxy = None
