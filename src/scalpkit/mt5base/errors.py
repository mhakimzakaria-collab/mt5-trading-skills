# Derived from mt5-gdrive (same maintainer; MIT), commit b77e6f9, file src/mt5_gdrive/errors.py.
# Modifications for MASI: kept only the MT5 exception hierarchy (no Drive, lock or validation-gate errors).
# See THIRD_PARTY_NOTICES.md.
"""Exceptions for read-only MT5 access."""


class MT5BaseError(Exception):
    exit_code = 1


class ConfigError(MT5BaseError):
    exit_code = 2


class MT5Error(MT5BaseError):
    exit_code = 3


class MT5ConnectionError(MT5Error):
    pass


class SymbolNotFoundError(MT5Error):
    pass


class ReadOnlyViolation(MT5Error):
    """Raised if code attempts to call a non-allow-listed (e.g. trading) function on the MT5 module."""
