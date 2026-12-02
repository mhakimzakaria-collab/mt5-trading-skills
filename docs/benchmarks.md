# Benchmarks (Phase 4.1)

Measured in the cloud development container (Linux, 4 CPUs, Python 3.13.18) on deterministic synthetic data
(`synthetic 2:1200`, profile A1, 100 replay steps, stride 6). Reproduce with `python scripts/benchmark_replay.py`.
Timings depend on the machine; the ratios are what matter.

## Profiling first
`cProfile` of `analysis.run_symbol` over full synthetic history (~2,640 M5 candles), five evaluations:

| Component | Share of time |
|---|---|
| indicators (`compute_indicators`: zone ATR + volatility regime) | ~31% |
| market structure (`structure.analyze`) | ~23% |
| result hashing (`canonical_hash` of the full analysis result) | ~16% |
| supply / demand detection | ~13% |
| persistent setup walk (`setups.build`) | ~10% |

The two indicator calls use different parameters, so they are not duplicates and were left alone. Making the
indicators incremental would be a larger change and was not done without approval.

## Optimisations (low risk, results unchanged)
1. **Frame reuse.** Replay builds each symbol's frames once and slices them at T (`analysis.align`). It no
   longer rebuilds a snapshot per step.
2. **No analysis hash in replay.** `run_symbol(hash_result=False)` is used only by research replay. Live and
   CLI outputs keep their hashes.
3. **Parallel steps.** Steps are independent, so they run in `workers` processes (the spawn context, which
   also works on Windows). Results are sorted by (symbol, T).
4. **Checkpointing and resume.** Per-step records are appended to `replay_steps.jsonl`. A resumed run skips
   finished steps and refuses a checkpoint written under a different evaluation config.

## Results
| Variant | Total | Per step | Speed-up |
|---|---|---|---|
| before: plain pipeline per step (snapshot cut at T) | 21.23 s | 212.3 ms | 1.00× |
| after: replay, 1 process | 13.39 s | 133.9 ms | 1.59× |
| after: replay, 4 processes | 4.66 s | 46.6 ms | 4.55× |

**How to read 4.55×:** it combines two separate effects, a **1.59×** algorithmic gain (1 process) and a
**2.87×** parallel gain from 4 processes (13.39 s → 4.66 s). It is not a parallel speed-up on its own. This
benchmark runs with `lookback: full`, the history mode its "before" path uses.

All three variants produce **identical** per-step records (asserted by the benchmark and by
`tests/test_phase41_research.py`: `test_frame_reuse_equals_truncated_snapshot`,
`test_parallel_workers_identical`, `test_checkpoint_resume_identical`, `test_prefix_invariance`).

## Corrective checkpoint: live-window replay (M-3)
Replay now gives each step the **live provider's candle windows** by default: the last N closed candles per
timeframe, from `engine candles.bars` (D1 300; H1 / M30 / M15 / M5 / M1 500). The per-step cost therefore no
longer grows with the length of the history.

Reproduce with `python scripts/benchmark_lookback.py --previous-ref c663230`.

**Measured** in the same container (Linux, 4 CPUs, Python 3.13.18, 1 process per measurement):

- **Workload:** synthetic seed 2, profile A1, the last 12 evaluation steps (stride 6) of each history length,
  so every mode evaluates the same analysis times.
- **Modes:** "previous" is the full-history implementation at `c663230` (before the corrective checkpoint).
- **Per-step time:** it includes the fixed per-run set-up (frames, dataset fingerprint) amortised over 12 steps.

| M5 history | live window (new default) | full history (new) | full history (previous) | peak RSS live / full |
|---|---|---|---|---|
| 2,040 | 139 ms | 247 ms | 215 ms | 76 / 80 MB |
| 4,040 | 153 ms | 550 ms | 426 ms | 78 / 85 MB |
| 8,040 | 164 ms | 1,459 ms | 1,149 ms | 82 / 99 MB |
| 16,040 | 194 ms | 6,339 ms | 5,444 ms | 89 / 124 MB |

- **Full-history mode** in the new code costs about 15–30 % more than the previous code. The time-correct setup
  walk (H-1) now also walks zones that have already ended, which is what makes their consumption evidence
  durable. Full history is a research mode only.
- **Parallel scaling, live mode** (`synthetic 2:2600`, warm-up 600, stride 3, 667 steps, identical results):

  | processes | total | per step | scaling |
  |---|---|---|---|
  | 1 | 88.4 s | 132.5 ms | 1.00× |
  | 2 | 46.0 s | 69.0 ms | 1.92× |
  | 4 | 24.6 s | 36.9 ms | 3.59× |

**Estimate, not a measurement:** 12 months of M5 for 14 instruments. That is about 74,900 candles per
instrument (288 a day × 260 days), so about 25,000 steps at the default stride 3, or 350,000 steps in all.

- At 130–195 ms per step: about 13–19 h on one core, and about 3.6–5.3 h on 4 processes at the measured 3.59×
  scaling.
- Real broker data may contain more zones and structure events than the synthetic series, so the real figure
  can differ. It should be measured on the first real dataset.
- On the full history the same replay is not feasible: several seconds per step at 16k candles, growing
  super-linearly.

**Remaining bottlenecks** (no rewrite done):

- `structure.analyze_degree`, super-linear in window length;
- indicator computation per step (not incremental);
- the Profile C M1 walk;
- per-step frame slicing and `align` copies.

## Known cost: Profile C (M1)
- **Before the corrective checkpoint:** Profile C walking **M1** over the **full** synthetic M1 history cost
  about 3.6 s per evaluation, against about 0.3 s for M5. Most of that was M1 structure analysis.
- **Now:** the live-window lookback limits M1 to the last 500 closed candles (8.3 h), the window the live
  provider uses. Measured on synthetic `2:1500:m1` (1 process, 5 steps, stride 80):

  | profile | lookback | per step |
  |---|---|---|
  | A1 | live | 183 ms |
  | C | live | 182 ms |
  | C | full (about 7,500 M1 candles) | 910 ms |

- A cProfile of C in live mode puts about 57 % of the time in indicator computation (`compute_indicators`,
  pandas-heavy Wilder smoothing) and about 10 % in the setup walk. Changing the indicator numerics was judged
  not low-risk, so it was left alone. Making indicators and structure incremental would be an architectural
  change and is deferred until approved.
