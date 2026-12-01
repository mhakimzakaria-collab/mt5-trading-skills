"""Annotated candlestick charts (standalone SVG + lightweight interactive HTML; no plotting dependency).

Rendering only: everything drawn comes from the Prepared candle arrays and engine records. No candle or
price is synthesised. Candles are placed by index (closures are not drawn as empty space); continuity
breaks are marked with a dotted vertical line. Each overlay type is its own SVG layer (class
``layer-*``) so the HTML viewer can toggle it; hover tooltips use SVG <title>.
"""

from __future__ import annotations

import datetime as dt
from html import escape

W, H = 1600, 820
ML, MR, MT, MB = 72, 250, 78, 70

COL = {
    "bull": "#2e7d32", "bear": "#c62828", "demand": "#2e7d32", "supply": "#c62828", "inactive": "#9e9e9e",
    "bid": "#1565c0", "ask": "#6a1b9a", "base": "#1565c0", "legout": "#ef6c00", "success": "#2e7d32",
    "failure": "#c62828", "unresolved": "#757575", "grid": "#eeeeee", "text": "#212121",
    "support": "#00838f", "resistance": "#ad1457", "level_off": "#b0bec5", "bos": "#283593", "choch": "#e65100",
    "sweep": "#6a1b9a", "group": "#5d4037", "setup": "#f9a825", "swing": "#455a64", "daily": "#37474f",
}
LAYERS = [("zones", "Supply / demand zones"), ("retests", "Zone retests"), ("groups", "Zone groups"),
          ("levels", "S/R levels"), ("daily", "Daily / session levels"), ("swings", "Swing points"),
          ("structure", "BOS / CHoCH"), ("sweeps", "Liquidity sweeps"), ("setups", "Confluence areas"),
          ("plan", "Trade plan")]


def _ts(raw: int) -> str:
    return dt.datetime.fromtimestamp(int(raw), dt.timezone.utc).strftime("%m-%d %H:%M")


def _digits(p: float) -> int:
    p = abs(p)
    return 5 if p < 5 else 3 if p < 200 else 2


class _Labels:
    """Greedy collision avoidance: shift a label vertically until its box is free."""

    def __init__(self):
        self.boxes = []

    def place(self, x, y, text, size=10, step=12, tries=14):
        w, h = len(text) * size * 0.58, size + 2
        for k in range(tries):
            for sgn in (1, -1):
                yy = y + sgn * k * step
                box = (x, yy - h, x + w, yy)
                if not any(not (box[2] < b[0] or box[0] > b[2] or box[3] < b[1] or box[1] > b[3]) for b in self.boxes):
                    self.boxes.append(box)
                    return yy
        self.boxes.append((x, y - h, x + w, y))
        return y


