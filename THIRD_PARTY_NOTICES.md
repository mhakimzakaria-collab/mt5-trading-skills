# Third-party and provenance notices

## Included code: `src/scalpkit/mt5base/`

The modules in `src/scalpkit/mt5base/` are derived from **mt5-gdrive**, a read-only MetaTrader 5 data pipeline created by the **same maintainer** (`mhakimzakaria-collab`). Its package metadata declares the MIT license. They are included here under MIT (see `LICENSE`), with the following provenance:

| MASI module | Derived from (mt5-gdrive, commit `b77e6f9`) | Changes |
|---|---|---|
| `mt5base/client.py` | `src/mt5_gdrive/mt5_client.py` | login/password branch removed (MASI never authenticates); import paths; message wording |
| `mt5base/timezones.py` | `src/mt5_gdrive/timezones.py` | `resolve_policy` and CSV time-column helpers removed (unused); import paths |
| `mt5base/frames.py` | `src/mt5_gdrive/storage.py` | only the rate-frame conversion and atomic text writes kept |
| `mt5base/util.py` | `src/mt5_gdrive/config.py` | only the broker clock presets, `expand_path`, `mask_account` kept |
| `mt5base/errors.py` | `src/mt5_gdrive/errors.py` | only the MT5 exception hierarchy kept |
| `mt5base/timeframes.py` | `src/mt5_gdrive/timeframes.py` | verbatim |
| `mt5base/indicators.py` | `src/mt5_gdrive/analysis/indicators.py` | verbatim |
| `mt5base/swings_ref.py` | `src/mt5_gdrive/analysis/swings.py` | verbatim (reference implementation used by tests) |

**Not included:** Google Drive upload and authentication, OAuth configuration, scheduled extraction, storage layout and manifests, configuration loading, credentials, private configuration or datasets.

**Ownership note:** the mt5-gdrive repository is owned by the maintainer. Its MIT license is declared in its package metadata (`pyproject.toml`); that repository contains no separate LICENSE file. Each derived file carries a provenance header.

## Runtime dependencies (installed separately, not redistributed)

| Package | License |
|---|---|
| pandas | BSD-3-Clause |
| NumPy | BSD-3-Clause (bundled components under compatible licenses) |
| PyYAML | MIT |
| tzdata | Apache-2.0 |
| python-dateutil (transitive) | Apache-2.0 / BSD-3-Clause |
| MetaTrader5 (optional extra `live`, Windows only) | proprietary (MetaQuotes); not redistributed; installed by the user from PyPI |

## Trademarks
MetaTrader is a trademark of MetaQuotes Ltd. MASI is an independent project, not affiliated with or endorsed by MetaQuotes or any broker.
