"""Run the Phase 3 multi-timeframe analysis over a market snapshot and write JSON + charts."""

from __future__ import annotations

import datetime as dt
import json
from html import escape
from pathlib import Path

from . import analysis
from .snd_runner import snapshot_frame

CHART_TFS = ["H1", "M15", "M5"]


def _ts(raw):
    return None if raw is None else dt.datetime.fromtimestamp(int(raw), dt.timezone.utc).strftime("%Y-%m-%d %H:%M")


def _panel(e: dict, res: dict, clock: dict) -> str:
    q = e.get("quote") or {}
    m = res["mtf"]
    rows = "".join(f"<tr><td>{tf}</td><td>{escape(str(m['structure_by_tf'].get(tf)))}</td>"
                   f"<td>{escape(str(m['internal_by_tf'].get(tf)))}</td><td>{escape(str(m['regime_by_tf'].get(tf)))}</td></tr>"
                   for tf in ("D1", "H1", "M30", "M15", "M5"))
    sp = res.get("spread") or {}
    setups = ""
    for s in [x for x in res["setups"] if x["setup_state"] != "NOT_NEAR"][:6]:
        fam = ", ".join(f"{k} {v['points']:.0f}" for k, v in s["breakdown"].items())
        setups += (f"<tr><td><b>{s['setup_state']}</b><br>{s['direction_hypothesis']} · {s['side']}</td>"
                   f"<td>score {s['confluence_score']}<br>dist {s['distance_atr']} ATR<br><span class='note'>{escape(fam)}</span>"
                   f"<br><span class='note'>conflicts: {escape('; '.join(s['conflicts']) or 'none')}</span></td></tr>")
    hc = clock.get("historical_conversion") or {}
    return f"""
<h3>{escape(e['canonical'])} ({escape(str(e['broker_symbol']))})</h3>
<div>analysis time (broker): {_ts(res['analysis_time_raw'])}<br>bid {q.get('bid')} · ask {q.get('ask')} · spread {q.get('spread_points')} pts</div>
<div class="note">Clock: offset {clock.get('current_offset_hours')}h {(clock.get('current_offset') or {}).get('status')},
DST calendar {(clock.get('dst_calendar') or {}).get('status')}, UTC conversion verified {hc.get('verified_from_utc')} .. {hc.get('verified_until_utc')}</div>
<h3>Structure / regime</h3>
<table><tr><td>TF</td><td>external</td><td>internal</td><td>regime</td></tr>{rows}</table>
<div>alignment: <b>{m['alignment']}</b> {escape('; '.join(m['conflicts']))}</div>
<h3>Execution conditions</h3>
<div>spread status: <b>{sp.get('status')}</b> (basis {sp.get('basis')}, live/median {sp.get('live_vs_group_median')})<br>
live spread/ATR: {escape(json.dumps(sp.get('live_spread_to_atr')))}</div>
<h3>Setups near price</h3>
<table>{setups or '<tr><td>none within watch distance</td></tr>'}</table>
<div>zones {len(res['zones'])} · groups {len(res['zone_groups'])} · congestion {len(res['congestion'])} · levels {len(res['levels'])} ·
daily {len(res['daily_levels'])} · sessions {res['session_levels']['status']}</div>
<p class="note">Market Intelligence mode: technical analysis only. Confluence and zone scores rank technical quality and are not
win probabilities. No BUY/SELL is produced before Phase 4 risk and eligibility checks.</p>"""


