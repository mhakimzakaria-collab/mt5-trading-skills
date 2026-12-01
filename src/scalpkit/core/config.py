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


def load_config(config_dir: str | Path | None = None) -> dict[str, Any]:
    d = Path(config_dir) if config_dir else config_dir_default()
    cfg: dict[str, Any] = {"_sources": {}}
    for name in NAMES:
        local_example = d / f"{name}.example.yaml"
        example = local_example if local_example.exists() else PACKAGE_CONFIG_DIR / f"{name}.example.yaml"
        user = d / f"{name}.yaml"
        if not example.exists():
            raise ConfigError(f"missing default configuration {example}")
        base = _read(example)
        merged = _deep_merge(base, _read(user)) if user.exists() else base
        cfg[name] = merged
        cfg["_sources"][name] = {"base": "packaged" if example.parent == PACKAGE_CONFIG_DIR else "local",
                                 "override": user.exists()}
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
