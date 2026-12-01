# MASI architecture

## Layers
| Layer | Package | Responsibility |
|---|---|---|
| Primitives | `scalpkit.mt5base` | Read-only MT5 client with allow-list, broker-clock/timezone helpers, rate frames, timeframes, causal indicators, reference swings (derived from the maintainer's mt5-gdrive; see THIRD_PARTY_NOTICES.md) |
| Providers | `scalpkit.providers` | Interchangeable data sources producing snapshot-shaped dicts: live MT5 (lazy, optional), saved snapshot, historical CSV (with `asof`), synthetic, remote placeholder. The engine never imports a data source |
| Access | `scalpkit.adapter` | Read-only MT5 proxy (`mt5_readonly`), symbol resolution (`symbols`), contract specs and calculators (`specs`), broker clock verification (`clock`), candles with closed/forming flags (`candles`), hashed snapshots (`market`) |
| Core | `scalpkit.core` | Config loading and validation, canonical hashing, gap classification and segments (`gaps`), ATR |
| Engines | `scalpkit.engines` | Supply & demand (`snd`), swings, structure, support & resistance (`snr`), volatility & spread, zone groups, confluence, multi-timeframe orchestration (`analysis`), runners |
| Decision | `scalpkit.decision` | Trade plans (`plan`), setup lifecycle, Current Setup Score, account state and kill switches |
| Reporting | `scalpkit.report` | Text reports, SVG and interactive HTML charts (rendering only) |
| Interface | `scalpkit.cli` | `market`, `clock`, `symbols`, `snd`, `analyze`, `scalp`, `demo`, `init-config`, `verify-snapshot`, `safety` |
| Configuration | `scalpkit/data/config` | packaged defaults; local overrides in `./config/<name>.yaml` |

## Data flow
1. **Snapshot** (`market`).
   - Resolve broker symbols and read specs and quotes.
   - Verify the broker clock from a live tick, the newest M1 candle and PC UTC.
   - Fetch D1–M1 candles with closed/forming flags.
   - Classify gaps and hash everything into `runs/<run_id>/snapshot.json`.
2. **Alignment**: analysis time T is the close of the last closed M5 candle. Every timeframe keeps only candles closed at T.
3. **Engines** (per timeframe): zones, levels, structure (internal/external), regimes.
4. **Combination**:
   - zone groups (non-destructive);
   - previous-day and session levels;
   - spread assessment;
   - confluence and setup state.
5. **Plans** (`scalp`): entry, stop, targets, costs, money, margin, eligibility, lifecycle, score. The mode is Market Intelligence or Account-Aware.
6. **Outputs**: JSON per symbol, text summary, charts.

## Determinism and causality
- **Separate immutable from time-dependent.** Formation records (zones, levels) never change once confirmed. Lifecycles are evaluated *as of* a candle using only earlier data.
- **Swings are knowable only after confirmation.** A swing exists only after its k right-side candles have closed.
- **Gaps never span a computation.** Rolling windows, patterns and reaction events never cross an unexplained or holiday-sized gap. Candles are never interpolated.
- **Replay tests run per engine.** The analysis on a data prefix must equal the analysis of the full series *as of* the prefix end, for every engine and for the full multi-timeframe pipeline.

## Safety boundaries
- **Two allow-lists guard data calls**: `scalpkit.adapter.mt5_readonly.ReadOnlyMT5Plus` and `scalpkit.mt5base.client.ReadOnlyMT5`. Calculators are reachable only through the first, and the deny-list is checked first.
- **No authentication.** The client refuses login, password and server settings.
- **No positions or deal history.** Open positions are declared in config, and cash flows go in a local ledger.

## Cloud readiness
Only `LiveMT5Provider` (and the CLI commands `market`, `clock`, `symbols`) touch MetaTrader5, and it is imported lazily. Engines, decisions, reports, offline providers and the whole test suite run on Linux or cloud environments without MT5. A subprocess test proves offline paths never import it.

## Original vs standalone architecture
- **Phases 1–4 (development):** MASI imported a pinned, privately hosted MT5 pipeline package for the read-only client, timezone primitives and indicators.
- **v0.4.0-alpha (standalone):** only the needed primitives were extracted into `scalpkit.mt5base`, behind the same interfaces. The package now has no private dependency. Defaults ship inside the wheel, and the extracted modules carry provenance headers.
