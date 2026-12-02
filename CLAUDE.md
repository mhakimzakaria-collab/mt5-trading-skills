# CLAUDE.md

Guidance for Claude Code (desktop, CLI, **Claude Code on the web / cloud**, mobile) working in this repository. The binding rules are in **[AGENTS.md](AGENTS.md)**; read it first. This file adds Claude-specific and cloud-specific notes.

## What this repository is
MASI (MT5 AI Scalping Intelligence): a **read-only** MetaTrader 5 analysis framework (package `scalpkit`). It never executes trades. Phases 1–4 are complete (v0.4.0-alpha). Phase 4.1 (persistent setup lifecycle, cost-convention fixes, diagnostics, profiles / entry types, offline replay & ablation) is implemented on `feature/phase-4.1-opportunity-calibration`; nothing is historically calibrated yet. **Do not start Phase 5 or any architectural change without the maintainer's approval.**

## Working in cloud / Linux environments (no MT5 available)
Everything except live market access works without MetaTrader 5:
```bash
pip install -e .
python -m unittest discover -s tests -t .        # full offline suite
masi demo                                        # synthetic end-to-end demonstration
masi scalp --provider synthetic                  # trade plans from synthetic data
masi analyze --provider csv --source <dir>       # your own CSV candles (see docs/cli.md)
masi scalp --provider snapshot --source <path>   # a saved snapshot.json
masi scalp --provider synthetic --profile B      # experimental profiles (A1 default; A = v0.4.0-alpha tag only)
masi replay --provider synthetic --workers 4     # offline replay + simulated fills (docs/replay-and-ablation.md)
masi ablate --provider synthetic --compare       # profiles / entry types on identical inputs
python scripts/baseline_compare.py               # Profile A (tag) vs current tree
```
- Research runs write to `runs/research/` (gitignored). Synthetic results are not evidence of edge, and the
  holdout stays locked until a configuration is frozen.
- **Never** try to install or run MetaTrader 5 in a cloud environment, and never ask for broker credentials. Live commands (`--provider mt5`, `market`, `clock`, `symbols`) are for the maintainer's Windows machine only.
- The engine consumes provider-agnostic snapshots (`src/scalpkit/providers/`). New data sources must implement the same interface and stay read-only.

## Before you finish any change
1. Run the full test suite. It must pass, and no existing test or safety check may be weakened.
2. For engine changes, add or extend a candle-by-candle replay / prefix-invariance test.
3. Update README / CHANGELOG / docs where behaviour changed.
4. Never commit `runs/`, `state/`, `config/*.yaml`, `.env*`, logs, broker data, live charts, personal paths or emails.

## Skills
MASI-specific Claude skills belong in **`.claude/skills/<skill-name>/SKILL.md`** inside this repository, so cloud sessions and other machines get them with the checkout. None are implemented yet (planned for Phase 6); see `.claude/skills/README.md` for the convention.

## Useful entry points
- `src/scalpkit/engines/analysis.py`: multi-timeframe orchestration
- `src/scalpkit/engines/setups.py`: persistent setup lifecycle (docs/snd-setup-lifecycle.md)
- `src/scalpkit/decision/plan.py`: entry / stop / targets / money / eligibility (docs/execution-costs.md)
- `src/scalpkit/decision/diagnostics.py`: opportunity classes, reasons, funnel
- `src/scalpkit/research/`: replay, fills, metrics, ablation
- `tests/scenarios.py`: hand-checkable BUY/SELL mirrored setup-lifecycle scenarios
- `src/scalpkit/adapter/mt5_readonly.py`: the read-only allow-list (do not widen)
- `tests/fakes.py`, `tests/synth.py`: fake MT5 module and synthetic candle builders
- `docs/FUTURE_DEPLOYMENT.md`: planned VPS / REST API / remote MCP architecture (**not implemented**)