def render(P, zones: list[dict], title: str, bid: float | None = None, ask: float | None = None,
           window: int = 150, max_zones: int = 14, subtitle: str = "", overlay: dict | None = None,
           responsive: bool = False) -> str:
    ov = overlay or {}
    n = P.n
    if n == 0:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="120"><text x="20" y="60">{escape(title)}: no closed candles</text></svg>'
    s = max(0, n - window)
    idx = list(range(s, n))
    t0, tN = int(P.t[s]), int(P.t[n - 1])

    def end_raw(z):
        inv = z["lifecycle"]["invalidation"]["time_raw"]
        return inv if inv is not None else tN

    vis = [z for z in zones if end_raw(z) >= t0]
    vis.sort(key=lambda z: (z["score"]["active"], z["formation"]["confirmation_time_raw"]), reverse=True)
    vis = vis[:max_zones]
    levels = [L for L in ov.get("levels", []) if L["strength"]["active"]]
    levels.sort(key=lambda L: -L["strength"]["total"])
    levels = levels[: ov.get("max_levels", 8)]
    daily = ov.get("daily_levels", [])

    lo, hi = float(P.l[s:n].min()), float(P.h[s:n].max())
    span = hi - lo
    keep = lambda a, b: (a >= lo - span * 0.3 and b <= hi + span * 0.3)
    vis = [z for z in vis if keep(min(z["formation"]["proximal"], z["formation"]["distal"]), max(z["formation"]["proximal"], z["formation"]["distal"]))]
    levels = [L for L in levels if keep(L["formation"]["band_low"], L["formation"]["band_high"])]
    daily = [L for L in daily if keep(L["formation"]["band_low"], L["formation"]["band_high"])]
    for z in vis:
        lo, hi = min(lo, z["formation"]["proximal"], z["formation"]["distal"]), max(hi, z["formation"]["proximal"], z["formation"]["distal"])
    for L in levels + daily:
        lo, hi = min(lo, L["formation"]["band_low"]), max(hi, L["formation"]["band_high"])
    for p in (bid, ask):
        if p:
            lo, hi = min(lo, p), max(hi, p)
    plans = [x for x in (ov.get("plans") or []) if (x.get("stop_loss") or {}).get("price") is not None]
    if plans:
        pl0 = plans[0]
        for v in [pl0["entry"]["range_low"], pl0["entry"]["range_high"], pl0["stop_loss"]["price"]] + [t["price"] for t in pl0["targets"]]:
            if v is not None:
                lo, hi = min(lo, v), max(hi, v)
    proj = 0.16 if plans else 0.0
    pad = (hi - lo) * 0.04 or 1.0
    lo, hi = lo - pad, hi + pad
    pw, ph = W - ML - MR, H - MT - MB
    pwc = pw * (1 - proj)  # candle area; the remainder is the plan projection area
    step = pwc / max(len(idx), 1)
    lab = _Labels()

    def X(i):
        return ML + (i - s + 0.5) * step

    def Y(price):
        return MT + (hi - price) / (hi - lo) * ph

    def x_of_raw(raw):
        if raw <= t0:
            return ML
        for i in idx:
            if int(P.t[i]) >= raw:
                return X(i) - step / 2
        return ML + pw

    size = f'width="100%" viewBox="0 0 {W} {H}" preserveAspectRatio="xMinYMin meet"' if responsive else f'width="{W}" height="{H}" viewBox="0 0 {W} {H}"'
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" {size} font-family="Segoe UI, Arial" font-size="11">',
           f'<rect width="{W}" height="{H}" fill="white"/>',
           f'<text x="{ML}" y="24" font-size="17" font-weight="bold" fill="{COL["text"]}">{escape(title)}</text>',
           f'<text x="{ML}" y="43" font-size="11" fill="#555">{escape(subtitle)}</text>']
    hdr = ov.get("header")
    if hdr:
        out.append(f'<text x="{ML}" y="62" font-size="12" fill="#222" font-weight="bold">{escape(hdr)}</text>')
    for k in range(9):
        price = lo + (hi - lo) * k / 8
        y = Y(price)
        out.append(f'<line x1="{ML}" y1="{y:.1f}" x2="{ML + pw}" y2="{y:.1f}" stroke="{COL["grid"]}"/>')
        out.append(f'<text x="{ML - 6}" y="{y + 4:.1f}" text-anchor="end" fill="#555">{price:.{_digits(hi)}f}</text>')
    every = max(1, len(idx) // 10)
    for k, i in enumerate(idx):
        if k % every == 0:
            out.append(f'<line x1="{X(i):.1f}" y1="{MT}" x2="{X(i):.1f}" y2="{MT + ph}" stroke="{COL["grid"]}"/>')
            out.append(f'<text x="{X(i):.1f}" y="{MT + ph + 16}" text-anchor="middle" fill="#555">{_ts(P.t[i])}</text>')
        if i > s and P.seg[i] != P.seg[i - 1]:
            out.append(f'<line x1="{X(i) - step / 2:.1f}" y1="{MT}" x2="{X(i) - step / 2:.1f}" y2="{MT + ph}" stroke="#000" stroke-dasharray="2,4"><title>continuity break: {escape(P.gap_kind[i])}</title></line>')
    out.append(f'<text x="{ML}" y="{H - 16}" fill="#555">Times: broker server clock (raw MT5 axis). Closed candles only. '
               f'Dotted vertical line = continuity break. Scores rank technical quality; they are not probabilities.</text>')

    # ---- levels (behind everything)
    out.append('<g class="layer-levels">')
    for L in levels:
        f, lc = L["formation"], L["lifecycle"]
        col = COL["support"] if lc["role"] == "SUPPORT" else COL["resistance"]
        x1 = x_of_raw(f["confirmation_time_raw"] - P.tf_seconds)
        y1, y2 = Y(f["band_high"]), Y(f["band_low"])
        tip = (f'{L["level_id"]} {lc["role"]} {lc["status"]} | band {f["band_low"]}-{f["band_high"]} | reactions {lc["reaction_count"]} '
               f'(touch {lc["touches"]}, sweep {lc["sweeps"]}, retest {lc["retests"]}) | strength {L["strength"]["total"]}')
        out.append(f'<rect x="{x1:.1f}" y="{y1:.1f}" width="{ML + pw - x1:.1f}" height="{max(y2 - y1, 1.5):.1f}" fill="{col}" '
                   f'fill-opacity="0.10" stroke="{col}" stroke-width="0.6" stroke-dasharray="1,2"><title>{escape(tip)}</title></rect>')
        txt = f'{"S" if lc["role"] == "SUPPORT" else "R"} {L["timeframe"]} {L["strength"]["total"]:.0f} x{lc["reaction_count"]}' + (" flip" if lc["status"] == "FLIPPED" else "")
        yy = lab.place(ML + pw + 4, (y1 + y2) / 2 + 4, txt)
        out.append(f'<text x="{ML + pw + 4}" y="{yy:.1f}" fill="{col}" font-size="10">{escape(txt)}</text>')
    out.append('</g><g class="layer-daily">')
    for L in daily:
        f, lc = L["formation"], L["lifecycle"]
        y = Y(f["centre"])
        out.append(f'<line x1="{ML}" y1="{y:.1f}" x2="{ML + pw}" y2="{y:.1f}" stroke="{COL["daily"]}" stroke-width="1.2" stroke-dasharray="8,3,2,3">'
                   f'<title>{escape(L["level_id"])} {f["centre"]} {lc["status"]} (touch {lc["touches"]}, sweep {lc["sweeps"]})</title></line>')
        txt = f'{L["source"]} {f["centre"]}'
        yy = lab.place(ML + pw + 4, y + 4, txt)
        out.append(f'<text x="{ML + pw + 4}" y="{yy:.1f}" fill="{COL["daily"]}" font-size="10" font-weight="bold">{escape(txt)}</text>')
    out.append('</g>')

    # ---- zone groups and confluence areas
    out.append('<g class="layer-groups">')
    for g in ov.get("groups", []):
        if len(g["member_zone_ids"]) < 2 or not keep(g["envelope"]["low"], g["envelope"]["high"]):
            continue
        y1, y2 = Y(g["envelope"]["high"]), Y(g["envelope"]["low"])
        out.append(f'<rect x="{ML + pw - 14:.1f}" y="{y1:.1f}" width="10" height="{max(y2 - y1, 2):.1f}" fill="none" stroke="{COL["group"]}" stroke-width="2">'
                   f'<title>{escape(g["group_id"])} {g["side"]} members {", ".join(g["member_zone_ids"])} | TFs {",".join(g["timeframes"])}</title></rect>')
    out.append('</g><g class="layer-setups">')
    gmap = {g["group_id"]: g for g in ov.get("groups", [])}
    for st in ov.get("setups", []):
        if st["setup_state"] == "NOT_NEAR" or st["group_id"] not in gmap:
            continue
        g = gmap[st["group_id"]]
        if not keep(g["envelope"]["low"], g["envelope"]["high"]):
            continue
        y1, y2 = Y(g["envelope"]["high"]), Y(g["envelope"]["low"])
        out.append(f'<rect x="{ML + pw - 40:.1f}" y="{y1 - 2:.1f}" width="36" height="{max(y2 - y1, 2) + 4:.1f}" fill="{COL["setup"]}" fill-opacity="0.35" stroke="{COL["setup"]}" stroke-width="2">'
                   f'<title>{escape(st["setup_state"])} {st["direction_hypothesis"]} confluence {st["confluence_score"]} | conflicts: {escape("; ".join(st["conflicts"]) or "none")}</title></rect>')
        short = {"CONFIRMED_SETUP": "CONFIRMED", "TAPPED_AWAITING_CONFIRMATION": "TAPPED", "CONFIRMED_PRICE_DEPARTED": "DEPARTED",
                 "POTENTIAL_SETUP": "POTENTIAL"}.get(st["setup_state"], st["setup_state"])
        txt = f'{short} {st["direction_hypothesis"]} {st["confluence_score"]:.0f}'
        yy = lab.place(ML + pw - 120, y1 - 4, txt, size=10)
        out.append(f'<text x="{ML + pw - 120:.1f}" y="{yy:.1f}" fill="#8d6e00" font-size="10" font-weight="bold">{escape(txt)}</text>')
    out.append('</g>')

    # ---- zones
    roles = {}
    out.append('<g class="layer-zones">')
    retest_svg = []
    for z in vis:
        f, lc = z["formation"], z["lifecycle"]
        active = z["score"]["active"]
        col = (COL["demand"] if f["side"] == "DEMAND" else COL["supply"]) if active else COL["inactive"]
        x1 = x_of_raw(f["formation_time_raw"])
        x2 = x_of_raw(lc["invalidation"]["time_raw"]) if lc["invalidation"]["time_raw"] else ML + pw
        yp, yd = Y(f["proximal"]), Y(f["distal"])
        top, hgt = min(yp, yd), abs(yd - yp)
        dash = '' if active else ' stroke-dasharray="5,3"'
        gap = (f.get("departure_gap") or {}).get("classification", "")
        tip = (f'{f["zone_id"]} {lc["status"]} r{lc["retest_count"]} | prox {f["proximal"]} dist {f["distal"]} | width {f["width_atr"]} ATR '
               f'| departure {f["departure_atr"]} ATR ({gap}) | score {z["score"]["total"]}')
        out.append(f'<rect x="{x1:.1f}" y="{top:.1f}" width="{max(x2 - x1, 1):.1f}" height="{max(hgt, 1):.1f}" fill="{col}" '
                   f'fill-opacity="{0.16 if active else 0.06}" stroke="{col}" stroke-width="0.8"{dash}><title>{escape(tip)}</title></rect>')
        out.append(f'<line x1="{x1:.1f}" y1="{yp:.1f}" x2="{x2:.1f}" y2="{yp:.1f}" stroke="{col}" stroke-width="1.4"/>')
        out.append(f'<line x1="{x1:.1f}" y1="{yd:.1f}" x2="{x2:.1f}" y2="{yd:.1f}" stroke="{col}" stroke-width="1" stroke-dasharray="4,3"/>')
        label = f'{f["timeframe"] if ov else ""} {f["pattern"]} {z["score"]["total"]:.0f} {lc["status"].replace("ACTIVE_", "")} r{lc["retest_count"]}'.strip()
        if gap.endswith("_ASSISTED"):
            label += " gap"
        ly = top + 11 if hgt >= 13 else (top - 3 if f["side"] == "SUPPLY" else top + hgt + 11)
        ly = lab.place(x1 + 4, ly, label)
        out.append(f'<text x="{x1 + 4:.1f}" y="{ly:.1f}" fill="{col}" font-size="10" font-weight="bold">{escape(label)}</text>')
        for c in f["source_candles"]:
            roles.setdefault(c["time_raw"], set()).add(c["role"])
        if f["confirmation_candle_open_raw"] >= t0:
            cx = x_of_raw(f["confirmation_candle_open_raw"]) + step / 2
            cy = Y(f["distal"]) + (14 if f["side"] == "DEMAND" else -14)
            out.append(f'<text x="{cx:.1f}" y="{cy:.1f}" text-anchor="middle" font-size="10" font-weight="bold" fill="{col}">C</text>')
        for e in lc["events"]:
            if e["visit_time_raw"] < t0:
                continue
            ex = x_of_raw(e["visit_time_raw"]) + step / 2
            ec = COL.get(e["counts_as"], COL["unresolved"])
            retest_svg.append(f'<circle cx="{ex:.1f}" cy="{yp:.1f}" r="4.5" fill="white" stroke="{ec}" stroke-width="2"><title>visit {e["visit_number"]}: {e["outcome"]} MFE {e["mfe_atr"]} MAE {e["mae_atr"]} ATR</title></circle>')
            retest_svg.append(f'<text x="{ex:.1f}" y="{yp - 7:.1f}" text-anchor="middle" font-size="9" fill="{ec}">{e["visit_number"]}</text>')
        if lc["invalidation"]["time_raw"] and lc["invalidation"]["time_raw"] >= t0:
            ix = x_of_raw(lc["invalidation"]["time_raw"]) + step / 2
            mark = "✕" if lc["invalidation"]["reason"] == "close_beyond_distal" else "⌛"
            out.append(f'<text x="{ix:.1f}" y="{yd + 4:.1f}" text-anchor="middle" font-size="14" fill="#000">{mark}</text>')
    out.append('</g><g class="layer-retests">' + "".join(retest_svg) + '</g>')

    # ---- candles
    out.append('<g class="layer-candles">')
    bw = max(step * 0.62, 1.0)
    for i in idx:
        up = P.c[i] >= P.o[i]
        col = COL["bull"] if up else COL["bear"]
        x = X(i)
        out.append(f'<line x1="{x:.1f}" y1="{Y(P.h[i]):.1f}" x2="{x:.1f}" y2="{Y(P.l[i]):.1f}" stroke="{col}" stroke-width="1"/>')
        y1, y2 = Y(max(P.o[i], P.c[i])), Y(min(P.o[i], P.c[i]))
        r = roles.get(int(P.t[i]), set())
        stroke = COL["base"] if "base" in r else COL["legout"] if "leg_out" in r else col
        sw = 1.8 if r & {"base", "leg_out"} else 0.6
        out.append(f'<rect x="{x - bw / 2:.1f}" y="{y1:.1f}" width="{bw:.1f}" height="{max(y2 - y1, 0.8):.1f}" '
                   f'fill="{col if not up else "white"}" stroke="{stroke}" stroke-width="{sw}"><title>{_ts(P.t[i])} O{P.o[i]} H{P.h[i]} L{P.l[i]} C{P.c[i]}</title></rect>')
    out.append('</g>')

    # ---- swings, structure events, sweeps
    st = ov.get("structure") or {}
    ext = st.get("external") or {}
    tmap = {int(P.t[i]): i for i in idx}
    out.append('<g class="layer-swings">')
    for sw in ext.get("swings", []):
        i = tmap.get(sw["pivot_time_raw"])
        if i is None:
            continue
        hi_ = sw["type"] == "HIGH"
        y = Y(sw["price"]) + (-8 if hi_ else 8)
        pts = f'{X(i) - 4:.1f},{y + (-3 if hi_ else 3):.1f} {X(i) + 4:.1f},{y + (-3 if hi_ else 3):.1f} {X(i):.1f},{y + (3 if hi_ else -3):.1f}'
        out.append(f'<polygon points="{pts}" fill="{COL["swing"]}"><title>{sw["type"]} {sw["price"]} {sw.get("label") or ""} (confirmed {_ts(sw["confirmation_time_raw"])})</title></polygon>')
        if sw.get("label"):
            out.append(f'<text x="{X(i):.1f}" y="{y + (-6 if hi_ else 13):.1f}" text-anchor="middle" font-size="9" fill="{COL["swing"]}">{sw["label"]}</text>')
    out.append('</g><g class="layer-structure">')
    for e in ext.get("events", []):
        if e["confirmation"] != "CANDLE_CLOSE":
            continue
        i = tmap.get(e["break_time_raw"])
        j = tmap.get(e["broken_swing_pivot_time_raw"])
        if i is None:
            continue
        xa = X(j) if j is not None else ML
        y = Y(e["level"])
        col = COL["choch"] if e["kind"].startswith("CHOCH") else COL["bos"]
        dash = ' stroke-dasharray="3,2"' if e.get("acceptance") == "REJECTED" else ''
        out.append(f'<line x1="{xa:.1f}" y1="{y:.1f}" x2="{X(i):.1f}" y2="{y:.1f}" stroke="{col}" stroke-width="1.3"{dash}/>')
        txt = ("CHoCH" if e["kind"].startswith("CHOCH") else "BOS") + ("↑" if e["dir"] == 1 else "↓") + ("✗" if e.get("acceptance") == "REJECTED" else "")
        yy = lab.place(X(i) - 14, y - 3 if e["dir"] == 1 else y + 11, txt, size=9)
        out.append(f'<text x="{X(i) - 14:.1f}" y="{yy:.1f}" font-size="9" font-weight="bold" fill="{col}">{txt}<title>{e["kind"]} {e["degree"]} close {e["break_close"]} beyond {e["level"]} '
                   f'({e["break_distance_atr"]} ATR) displacement {e["displacement"]} acceptance {e["acceptance"]} significance {e.get("significance")}</title></text>')
    out.append('</g><g class="layer-sweeps">')
    for e in ext.get("events", []) + (st.get("internal") or {}).get("events", []):
        if not e["kind"].startswith("LIQUIDITY_SWEEP"):
            continue
        i = tmap.get(e["break_time_raw"])
        if i is None:
            continue
        y = Y(e["wick_extreme"]) + (-6 if e["dir"] == 1 else 6)
        out.append(f'<text x="{X(i):.1f}" y="{y + 4:.1f}" text-anchor="middle" font-size="11" fill="{COL["sweep"]}">◆<title>{e["kind"]} ({e["degree"]}) wick {e["wick_extreme"]} beyond {e["level"]}, close back {e["break_close"]}</title></text>')
    out.append('</g>')

    if plans:
        pl = plans[0]
        x0, x1 = ML + pwc + 6, ML + pw - 4
        out.append(f'<g class="layer-plan"><line x1="{ML + pwc:.1f}" y1="{MT}" x2="{ML + pwc:.1f}" y2="{MT + ph}" stroke="#90a4ae" stroke-dasharray="3,3"/>')
        out.append(f'<text x="{x0:.1f}" y="{MT + 12}" font-size="10" fill="#455a64">plan projection</text>')
        e_, sl_ = pl["entry"]["price"], pl["stop_loss"]["price"]
        tp_ = [t for t in pl["targets"] if t["price"] is not None]
        # risk and reward regions
        out.append(f'<rect x="{x0:.1f}" y="{min(Y(e_), Y(sl_)):.1f}" width="{x1 - x0:.1f}" height="{abs(Y(sl_) - Y(e_)):.1f}" fill="#c62828" fill-opacity="0.18"><title>risk region: entry {e_} to stop {sl_}</title></rect>')
        if tp_:
            far = tp_[-1]["price"]
            out.append(f'<rect x="{x0:.1f}" y="{min(Y(e_), Y(far)):.1f}" width="{x1 - x0:.1f}" height="{abs(Y(far) - Y(e_)):.1f}" fill="#2e7d32" fill-opacity="0.14"><title>reward region: entry {e_} to {tp_[-1]["name"]} {far}</title></rect>')
        yl, yh = Y(pl["entry"]["range_high"]), Y(pl["entry"]["range_low"])
        out.append(f'<rect x="{ML + pwc * 0.82:.1f}" y="{yl:.1f}" width="{x1 - ML - pwc * 0.82:.1f}" height="{max(yh - yl, 1.5):.1f}" fill="#1565c0" fill-opacity="0.15" stroke="#1565c0" stroke-dasharray="4,2"><title>acceptable entry range {pl["entry"]["range_low"]} - {pl["entry"]["range_high"]} (max deviation {pl["entry"]["max_deviation"]})</title></rect>')
        lines = [(e_, "#1565c0", f'ENTRY {pl["entry"]["type"]} {e_}', 1.8), (sl_, "#c62828", f'SL {sl_} ({pl["stop_loss"]["distance_atr"]} ATR)', 1.8)]
        lines += [(t["price"], "#2e7d32", f'{t["name"]} {t["price"]} RR {t["rr_gross"]} (net~{t["rr_net_est"]})', 1.4) for t in tp_]
        inv = (pl.get("invalidation") or {}).get("close_beyond")
        if inv is not None:
            lines.append((inv, "#6d4c41", f"invalidation close {inv}", 1.0))
        for price, col, txt, wdt in lines:
            y = Y(price)
            out.append(f'<line x1="{ML + pwc * 0.82:.1f}" y1="{y:.1f}" x2="{x1:.1f}" y2="{y:.1f}" stroke="{col}" stroke-width="{wdt}"' + (' stroke-dasharray="2,2"' if "invalidation" in txt else '') + '/>')
            yy = lab.place(x0, y - 3, txt, size=9)
            out.append(f'<text x="{x0:.1f}" y="{yy:.1f}" font-size="9" font-weight="bold" fill="{col}">{escape(txt)}</text>')
        ce = (pl["entry"].get("confirmation_event") or {})
        if ce.get("break_time_raw") and ce["break_time_raw"] >= t0:
            cx = x_of_raw(ce["break_time_raw"]) + step / 2
            out.append(f'<text x="{cx:.1f}" y="{Y(ce["level"]) - 8:.1f}" text-anchor="middle" font-size="14" fill="#1565c0">★<title>confirmation: {ce.get("kind")} on {ce.get("timeframe")} at {_ts(ce["break_time_raw"])} ({ce.get("acceptance")})</title></text>')
        reasons = ", ".join(pl["technical_rejections"] + pl["data_rejections"] + pl["account_rejections"] + pl["account_limitations"]) or "none"
        status = (f'PLAN {pl["direction"]} | {pl["lifecycle_state"]} | technical {pl["technical_status"]} | eligibility {pl["trade_eligibility"]} | '
                  f'Current Setup Score {pl["score"]["total"]} (provisional) | issues: {reasons}')
        out.append(f'<text x="{ML}" y="{MT - 4}" font-size="11" font-weight="bold" fill="#1a237e">{escape(status[:230])}</text></g>')

    for p, name in ((bid, "bid"), (ask, "ask")):
        if p:
            y = Y(p)
            out.append(f'<line x1="{ML}" y1="{y:.1f}" x2="{ML + pw}" y2="{y:.1f}" stroke="{COL[name]}" stroke-dasharray="6,3"/>')
            yy = lab.place(ML + pw + 4, y + (12 if name == "bid" else -4), f"{name} {p:.{_digits(p)}f}")
            out.append(f'<text x="{ML + pw + 4}" y="{yy:.1f}" fill="{COL[name]}" font-weight="bold">{name} {p:.{_digits(p)}f}</text>')

    # legend
    lx, ly = ML + pw + 120, MT + 300
    items = [("rect", COL["demand"], "Demand zone"), ("rect", COL["supply"], "Supply zone"),
             ("rect", COL["inactive"], "Invalidated / expired"), ("cand", COL["base"], "Base candle"),
             ("cand", COL["legout"], "Departure candle"), ("circ", COL["success"], "Retest: success"),
             ("circ", COL["failure"], "Retest: failure")]
    if ov:
        items += [("rect", COL["support"], "Support level"), ("rect", COL["resistance"], "Resistance level"),
                  ("line", COL["bos"], "BOS (close)"), ("line", COL["choch"], "CHoCH (close)"),
                  ("txt", COL["sweep"], "◆ liquidity sweep"), ("tri", COL["swing"], "Swing (external)"),
                  ("rect", COL["setup"], "Confluence area"), ("bar", COL["group"], "Zone group")]
    for k, (kind, col, txt) in enumerate(items):
        y = ly + k * 18
        if kind == "rect":
            out.append(f'<rect x="{lx}" y="{y - 9}" width="14" height="9" fill="{col}" fill-opacity="0.3" stroke="{col}"/>')
        elif kind == "line":
            out.append(f'<line x1="{lx}" y1="{y - 4}" x2="{lx + 14}" y2="{y - 4}" stroke="{col}" stroke-width="2"/>')
        elif kind == "cand":
            out.append(f'<rect x="{lx + 3}" y="{y - 11}" width="8" height="12" fill="white" stroke="{col}" stroke-width="2"/>')
        elif kind == "circ":
            out.append(f'<circle cx="{lx + 7}" cy="{y - 4}" r="4.5" fill="white" stroke="{col}" stroke-width="2"/>')
        elif kind == "tri":
            out.append(f'<polygon points="{lx + 3},{y - 8} {lx + 11},{y - 8} {lx + 7},{y - 1}" fill="{col}"/>')
        elif kind == "bar":
            out.append(f'<rect x="{lx + 3}" y="{y - 11}" width="8" height="12" fill="none" stroke="{col}" stroke-width="2"/>')
        out.append(f'<text x="{lx + 20}" y="{y}" fill="{COL["text"]}" font-size="10">{escape(txt)}</text>')
    out.append("</svg>")
    return "\n".join(out)


def render_html(svg_responsive: str, title: str, panel_html: str) -> str:
    toggles = "".join(f'<label><input type="checkbox" checked data-layer="{k}"> {escape(v)}</label>' for k, v in LAYERS)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>
 body {{ font-family: Segoe UI, Arial, sans-serif; margin: 0; color: #212121; background: #fafafa; }}
 header {{ padding: 10px 16px; background: #fff; border-bottom: 1px solid #ddd; position: sticky; top: 0; z-index: 2; }}
 header label {{ margin-right: 14px; font-size: 13px; white-space: nowrap; }}
 .wrap {{ display: flex; flex-wrap: wrap; gap: 12px; padding: 12px; }}
 .chart {{ flex: 1 1 900px; min-width: 600px; background: #fff; border: 1px solid #ddd; }}
 .panel {{ flex: 0 1 380px; background: #fff; border: 1px solid #ddd; padding: 10px 14px; font-size: 13px; }}
 .panel h3 {{ margin: 8px 0 4px; font-size: 14px; }}
 .panel table {{ border-collapse: collapse; width: 100%; }}
 .panel td {{ border-bottom: 1px solid #eee; padding: 3px 4px; vertical-align: top; }}
 .note {{ color: #666; font-size: 12px; }}
</style></head><body>
<header><b>{escape(title)}</b><br>{toggles}</header>
<div class="wrap"><div class="chart">{svg_responsive}</div><div class="panel">{panel_html}</div></div>
<script>
 document.querySelectorAll('header input[data-layer]').forEach(function(cb) {{
   cb.addEventListener('change', function() {{
     document.querySelectorAll('.layer-' + cb.dataset.layer).forEach(function(g) {{ g.style.display = cb.checked ? '' : 'none'; }});
   }});
 }});
</script></body></html>"""
