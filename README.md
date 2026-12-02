# MT5 AI Scalping Intelligence (MASI)

**MT5 AI Scalping Intelligence (MASI)** is a read-only, multi-asset trading intelligence framework. It analyzes real MetaTrader 5 candle data using deterministic technical analysis and risk management. It produces evidence-based, *conditional* trading plans and explains why a setup is or is not actionable.

> ⚠️ **Experimental trading research software.**
> - The framework is **read-only**. **Automated order execution is not supported.** MASI never places, modifies or closes orders.
> - **Current Setup Scores are not win probabilities.** **Trading profitability has not been established.**
> - **Phase 4.1** (opportunity calibration, on the `feature/phase-4.1-opportunity-calibration` branch, unreleased) adds a persistent setup lifecycle, entry types, trading profiles, diagnostics and an offline replay framework. **No profile or threshold has been calibrated on historical data yet.** A corrective checkpoint (time-correct setup membership, a shared holdout registry, checkpoint fingerprints, cross-type de-duplication and live-equivalent replay windows) and a final SND entry-integrity correction (a Type 2 entry stays on the zone that was actually touched; EXHAUSTED zones never anchor a default entry) are on the same branch; live validation has not been run.
> - Historical Asset Behaviour Profiling is **planned for Phase 5**. Claude skill slash commands are **not yet available**; today MASI is used through its command line.
> - Read the [trading risk disclaimer](#trading-risk-disclaimer).

**Version:** `0.4.0a0` (release `v0.4.0-alpha`) · **License:** [MIT](LICENSE) · **Python:** 3.12+ (tested 3.12, 3.13) · **Live use:** Windows + MetaTrader 5 · **Offline tests & demo:** Windows / Linux

---

## Contents
[Completed features](#completed-features) · [Development status](#development-status) · [Architecture](#architecture) · [Data providers & cloud development](#data-providers-and-cloud-development) · [Instruments](#supported-instruments) · [Timeframes](#supported-timeframes) · [Methodology](#methodology) · [Risk management](#risk-management) · [Installation](#installation) · [Quick start](#quick-start) · [CLI reference](#cli-reference) · [Synthetic demo](#synthetic-demonstration) · [Testing](#testing) · [Repository structure](#repository-structure) · [Roadmap](#roadmap) · [Limitations](#known-limitations) · [Safety](#read-only-safety-guarantees)

## Completed features
- Multi-asset MT5 connectivity (read-only, attaches to a running terminal; no login)
- Broker symbol resolution (aliases and suffixes; ambiguity reported, never guessed)
- Candle and market data validation (closed vs forming candles, gap classification, stale quotes, runtime broker-clock verification)
- Multi-timeframe analysis with timestamp-safe alignment (no look-ahead)
- Supply and demand zone detection (RBR / DBR / DBD / RBD)
- Support and resistance detection (swing clusters, previous-day and verified session levels)
- Market structure analysis (internal / external swings, HH/HL/LH/LL)
- BOS and CHoCH detection (candle-close confirmed, with acceptance)
- Liquidity sweep detection (wick-only penetration with reclaim)
- Volatility classification (trending, ranging, compression, expansion, excessive)
- Technical confluence assessment (seven independent evidence families)
- Entry planning (market / limit / confirmation-based, no-chase rule)
- Structural stop loss calculation (never tightened to fit risk)
- Structural take profit selection (TP1/TP2, optional higher-timeframe TP3; never fabricated)
- Risk and margin assessment (broker tick values; broker calculator authoritative when available)
- Current Setup Score (provisional, 0–100, not a probability)
- Persistent setup lifecycle (Phase 4.1): POTENTIAL → TAPPED → CONFIRMED → AWAITING_PULLBACK ⇄ ENTRY_CANDIDATE → ENTRY_READY / CONSUMED / EXPIRED / INVALIDATED. Stable setup IDs, distinct-touch counting, and a confirmation that survives the second-touch pullback
- Entry types (confirmed second-touch pullback = primary; fresh first touch and breakout-retest = experimental) and trading profiles (A1 default; B and C experimental)
- Opportunity diagnostics: 12 opportunity classes, primary and all overlapping reasons, failed vs not-evaluated checks, a per-symbol "why", and a run funnel
- Offline research framework: chronological replay with live-equivalent candle windows (default), simulated fills with intrabar-ambiguity policies, cost scenarios, 60/20/20 splits with a shared holdout registry, fingerprinted checkpoints, a seeded random-entry benchmark, block bootstrap, and single-factor ablation
- Interactive HTML and SVG charts (layer toggles, hover details)
- Market Intelligence Mode and Account-Aware Mode
- Offline synthetic demonstration (no MT5, no broker data)
- Interchangeable data providers (live MT5, saved snapshot, historical CSV, synthetic) for offline research and cloud development

## Development status

| Phase | Status | Content |
|---|---|---|
| 1. MT5 connectivity & data foundation | ✅ complete | read-only adapter, symbols, specs, quotes, broker clock, snapshots |
| 2. Supply & demand engine | ✅ complete | zones, lifecycle, reaction events, gap handling |
| 3. S/R, market structure, volatility | ✅ complete | levels, BOS/CHoCH, sweeps, regimes, spread, zone groups, confluence |
| 4. Entry, exit, risk, setup scoring | ✅ complete | trade plans, eligibility, kill switches, lifecycle, Current Setup Score |
| 4.1 Opportunity calibration | 🧪 implemented on the feature branch (unreleased) | persistent setup lifecycle, cost-convention fixes, diagnostics, profiles / entry types, offline replay and ablation. Historical calibration **not done** |
| Standalone package | ✅ complete | no private dependencies; packaged configuration; wheel/sdist; provider layer; cloud/Linux ready |
| 5. Asset behaviour profiling | 🔜 planned | historical replay statistics and an Asset Behaviour Score |
| 6. Claude Code skills | 🔜 planned | `/mt5-scan`, `/mt5-scalp`, `/mt5-snd`, `/mt5-snr` (**not available yet**) |
| 7. Validation | 🔜 planned | walk-forward, placebo baselines, manual-label accuracy, calibration |
| 8. Economic news | 🔜 planned | until then, news status is always reported as `UNAVAILABLE` (never "low risk") |

All scores, weights and thresholds are **provisional** until historical validation.

## Architecture

```mermaid
flowchart TB
    subgraph live [Live, read-only]
        MT5[(MetaTrader 5 terminal)] -->|allow-list: data reads +<br/>order_calc_margin / order_calc_profit| AD[MT5 data adapter<br/>symbols · specs · quotes · broker clock]
    end
    subgraph offline [Offline providers]
        SYN[Synthetic provider<br/>demo] --> SNAP
        CSV[Historical CSV provider<br/>replay · backtesting] --> SNAP
        SAVED[Saved snapshot provider] --> SNAP
        FAKE[Fake MT5 module +<br/>synthetic candles] --> TESTS[Offline test suite<br/>replay · prefix invariance]
    end
    AD --> VAL[Data validation<br/>closed candles · gaps · stale quotes]
    VAL --> SNAP[Hashed market snapshot]
    SNAP --> MTF[Multi-timeframe orchestration<br/>candles closed at analysis time T]
    MTF --> ENG
    subgraph ENG [Technical analysis engines]
        SND[Supply & demand] --- SNR[Support & resistance] --- STR[Market structure<br/>BOS · CHoCH · sweeps] --- VOL[Volatility & spread]
    end
    ENG --> CONF[Confluence engine<br/>zone groups · setup state]
    CONF --> PLAN[Trade planning engine<br/>entry · structural SL · structural TP]
    PLAN --> RISK[Risk & eligibility engine<br/>money · margin · kill switches · lifecycle · score]
    RISK --> OUT[Reports & charts<br/>JSON · text · SVG · interactive HTML]
    TESTS -.verifies.-> ENG & PLAN & RISK
```

Every engine is **deterministic and causal**: values at analysis time T use only candles closed at T, which candle-by-candle replay tests verify. Rendering is separate from analysis. See [docs/architecture.md](docs/architecture.md).

## Data providers and cloud development

The analysis engine consumes provider-agnostic snapshots and never talks to a data source directly (`src/scalpkit/providers/`):

| Provider | Use | Needs MT5 |
|---|---|---|
| `mt5` (default for live commands) | live, read-only terminal data and broker calculators | yes (Windows, extra `live`) |
| `snapshot` | re-analyse a saved `snapshot.json` | no |
| `csv` | your own historical candles (`<SYMBOL>_<TF>.csv`), with `--asof` for look-ahead-free replay | no |
| `synthetic` | deterministic synthetic market (demo, tests) | no |
| `remote` | placeholder for a future read-only remote API | not implemented |

MetaTrader5 is an **optional** dependency. Installation, offline tests, replay, backtesting and the demo work on **Linux and cloud environments** (Claude Code on the web / mobile, GitHub Actions, other coding agents) without the maintainer's PC:
```bash
pip install -e . && python -m unittest discover -s tests -t . && masi scalp --provider synthetic
```
- **Instructions for AI assistants**: [AGENTS.md](AGENTS.md) and [CLAUDE.md](CLAUDE.md). Repository Claude skills (planned) go in [`.claude/skills/`](.claude/skills/).
- **Future deployment**: a Windows VPS, persistent MT5, a read-only REST API, an authenticated remote MCP server and mobile access are **designed, not implemented**. See [docs/FUTURE_DEPLOYMENT.md](docs/FUTURE_DEPLOYMENT.md).

## Supported instruments

The default universe has 14 instruments and is configurable in `universe.example.yaml`:

| Class | Instruments (canonical) | Typical broker aliases handled |
|---|---|---|
| Metals | XAUUSD, XAGUSD | GOLD, SILVER |
| FX | EURUSD, GBPUSD, USDJPY, AUDUSD, USDCHF, USDCAD | suffixes such as `.m`, `.r`, `.pro`, `-ecn`, `+` |
| Indices | NAS100, US30, SPX500, GER40 | USTEC/US100/NDX100 · DJ30/WS30 · US500/SP500 · DE40/DAX40 |
| Energy | WTI, BRENT | USOIL/XTIUSD/USOUSD · UKOIL/XBRUSD/UKOUSD |

Resolution order: exact → case-insensitive → alias → known suffix. Otherwise the symbol is reported `AMBIGUOUS` or `NOT_FOUND`, and you can pin it with `broker_symbol_overrides`. Account limitations such as a broker minimum lot affect only *eligibility*, never technical analysis.

## Supported timeframes

| TF | Purpose |
|---|---|
| **D1** | major context and previous-day high/low levels |
| **H1** | primary market structure, major zones and levels, higher-timeframe alignment |
| **M30** | additional context (zones and levels; zero weight in scoring until validated) |
| **M15** | setup identification (zones, structure, entry range, stop anchor) |
| **M5** | entry confirmation (close-confirmed CHoCH/BOS after the zone is tapped) |
| **M1** | precision timing only, and only when spread / ATR(M1) permits |

## Methodology

Thresholds are **ATR multiples or ratios**, never fixed price distances. Scaling all prices by 1000 gives identical results, and a test checks this.

**Supply & demand.**
- **Pattern**: leg-in (≥ 1 ATR) → 1–5 base candles (body/range ≤ 0.5, base ≤ 1.5 ATR) → departure ≥ 2 ATR with a close beyond the base.
- **Boundaries and availability**: proximal = base body edge; distal = base and first-departure wick. A zone exists only from the close of its confirmation candle.
- **Lifecycle**: freshness, retests (re-armed after 0.5 ATR away), wick-only sweeps, invalidation by close beyond distal, expiry.
- **Gap-assisted departures** (weekend, holiday or session gap) are scored without the gap's contribution.

**Support & resistance.**
- **Levels**: confirmed swing clusters (within 0.35 ATR), confirmed only after the second swing is confirmed.
- **Lifecycle**: touch, sweep & reclaim, close break (≥ 0.25 ATR), false breakout, breakout-retest → role reversal.
- **Other levels**: previous-day high/low from closed D1 candles, and session highs/lows only where the candle UTC time is verified.

**Market structure & volatility.**
- **Swings**: internal (k = 2) and external (k = 5, ≥ 1.5 ATR).
- **Breaks**: BOS/CHoCH require a candle close ≥ 0.1 ATR beyond the swing; wicks are sweeps. A break counts as significant only after 2 accepting closes.
- **Regime**: from ADX, ATR14/ATR100 and the Bollinger-bandwidth percentile.
- **Execution checks**: tick-volume anomalies, and spread vs session/hour medians (insufficient samples are reported, never guessed).

**Trade plans.**
- **Confluence**: seven evidence families on non-destructive zone groups, each counted once. A zone alone is never a trade.
- **Entry** (A1): a distinct first touch, then an M5 close-confirmed break. The confirmation persists for the setup ([lifecycle](docs/snd-setup-lifecycle.md)). Inside the frozen entry range or ≤ 0.25 ATR beyond it → MARKET; ≤ 1 ATR → LIMIT at the range edge; beyond → AWAITING_PULLBACK (not chased; the second-touch pullback needs no new BOS).
- **Stop**: structural anchor ∓ max(0.15 ATR, 2 × spread), tick-rounded away from the entry. It is only ever widened (broker minimum stop), never tightened.
- **Targets**: opposing zones, levels and swings beyond both the entry and the current price.

## Risk management

| Policy (`risk.example.yaml`) | Default |
|---|---|
| Reference balance · leverage · lot | USD 100 · 1:500 · fixed 0.01 |
| Risk cap per trade | **2%**. Research scenarios 1% / 3% / 5% only via `--risk-scenario low|moderate|wide`; never raised automatically |
| Positions | single entry, max one open position, **no martingale, grid or layering** |
| Kill switches | USD 50 realized-balance hard stop until the high-water mark first reaches USD 300; then a **persistent** 25% trailing drawdown from the HWM (also below 300). Deposits and withdrawals are excluded (manual cash-flow ledger) |
| Costs | spread paid once on both sides (BUY at ask, SELL at bid; [convention](docs/execution-costs.md)); slippage ESTIMATED per order type; commission **UNKNOWN unless configured** (never assumed zero) |
| Floors | a trade whose estimated loss would take the performance balance to the active floor is rejected; `EQUITY_NEAR_FLOOR` is advisory |
| Money | risk and margin from the **MT5 broker calculator when available (authoritative)**, else a labelled conservative estimate; money that counts against limits is rounded up, rewards down |

- **Market Intelligence Mode** shows technical plans for every instrument and lists account limitations.
- **Account-Aware Mode** uses the real balance, equity and free margin (read-only) and reports `ELIGIBLE` / `REJECTED` with explicit reasons.
- Only `ENTRY_READY` plans carry BUY/SELL, and hard rejections always override the score.
- Execution checks (cost share, net RR, spread spike, quote, trade mode) bind in **both** modes (Phase 4.1).

## Installation

Requirements: Python 3.12+ (tested on 3.12 and 3.13). For **live** use: Windows 10/11 and MetaTrader 5, installed, running and logged in (a demo account is recommended). There are **no private dependencies**.

```powershell
git clone https://github.com/mhakimzakaria-collab/mt5-trading-skills.git
cd mt5-trading-skills
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[live]"     # live MT5 access (Windows)
# or:  .\.venv\Scripts\python.exe -m pip install -e .        # offline use only (tests, demo)
```

Linux / macOS (offline tests and the synthetic demo only):
```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -e .
```

**Configuration.**
- **Defaults** ship inside the package.
- **Editing**: `masi init-config` copies them to `./config/` as `*.example.yaml`. Put your overrides in `./config/<name>.yaml` (gitignored), e.g. `engine.yaml`, `universe.yaml`, `risk.yaml`.
- **Upgrading**: a local `./config/<name>.example.yaml` replaces the packaged defaults as the base. A copy made by an older version (different `config_schema`) is refused with the missing keys and migration steps; MASI never rewrites your files. Deprecated keys (for example `plan.max_chase_atr`, replaced by `setup.pullback_limit_max_atr`) print a `config warning:` on stderr.
- **Environment variables**: `MASI_CONFIG_DIR` points to another config folder; `MASI_HOME` sets where `runs/` and `state/` are written (default: the current directory).

Common settings:
- `account.read_balance`: whether Account-Aware mode may read balance and equity;
- `universe.broker_symbol_overrides`;
- `risk.costs.commission_per_lot_round_turn`;
- `risk.open_positions`.

## Quick start

```powershell
masi demo                         # offline synthetic demonstration (no MT5 needed)
masi safety                       # show the read-only allow / deny lists
masi market                       # live snapshot: symbols, specs, quotes, broker clock, candles
masi scalp --chart                # live trade plans (Market Intelligence) + charts
masi scalp --mode account         # live Account-Aware eligibility
```
`masi` and `python -m scalpkit` are equivalent. Outputs go to `runs/<run_id>/`, which is gitignored.

## CLI reference

| Command | Purpose | Needs MT5 |
|---|---|---|
| `demo [--out DIR]` | synthetic end-to-end demonstration (labelled SYNTHETIC) | no |
| `safety` | print allowed, calculation-only and denied MT5 functions | no |
| `init-config [--dir DIR] [--force]` | copy packaged default configuration for editing | no |
| `verify-snapshot <run_id\|path>` | recompute a snapshot's SHA-256 | no |
| `market [--symbols ...] [--json] [--no-write]` | snapshot of symbols, specs, quotes, clock, candles | yes |
| `clock [--json]` | runtime broker-clock verification | yes |
| `symbols [--search TEXT]` | list broker symbols | yes |
| `snd [--symbols ...] [--tf ...] [--snapshot latest\|ID] [--chart]` | supply & demand zones | yes, or a saved snapshot |
| `analyze [--symbols ...] [--snapshot ...] [--chart]` | multi-timeframe analysis (zones, levels, structure, regimes, confluence) | yes, or a saved snapshot |
| `scalp [--symbols ...] [--mode intelligence\|account] [--risk-scenario default\|low\|moderate\|wide] [--profile A1\|B\|C] [--entry-types ...] [--snapshot ...] [--chart] [--json]` | trade plans with risk, eligibility and diagnostics | yes, or a saved snapshot |
| `replay [--config FILE] [--provider synthetic\|snapshot\|csv] [--source ...] [--workers N] [--out DIR]` | offline chronological replay, simulated fills, metrics ([docs](docs/replay-and-ablation.md)) | no (offline only) |
| `ablate [--config FILE] [--factors ...] [--compare]` | single-factor ablation, or a profile / entry-type comparison | no (offline only) |

`snd`, `analyze` and `scalp` also accept `--provider mt5|snapshot|csv|synthetic`, `--source …` and `--asof EPOCH`, so they run fully offline with non-MT5 providers.

Exit codes: `0` ok, `1` unexpected error, `2` configuration error, `3` MT5 unavailable. Full details: [docs/cli.md](docs/cli.md).

## Synthetic demonstration

`masi demo` generates deterministic **synthetic** candles for a fictitious symbol `SYNTH` and runs the full pipeline without MT5. **It is not market data and not a live opportunity.**
```text
SYNTH   (SYNTH)  bid 2013.52 ask 2013.64 spread 12 pts | MTF CONFLICTING | spread NORMAL | DECISION: BUY
    why: best candidate ST2-D-66e9ffd9c1c2 is TECHNICALLY_VALID_ACCOUNT_INELIGIBLE: RISK_ABOVE_CAP
    BUY      ENTRY_READY        TECHNICALLY_VALID_ACCOUNT_INELIGIBLE   SND_CONFIRMED_PULLBACK ST2-D-66e9ffd9c1c2
             DEMAND CSS 54.81 | entry LIMIT 2011.63 [2011.07-2011.63] SL 2009.43 (1.15 ATR)
             TP1 2015.69 (RR 1.845/~1.566) TP2 2017.27 (RR 2.564/~2.213) TP3 2020.52 (RR 4.041/~3.545)
             risk $2.2 (+est. cost $0.24) vs cap $2.0 | technical VALID | issues: RISK_ABOVE_CAP
    WAIT     POTENTIAL          AWAITING_FIRST_TOUCH                   SND_CONFIRMED_PULLBACK G-D-f5f928d3a5
    NO TRADE CONSUMED           CONSUMED                               SND_CONFIRMED_PULLBACK ST2-S-cffeb886601e
```
The plan is technically valid and executable, but its USD 2.20 risk exceeds the 2% cap of the USD 100
reference balance. Market Intelligence mode shows it with that limitation; Account-Aware mode would reject it.
`CSS` is the provisional Current Setup Score. `RR a/~b` means gross / estimated net risk-to-reward. The demo also writes SVG and interactive HTML charts (`SYNTHETIC_*`).

## Testing

```powershell
python -m unittest discover -s tests -t .
```
The offline suite uses a fake MT5 module and synthetic candles; it needs no terminal, broker or credentials. Coverage includes:
- read-only enforcement (blocked functions, a source scan for trading calls, logins refused);
- candle-by-candle replay and prefix invariance for every engine and for trade plans;
- multi-timeframe look-ahead and price-scaling invariance;
- entry/stop/target arithmetic, money and margin, kill switches, lifecycle transitions, hard-rejection precedence;
- packaged configuration and the CLI;
- Phase 4.1 SND entry integrity: the original touched zone is preserved through merges and bridges (BUY and SELL), EXHAUSTED zones never anchor a default entry, no substitution when the touched zone ends, and the read-only closed-candle validation script.
- Phase 4.1 corrective checkpoint: group membership changes (expiry, invalidation, join, split, merge, rolling window, restart, saved snapshot), cross-type de-duplication, holdout-registry bypasses and concurrency, checkpoint fingerprints, lookback modes, config migration, and the sanitized live-compare script.
- Phase 4.1: BUY/SELL second-touch lifecycle regressions, mirrored execution costs, diagnostics, profile and entry-type isolation, replay determinism, prefix invariance, intrabar ambiguity, and optimisation equivalence (parallel workers, checkpoint resume, frame reuse).

CI runs the suite on Windows and Linux, and also builds the package, installs the wheel into a clean environment and runs the demo ([workflow](.github/workflows/tests.yml)).

## Repository structure

```text
src/scalpkit/
  mt5base/     read-only MT5 primitives (client, timezones, indicators; see THIRD_PARTY_NOTICES.md)
  providers/   market-data providers (mt5, snapshot, csv, synthetic, remote placeholder)
  adapter/     read-only proxy, symbols, specs, broker clock, candles, snapshot
  core/        configuration, hashing, gap classification, ATR
  engines/     supply & demand, swings, structure, S/R, volatility, zone groups, persistent setups, confluence, orchestration
  decision/    trade plans, setup lifecycle, diagnostics, Current Setup Score, account state & kill switches
  research/    offline replay, simulated fills, metrics, splits / holdout lock, benchmark, bootstrap, ablation
  report/      text reports, SVG and interactive HTML charts
  data/config/ packaged default configuration (*.example.yaml)
  demo.py      offline synthetic demonstration
  cli.py       command line
tests/         offline unit, regression, replay, provider and standalone tests
.claude/skills/ repository Claude skills (planned; convention documented)
docs/          architecture, CLI reference, phase reports, handover, publication procedure
```

## Roadmap
- **Phase 5:** Asset Behaviour Profiling on deeper history (replay, de-clustered event statistics, placebo baselines, reliability intervals), with an Asset Behaviour Score kept separate from the Current Setup Score.
- **Phase 6:** Claude Code skills orchestrating the CLI.
- **Phase 7:** walk-forward and out-of-sample validation, manual-label accuracy study, score calibration.
- **Phase 8:** economic-news integration.

## Known limitations
- **Nothing is historically validated yet:** detection accuracy, weights and thresholds are unmeasured or provisional, and no profitability is claimed.
- **Costs are partly assumed:** commission is unknown unless configured, slippage is an assumption, and broker candle spreads understate cost.
- **Session features are limited** to the verified UTC range of the broker clock, and the DST calendar may remain unverified.
- **History depth:** the live window is about 500 candles per timeframe, and there is no holiday calendar (closures are classified by duration; candles are never filled).
- **Positions are declared manually:** open positions are set in config, because position and deal queries are deliberately blocked.
- **Entry-ready setups are rare by design**, so live runs often report WAIT or NO TRADE. Each symbol's diagnostics now say why.
- **Profiles B and C, and entry types 1 and 3, are experimental hypotheses.** Results on synthetic data exercise the machinery only.

## Read-only safety guarantees
- **Allow-list proxy.** Every MetaTrader5 call goes through it. Only data reads and the pure calculators `order_calc_margin` / `order_calc_profit` are reachable. `order_send`, `order_check`, `positions_*`, `orders_*`, `history_*` and `login` are denied, which tests enforce.
- **No credentials.** MASI never authenticates and rejects login settings. Balance and equity are read only when enabled, and outputs stay in gitignored folders.

## Trading risk disclaimer
MASI is research and educational software. It is **not financial advice** and makes **no claim** of profitability, accuracy or future performance. Scores rank technical conditions and are **not probabilities**. Trading leveraged products such as CFDs, FX, metals, indices and energy carries a high risk of losing money. Every trading decision, and its consequences, is yours alone. Use a demo account first.

## Project documents
[LICENSE](LICENSE) · [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES.md) · [CHANGELOG](CHANGELOG.md) · [SECURITY](SECURITY.md) · [CONTRIBUTING](CONTRIBUTING.md) · [AGENTS](AGENTS.md) · [CLAUDE](CLAUDE.md) · [Future deployment](docs/FUTURE_DEPLOYMENT.md) · [Architecture](docs/architecture.md) · [CLI](docs/cli.md) · [Setup lifecycle](docs/snd-setup-lifecycle.md) · [Entry types](docs/entry-types.md) · [Profiles](docs/trading-profiles.md) · [Execution costs](docs/execution-costs.md) · [Replay & ablation](docs/replay-and-ablation.md) · [Benchmarks](docs/benchmarks.md) · [Phase reports](docs/phase-reports/) · [Handover](docs/HANDOVER.md)

MetaTrader is a trademark of MetaQuotes Ltd. MASI is independent and not affiliated with MetaQuotes or any broker.
