"""Phase 1 market snapshot: symbols, specs, quotes, account, clock, candles, availability.

Two analysis modes are kept apart:
* Market Intelligence: ``availability`` / ``unavailable_reasons`` cover only whether the
  data allow technical analysis (symbol resolved, live quote, history, integrity).
* Account-Aware (final in Phase 4): ``prelim_eligibility_flags`` are single-snapshot,
  preliminary flags (spread vs ATR, trade mode, minimum lot). They NEVER remove a symbol
  from technical analysis and never permanently exclude an asset.
"""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from typing import Callable

from scalpkit.mt5base.util import mask_account

from .. import ENGINE_PHASE, MT5BASE_SOURCE_COMMIT, __version__
from ..core.atr import atr_last_closed
from ..core.config import resolve_path
from ..core.hashing import canonical_hash, canonical_json
from .candles import basic_checks, fetch_recent, mark_closed
from .clock import verify_clock
from .specs import asdict, calc_figures, normalise_lots, quote, symbol_spec
from .symbols import RESOLVED, resolve_universe

SCHEMA = "scalpkit.market_snapshot/1"
CANDLE_COLUMNS = ["time_raw", "time_utc", "tz_flag", "open", "high", "low", "close", "tick_volume", "spread",
                  "is_closed"]


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _account_block(client, read_balance: bool) -> dict:
    a = client.account or {}
    out = {
        "login_masked": mask_account(a.get("login")) if a.get("login") else None,
        "server": a.get("server"),
        "company": a.get("company"),
        "currency": a.get("currency"),
        "leverage": a.get("leverage"),
        "trade_allowed": a.get("trade_allowed"),
        "trade_expert": a.get("trade_expert"),
        "margin_mode": a.get("margin_mode"),
        "balance_read": bool(read_balance),
    }
    if read_balance:
        out.update(balance=a.get("balance"), equity=a.get("equity"), margin_free=a.get("margin_free"))
    return out


def _candle_records(df, clock) -> list[list]:
    utc, flags = clock.to_utc(df["time_raw"].to_numpy())
    utc_s = [None if (u is None or str(u) == "NaT") else u.strftime("%Y-%m-%dT%H:%M:%SZ") for u in utc]
    rows = []
    for i, r in enumerate(df.itertuples(index=False)):
        rows.append([int(r.time_raw), utc_s[i], flags[i] or None, float(r.open), float(r.high), float(r.low),
                     float(r.close), int(r.tick_volume), int(r.spread), bool(r.is_closed)])
    return rows


