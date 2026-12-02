"""Research integrity (Phase 4.1 corrective checkpoint, H-2 and M-1).

DATASET FINGERPRINT  deterministic content hash of the candles a replay uses: per symbol, per timeframe, a
  SHA-256 of the canonical candle rows. It depends only on the data, never on file paths, run ids, output
  directories or configuration names.

CHECKPOINT FINGERPRINT  everything that can change a per-step replay record: dataset content, code (package
  version + a hash of every scalpkit source file), the effective engine / risk configuration after profile
  resolution and overrides, profile and entry types, execution assumptions, replay settings (warm-up,
  stride, window, lookback), split fractions and the checkpoint schema version. A checkpoint is resumed only
  when every component matches; otherwise it is refused with the list of differing components.

HOLDOUT REGISTRY  one shared JSON file per user, outside the repository and independent of output directory,
  checkpoint location, configuration name or experiment name:
      $MASI_HOLDOUT_REGISTRY  if set, else  ~/.masi/research/holdout_registry.json
  The first unlock of a holdout records (frozen configuration hash, per-symbol data fingerprints, holdout
  period). A later unlock with a DIFFERENT frozen configuration is refused when it shares a symbol whose
  holdout period overlaps a recorded one (for synthetic data: only when the candle content is also identical,
  because synthetic seeds share symbol names and timestamps). The same frozen configuration may look again.
  Updates are atomic: an exclusive lock file (O_CREAT | O_EXCL) serialises read-modify-write, and the
  registry is replaced with os.replace, so concurrent unlocks cannot both succeed.
  LIMITATION: this is a research-governance safeguard against ACCIDENTAL holdout reuse, not a tamper-proof
  security boundary. Deleting or editing the registry file (or pointing MASI_HOLDOUT_REGISTRY elsewhere)
  defeats it; the report always states which registry was used.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import time
from pathlib import Path

from ..core.hashing import canonical_hash

CHECKPOINT_SCHEMA = 2
REPORT_ONLY_KEYS = ("workers", "checkpoint", "unlock_holdout", "benchmark", "bootstrap",
                    "name", "experiment", "label", "notes")          # run mechanics, reporting and naming only


# ----------------------------------------------------------------------------- fingerprints
def dataset_fingerprint(snap: dict, symbols: list[str] | None = None) -> dict:
    """{"content_hash", "symbols": {canonical: {"broker_symbol", "timeframes": {tf: {"rows", "first", "last",
    "hash"}}, "hash"}}} for the symbols a replay uses."""
    want = {s.upper() for s in symbols} if symbols else None
    out = {}
    for e in snap.get("symbols", []):
        b = e.get("broker_symbol")
        if (want and e["canonical"].upper() not in want) or not b or b not in snap.get("candles", {}):
            continue
        tfs = {}
        for tf, rows in sorted((snap["candles"][b] or {}).items()):
            if not rows:
                continue
            tfs[tf] = {"rows": len(rows), "first": int(rows[0][0]), "last": int(rows[-1][0]), "hash": canonical_hash(rows)}
        out[e["canonical"]] = {"broker_symbol": b, "timeframes": tfs,
                               "hash": canonical_hash({tf: v["hash"] for tf, v in tfs.items()})}
    return {"content_hash": canonical_hash({k: v["hash"] for k, v in sorted(out.items())}), "symbols": out}


_CODE: dict = {}


def code_fingerprint() -> dict:
    """Package version + SHA-256 over every scalpkit source file (relative path + bytes), computed once."""
    if not _CODE:
        import hashlib

        from .. import __version__

        root = Path(__file__).resolve().parents[1]
        h = hashlib.sha256()
        files = sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)
        for p in files:
            h.update(p.relative_to(root).as_posix().encode())
            h.update(b"\0")
            h.update(p.read_bytes())
            h.update(b"\0")
        _CODE.update(version=__version__, source_hash=h.hexdigest(), files=len(files))
    return dict(_CODE)


def frozen_config_hash(rc: dict) -> str:
    """Configuration identity for the holdout: everything except report-only / run-mechanics keys."""
    return canonical_hash({k: v for k, v in rc.items() if k not in REPORT_ONLY_KEYS})


def checkpoint_fingerprint(rc: dict, cfg: dict, dataset: dict) -> dict:
    eff = {k: cfg[k] for k in sorted(cfg) if not k.startswith("_")}
    comp = {
        "schema_version": CHECKPOINT_SCHEMA,
        "dataset_content_hash": dataset["content_hash"],
        "code": code_fingerprint(),
        "effective_config_hash": canonical_hash(eff),
        "profile": cfg["engine"].get("profile"),
        "entry_types": list(cfg["engine"].get("entry_types") or []),
        "execution": {k: rc.get(k) for k in ("mode", "risk_scenario", "fill", "cost_scenarios", "slippage_spread_fraction")},
        "replay": {k: rc.get(k) for k in ("provider", "symbols", "warmup_bars", "stride_bars", "start_time_raw",
                                          "end_time_raw", "lookback", "engine_overrides")},
        "splits": rc.get("splits"),
    }
    return {"hash": canonical_hash(comp), "components": comp}


def fingerprint_diff(old: dict | None, new: dict) -> list[str]:
    if not old or "components" not in (old or {}):
        return ["checkpoint has no fingerprint (written by an older version / schema)"]
    a, b = old["components"], new["components"]
    return [k for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]


# ----------------------------------------------------------------------------- holdout registry
def registry_path() -> Path:
    env = os.environ.get("MASI_HOLDOUT_REGISTRY")
    return Path(env) if env else Path.home() / ".masi" / "research" / "holdout_registry.json"


class _Lock:
    """Exclusive inter-process lock: a lock file created with O_CREAT | O_EXCL. A lock older than
    ``stale_seconds`` (crashed process) is broken."""

    def __init__(self, path: Path, timeout: float = 30.0, stale_seconds: float = 120.0):
        self.path, self.timeout, self.stale = path, timeout, stale_seconds
        self.fd = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, str(os.getpid()).encode())
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > self.stale:
                        self.path.unlink(missing_ok=True)
                        continue
                except FileNotFoundError:
                    continue
                if time.monotonic() - t0 > self.timeout:
                    raise TimeoutError(f"holdout registry is locked by another process: {self.path}")
                time.sleep(0.02)

    def __exit__(self, *exc):
        if self.fd is not None:
            os.close(self.fd)
        self.path.unlink(missing_ok=True)


def _read(path: Path) -> dict:
    if not path.exists():
        return {"schema": 1, "entries": []}
    return json.loads(path.read_text(encoding="utf-8"))


def _write_atomic(path: Path, data: dict) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def _conflicts(entry: dict, prev: dict) -> list[str]:
    out = []
    for sym, s in entry["symbols"].items():
        p = prev["symbols"].get(sym)
        if not p:
            continue
        overlap = max(s["holdout_start"], p["holdout_start"]) <= min(s["holdout_end"], p["holdout_end"])
        if not overlap:
            continue
        if entry["synthetic"] and prev.get("synthetic") and s["data_hash"] != p["data_hash"]:
            continue                       # different synthetic series that merely share names and timestamps
        out.append(sym)
    return out


def holdout_unlock(rc: dict, dataset: dict, bounds: list, path: Path | None = None) -> tuple[bool, str, dict]:
    """Register / check a holdout unlock. Returns (allowed, explanation, record)."""
    path = path or registry_path()
    hold = next((b for b in bounds if b[0] == "holdout"), None)
    if hold is None:
        return False, "no holdout period in this replay", {}
    fh = frozen_config_hash(rc)
    entry = {"frozen_config_hash": fh, "dataset_content_hash": dataset["content_hash"],
             "synthetic": rc.get("provider") == "synthetic", "profile": rc.get("profile"),
             "symbols": {sym: {"data_hash": v["hash"], "timeframes": sorted(v["timeframes"]),
                               "holdout_start": int(hold[1]), "holdout_end": int(hold[2])}
                         for sym, v in dataset["symbols"].items()}}
    with _Lock(path.with_name(path.name + ".lock")):
        reg = _read(path)
        for prev in reg["entries"]:
            clash = _conflicts(entry, prev)
            if not clash:
                continue
            if prev["frozen_config_hash"] == fh:
                return True, f"holdout unlocked again for the same frozen configuration (registry {path})", prev
            return False, (f"holdout for {', '.join(clash)} was already unlocked by a different frozen configuration "
                           f"({prev['frozen_config_hash'][:12]}, {prev.get('unlocked_at_utc')}): refused, no tuning on "
                           f"holdout (registry {path})"), prev
        entry["unlocked_at_utc"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        reg["entries"].append(entry)
        _write_atomic(path, reg)
    return True, f"holdout unlocked for the first time; recorded in the registry {path}", entry