def run(snap: dict, cfg: dict, only: list[str] | None = None, out_dir: Path | None = None,
        charts: bool = False, profile: str | None = None, entry_types: list[str] | None = None) -> dict:
    from ..core import profiles

    cfg = profiles.resolve(cfg, profile, entry_types)
    want = {o.upper() for o in only} if only else None
    summary = {"run_id": snap["run_id"], "snapshot_hash": snap["snapshot_hash"], "mode": "MARKET_INTELLIGENCE",
               "clock": {k: snap["clock"].get(k) for k in ("current_offset", "dst_calendar", "historical_conversion")},
               "symbols": []}
    for e in snap["symbols"]:
        if want and e["canonical"].upper() not in want:
            continue
        item = {"canonical": e["canonical"], "broker_symbol": e["broker_symbol"], "availability": e["availability"],
                "unavailable_reasons": e["unavailable_reasons"], "prelim_eligibility_flags": e.get("prelim_eligibility_flags", [])}
        summary["symbols"].append(item)
        if not e["broker_symbol"] or e["broker_symbol"] not in snap["candles"]:
            item["status"] = "NO_DATA"
            continue
        frames = {tf: snapshot_frame(snap, e["broker_symbol"], tf) for tf in analysis.ALL_TFS}
        point = (e.get("spec") or {}).get("point")
        res, P = analysis.run_symbol(e["canonical"], frames, cfg, quote=e.get("quote"), point=point)
        item["status"] = res["status"]
        if res["status"] != "OK":
            continue
        item.update({
            "analysis_time_raw": res["analysis_time_raw"], "mtf": res["mtf"],
            "spread_status": (res.get("spread") or {}).get("status"),
            "counts": {"zones": len(res["zones"]), "active_zones": sum(z["score"]["active"] for z in res["zones"]),
                       "groups": len(res["zone_groups"]),
                       "multi_member_groups": sum(len(g["member_zone_ids"]) > 1 for g in res["zone_groups"]),
                       "congestion": len(res["congestion"]), "levels": len(res["levels"]),
                       "active_levels": sum(L["strength"]["active"] for L in res["levels"]),
                       "gap_assisted_zones": sum((z["formation"].get("departure_gap") or {}).get("classification", "").endswith("_ASSISTED") for z in res["zones"])},
            "setups": [{k: s[k] for k in ("group_id", "side", "direction_hypothesis", "setup_state", "confluence_score",
                                          "distance_atr", "conflicts")} for s in res["setups"] if s["setup_state"] != "NOT_NEAR"],
            "result_hash": res["result_hash"],
        })
        if out_dir is not None:
            d = out_dir / "analysis"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{e['canonical']}.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
            if charts:
                from ..report.chart_svg import render, render_html

                cd = out_dir / "charts3"
                cd.mkdir(parents=True, exist_ok=True)
                q = e.get("quote") or {}
                for tf in CHART_TFS:
                    if tf not in P:
                        continue
                    zt = [z for z in res["zones"] if z["formation"]["timeframe"] == tf]
                    lv = [L for L in res["levels"] if L["timeframe"] in (tf, "H1")]
                    vr = res["volatility"].get(tf, {})
                    hdr = (f"{tf} structure {res['mtf']['structure_by_tf'].get(tf)} (internal {res['mtf']['internal_by_tf'].get(tf)}) | "
                           f"regime {vr.get('regime')} ATR ratio {vr.get('atr_ratio')} ADX {vr.get('adx')} | "
                           f"MTF {res['mtf']['alignment']} | spread {(res.get('spread') or {}).get('status')}")
                    ov = {"levels": lv, "daily_levels": res["daily_levels"], "groups": res["zone_groups"],
                          "setups": res["setups"], "structure": res["structure"].get(tf), "header": hdr}
                    title = f"{e['canonical']} ({e['broker_symbol']}) {tf}"
                    sub = (f"run {snap['run_id']} | analysis time {_ts(res['analysis_time_raw'])} broker | "
                           f"{len(zt)} zones, {len(lv)} levels shown from {tf}/H1 | Market Intelligence mode")
                    svg = render(P[tf], zt, title, bid=q.get("bid"), ask=q.get("ask"), subtitle=sub, overlay=ov, window=160)
                    (cd / f"{e['canonical']}_{tf}.svg").write_text(svg, encoding="utf-8")
                    rsvg = render(P[tf], zt, title, bid=q.get("bid"), ask=q.get("ask"), subtitle=sub, overlay=ov,
                                  window=160, responsive=True)
                    (cd / f"{e['canonical']}_{tf}.html").write_text(render_html(rsvg, title, _panel(e, res, snap["clock"])),
                                                                      encoding="utf-8")
    return summary


def render_text(summary: dict) -> str:
    out = [f"Phase 3 analysis | run {summary['run_id']} | mode {summary['mode']}",
           "Structure: external (internal) per TF. Scores are technical rankings, not probabilities. No BUY/SELL in this phase.", ""]
    for s in summary["symbols"]:
        if s.get("status") != "OK":
            out.append(f"{s['canonical']}: {s.get('status')}")
            continue
        m = s["mtf"]
        st = " ".join(f"{tf}:{(m['structure_by_tf'].get(tf) or '-')[:4]}({(m['internal_by_tf'].get(tf) or '-')[:4]})" for tf in ("D1", "H1", "M15", "M5"))
        rg = " ".join(f"{tf}:{m['regime_by_tf'].get(tf)}" for tf in ("H1", "M15", "M5"))
        c = s["counts"]
        out.append(f"{s['canonical']:<7} {m['alignment']:<17} {st}")
        out.append(f"        regime {rg} | spread {s['spread_status']} | zones {c['zones']} (active {c['active_zones']}, gap-assisted {c['gap_assisted_zones']}) "
                   f"groups {c['groups']} (multi {c['multi_member_groups']}) congestion {c['congestion']} levels {c['levels']} (active {c['active_levels']})")
        for x in s["setups"][:3]:
            out.append(f"        {x['setup_state']:<29} {x['direction_hypothesis']:<5} score {x['confluence_score']:>5} dist {x['distance_atr']:+.2f} ATR"
                       + (f"  conflicts: {'; '.join(x['conflicts'])}" if x["conflicts"] else ""))
    return "\n".join(out)
