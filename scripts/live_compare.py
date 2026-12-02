"""Sanitized comparison of MASI `scalp --json` outputs (profiles x modes on ONE saved snapshot).

Usage:  python scripts/live_compare.py <dir-with-scalp_*.json> <out.md> [--previous <earlier-dir>]
Input files are named scalp_<PROFILE>_<mode>.json (e.g. scalp_A1_intelligence.json). With --previous, the
consecutive-scan continuity check compares against an earlier scan of the same profiles and modes (a setup that
ended must never come back; see docs/live-validation-runbook.md).

Sanitizing: only whitelisted technical fields are copied. Account blocks, balances, equity, free margin,
money / lot amounts, broker server / company, masked login, run ids and file paths are never read into the
report. A final scan rejects the report if anything that looks like an e-mail, a Windows / home path or a long
digit run (account-number-like) slipped through.
Read-only: this script only reads JSON files; it never imports MetaTrader5.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

TERMINAL = ("CONSUMED", "EXPIRED", "INVALIDATED")
PLAN_FIELDS = ("entry_type", "setup_state", "lifecycle_state", "opportunity_class", "technical_status",
               "direction", "primary_reason")
FORBIDDEN = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "e-mail address"),
    (re.compile(r"\b[A-Za-z]:\\"), "Windows path"),
    (re.compile(r"(?i)\\users\\|/home/|/users/"), "user directory path"),
    (re.compile(r"\b\d{7,}\b"), "long digit run (account-number-like)"),
]


def _load(d: Path) -> dict:
    out = {}
    for f in sorted(d.glob("scalp_*_*.json")):
        _, prof, mode = f.stem.split("_", 2)
        out[(prof, mode)] = json.loads(f.read_text(encoding="utf-8-sig"))
    if not out:
        raise SystemExit(f"no scalp_<PROFILE>_<mode>.json files in {d}")
    return out


def _plan_row(p: dict) -> dict:
    r = {k: p.get(k) for k in PLAN_FIELDS}
    s = p.get("setup") or {}
    r["setup_id"] = (str(p.get("setup_id"))[:12] if p.get("setup_id") else None)
    r["touches"] = s.get("distinct_touch_count")
    r["duplicate_of"] = str(p["duplicate_of"])[:12] if p.get("duplicate_of") else None
    r["order"] = (p.get("entry") or {}).get("type")
    r["technical_rejections"] = sorted(p.get("technical_rejections") or [])
    r["execution_rejections"] = sorted(p.get("execution_rejections") or [])
    r["account_rejections"] = sorted(p.get("account_rejections") or [])
    r["account_warnings"] = sorted(p.get("account_warnings") or [])
    r["account_limitations"] = sorted(p.get("account_limitations") or [])
    r["checks_failed"] = sorted(c if isinstance(c, str) else c.get("filter", "?") for c in (p.get("checks_failed") or []))
    cs = (p.get("costs") or {}).get("cost_share_of_sl")
    r["cost_share_of_sl"] = round(cs, 3) if isinstance(cs, (int, float)) else None
    t = (p.get("targets") or [{}])[0] if p.get("targets") else {}
    r["rr_net_t1"] = t.get("rr_net_est")
    return r


def _fmt(v) -> str:
    if v in (None, [], ""):
        return "-"
    if isinstance(v, list):
        return ", ".join(map(str, v))
    return str(v).replace("|", "/")


def build(runs: dict) -> str:
    keys = sorted(runs)
    snap_hashes = {runs[k].get("snapshot_hash") for k in keys}
    L = ["# MASI Phase 4.1 live comparison (sanitized)", "",
         "Read-only analysis of ONE saved market snapshot. No orders were placed, modified or cancelled.",
         "Scores are rankings, not probabilities. This report is evidence for review, not a validation verdict.", ""]
    L.append(f"- Snapshot hash(es): {', '.join(str(h)[:16] for h in snap_hashes)}"
             + ("" if len(snap_hashes) == 1 else "  **WARNING: runs used different snapshots**"))
    L.append(f"- Runs: {', '.join(f'{p}/{m}' for p, m in keys)}")
    L.append("")
    L += ["## Totals per run", "",
          "| profile | mode | entry types | experimental | symbols | plans | technically valid | entry ready | account eligible |",
          "|---|---|---|---|---|---|---|---|---|"]
    for k in keys:
        r = runs[k]
        t = r.get("totals") or {}
        L.append(f"| {k[0]} | {r.get('mode')} | {_fmt(r.get('entry_types'))} | {r.get('profile_experimental')} | "
                 f"{t.get('symbols')} | {t.get('plans')} | {t.get('technically_valid')} | {t.get('entry_ready')} | "
                 f"{t.get('account_eligible')} |")
    L += ["", "## Opportunity funnel (candidates by class)", ""]
    classes = sorted({c for k in keys for c in ((runs[k].get("funnel") or {}).get("candidates_by_class") or {})})
    L.append("| class | " + " | ".join(f"{p}/{m}" for p, m in keys) + " |")
    L.append("|---|" + "---|" * len(keys))
    for c in classes:
        L.append(f"| {c} | " + " | ".join(str(((runs[k].get('funnel') or {}).get('candidates_by_class') or {}).get(c, 0))
                                         for k in keys) + " |")
    L += ["", "## Failed checks (every overlap counted)", ""]
    fc = sorted({c for k in keys for c in ((runs[k].get("funnel") or {}).get("failed_checks") or {})})
    L.append("| check | " + " | ".join(f"{p}/{m}" for p, m in keys) + " |")
    L.append("|---|" + "---|" * len(keys))
    for c in fc:
        L.append(f"| {c} | " + " | ".join(str(((runs[k].get('funnel') or {}).get('failed_checks') or {}).get(c, 0))
                                         for k in keys) + " |")
    # per symbol
    syms = sorted({s["canonical"] for k in keys for s in runs[k].get("symbols") or []})
    L += ["", "## Per symbol", ""]
    dup_notes, walk_notes = [], []
    for sym in syms:
        L += [f"### {sym}", ""]
        L.append("| profile/mode | status | decision | type | setup | dup of | setup_state | lifecycle | class | order | dir | touches "
                 "| tech rej | exec rej | acct rej | acct warn | acct limit | failed checks | cost/SL | netRR1 | primary reason |")
        L.append("|" + "---|" * 21)
        for k in keys:
            e = next((s for s in runs[k].get("symbols") or [] if s["canonical"] == sym), None)
            if e is None:
                L.append(f"| {k[0]}/{k[1]} | (absent) |" + " |" * 19)
                continue
            dec = e.get("decision")
            decs = (dec.get("action") or dec.get("direction") or dec.get("state")) if isinstance(dec, dict) else dec
            plans = e.get("plans") or []
            if not plans:
                L.append(f"| {k[0]}/{k[1]} | {e.get('status')} | {_fmt(decs)} | - | - | - | - | - | - | - | - | - | - | - | - "
                         f"| - | - | - | - | - | {_fmt((e.get('diagnostics') or {}).get('primary_reason'))} |")
            ready = Counter()
            for p in plans:
                r = _plan_row(p)
                if r["lifecycle_state"] == "ENTRY_READY" and not p.get("duplicate_of"):
                    ready[(tuple(sorted((p.get("setup") or {}).get("member_zone_ids") or [p.get("group_id")])))] += 1
                L.append(f"| {k[0]}/{k[1]} | {e.get('status')} | {_fmt(decs)} | {_fmt(r['entry_type'])} | {_fmt(r['setup_id'])} "
                         f"| {_fmt(r['duplicate_of'])} "
                         f"| {_fmt(r['setup_state'])} | {_fmt(r['lifecycle_state'])} | {_fmt(r['opportunity_class'])} "
                         f"| {_fmt(r['order'])} | {_fmt(r['direction'])} | {_fmt(r['touches'])} "
                         f"| {_fmt(r['technical_rejections'])} | {_fmt(r['execution_rejections'])} "
                         f"| {_fmt(r['account_rejections'])} | {_fmt(r['account_warnings'])} "
                         f"| {_fmt(r['account_limitations'])} | {_fmt(r['checks_failed'])} | {_fmt(r['cost_share_of_sl'])} "
                         f"| {_fmt(r['rr_net_t1'])} | {_fmt(r['primary_reason'])} |")
            for z, n in ready.items():
                if n > 1:
                    dup_notes.append(f"{sym} {k[0]}/{k[1]}: {n} ENTRY_READY plans on the same zone group")
            if e.get("setup_walk_note"):
                walk_notes.append(f"{sym} {k[0]}/{k[1]}: {e['setup_walk_note']}")
        L.append("")
    L += ["## Same-zone multiple ENTRY_READY (cross-entry-type duplicate check)", "",
          "Plans marked 'dup of' fail DUPLICATE_OPPORTUNITY and are not counted. Expected: none, for every profile.", ""]
    L += [f"- {n}" for n in dup_notes] or ["- none observed in this snapshot"]
    dups = sum(1 for k in keys for e in runs[k].get("symbols") or [] for p in e.get("plans") or [] if p.get("duplicate_of"))
    L += ["", f"- plans marked as cross-entry-type duplicates: {dups}", ""]
    L += ["## Setup-walk disclosures (history truncated / walk timeframe fallback)", ""]
    L += [f"- {n}" for n in walk_notes] or ["- none"]
    L += ["", "## Mode consistency (technical layer must not depend on the mode)", ""]
    incons = []
    for prof in sorted({p for p, _ in keys}):
        a, b = runs.get((prof, "intelligence")), runs.get((prof, "account"))
        if not (a and b):
            continue
        for sym in syms:
            ea = next((s for s in a.get("symbols") or [] if s["canonical"] == sym), {}) or {}
            eb = next((s for s in b.get("symbols") or [] if s["canonical"] == sym), {}) or {}
            ta = sorted((str(p.get("setup_id")), p.get("setup_state"), tuple(sorted(p.get("technical_rejections") or [])))
                        for p in ea.get("plans") or [])
            tb = sorted((str(p.get("setup_id")), p.get("setup_state"), tuple(sorted(p.get("technical_rejections") or [])))
                        for p in eb.get("plans") or [])
            if ta != tb:
                incons.append(f"{prof} {sym}: technical setups differ between modes")
    L += [f"- {x}" for x in incons] or ["- technical setups identical between modes for every profile and symbol"]
    L.append("")
    return "\n".join(L)


def continuity(prev: dict, cur: dict) -> list[str]:
    """Consecutive scans: a setup that ended (CONSUMED / EXPIRED / INVALIDATED) must not reappear in a live state."""
    L = ["", "## Consecutive-scan continuity", ""]
    snaps = ({str(r.get("snapshot_hash"))[:16] for r in prev.values()}, {str(r.get("snapshot_hash"))[:16] for r in cur.values()})
    L.append(f"- previous snapshot(s): {', '.join(sorted(snaps[0]))}; current: {', '.join(sorted(snaps[1]))}")
    bad, kept, new_on_consumed = [], 0, []
    for k in sorted(set(prev) & set(cur)):
        before, ended, zones_done = {}, set(), {}
        for e in prev[k].get("symbols") or []:
            for p in e.get("plans") or []:
                sid = p.get("setup_id")
                if not sid:
                    continue
                before[(e["canonical"], sid)] = p.get("setup_state")
                if p.get("setup_state") in TERMINAL:
                    ended.add((e["canonical"], sid))
                    if p.get("setup_state") == "CONSUMED":
                        for z in (p.get("setup") or {}).get("member_zone_ids") or []:
                            zones_done[(e["canonical"], z)] = sid
        for e in cur[k].get("symbols") or []:
            for p in e.get("plans") or []:
                sid, st = p.get("setup_id"), p.get("setup_state")
                if not sid:
                    continue
                key = (e["canonical"], sid)
                if key in ended and st not in TERMINAL:
                    bad.append(f"{k[0]}/{k[1]} {e['canonical']}: setup {str(sid)[:12]} was {before[key]} and is now {st}")
                elif key in before and before[key] not in TERMINAL:
                    kept += 1
                if key not in before and st not in TERMINAL:
                    hit = {zones_done[(e["canonical"], z)] for z in (p.get("setup") or {}).get("member_zone_ids") or []
                           if (e["canonical"], z) in zones_done}
                    if hit:
                        new_on_consumed.append(f"{k[0]}/{k[1]} {e['canonical']}: new setup {str(sid)[:12]} ({st}) shares zones "
                                               f"with consumed {', '.join(str(h)[:12] for h in sorted(hit))}: check that "
                                               "price re-armed (moved away by rearm_atr) between the scans")
    L.append(f"- live setups that kept their ID: {kept}")
    L += ["", "Resurrections (must be none):", ""] + ([f"- **{b}**" for b in bad] or ["- none"])
    L += ["", "New setups on zones of a consumed setup (review, not automatically wrong):", ""]
    L += [f"- {n}" for n in new_on_consumed] or ["- none"]
    L.append("")
    return L


def scan(text: str) -> list[str]:
    return [f"{why}: {m.group(0)!r}" for rx, why in FORBIDDEN for m in rx.finditer(text)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="sanitized comparison of masi scalp --json outputs (read-only)")
    ap.add_argument("runs_dir")
    ap.add_argument("out")
    ap.add_argument("--previous", help="directory with an earlier scan (consecutive-scan continuity check)")
    a = ap.parse_args(argv)
    cur = _load(Path(a.runs_dir))
    report = build(cur)
    if a.previous:
        report += "\n".join(continuity(_load(Path(a.previous)), cur)) + "\n"
    bad = scan(report)
    if bad:
        print("REFUSED: possible private data in the report; nothing written:\n  " + "\n  ".join(bad[:20]))
        return 1
    Path(a.out).write_text(report, encoding="utf-8")
    print(f"sanitized report written: {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