def build_snapshot(cfg: dict, client, proxy, only: list[str] | None = None,
                   utc_now: Callable[[], dt.datetime] = _utc_now,
                   sleep: Callable[[float], None] = time.sleep) -> dict:
    eng, uni, risk = cfg["engine"], cfg["universe"], cfg["risk"]
    broker_names = [s["name"] for s in client.list_symbols()]
    resolutions = resolve_universe(uni, broker_names)
    if only:
        want = {o.upper() for o in only}
        resolutions = [r for r in resolutions if r["canonical"].upper() in want]
    by_canon = {r["canonical"].upper(): r for r in resolve_universe(uni, broker_names)}

    select = bool(eng["mt5"].get("select_symbols", True))
    selected: dict[str, dict] = {}

    newly_selected: set[str] = set()

    def info_for(sym):
        if sym not in selected:
            before = asdict(client.mt5.symbol_info(sym))
            if select and not before.get("visible", True):
                newly_selected.add(sym)
            selected[sym] = client.ensure_selected(sym) if select else before
        return selected[sym]

    def fetch_stable(sym, tf, n):
        """For a symbol just added to Market Watch the terminal may still be downloading history
        (live finding 2026-12-01: WTI D1 returned bars to 13 Nov, then the 1 Dec bar). Re-fetch until
        two consecutive reads agree, up to history_sync_wait_seconds."""
        df = fetch_recent(client, sym, tf, n)
        if sym not in newly_selected:
            return df, 0.0
        waited, limit = 0.0, float(mk.get("history_sync_wait_seconds", 10))
        while waited < limit:
            sleep(1.0)
            waited += 1.0
            df2 = fetch_recent(client, sym, tf, n)
            if len(df2) == len(df) and (df2["time_raw"].to_numpy() == df["time_raw"].to_numpy()).all()                     and waited >= 2.0:
                return df2, waited
            df = df2
        return df, waited

    probes = []
    for p in eng["clock"].get("probe_symbols", []):
        r = by_canon.get(str(p).upper())
        if r and r["status"] == RESOLVED:
            info_for(r["broker_symbol"])
            probes.append(r["broker_symbol"])
    clock = verify_clock(client, probes, eng["clock"], resolve_path(eng["clock"]["state_file"]),
                         utc_now=utc_now, sleep=sleep)
    now = utc_now()
    server_now = clock.server_now_raw(now)

    acct = _account_block(client, bool(cfg["engine"]["account"].get("read_balance", False)))
    acct_ccy = acct.get("currency") or risk.get("account_currency", "USD")
    leverage = acct.get("leverage") or risk.get("leverage")
    balance_basis = acct.get("balance") if acct.get("balance_read") and acct.get("balance") else risk["start_balance"]
    risk_cap_money = float(balance_basis) * float(risk["risk_cap_pct"]) / 100.0

    tfs = eng["candles"]["timeframes"]
    bars_cfg, min_cfg = eng["candles"]["bars"], eng["candles"]["min_closed_bars"]
    mk = eng["market"]
    symbols_out, candles_out = [], {}
    ticks_raw = []

    for r in resolutions:
        entry = {"canonical": r["canonical"], "asset_class": r["asset_class"], "resolution": r,
                 "broker_symbol": r["broker_symbol"], "availability": "UNAVAILABLE", "unavailable_reasons": [],
                 "prelim_eligibility_flags": [],
                 "warnings": []}
        symbols_out.append(entry)
        if r["status"] != RESOLVED:
            entry["unavailable_reasons"].append(r["status"] if r["method"] != "override_not_found" else "OVERRIDE_NOT_FOUND")
            continue
        sym = r["broker_symbol"]
        try:
            info = info_for(sym)
        except Exception as e:
            entry["unavailable_reasons"].append("SELECT_FAILED")
            entry["warnings"].append(str(e))
            continue
        spec = symbol_spec(info)
        # A symbol just added to Market Watch may return an all-zero tick until the terminal syncs it.
        q = quote(asdict(client.mt5.symbol_info_tick(sym)), spec.get("point"))
        waited = 0.0
        while (not q["bid"] or not q["ask"]) and waited < float(mk.get("quote_wait_seconds", 5)):
            sleep(0.5)
            waited += 0.5
            q = quote(asdict(client.mt5.symbol_info_tick(sym)), spec.get("point"))
        read_at = utc_now()
        q["read_server_now_raw"] = clock.server_now_raw(read_at)
        q["quote_wait_seconds"] = waited
        entry["spec"], entry["quote"] = spec, q
        if q["tick_time_raw"]:
            ticks_raw.append(q["tick_time_raw"])

        tf_block, closed_frames = {}, {}
        for tf in tfs:
            # closed/forming judged at the moment of each fetch, not at the start of the run
            raw_df, sync_wait = fetch_stable(sym, tf, bars_cfg[tf])
            df = mark_closed(raw_df, tf, clock.server_now_raw(utc_now()))
            chk = basic_checks(df, tf, eng.get("gaps"))
            chk["history_sync_wait_seconds"] = sync_wait
            chk["closed_basis"] = df.attrs.get("closed_basis")
            chk.update(atr_last_closed(df, eng["indicators"]) if not df.empty else {})
            tf_block[tf] = chk
            closed_frames[tf] = df
            candles_out.setdefault(sym, {})[tf] = _candle_records(df, clock)
        entry["timeframes"] = tf_block
        entry["newly_added_to_market_watch"] = sym in newly_selected

        atr_m5 = tf_block.get("M5", {}).get("atr")
        atr_m1 = tf_block.get("M1", {}).get("atr")
        sp = q["spread_price"]
        entry["spread_suitability"] = {
            "spread_to_atr_m5": (sp / atr_m5) if (sp is not None and atr_m5) else None,
            "spread_to_atr_m1": (sp / atr_m1) if (sp is not None and atr_m1) else None,
            "m1_timing_allowed": bool(sp is not None and atr_m1 and sp / atr_m1 <= mk["m1_max_spread_to_atr"]),
            "basis": "live spread vs ATR14 of closed bars (preliminary; time-of-day medians in Phase 3)",
        }

        lots = normalise_lots(float(risk["fixed_lot"]), spec["volume_min"] or 0.01, spec["volume_step"] or 0.01,
                              spec["volume_max"])
        fig = calc_figures(proxy, spec, q, lots["lots"], leverage, acct_ccy)
        atr_m15 = tf_block.get("M15", {}).get("atr")
        mppu = fig.get("money_per_price_unit_loss")
        entry["affordability_info"] = {
            "note": "informational only; trade eligibility is evaluated in Phase 4",
            "lot_normalisation": lots,
            **fig,
            "balance_basis": balance_basis,
            "balance_source": "ACCOUNT" if acct.get("balance_read") and acct.get("balance") else "CONFIG",
            "margin_pct_of_balance": (fig["margin_buy"] / balance_basis * 100) if fig.get("margin_buy") else None,
            "risk_cap_money": risk_cap_money,
            "money_per_1_atr_m15": (mppu * atr_m15) if (mppu and atr_m15) else None,
            "atr_m15_risk_vs_cap": ((mppu * atr_m15) / risk_cap_money) if (mppu and atr_m15) else None,
        }

        if spec["trade_mode"] == "DISABLED":
            entry["prelim_eligibility_flags"].append("TRADE_DISABLED")
        elif spec["trade_mode"] == "CLOSE_ONLY":
            entry["prelim_eligibility_flags"].append("CLOSE_ONLY")
        if not q["bid"] or not q["ask"]:
            entry["unavailable_reasons"].append("NO_QUOTE")
        for tf in tfs:
            c = tf_block[tf]
            if c["closed_bars"] < int(min_cfg[tf]):
                entry["unavailable_reasons"].append(f"INSUFFICIENT_HISTORY_{tf}")
            if c["issues"]:
                entry["unavailable_reasons"].append(f"DATA_INTEGRITY_{tf}")
            if c.get("unexplained_gaps"):
                entry["unavailable_reasons"].append(f"DATA_GAP_UNEXPLAINED_{tf}")
        s5 = entry["spread_suitability"]["spread_to_atr_m5"]
        if s5 is not None and s5 > float(mk["max_spread_to_atr_m5"]):
            entry["prelim_eligibility_flags"].append("SPREAD_EXCESSIVE_PRELIM")
        if lots["status"] == "MIN_LOT_ABOVE_CONFIG":
            entry["prelim_eligibility_flags"].append("MIN_LOT_ABOVE_CONFIG")
        if fig.get("tick_value_check") and fig["tick_value_check"]["deviation_pct"] > 5:
            entry["warnings"].append("tick_value differs from order_calc_profit by >5% (cross-currency or stale tick value)")

    # Quote age: verified server time at the moment that quote was read; else relative to the freshest tick.
    freshest = max(ticks_raw) if ticks_raw else None
    for e in symbols_out:
        q = e.get("quote")
        if not q or not q.get("tick_time_raw") or not q.get("bid"):
            continue
        ref, basis = ((q["read_server_now_raw"], "verified_server_time_at_read") if q.get("read_server_now_raw")
                      else (freshest, "relative_to_freshest_tick"))
        if ref is None:
            continue
        age = int(ref) - int(q["tick_time_raw"])
        q["quote_age_seconds"], q["quote_age_basis"] = age, basis
        if age > int(mk["stale_quote_seconds"]):
            e["unavailable_reasons"].append("STALE_QUOTE_OR_MARKET_CLOSED")
    for e in symbols_out:
        if e["resolution"]["status"] == RESOLVED and not e["unavailable_reasons"]:
            e["availability"] = "AVAILABLE"

    snap = {
        "schema": SCHEMA,
        "engine_version": __version__,
        "engine_phase": ENGINE_PHASE,
        "mt5base_derived_from": MT5BASE_SOURCE_COMMIT,
        "config_hash": cfg.get("_hash"),
        "created_at_utc": now.isoformat(timespec="seconds"),
        "broker": client.broker_info(),
        "account": acct,
        "clock": clock.to_dict(),
        "server_now_raw": server_now,
        "news_status": "UNAVAILABLE",
        "symbols": symbols_out,
        "candle_columns": CANDLE_COLUMNS,
        "candles": candles_out,
    }
    snap["snapshot_hash"] = canonical_hash(snap)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    snap["run_id"] = f"{stamp}-{snap['snapshot_hash'][:8]}"
    return snap


def summary_view(snap: dict) -> dict:
    """Snapshot without candle arrays (what skills/Claude read first)."""
    return {k: v for k, v in snap.items() if k != "candles"}


def write_snapshot(snap: dict, runs_dir: str | Path) -> Path:
    d = resolve_path(runs_dir) / snap["run_id"]
    d.mkdir(parents=True, exist_ok=True)
    (d / "snapshot.json").write_text(canonical_json(snap), encoding="utf-8")
    (d / "market.json").write_text(json.dumps(summary_view(snap), indent=2, default=str), encoding="utf-8")
    (resolve_path(runs_dir) / "LATEST").write_text(snap["run_id"], encoding="utf-8")
    return d


def verify_snapshot_file(path: str | Path) -> dict:
    """Recompute the hash of a saved snapshot (reproducibility check)."""
    snap = json.loads(Path(path).read_text(encoding="utf-8"))
    stored = snap.pop("snapshot_hash")
    run_id = snap.pop("run_id")
    return {"run_id": run_id, "stored": stored, "recomputed": canonical_hash(snap),
            "match": stored == canonical_hash(snap)}
