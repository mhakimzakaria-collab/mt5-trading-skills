"""Config loading.

Defaults ship INSIDE the package (``scalpkit/data/config/<name>.example.yaml``), so a pip-installed
MASI works without a source checkout. Local overrides are optional:

  config directory = ``--config-dir`` argument, else env ``MASI_CONFIG_DIR``, else ``./config``
  for each of engine / universe / risk:
      base     = <config dir>/<name>.example.yaml if present, else the packaged default
      override = <config dir>/<name>.yaml if present (deep-merged over the base; gitignored)

``python -m scalpkit init-config`` copies the packaged defaults into ./config for editing.
Runtime folders (runs/, state/) resolve relative to env ``MASI_HOME`` if set, else the current
working directory; absolute paths in the config are used as given.
"""

from __future__ import annotations

import copy
import os
import shutil
from pathlib import Path
from typing import Any

import yaml

from .hashing import canonical_hash

PACKAGE_CONFIG_DIR = Path(__file__).resolve().parents[1] / "data" / "config"
NAMES = ("engine", "universe", "risk")


def config_dir_default() -> Path:
    env = os.environ.get("MASI_CONFIG_DIR")
    return Path(env) if env else Path.cwd() / "config"


def home_dir() -> Path:
    env = os.environ.get("MASI_HOME")
    return Path(env) if env else Path.cwd()


class ConfigError(Exception):
    pass


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _read(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be a mapping")
    return data


# Deprecated settings: (section, *path) -> migration advice. They are never mapped silently.
DEPRECATED = {
    ("engine", "plan", "max_chase_atr"): (
        "plan.max_chase_atr is deprecated since Phase 4.1 and has no effect on entries: the pending-pullback limit "
        "distance is setup.pullback_limit_max_atr (default 1.0 ATR; null = unbounded), and confluence.max_chase_atr "
        "only labels the confluence entry_window. Move your value to setup.pullback_limit_max_atr in "
        "config/engine.yaml and remove plan.max_chase_atr."),
}


def _missing_keys(packaged: dict, local: dict, depth: int = 2, prefix: str = "") -> list[str]:
    out = []
    for k, v in packaged.items():
        if k not in local:
            out.append(prefix + k)
        elif depth > 1 and isinstance(v, dict) and isinstance(local.get(k), dict):
            out += _missing_keys(v, local[k], depth - 1, prefix + k + ".")
    return out


def _check_local_example(name: str, path: Path, local: dict, packaged: dict) -> None:
    """A local <name>.example.yaml REPLACES the packaged defaults as the base. A copy made by an older version
    (different config_schema) would hide every newer setting, so it is refused with migration steps. User files
    are never modified."""
    want, have = packaged.get("config_schema"), local.get("config_schema")
    if have == want:
        return
    miss = _missing_keys(packaged, local)
    raise ConfigError(
        f"{path} is an out-of-date copy of the packaged defaults (config_schema {have or '1 (v0.4.0)'}; this version "
        f"expects {want}). Because it takes precedence over the packaged defaults, newer settings would be missing"
        + (f" ({', '.join(miss[:12])}{', ...' if len(miss) > 12 else ''})" if miss else "") + ". Nothing was changed. "
        f"To migrate: (1) put only the settings you changed into {path.parent / (name + '.yaml')} (deep-merged over "
        f"the defaults; list just those keys); (2) move the old copy aside, e.g. rename it to {name}.example.v1.yaml, "
        f"or delete it; (3) optional: 'masi init-config --force' writes fresh reference copies.")


def _deprecations(name: str, user: dict) -> list[str]:
    out = []
    for (sec, *path), msg in DEPRECATED.items():
        if sec != name:
            continue
        node = user
        for k in path:
            node = node.get(k) if isinstance(node, dict) else None
            if node is None:
                break
        else:
            out.append(msg)
    return out


def load_config(config_dir: str | Path | None = None) -> dict[str, Any]:
    d = Path(config_dir) if config_dir else config_dir_default()
    cfg: dict[str, Any] = {"_sources": {}, "_warnings": []}
    for name in NAMES:
        local_example = d / f"{name}.example.yaml"
        packaged = PACKAGE_CONFIG_DIR / f"{name}.example.yaml"
        example = local_example if local_example.exists() else packaged
        user = d / f"{name}.yaml"
        if not example.exists():
            raise ConfigError(f"missing default configuration {example}")
        base = _read(example)
        if example != packaged:
            _check_local_example(name, local_example, base, _read(packaged))
        over = _read(user) if user.exists() else {}
        if over.get("config_schema") not in (None, base.get("config_schema")):
            raise ConfigError(f"{user}: config_schema {over.get('config_schema')} does not match the defaults "
                              f"({base.get('config_schema')}); remove config_schema from your override file")
        cfg["_warnings"] += [f"{user}: {m}" for m in _deprecations(name, over)]
        merged = _deep_merge(base, over) if user.exists() else base
        cfg[name] = merged
        cfg["_sources"][name] = {"base": "packaged" if example == packaged else "local", "override": user.exists()}
    validate(cfg)
    cfg["_hash"] = canonical_hash({k: cfg[k] for k in NAMES})
    return cfg


def init_config(target: str | Path | None = None, force: bool = False) -> list[str]:
    """Copy the packaged default configuration files into ``target`` (default ./config)."""
    t = Path(target) if target else Path.cwd() / "config"
    t.mkdir(parents=True, exist_ok=True)
    written = []
    for name in NAMES:
        src = PACKAGE_CONFIG_DIR / f"{name}.example.yaml"
        dst = t / f"{name}.example.yaml"
        if dst.exists() and not force:
            continue
        shutil.copyfile(src, dst)
        written.append(str(dst))
    return written


def validate(cfg: dict) -> None:
    errors = []
    syms = cfg["universe"].get("symbols") or []
    if not syms:
        errors.append("universe.symbols is empty")
    seen = set()
    for s in syms:
        c = str(s.get("canonical", "")).strip()
        if not c:
            errors.append(f"universe entry without canonical: {s}")
        if c.upper() in seen:
            errors.append(f"duplicate canonical {c}")
        seen.add(c.upper())
    risk = cfg["risk"]
    if float(risk.get("risk_cap_pct", 0)) <= 0:
        errors.append("risk.risk_cap_pct must be > 0")
    if float(risk.get("fixed_lot", 0)) <= 0:
        errors.append("risk.fixed_lot must be > 0")
    tfs = cfg["engine"].get("candles", {}).get("timeframes", [])
    for tf in tfs:
        if tf not in ("D1", "H1", "M30", "M15", "M5", "M1"):
            errors.append(f"unsupported timeframe {tf}")
    if errors:
        raise ConfigError("; ".join(errors))


def resolve_path(p: str | Path) -> Path:
    p = Path(p)
    return p if p.is_absolute() else home_dir() / p
