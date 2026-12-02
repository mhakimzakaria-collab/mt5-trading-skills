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

All three variants produce **identical** per-step records (asserted by the benchmark and by
`tests/test_phase41_research.py`: `test_frame_reuse_equals_truncated_snapshot`,
`test_parallel_workers_identical`, `test_checkpoint_resume_identical`, `test_prefix_invariance`).

## Known cost
Profile C walking **M1** (synthetic M1 data) costs about 3.6 s per evaluation, against about 0.3 s for M5. Most
of that is M1 structure analysis over the full M1 history. Faster M1 would need incremental or windowed
analysis: an architectural change left for approval.
