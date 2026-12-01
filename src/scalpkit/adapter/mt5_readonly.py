"""Read-only MetaTrader5 access for scalpkit.

``ReadOnlyMT5Plus`` = the base allow-list of ``scalpkit.mt5base.client`` (data reading only)
+ ``order_calc_margin`` and ``order_calc_profit``, which are pure calculators:
they return a number and send nothing to the broker (approved 2026-12-01).

Everything else is refused, and the execution / position / order-history
functions are additionally named in ``EXPLICITLY_DENIED`` so a future edit of
the allow-list cannot silently re-enable them (``ReadOnlyMT5Plus`` checks the
deny-list first).

Connection never passes a login or password: it attaches to the terminal you
already have running and logged in.
"""

from __future__ import annotations

import subprocess
import sys
from typing import Any

from scalpkit.mt5base.errors import MT5ConnectionError, ReadOnlyViolation
from scalpkit.mt5base.client import ALLOWED_FUNCTIONS as BASE_ALLOWED
from scalpkit.mt5base.client import MT5Client, import_mt5

CALC_ONLY = frozenset({"order_calc_margin", "order_calc_profit"})
ALLOWED = frozenset(BASE_ALLOWED) | CALC_ONLY

EXPLICITLY_DENIED = frozenset(
    {
        "order_send",
        "order_check",
        "orders_total",
        "orders_get",
        "positions_total",
        "positions_get",
        "history_orders_total",
        "history_orders_get",
        "history_deals_total",
        "history_deals_get",
        "market_book_add",
        "market_book_get",
        "market_book_release",
        "login",
    }
)

assert not (ALLOWED & EXPLICITLY_DENIED), "allow-list and deny-list overlap"


class ReadOnlyMT5Plus:
    """Attribute proxy over the MetaTrader5 module: allow-list only, deny-list first."""

    def __init__(self, module: Any):
        object.__setattr__(self, "_m", module)

    def __getattr__(self, name: str) -> Any:
        if name in EXPLICITLY_DENIED:
            raise ReadOnlyViolation(f"MetaTrader5.{name} is permanently blocked in scalpkit (no execution).")
        if name.isupper():  # TIMEFRAME_*, ORDER_TYPE_*, SYMBOL_* constants
            return getattr(self._m, name)
        if name in ALLOWED:
            return getattr(self._m, name)
        raise ReadOnlyViolation(f"MetaTrader5.{name} is not on scalpkit's read-only allow-list.")

    def __setattr__(self, name, value):
        raise ReadOnlyViolation("ReadOnlyMT5Plus is immutable")


def terminal_running() -> bool | None:
    """True/False on Windows (tasklist), None where it cannot be determined."""
    if sys.platform != "win32":
        return None
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq terminal64.exe", "/NH"],
            capture_output=True, text=True, timeout=15,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return "terminal64.exe" in out.lower()


def connect(engine_cfg: dict, module: Any | None = None) -> tuple[MT5Client, ReadOnlyMT5Plus]:
    """Attach to the running terminal. Returns (read-only MT5Client, calc-capable proxy).

    The MT5Client wraps our proxy in the base ReadOnlyMT5, so data calls
    pass through two allow-lists; calculators are reached only via the second
    return value.
    """
    mcfg = engine_cfg.get("mt5", {})
    if module is None:
        if mcfg.get("require_running_terminal", True) and terminal_running() is False:
            raise MT5ConnectionError(
                "MetaTrader 5 (terminal64.exe) is not running. Start it and log in, then retry. "
                "scalpkit does not launch the terminal (mt5.require_running_terminal: true)."
            )
        module = import_mt5()
    proxy = ReadOnlyMT5Plus(module)
    client_cfg = {
        "terminal_path": mcfg.get("terminal_path", "auto"),
        "connect_timeout_ms": mcfg.get("connect_timeout_ms", 60000),
        "connect_retries": mcfg.get("connect_retries", 2),
    }
    client = MT5Client(client_cfg, module=proxy)
    client.connect()
    return client, proxy
