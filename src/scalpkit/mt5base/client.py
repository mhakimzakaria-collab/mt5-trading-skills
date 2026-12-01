# Derived from mt5-gdrive (same maintainer; MIT), commit b77e6f9, file src/mt5_gdrive/mt5_client.py.
# Modifications for MASI: removed the login/password branch (MASI never authenticates); import paths; message wording.
# See THIRD_PARTY_NOTICES.md.
"""Read-only wrapper around the official MetaTrader5 Python package.

SAFETY: this module only exposes data-reading functions.  The underlying
MetaTrader5 module is wrapped in ``ReadOnlyMT5`` which refuses access to any
attribute not on an explicit allow-list, so trading functions such as
``order_send``, ``order_check``, ``positions_*`` or ``orders_*`` cannot be
called through this package even by mistake.

``symbol_select`` is allowed: it only adds a symbol to Market Watch so the
terminal will download its history.  It does not trade.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import time
from typing import Any, Callable

import pandas as pd

from .util import mask_account
from .errors import MT5ConnectionError, MT5Error, ReadOnlyViolation, SymbolNotFoundError
from .frames import rates_to_frame
from .timeframes import Timeframe

log = logging.getLogger(__name__)

ALLOWED_FUNCTIONS = frozenset(
    {
        "initialize",
        "shutdown",
        "last_error",
        "version",
        "terminal_info",
        "account_info",
        "symbols_total",
        "symbols_get",
        "symbol_info",
        "symbol_info_tick",
        "symbol_select",
        "copy_rates_range",
        "copy_rates_from_pos",
        "copy_rates_from",
    }
)
FORBIDDEN_HINT = ("order_send", "order_check", "positions_get", "orders_get", "order_calc")

# MT5 error codes treated as transient (IPC / terminal busy).
TRANSIENT_ERRORS = {-10001, -10002, -10003, -10004, -10005, -10006}


class ReadOnlyMT5:
    """Proxy that only exposes read-only MetaTrader5 functions and constants."""

    def __init__(self, module: Any):
        object.__setattr__(self, "_m", module)

    def __getattr__(self, name: str) -> Any:
        if name.isupper():  # TIMEFRAME_* and other constants
            return getattr(self._m, name)
        if name in ALLOWED_FUNCTIONS:
            return getattr(self._m, name)
        raise ReadOnlyViolation(
            f"MetaTrader5.{name} is blocked: access is strictly read-only and never trades."
        )

    def __setattr__(self, name, value):  # pragma: no cover - defensive
        raise ReadOnlyViolation("ReadOnlyMT5 is immutable")


def import_mt5():
    try:
        import MetaTrader5 as mt5  # type: ignore
    except ImportError as e:
        raise MT5ConnectionError(
            "The MetaTrader5 Python package is not installed. It is only available on Windows: "
            "run  pip install MetaTrader5  inside the project's virtual environment."
        ) from e
    return mt5


def raw_to_mt5_datetime(raw: int) -> dt.datetime:
    """MT5 compares requested datetimes against its raw (server wall clock) axis.

    Passing a UTC-aware datetime whose epoch equals the raw value keeps the
    request on that axis exactly.
    """
    return dt.datetime.fromtimestamp(int(raw), tz=dt.timezone.utc)


class MT5Client:
    def __init__(
        self,
        mt5cfg: dict,
        module: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.cfg = mt5cfg
        self._module = module
        self.mt5: ReadOnlyMT5 | None = None
        self.sleep = sleep
        self.connected = False
        self.terminal: dict = {}
        self.account: dict = {}

    # ------------------------------------------------------------------ connection
    def connect(self) -> None:
        module = self._module if self._module is not None else import_mt5()
        self.mt5 = ReadOnlyMT5(module)
        kwargs: dict[str, Any] = {"timeout": int(self.cfg.get("connect_timeout_ms", 60000))}
        path = self.cfg.get("terminal_path")
        if path and str(path).lower() != "auto":
            from .util import expand_path

            kwargs["path"] = str(expand_path(path))
        # MASI never authenticates: no login, password or server is ever passed (removed from the original).
        if self.cfg.get("login") or self.cfg.get("password_env") or self.cfg.get("server"):
            raise MT5ConnectionError("MASI attaches to an already logged-in terminal; login settings are not supported.")
        retries = int(self.cfg.get("connect_retries", 3))
        last = None
        for attempt in range(1, retries + 1):
            ok = self.mt5.initialize(**kwargs)
            if ok:
                break
            last = self.mt5.last_error()
            log.warning("MT5 initialize failed (attempt %d/%d): %s", attempt, retries, last)
            if attempt < retries:
                self.sleep(min(2**attempt, 30))
        else:
            raise MT5ConnectionError(
                f"Could not connect to the MetaTrader 5 terminal: {last}. Make sure MT5 is installed, "
                "running, logged in to your broker account, and that 'Algo Trading' / Python API "
                "access is not blocked."
            )
        ti = self.mt5.terminal_info()
        if ti is None:
            raise MT5ConnectionError(f"terminal_info() failed: {self.mt5.last_error()}")
        self.terminal = _asdict(ti)
        if not self.terminal.get("connected", False):
            raise MT5ConnectionError(
                "MT5 terminal is running but NOT connected to the broker server (check internet / login)."
            )
        ai = self.mt5.account_info()
        if ai is None:
            raise MT5ConnectionError(f"No trading account is logged in: {self.mt5.last_error()}")
        self.account = _asdict(ai)
        self.connected = True
        log.info(
            "Connected to MT5 '%s' build %s, broker '%s', server '%s', account %s",
            self.terminal.get("name"),
            self.terminal.get("build"),
            self.account.get("company"),
            self.account.get("server"),
            mask_account(self.account.get("login")),
        )

    def shutdown(self) -> None:
        if self.mt5 is not None:
            try:
                self.mt5.shutdown()
            except Exception:  # pragma: no cover
                pass
        self.connected = False

    def __enter__(self) -> "MT5Client":
        self.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.shutdown()

    def _require(self) -> ReadOnlyMT5:
        if not self.connected or self.mt5 is None:
            raise MT5ConnectionError("Not connected to MT5")
        return self.mt5

    def check_connected(self) -> None:
        """Re-check that the terminal is still connected (it can drop mid-run)."""
        mt5 = self._require()
        ti = mt5.terminal_info()
        if ti is None or not _asdict(ti).get("connected", False):
            self.connected = False
            raise MT5ConnectionError("Lost connection to the MT5 terminal / broker server")

    # ------------------------------------------------------------------ info
    def broker_info(self) -> dict:
        """Non-sensitive broker/terminal metadata (account number masked)."""
        return {
            "broker": self.account.get("company"),
            "server": self.account.get("server"),
            "account": mask_account(self.account.get("login")) if self.account.get("login") else None,
            "account_currency": self.account.get("currency"),
            "terminal_name": self.terminal.get("name"),
            "terminal_build": self.terminal.get("build"),
            "terminal_max_bars": self.terminal.get("maxbars"),
            "terminal_path": self.terminal.get("path"),
        }

    @property
    def server(self) -> str | None:
        return self.account.get("server")

    def list_symbols(self, pattern: str | None = None) -> list[dict]:
        mt5 = self._require()
        syms = mt5.symbols_get(f"*{pattern}*") if pattern else mt5.symbols_get()
        out = []
        for s in syms or ():
            d = _asdict(s)
            out.append(
                {
                    "name": d.get("name"),
                    "description": d.get("description", ""),
                    "path": d.get("path", ""),
                    "visible": d.get("visible", False),
                    "digits": d.get("digits"),
                    "point": d.get("point"),
                }
            )
        return out

    def resolve_symbol(self, requested: str) -> str:
        """Discover the broker's actual symbol name (e.g. XAUUSD -> XAUUSD.m / GOLD)."""
        mt5 = self._require()
        aliases = self.cfg.get("symbol_aliases") or {}
        candidates = [aliases[requested]] if requested in aliases else []
        candidates.append(requested)
        for name in candidates:
            if mt5.symbol_info(name) is not None:
                return name
        all_syms = [s["name"] for s in self.list_symbols()]
        req = requested.upper()
        fuzzy = [n for n in all_syms if n.upper().startswith(req) or req in n.upper()]
        if not fuzzy and req in ("XAUUSD", "GOLD"):
            fuzzy = [n for n in all_syms if n.upper().startswith("GOLD") or n.upper().startswith("XAUUSD")]
        if len(fuzzy) == 1:
            log.info("Symbol '%s' resolved to broker symbol '%s'", requested, fuzzy[0])
            return fuzzy[0]
        if fuzzy:
            fuzzy.sort(key=len)
            raise SymbolNotFoundError(
                f"Symbol '{requested}' is ambiguous on this broker; candidates: {fuzzy[:15]}. "
                f"Set mt5.symbol_aliases: {{{requested}: <exact name>}} in config.yaml."
            )
        raise SymbolNotFoundError(f"Symbol '{requested}' not found on this broker. Run 'symbols' to list them.")

    def ensure_selected(self, symbol: str) -> dict:
        mt5 = self._require()
        if not mt5.symbol_select(symbol, True):
            raise SymbolNotFoundError(f"symbol_select({symbol}) failed: {mt5.last_error()}")
        info = mt5.symbol_info(symbol)
        return _asdict(info) if info is not None else {}

    def tick_time_raw(self, symbol: str) -> int | None:
        mt5 = self._require()
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            return None
        t = _asdict(tick).get("time")
        return int(t) if t else None

    # ------------------------------------------------------------------ data
    def _call_with_retry(self, fn_name: str, *args, attempts: int = 3):
        mt5 = self._require()
        fn = getattr(mt5, fn_name)
        for attempt in range(1, attempts + 1):
            res = fn(*args)
            if res is not None:
                return res
            err = mt5.last_error()
            code = err[0] if isinstance(err, (tuple, list)) and err else None
            if code in TRANSIENT_ERRORS and attempt < attempts:
                log.warning("%s transient error %s; retry %d", fn_name, err, attempt)
                self.sleep(2 * attempt)
                continue
            if code in TRANSIENT_ERRORS:
                self.check_connected()
            raise MT5Error(f"{fn_name}{args[:2]} failed: {err}")
        return None  # pragma: no cover

    def copy_rates_range(self, symbol: str, tf: Timeframe, from_raw: int, to_raw: int) -> pd.DataFrame:
        mt5 = self._require()
        const = getattr(mt5, tf.mt5_constant)
        rates = self._call_with_retry(
            "copy_rates_range", symbol, const, raw_to_mt5_datetime(from_raw), raw_to_mt5_datetime(to_raw)
        )
        return rates_to_frame(rates)

    def latest_bar_time(self, symbol: str, tf: Timeframe) -> int | None:
        """Open time of the newest bar the terminal has (the forming bar if market is open)."""
        mt5 = self._require()
        const = getattr(mt5, tf.mt5_constant)
        rates = mt5.copy_rates_from_pos(symbol, const, 0, 1)
        if rates is None or len(rates) == 0:
            return None
        return int(rates[0]["time"])


def _asdict(obj) -> dict:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "_asdict"):
        return dict(obj._asdict())
    return {k: getattr(obj, k) for k in dir(obj) if not k.startswith("_")}
