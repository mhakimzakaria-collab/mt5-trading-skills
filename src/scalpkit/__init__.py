"""scalpkit: read-only, deterministic MT5 multi-asset scalping analysis engine.

SAFETY: this package never places, modifies or closes orders. All MetaTrader5
access goes through ``scalpkit.adapter.mt5_readonly.ReadOnlyMT5Plus``.
"""

__version__ = "0.4.0a0"
ENGINE_PHASE = 4
MT5BASE_SOURCE_COMMIT = "b77e6f90511f00b77b7ca66fccd1925edb276500"  # provenance of scalpkit.mt5base (see THIRD_PARTY_NOTICES.md)
