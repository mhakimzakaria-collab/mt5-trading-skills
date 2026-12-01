"""Non-destructive grouping of overlapping / nested SND zones, and opposing-zone congestion areas.

Zone records are never modified, merged or deleted: groups only reference zone IDs.

Same-side zones A, B are LINKED when
  gap(A, B) <= link_gap_atr * min(atr_ref_A, atr_ref_B)
where gap = distance between their price intervals (0 if they overlap). Groups = connected components
(union-find, deterministic order by zone_id). Inputs are zones of any timeframe, typically the ACTIVE
ones as of the analysis time (statuses in ``include_statuses``).

Per group:
  envelope     [min low, max high] of all members
  core         intersection of all member intervals if non-empty, else the interval of the anchor
  anchor       member chosen by: highest timeframe rank, then FRESH before TESTED, then higher zone
               score, then newer confirmation, then zone_id
  relations    pairwise OVERLAP / NESTED (one interval inside the other) / ADJACENT (linked, no overlap)
  confluence   number of members and distinct timeframes (one vote per timeframe, not per zone)

Opposing groups (demand vs supply) whose envelopes overlap or lie within link_gap_atr are reported as
CONGESTION areas and are never merged.
"""

from __future__ import annotations

from ..core.hashing import canonical_hash

TF_RANK = {"D1": 6, "H1": 5, "M30": 4, "M15": 3, "M5": 2, "M1": 1}
DEFAULTS = {"link_gap_atr": 0.25, "include_statuses": ["ACTIVE_FRESH", "ACTIVE_TESTED", "EXHAUSTED"]}


def _iv(z):
    f = z["formation"]
    return min(f["proximal"], f["distal"]), max(f["proximal"], f["distal"])


def _gap(a, b):
    (a0, a1), (b0, b1) = a, b
    return max(0.0, max(a0, b0) - min(a1, b1))


def _relation(a, b):
    (a0, a1), (b0, b1) = a, b
    if (a0 >= b0 and a1 <= b1) or (b0 >= a0 and b1 <= a1):
        return "NESTED"
    return "OVERLAP" if _gap(a, b) == 0 else "ADJACENT"


def _anchor_key(z):
    f, lc = z["formation"], z["lifecycle"]
    return (-TF_RANK.get(f["timeframe"], 0), 0 if lc["freshness"] == "FRESH" else 1, -z["score"]["total"],
            -f["confirmation_time_raw"], f["zone_id"])


def group_zones(zones: list[dict], params: dict | None = None) -> dict:
    q = {**DEFAULTS, **(params or {})}
    zs = sorted([z for z in zones if z["lifecycle"]["status"] in q["include_statuses"]],
                key=lambda z: z["formation"]["zone_id"])
    groups_by_side = {}
    for side in ("DEMAND", "SUPPLY"):
        S = [z for z in zs if z["formation"]["side"] == side]
        parent = list(range(len(S)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for i in range(len(S)):
            for j in range(i + 1, len(S)):
                tol = q["link_gap_atr"] * min(S[i]["formation"]["atr_ref"], S[j]["formation"]["atr_ref"])
                if _gap(_iv(S[i]), _iv(S[j])) <= tol:
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[max(ri, rj)] = min(ri, rj)
        comps = {}
        for i in range(len(S)):
            comps.setdefault(find(i), []).append(S[i])
        out = []
        for members in comps.values():
            ivs = [_iv(z) for z in members]
            lo, hi = min(a for a, _ in ivs), max(b for _, b in ivs)
            c0, c1 = max(a for a, _ in ivs), min(b for _, b in ivs)
            anchor = sorted(members, key=_anchor_key)[0]
            core = (c0, c1) if c0 <= c1 else _iv(anchor)
            rel = []
            for i in range(len(members)):
                for j in range(i + 1, len(members)):
                    rel.append({"a": members[i]["formation"]["zone_id"], "b": members[j]["formation"]["zone_id"],
                                "relation": _relation(ivs[i], ivs[j])})
            ids = sorted(z["formation"]["zone_id"] for z in members)
            tfs = sorted({z["formation"]["timeframe"] for z in members}, key=lambda t: -TF_RANK.get(t, 0))
            out.append({
                "group_id": f"G-{side[0]}-{canonical_hash(ids)[:10]}",
                "side": side,
                "member_zone_ids": ids,
                "members": [{"zone_id": z["formation"]["zone_id"], "timeframe": z["formation"]["timeframe"],
                             "pattern": z["formation"]["pattern"], "status": z["lifecycle"]["status"],
                             "freshness": z["lifecycle"]["freshness"], "score": z["score"]["total"],
                             "proximal": z["formation"]["proximal"], "distal": z["formation"]["distal"],
                             "departure_gap": (z["formation"].get("departure_gap") or {}).get("classification")}
                            for z in sorted(members, key=_anchor_key)],
                "anchor_zone_id": anchor["formation"]["zone_id"],
                "envelope": {"low": lo, "high": hi},
                "core": {"low": core[0], "high": core[1], "basis": "intersection" if c0 <= c1 else "anchor_zone"},
                "proximal": hi if side == "DEMAND" else lo,   # outer edge price meets first
                "distal": lo if side == "DEMAND" else hi,
                "relations": rel,
                "timeframes": tfs,
                "confluence_count": len(tfs),  # one vote per timeframe (no double counting of nested zones)
                "best_score": max(z["score"]["total"] for z in members),
                "atr_ref_min": min(z["formation"]["atr_ref"] for z in members),
            })
        groups_by_side[side] = sorted(out, key=lambda g: g["envelope"]["low"])
    congestion = []
    for d in groups_by_side["DEMAND"]:
        for s in groups_by_side["SUPPLY"]:
            tol = q["link_gap_atr"] * min(d["atr_ref_min"], s["atr_ref_min"])
            g = _gap((d["envelope"]["low"], d["envelope"]["high"]), (s["envelope"]["low"], s["envelope"]["high"]))
            if g <= tol:
                congestion.append({"demand_group": d["group_id"], "supply_group": s["group_id"],
                                   "low": max(d["envelope"]["low"], s["envelope"]["low"]) if g == 0 else min(d["envelope"]["high"], s["envelope"]["high"]),
                                   "high": min(d["envelope"]["high"], s["envelope"]["high"]) if g == 0 else max(d["envelope"]["low"], s["envelope"]["low"]),
                                   "kind": "OVERLAPPING_OPPOSING_ZONES" if g == 0 else "ADJACENT_OPPOSING_ZONES",
                                   "note": "conflict / congestion area; opposing zones are never merged"})
    return {"groups": groups_by_side["DEMAND"] + groups_by_side["SUPPLY"], "congestion": congestion,
            "params": q}
