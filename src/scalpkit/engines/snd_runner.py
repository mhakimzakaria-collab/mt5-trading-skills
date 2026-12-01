"""Run the SND engine over a market snapshot (Market Intelligence mode: no account filtering)."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from ..core.hashing import canonical_hash
from . import snd


def snapshot_frame(snap: dict, broker_symbol: str, tf: str) -> pd.DataFrame:
    cols = snap["candle_columns"]
    rows = snap["candles"].get(broker_symbol, {}).get(tf, [])
    return pd.DataFrame(rows, columns=cols)


def summarize(zones: list[dict]) -> dict:
    st = {}
    for z in zones:
        st[z["lifecycle"]["status"]] = st.get(z["lifecycle"]["status"], 0) + 1
    ev = [e for z in zones for e in z["lifecycle"]["events"]]
    return {
        "zones": len(zones),
        "by_status": st,
        "by_pattern": {p: sum(z["formation"]["pattern"] == p for z in zones) for p in ("RBR", "DBR", "DBD", "RBD")},
        "events": len(ev),
        "event_outcomes": {o: sum(e["outcome"] == o for e in ev) for o in sorted({e["outcome"] for e in ev})},
    }


def run(snap: dict, cfg: dict, only: list[str] | None = None, tfs: list[str] | None = None,
        out_dir: Path | None = None, charts: bool = False) -> dict:
    params = cfg["engine"].get("snd") or {}
    gap_params = cfg["engine"].get("gaps")
    tfs = tfs or params.get("timeframes") or snd.DEFAULT_PARAMS["timeframes"]
    want = {o.upper() for o in only} if only else None
    results = {"run_id": snap["run_id"], "snapshot_hash": snap["snapshot_hash"], "mode": "MARKET_INTELLIGENCE",
               "params_hash": snd.params_hash(params), "clock": snap["clock"].get("historical_conversion"),
               "symbols": []}
    for e in snap["symbols"]:
        if want and e["canonical"].upper() not in want:
            continue
        entry = {"canonical": e["canonical"], "broker_symbol": e["broker_symbol"], "availability": e["availability"],
                 "unavailable_reasons": e["unavailable_reasons"],
                 "prelim_eligibility_flags": e.get("prelim_eligibility_flags", []),
                 "quote": {k: (e.get("quote") or {}).get(k) for k in ("bid", "ask", "spread_points", "tick_time_raw")},
                 "timeframes": {}}
        results["symbols"].append(entry)
        if not e["broker_symbol"] or e["broker_symbol"] not in snap["candles"]:
            continue
        for tf in tfs:
            df = snapshot_frame(snap, e["broker_symbol"], tf)
            if df.empty:
                entry["timeframes"][tf] = {"error": "no candles in snapshot"}
                continue
            P = snd.prepare(df, e["canonical"], tf, params, gap_params)
            zones = snd.analyze(P)
            block = {"asof_time_raw": int(P.t[-1]) if P.n else None, "closed_candles": P.n,
                     "forming_dropped": P.dropped_forming, "segments": int(P.seg.max() + 1) if P.n else 0,
                     "summary": summarize(zones), "zones": zones}
            block["result_hash"] = canonical_hash(block)
            entry["timeframes"][tf] = block
            if out_dir is not None:
                d = out_dir / "snd"
                d.mkdir(parents=True, exist_ok=True)
                (d / f"{e['canonical']}_{tf}.json").write_text(json.dumps(block, indent=1, default=str), encoding="utf-8")
                if charts:
                    from ..report.chart_svg import render

                    q = e.get("quote") or {}
                    cd = out_dir / "charts"
                    cd.mkdir(parents=True, exist_ok=True)
                    hc = snap["clock"].get("historical_conversion") or {}
                    sub = (f"run {snap['run_id']} | {len(zones)} zones on {P.n} closed candles | "
                           f"offset {snap['clock'].get('current_offset_hours')}h verified, DST calendar "
                           f"{(snap['clock'].get('dst_calendar') or {}).get('status')} | Market Intelligence mode")
                    svg = render(P, zones, f"{e['canonical']} ({e['broker_symbol']}) {tf}: supply & demand zones",
                                 bid=q.get("bid"), ask=q.get("ask"), subtitle=sub)
                    (cd / f"{e['canonical']}_{tf}.svg").write_text(svg, encoding="utf-8")
    return results
