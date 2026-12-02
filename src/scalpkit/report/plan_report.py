"""Human-readable trade-plan report and trade-plan charts (rendering only)."""

from __future__ import annotations

import datetime as dt
import json
from html import escape
from pathlib import Path

DISCLAIMER = ("Analysis only. MASI never places orders. Scores are provisional technical rankings, not win "
              "probabilities. Net figures include ESTIMATED costs. Not financial advice.")


def _ts(raw):
    return "-" if raw is None else dt.datetime.fromtimestamp(int(raw), dt.timezone.utc).strftime("%m-%d %H:%M")


def render_text(summary: dict) -> str:
    t = summary["totals"]
    out = [f"MASI trade plans | run {summary['run_id']} | mode {summary['mode']} | risk cap {summary['risk_cap_pct']}% "
           f"({summary['risk_scenario']}) | news {summary['news_status']}",
           f"plans {t['plans']} | technically valid {t['technically_valid']} | entry-ready {t['entry_ready']} | "
           f"account-eligible {t['account_eligible']} | states {t['by_state']}",
           f"profile {summary.get('profile')} | entry types {', '.join(summary.get('entry_types') or [])}"
           + (" | EXPERIMENTAL" if summary.get("profile_experimental") else ""),
           f"account: {json.dumps(summary['account'])}", DISCLAIMER, ""]
    for s in summary["symbols"]:
        dg = s.get("diagnostics") or {}
        if s.get("status") != "OK":
            out.append(f"{s['canonical']:<7} {s.get('status')}  -> NO TRADE" + (f" | {dg['explanation']}" if dg else ""))
            continue
        out.append(f"{s['canonical']:<7} ({s['broker_symbol']})  bid {s['bid']} ask {s['ask']} spread {s['spread_points']} pts | "
                   f"MTF {s['mtf']['alignment']} | spread {s['spread']['status']} | DECISION: {s['decision']}")
        if dg:
            out.append(f"    why: {dg['explanation']}")
        for p in s["plans"][:4]:
            if p.get("status") == "INSUFFICIENT_DATA":
                out.append(f"    {p['group_id']}: insufficient data")
                continue
            tps = " ".join(f"{x['name']} {x['price']} (RR {x['rr_gross']}/~{x['rr_net_est']})" for x in p["targets"]) or "no structural target"
            issues = p["technical_rejections"] + p["data_rejections"] + p["account_rejections"] + p["account_limitations"]
            out.append(f"    {p['direction']:<8} {p['lifecycle_state']:<18} {p.get('opportunity_class', ''):<38} "
                       f"{p.get('entry_type') or '':<22} {p.get('setup_id') or p['group_id']}")
            out.append(f"             {p['side']:<6} CSS {p['score']['total']:>5} | entry {p['entry']['type']} "
                       f"{p['entry']['price']} [{p['entry']['range_low']}-{p['entry']['range_high']}] SL {p['stop_loss']['price']} "
                       f"({p['stop_loss']['distance_atr']} ATR) {tps}")
            out.append(f"             risk ${p['money']['risk_money_gross']} (+est. cost ${p['costs']['total_cost_money_est']}) vs cap "
                       f"${p['money']['risk_cap_money']} | margin ${p['money']['margin']} | technical {p['technical_status']} | "
                       f"eligibility {p['trade_eligibility']} | expires {_ts(p['expiry_time_raw'])}"
                       + (f" | issues: {', '.join(issues)}" if issues else ""))
    fn = summary.get("funnel")
    if fn:
        out += ["", "funnel (candidates by class): " + ", ".join(f"{k} {v}" for k, v in fn["candidates_by_class"].items() if v),
                "failed checks (overlapping): " + (", ".join(f"{k} {v}" for k, v in fn["failed_checks"].items()) or "none"),
                "not evaluated: " + (", ".join(f"{k} {v}" for k, v in fn["not_evaluated_checks"].items()) or "none")]
    return "\n".join(out)


