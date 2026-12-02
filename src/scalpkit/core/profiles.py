"""Trading profiles and entry types: two independent configuration dimensions (Phase 4.1).

A profile is a named set of overrides for the engine sections ``setup`` (persistent setup lifecycle),
``plan`` (entry / stop / target / cost thresholds) and ``confluence``, plus a default list of entry types.
Entry types can be overridden independently of the profile (``entry_types`` argument / ``--entry-types``).

  A    original v0.4.0-alpha baseline: NOT a live code path. It is reproducible only from the frozen release
       (git tag v0.4.0-alpha, commit b736480); see docs/trading-profiles.md and scripts/baseline_compare.py.
  A1   corrected conservative (DEFAULT): v0.4.0 rules + the verified Phase 4.1 correctness fixes, persistent
       confirmation, confirmed second-touch pullback entry (SND_CONFIRMED_PULLBACK only).
  B, C research profiles (EXPERIMENTAL): defined in engine.example.yaml under ``profiles``; never the default.

Every profile keeps the structural stop, structural targets, the cost-aware execution checks, the approved
account risk controls, explicit invalidation, closed-candle (no-look-ahead) evidence and single entry.
"""

from __future__ import annotations

import copy

from ..engines.setups import ENTRY_TYPES

SECTIONS = ("setup", "plan", "confluence")


class ProfileError(ValueError):
    pass


def available(cfg: dict) -> list[str]:
    return [k for k in ((cfg["engine"].get("profiles") or {}).keys()) if k != "default"]


def resolve(cfg: dict, profile: str | None = None, entry_types: list[str] | None = None) -> dict:
    """Return a deep copy of cfg with the profile's overrides merged into cfg['engine'] and
    cfg['engine']['profile'] / ['entry_types'] / ['profile_experimental'] set. Idempotent per profile."""
    cfg = copy.deepcopy(cfg)
    eng = cfg["engine"]
    profs = eng.get("profiles") or {}
    name = profile or profs.get("default") or "A1"
    if name == "A":
        raise ProfileError("Profile A (v0.4.0-alpha) is reproducible only from the frozen release tag v0.4.0-alpha; "
                           "use scripts/baseline_compare.py or check out the tag")
    if name not in profs:
        raise ProfileError(f"unknown profile {name!r}; available: {', '.join(available(cfg)) or 'A1'}")
    p = profs[name] or {}
    if eng.get("profile") == name and entry_types is None:
        return cfg
    for sec in SECTIONS:
        over = p.get(sec) or {}
        base = dict(eng.get(sec) or {})
        for k, v in over.items():
            if isinstance(v, dict) and isinstance(base.get(k), dict):
                base[k] = {**base[k], **v}
            else:
                base[k] = v
        eng[sec] = base
    ets = list(entry_types) if entry_types else list(p.get("entry_types") or ["SND_CONFIRMED_PULLBACK"])
    bad = [e for e in ets if e not in ENTRY_TYPES]
    if bad:
        raise ProfileError(f"unknown entry type(s) {bad}; available: {', '.join(ENTRY_TYPES)}")
    eng["profile"] = name
    eng["entry_types"] = ets
    eng["profile_experimental"] = bool(p.get("experimental", False)) or any(
        e != "SND_CONFIRMED_PULLBACK" for e in ets)
    eng["profile_description"] = p.get("description", "")
    return cfg
