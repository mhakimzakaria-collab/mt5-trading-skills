"""scalpkit command line. Read-only: no command can place, modify or close orders.

  python -m scalpkit market  [--symbols XAUUSD,EURUSD] [--json] [--no-write]
  python -m scalpkit clock   [--json]
  python -m scalpkit symbols [--search XAU]
  python -m scalpkit snd     [--symbols XAUUSD,EURUSD] [--tf H1,M15] [--snapshot latest|<run_id>] [--chart] [--json]
  python -m scalpkit analyze [--symbols ...] [--snapshot latest|<run_id>] [--chart] [--json]
  python -m scalpkit scalp   [--symbols ...] [--mode intelligence|account] [--risk-scenario default|low|moderate|wide] [--chart]
                             [--profile A1|B|C] [--entry-types SND_CONFIRMED_PULLBACK,BREAKOUT_RETEST,...]
  python -m scalpkit demo    [--out DIR]          (offline synthetic demonstration)
  python -m scalpkit init-config [--dir DIR] [--force]
  (snd / analyze / scalp accept --provider mt5|snapshot|csv|synthetic [--source ...] [--asof EPOCH])
  python -m scalpkit verify-snapshot <run_id | path>
  python -m scalpkit safety

Exit codes: 0 ok, 1 unexpected error, 2 config error, 3 MT5 unavailable.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import MT5BASE_SOURCE_COMMIT, __version__


def _connect(cfg):
    from .adapter.mt5_readonly import connect

    return connect(cfg["engine"])


def cmd_market(a, cfg) -> int:
    from .adapter.market import build_snapshot, summary_view, write_snapshot
    from .report.render_text import render_market

    client, proxy = _connect(cfg)
    try:
        only = [s.strip() for s in a.symbols.split(",")] if a.symbols else None
        snap = build_snapshot(cfg, client, proxy, only=only)
    finally:
        client.shutdown()
    if not a.no_write:
        d = write_snapshot(snap, cfg["engine"]["output"]["runs_dir"])
        snap_path = str(d / "snapshot.json")
    else:
        snap_path = None
    if a.json:
        view = summary_view(snap)
        view["snapshot_file"] = snap_path
        print(json.dumps(view, indent=2, default=str))
    else:
        print(render_market(snap))
        if snap_path:
            print(f"\nSnapshot written: {snap_path}")
    return 0


def _open(a, cfg, only):
    """Return (provider, snapshot, run_dir). --snapshot is shorthand for --provider snapshot --source <id>."""
    from .adapter.market import write_snapshot
    from .core.config import resolve_path
    from .providers import make_provider

    kind, source = ("snapshot", a.snapshot) if getattr(a, "snapshot", None) else (a.provider, a.source)
    provider = make_provider(kind, cfg, source, getattr(a, "asof", None))
    snap = provider.snapshot(only)
    if provider.live:
        run_dir = write_snapshot(snap, cfg["engine"]["output"]["runs_dir"])
    elif kind == "snapshot":
        run_dir = provider.run_dir
    else:
        run_dir = resolve_path(cfg["engine"]["output"]["runs_dir"]) / snap["run_id"]
        run_dir.mkdir(parents=True, exist_ok=True)
    return provider, snap, run_dir


def cmd_snd(a, cfg) -> int:
    from .engines import snd_runner
    from .report.render_text import render_snd

    only = [s.strip() for s in a.symbols.split(",")] if a.symbols else None
    provider, snap, run_dir = _open(a, cfg, only)
    try:
        tfs = [t.strip().upper() for t in a.tf.split(",")] if a.tf else None
        res = snd_runner.run(snap, cfg, only=only, tfs=tfs, out_dir=run_dir, charts=a.chart)
    finally:
        provider.close()
    if a.json:
        print(json.dumps(res, indent=1, default=str))
    else:
        print(render_snd(res))
        print()
        print(f"Zone files: {run_dir / 'snd'}")
        if a.chart:
            print(f"Charts:     {run_dir / 'charts'}")
    return 0


def _entry_types(a):
    v = getattr(a, "entry_types", None)
    return [x.strip() for x in v.split(",") if x.strip()] if v else None


def cmd_analyze(a, cfg) -> int:
    from .engines import analysis_runner

    only = [s.strip() for s in a.symbols.split(",")] if a.symbols else None
    provider, snap, run_dir = _open(a, cfg, only)
    try:
        res = analysis_runner.run(snap, cfg, only=only, out_dir=run_dir, charts=a.chart, profile=a.profile,
                                  entry_types=_entry_types(a))
    finally:
        provider.close()
    if a.json:
        print(json.dumps(res, indent=1, default=str))
    else:
        print(analysis_runner.render_text(res))
        print()
        print(f"Analysis files: {run_dir / 'analysis'}")
        if a.chart:
            print(f"Charts:         {run_dir / 'charts3'}  (*.html = interactive, *.svg = static)")
    return 0


def cmd_scalp(a, cfg) -> int:
    from .engines import plan_runner
    from .report.plan_report import render_text

    only = [s.strip() for s in a.symbols.split(",")] if a.symbols else None
    mode = "ACCOUNT_AWARE" if a.mode == "account" else "MARKET_INTELLIGENCE"
    provider, snap, run_dir = _open(a, cfg, only)
    try:
        res = plan_runner.run(snap, cfg, mode, a.risk_scenario, only, run_dir, a.chart, calc=provider.calculator(),
                              persist_account=(provider.live and mode == "ACCOUNT_AWARE"), profile=a.profile,
                              entry_types=_entry_types(a))
    finally:
        provider.close()
    res["provider"] = snap.get("provider", provider.name)
    (run_dir / f"plans_{mode.lower()}.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    if a.json:
        print(json.dumps(res, indent=1, default=str))
    else:
        print(render_text(res))
        print()
        print(f"Plans: {run_dir / 'plans'}")
        if a.chart:
            print(f"Charts: {run_dir / 'charts4'}")
    return 0


def cmd_init_config(a, cfg) -> int:
    from .core.config import init_config

    written = init_config(a.dir, a.force)
    for w in written:
        print(w)
    if not written:
        print("nothing written (files exist; use --force to overwrite)")
    print("Edit overrides in <dir>/<name>.yaml (gitignored); *.example.yaml are the defaults.")
    return 0


def cmd_demo(a, cfg) -> int:
    from .demo import run_demo

    path = run_demo(cfg, a.out)
    print(f"SYNTHETIC demonstration written to {path} (not market data; no MT5 connection used)")
    return 0


def cmd_clock(a, cfg) -> int:
    from .adapter.clock import verify_clock
    from .adapter.symbols import RESOLVED, resolve_universe
    from .core.config import resolve_path
    from .report.render_text import render_clock

    client, _ = _connect(cfg)
    try:
        names = [s["name"] for s in client.list_symbols()]
        res = {r["canonical"].upper(): r for r in resolve_universe(cfg["universe"], names)}
        probes = []
        for p in cfg["engine"]["clock"]["probe_symbols"]:
            r = res.get(p.upper())
            if r and r["status"] == RESOLVED:
                client.ensure_selected(r["broker_symbol"])
                probes.append(r["broker_symbol"])
        c = verify_clock(client, probes, cfg["engine"]["clock"], resolve_path(cfg["engine"]["clock"]["state_file"]))
    finally:
        client.shutdown()
    print(json.dumps(c.to_dict(), indent=2, default=str) if a.json else render_clock(c.to_dict()))
    return 0


def cmd_symbols(a, cfg) -> int:
    client, _ = _connect(cfg)
    try:
        syms = client.list_symbols(a.search)
    finally:
        client.shutdown()
    for s in syms:
        print(f"{s['name']:<20} {s['path']:<40} {s['description']}")
    print(f"\n{len(syms)} symbols")
    return 0


def cmd_verify(a, cfg) -> int:
    from .adapter.market import verify_snapshot_file
    from .core.config import resolve_path

    p = Path(a.target)
    if not p.exists():
        p = resolve_path(cfg["engine"]["output"]["runs_dir"]) / a.target / "snapshot.json"
    r = verify_snapshot_file(p)
    print(json.dumps(r, indent=2))
    return 0 if r["match"] else 1


def cmd_safety(a, cfg) -> int:
    from .adapter.mt5_readonly import ALLOWED, CALC_ONLY, EXPLICITLY_DENIED

    print(json.dumps({"allowed": sorted(ALLOWED), "calculation_only": sorted(CALC_ONLY),
                      "explicitly_denied": sorted(EXPLICITLY_DENIED), "mt5base_derived_from": MT5BASE_SOURCE_COMMIT}, indent=2))
    return 0


def _provider_args(p):
    p.add_argument("--provider", choices=["mt5", "snapshot", "csv", "synthetic", "remote"], default="mt5",
                   help="market data source (default mt5 = live terminal; others work offline)")
    p.add_argument("--source", default=None,
                   help="snapshot: run_id|latest|path; csv: directory; synthetic: SEED[:CUT]")
    p.add_argument("--asof", type=int, default=None, help="csv provider: only candles closed at this raw epoch time")


def _profile_args(p):
    p.add_argument("--profile", default=None,
                   help="trading profile: A1 (default, corrected conservative) | B | C (experimental). "
                        "Profile A = v0.4.0-alpha baseline: use scripts/baseline_compare.py")
    p.add_argument("--entry-types", default=None,
                   help="comma-separated entry types overriding the profile: SND_CONFIRMED_PULLBACK, "
                        "SND_FRESH_FIRST_TOUCH, BREAKOUT_RETEST (types other than SND_CONFIRMED_PULLBACK are experimental)")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="scalpkit", description=f"scalpkit {__version__}: read-only MT5 analysis (never trades)")
    ap.add_argument("--config-dir", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("market", help="symbols, specs, quotes, clock, candles -> snapshot")
    p.add_argument("--symbols", default=None, help="comma-separated canonical names (default: whole universe)")
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-write", action="store_true")
    p = sub.add_parser("clock", help="runtime broker clock verification")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("symbols", help="list broker symbols")
    p.add_argument("--search", default=None)
    p = sub.add_parser("snd", help="supply & demand zones (market intelligence mode)")
    _provider_args(p)
    p.add_argument("--symbols", default=None)
    p.add_argument("--tf", default=None, help="comma-separated timeframes (default: engine snd.timeframes)")
    p.add_argument("--snapshot", default=None, help="'latest' or a run_id; default: take a fresh live snapshot")
    p.add_argument("--chart", action="store_true", help="write annotated SVG charts")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("analyze", help="Phase 3 multi-timeframe analysis (SND, SNR, structure, volatility, confluence)")
    _provider_args(p)
    p.add_argument("--symbols", default=None)
    p.add_argument("--snapshot", default=None, help="'latest' or a run_id; default: take a fresh live snapshot")
    p.add_argument("--chart", action="store_true", help="write annotated SVG + interactive HTML charts")
    p.add_argument("--json", action="store_true")
    _profile_args(p)
    p = sub.add_parser("scalp", help="Phase 4 trade plans (entry / SL / TP / risk / eligibility); never places orders")
    _provider_args(p)
    p.add_argument("--symbols", default=None)
    p.add_argument("--mode", choices=["intelligence", "account"], default="intelligence")
    p.add_argument("--risk-scenario", default="default", help="default (2%%) or a research scenario: low (1%%), moderate (3%%), wide (5%%)")
    _profile_args(p)
    p.add_argument("--snapshot", default=None, help="'latest' or a run_id; default: take a fresh live snapshot")
    p.add_argument("--chart", action="store_true")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("init-config", help="copy the packaged default configuration into ./config")
    p.add_argument("--dir", default=None)
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("demo", help="offline SYNTHETIC demonstration (no MT5)")
    p.add_argument("--out", default=None)
    p = sub.add_parser("verify-snapshot", help="recompute a saved snapshot's hash")
    p.add_argument("target")
    sub.add_parser("safety", help="show the read-only allow/deny lists")
    a = ap.parse_args(argv)

    from scalpkit.mt5base.errors import MT5ConnectionError, MT5Error

    from .core.config import ConfigError, load_config
    from .core.profiles import ProfileError
    from .providers import ProviderError

    try:
        cfg = load_config(a.config_dir)
        return {"market": cmd_market, "clock": cmd_clock, "symbols": cmd_symbols,
                "verify-snapshot": cmd_verify, "snd": cmd_snd, "analyze": cmd_analyze, "scalp": cmd_scalp, "demo": cmd_demo, "init-config": cmd_init_config, "safety": cmd_safety}[a.cmd](a, cfg)
    except (ConfigError, ProviderError, ProfileError) as e:
        print(f"Config error: {e}", file=sys.stderr)
        return 2
    except MT5ConnectionError as e:
        print(f"MT5 unavailable: {e}", file=sys.stderr)
        return 3
    except MT5Error as e:
        print(f"MT5 error: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
