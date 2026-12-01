# Contributing to MASI

Thank you for your interest. MASI is alpha research software; contributions that keep it **deterministic, causal, read-only and honest about uncertainty** are welcome.

## Ground rules
1. **Read-only.** No change may add order execution or position management, or weaken the allow-list in `adapter/mt5_readonly.py`. `tests/test_safety.py` must keep passing.
2. **No look-ahead.** Any engine change must keep the replay / prefix-invariance tests passing. New engines need their own candle-by-candle replay test.
3. **No absolute price thresholds.** Express distances as ATR multiples or ratios, and keep the price-scaling invariance tests passing.
4. **No unvalidated claims.** Scores are rankings. Do not label anything as a probability, win rate or expected profit without an out-of-sample calibration study.
5. **No real account data** in code, tests, fixtures, docs or issues. Use the fake MT5 module (`tests/fakes.py`) and the synthetic builders (`tests/synth.py`, `src/scalpkit/demo.py`).
6. **No broker market datasets** in the repository.

## Development
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[live]"
.\.venv\Scripts\python.exe -m unittest discover -s tests -t .
```
- Read `AGENTS.md` first. Keep thresholds configurable in `src/scalpkit/data/config/*.example.yaml` and documented in the module docstring.
- Add tests with every behaviour change, and describe the rule mathematically in the docstring.
- One topic per pull request; describe what changed, why, and how it was tested.

## Commit messages
Use a short imperative subject line and a body that explains the reasoning. Reference the affected phase or engine.