def _panel(s: dict, pl: dict | None) -> str:
    if not pl:
        return f"<h3>{escape(s['canonical'])}</h3><p>No plan within watch distance: <b>NO TRADE</b>.</p><p class='note'>{DISCLAIMER}</p>"
    tps = "".join(f"<tr><td>{t['name']}</td><td>{t['price']}</td><td>RR {t['rr_gross']} / net~{t['rr_net_est']}</td>"
                  f"<td>${t['reward_money_gross']}</td></tr>" for t in pl["targets"])
    issues = pl["technical_rejections"] + pl["data_rejections"] + pl["account_rejections"] + pl["account_limitations"]
    path = "".join(f"<li>{escape(x['state'])} @ {_ts(x['time_raw'])}: {escape(x['reason'])}</li>" for x in pl["lifecycle_path"])
    sc = "".join(f"<tr><td>{k}</td><td>{v['points']}/{v['weight']}</td></tr>" for k, v in pl["score"]["breakdown"].items())
    return f"""
<h3>{escape(s['canonical'])} ({escape(str(s['broker_symbol']))}): <span style="color:#1a237e">{pl['direction']}</span></h3>
<div>bid {s['bid']} · ask {s['ask']} · spread {s['spread_points']} pts · news {s['news_status']}</div>
<div>state <b>{pl['lifecycle_state']}</b> · technical <b>{pl['technical_status']}</b> · eligibility <b>{escape(pl['trade_eligibility'])}</b></div>
<div>issues: {escape(', '.join(issues) or 'none')}</div>
<h3>Plan ({pl['mode']})</h3>
<table><tr><td>entry</td><td colspan=3>{pl['entry']['type']} {pl['entry']['price']} · range {pl['entry']['range_low']}–{pl['entry']['range_high']} · no chase beyond {pl['entry']['acceptable_limit']}</td></tr>
<tr><td>confirmation</td><td colspan=3>{escape(pl['entry']['required_confirmation'])}</td></tr>
<tr><td>stop</td><td colspan=3>{pl['stop_loss']['price']} ({pl['stop_loss']['distance_atr']} ATR) · {escape('; '.join(pl['stop_loss']['basis']))}</td></tr>
{tps}
<tr><td>risk</td><td colspan=3>${pl['money']['risk_money_gross']} gross (+ est. cost ${pl['costs']['total_cost_money_est']}) vs cap ${pl['money']['risk_cap_money']} · margin ${pl['money']['margin']}</td></tr>
<tr><td>expiry</td><td colspan=3>{_ts(pl['expiry_time_raw'])} · invalidation: {escape(pl['invalidation']['rule'])}</td></tr></table>
<h3>Current Setup Score {pl['score']['total']} (provisional)</h3><table>{sc}</table>
<h3>Lifecycle</h3><ul>{path}</ul>
<h3>For / against</h3><div class="note">+ {escape(' | '.join(pl['reasons_supporting']))}</div><div class="note">− {escape(' | '.join(pl['reasons_opposing']))}</div>
<p class="note">Costs: {escape('; '.join(pl['costs']['uncertainty']))}</p>
<p class="note">{DISCLAIMER}</p>"""


def write_plan_charts(out_dir: Path, e: dict, res: dict, P: dict, s: dict, snap: dict, tfs=("M15", "M5"),
                      label: str | None = None) -> None:
    from .chart_svg import render, render_html

    out_dir.mkdir(parents=True, exist_ok=True)
    q = e.get("quote") or {}
    plan = next((p for p in s["plans"] if (p.get("stop_loss") or {}).get("price") is not None), None)
    for tf in tfs:
        if tf not in P:
            continue
        zt = [z for z in res["zones"] if z["formation"]["timeframe"] in (tf, "M15", "H1")]
        lv = [L for L in res["levels"] if L["timeframe"] in (tf, "H1")]
        vr = res["volatility"].get(tf, {})
        hdr = (f"{tf} structure {res['mtf']['structure_by_tf'].get(tf)} | regime {vr.get('regime')} | MTF {res['mtf']['alignment']} | "
               f"spread {(res.get('spread') or {}).get('status')} | decision {s['decision']}")
        ov = {"levels": lv, "daily_levels": res["daily_levels"], "groups": res["zone_groups"], "setups": res["setups"],
              "structure": res["structure"].get(tf), "header": hdr, "plans": [plan] if plan else []}
        title = f"{label + ' | ' if label else ''}{e['canonical']} ({e['broker_symbol']}) {tf}: trade plan"
        sub = f"run {snap['run_id']} | analysis time {_ts(res['analysis_time_raw'])} broker | {DISCLAIMER}"
        svg = render(P[tf], zt, title, bid=q.get("bid"), ask=q.get("ask"), subtitle=sub, overlay=ov, window=140, max_zones=10)
        (out_dir / f"{e['canonical']}_{tf}.svg").write_text(svg, encoding="utf-8")
        rsvg = render(P[tf], zt, title, bid=q.get("bid"), ask=q.get("ask"), subtitle=sub, overlay=ov, window=140, max_zones=10,
                      responsive=True)
        (out_dir / f"{e['canonical']}_{tf}.html").write_text(render_html(rsvg, title, _panel(s, plan)), encoding="utf-8")
