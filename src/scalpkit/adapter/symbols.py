"""Deterministic broker-symbol resolution. Never guesses: ties are reported as AMBIGUOUS."""

from __future__ import annotations

RESOLVED, NOT_FOUND, AMBIGUOUS = "RESOLVED", "NOT_FOUND", "AMBIGUOUS"


def _uniq(seq):
    out = []
    for x in seq:
        if x not in out:
            out.append(x)
    return out


def resolve_one(entry: dict, broker_names: list[str], suffixes: list[str], overrides: dict) -> dict:
    canonical = str(entry["canonical"]).strip()
    aliases = [str(a).strip() for a in (entry.get("aliases") or []) if str(a).strip()]
    roots = _uniq([canonical] + aliases)
    res = {"canonical": canonical, "asset_class": entry.get("class"), "status": NOT_FOUND,
           "broker_symbol": None, "method": None, "candidates": []}
    names = list(broker_names)
    name_set = set(names)

    ov = (overrides or {}).get(canonical)
    if ov:
        if ov in name_set:
            res.update(status=RESOLVED, broker_symbol=ov, method="override")
        else:
            res.update(method="override_not_found", candidates=[ov])
        return res

    if canonical in name_set:
        res.update(status=RESOLVED, broker_symbol=canonical, method="exact")
        return res

    upper: dict[str, list[str]] = {}
    for n in names:
        upper.setdefault(n.upper(), []).append(n)

    def ci(root):
        return upper.get(root.upper(), [])

    hits = ci(canonical)
    if len(hits) == 1:
        res.update(status=RESOLVED, broker_symbol=hits[0], method="case_insensitive")
        return res
    alias_hits = _uniq([h for a in aliases for h in ci(a)])
    if len(alias_hits) == 1:
        res.update(status=RESOLVED, broker_symbol=alias_hits[0], method="alias")
        return res
    if len(alias_hits) > 1 or len(hits) > 1:
        res.update(status=AMBIGUOUS, method="alias", candidates=sorted(_uniq(hits + alias_hits)))
        return res

    sfx = {s.lower() for s in suffixes}
    suffix_hits = []
    for n in names:
        nu = n.upper()
        for r in roots:
            ru = r.upper()
            if nu.startswith(ru) and len(nu) > len(ru) and n[len(r):].lower() in sfx:
                suffix_hits.append(n)
                break
    suffix_hits = _uniq(suffix_hits)
    if len(suffix_hits) == 1:
        res.update(status=RESOLVED, broker_symbol=suffix_hits[0], method="suffix")
    elif suffix_hits:
        res.update(status=AMBIGUOUS, method="suffix", candidates=sorted(suffix_hits))
    return res


def resolve_universe(universe_cfg: dict, broker_names: list[str]) -> list[dict]:
    suffixes = universe_cfg.get("known_suffixes") or []
    overrides = universe_cfg.get("broker_symbol_overrides") or {}
    return [resolve_one(e, broker_names, suffixes, overrides) for e in universe_cfg.get("symbols", [])]
