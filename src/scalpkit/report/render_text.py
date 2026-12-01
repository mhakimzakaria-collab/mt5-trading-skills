"""Plain-text rendering of a market snapshot (no candle arrays)."""

from __future__ import annotations


def _f(x, nd=2, suffix=""):
    if x is None:
        return "-"
    try:
        return f"{x:.{nd}f}{suffix}"
    except (TypeError, ValueError):
        return str(x)


def render_clock(c: dict) -> str:
    lines = [f"Broker clock: {c['status']}  (server {c.get('server')}, checked {c.get('checked_at_utc')})"]
    if c.get("current_offset_hours") is not None:
        lines.append(f"  current offset UTC{c['current_offset_hours']:+g}h, probe {c.get('probe_symbol')}")
    if c.get("consistent_clocks"):
        lines.append(f"  consistent clocks: {', '.join(c['consistent_clocks'][:5])}")
    hc = c.get("historical_conversion") or {}
    lines.append(f"  current offset: {(c.get('current_offset') or {}).get('status')}   "
                 f"DST calendar: {(c.get('dst_calendar') or {}).get('status')}   "
                 f"historical conversion: {hc.get('status')} [{hc.get('verified_from_utc')} .. {hc.get('verified_until_utc')}]")
    lines.append(f"  session features enabled: {c.get('sessions_enabled')}   configured timezone used: no")
    for w in c.get("warnings", []):
        lines.append(f"  ! {w}")
    return "\n".join(lines)


def render_market(s: dict) -> str:
    a = s["account"]
    out = [
        f"scalpkit {s['engine_version']} (phase {s['engine_phase']})  run {s['run_id']}",
        f"Broker {s['broker'].get('broker')} / {s['broker'].get('server')}  account {a.get('login_masked')}  "
        f"{a.get('currency')} 1:{a.get('leverage')}  balance read: {a.get('balance_read')}",
        render_clock(s["clock"]),
        f"News: {s['news_status']} (not assumed low-risk)",
        "",
        f"{'Canonical':<8} {'Broker':<12} {'Avail':<9} {'Bid':>11} {'Ask':>11} {'Sprd':>5} {'Age s':>6} "
        f"{'Sp/ATR5':>7} {'M1':>3} {'Margin':>8} {'$/ATR15':>8}  Unavailable | Prelim eligibility flags",
    ]
    for e in s["symbols"]:
        q = e.get("quote") or {}
        ss = e.get("spread_suitability") or {}
        af = e.get("affordability_info") or {}
        digits = (e.get("spec") or {}).get("digits") or 2
        out.append(
            f"{e['canonical']:<8} {str(e.get('broker_symbol') or '-'):<12} {e['availability']:<9} "
            f"{_f(q.get('bid'), digits):>11} {_f(q.get('ask'), digits):>11} {str(q.get('spread_points', '-')):>5} "
            f"{str(q.get('quote_age_seconds', '-')):>6} {_f(ss.get('spread_to_atr_m5'), 3):>7} "
            f"{('yes' if ss.get('m1_timing_allowed') else 'no') if ss else '-':>3} {_f(af.get('margin_buy')):>8} "
            f"{_f(af.get('money_per_1_atr_m15')):>8}  {','.join(e['unavailable_reasons']) or '-'} | "
            f"{','.join(e.get('prelim_eligibility_flags', [])) or '-'}"
        )
        if e["resolution"].get("candidates"):
            out.append(f"{'':<8} candidates: {e['resolution']['candidates']}")
    out.append("")
    out.append("Margin = order_calc_margin for the configured lot (BUY at ask). $/ATR15 = money moved by one M15 ATR at "
               "that lot (informational; eligibility is Phase 4).")
    return "\n".join(out)


def render_snd(res: dict) -> str:
    out = [f"Supply & demand zones | run {res['run_id']} | mode {res['mode']} | params {res['params_hash'][:10]}",
           "Score = technical zone quality 0-100 (not a probability). Status as of the last CLOSED candle.", ""]
    for e in res["symbols"]:
        q = e["quote"]
        out.append(f"{e['canonical']} ({e['broker_symbol']})  bid {q.get('bid')} ask {q.get('ask')}  "
                   f"availability {e['availability']}  prelim flags {','.join(e['prelim_eligibility_flags']) or '-'}")
        for tf, b in e["timeframes"].items():
            if "error" in b:
                out.append(f"  {tf}: {b['error']}")
                continue
            s = b["summary"]
            out.append(f"  {tf}: {s['zones']} zones {s['by_status']}  events {s['event_outcomes']}")
            act = [z for z in b["zones"] if z["score"]["active"]]
            act.sort(key=lambda z: abs(z["lifecycle"]["distance_from_proximal_atr"]))
            for z in act[:4]:
                f, lc = z["formation"], z["lifecycle"]
                out.append(f"     {f['side']:<6} {f['pattern']} prox {f['proximal']} dist {f['distal']} "
                           f"w {f['width_atr']}ATR dep {f['departure_atr']}ATR | {lc['status']} r{lc['retest_count']} "
                           f"dist {lc['distance_from_proximal_atr']:+.2f}ATR | score {z['score']['total']}")
        out.append("")
    return chr(10).join(out)
