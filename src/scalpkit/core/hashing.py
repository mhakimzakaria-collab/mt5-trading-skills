"""Canonical JSON + SHA-256, so identical inputs always give identical hashes."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any


def _norm(o: Any) -> Any:
    if isinstance(o, float):
        if math.isnan(o) or math.isinf(o):
            return None
        return o
    if isinstance(o, dict):
        return {str(k): _norm(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_norm(v) for v in o]
    if hasattr(o, "item") and callable(o.item):  # numpy scalars
        return _norm(o.item())
    return o


def canonical_json(obj: Any) -> str:
    return json.dumps(_norm(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def canonical_hash(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def to_jsonable(obj: Any) -> Any:
    return _norm(obj)
