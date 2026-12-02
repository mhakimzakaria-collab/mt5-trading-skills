# MASI Phase 4.1: corrective checkpoint report

| | |
|---|---|
| Date | 2026-12-02 |
| Branch | `feature/phase-4.1-opportunity-calibration` (PR #1, not merged; no tag; no release) |
| Reviewed state | `c663230` ([acceptance report](phase-4.1-acceptance-report.md)) |
| Scope | Corrections of findings H-1, H-2, M-1, M-2, M-3, L-1, L-2, L-3; live-validation tooling. Phase 5 not started. |

**Not claimed:** no historical calibration has been done and live validation has not been run. Every replay
figure below comes from deterministic synthetic data. Synthetic data tests the machinery, not an edge.

**Unchanged:**
- the USD100 reference balance, the fixed 0.01 lot and the 2 % risk cap;
- the floor and drawdown protections and the 15 % cost-to-stop threshold;
- A1 as the default, with B and C experimental;
- strict read-only MT5 (the allow-list is unchanged) and no order execution;
- no filter was loosened.

## 1. Root causes and corrections

### H-1: setup history rewritten when group membership changed
- **Root cause.** `setups.py` rebuilt every setup from the zone groups that exist **now**. A group's member
  list, envelope and identity therefore reflected the zones active at T, not those active when the touch
  happened. When a zone expired, broke, joined, split off or merged, the reconstruction walked a different
  envelope with a different identity. The consumption evidence then disappeared, and the entry candle could be
  re-read as a new first touch.
- **Correction** (`engines/setups.py`, `snd_side_setups` / `snd_setups_all`):
  - **Historical membership.** Every zone (including ended ones) is usable over
    `[confirmation close, end)`. At each walk candle, groups are formed only from the zones usable then
    (union-find linking with the zone-group link gap). No future membership is ever used.
  - **Identity separated.** A setup's identity is fixed at its first touch:
    hash(entry type, side, members at the touch, touch time). The group is a mutable display location
    (`current_group_id`). The setup follows its zones through lineage (largest overlap, deterministic ties).
    In a merge the older live setup survives and the other ends EXPIRED with `merged_into`. When all lineage
    zones have ended, the setup ends.
  - **Deterministic re-arm.** Each ended setup leaves its price region in a ledger. A new setup there needs a
    close at least `rearm_atr` beyond the region: new market evidence. Refusals are recorded in
    `rearm_blocks`. It is a region rule, not a global ban.
  - **Rolling windows / restarts / saved snapshots.** Nothing is persisted between runs: state is rebuilt
    from candles, so a restart and a saved-snapshot run give the same result as a live scan. When zones
    predate the first candle in the window, no new setup starts until an evidence warm-up (tapped + confirmed
    lifetime) has passed. A touch seen during the warm-up blocks its region until its possible lifetime has
    passed. The truncation is disclosed (`history_truncated`, `setup_walk_note`).
  - `zone.score.at_confirmation` gives a causal anchor ranking that does not depend on later retests.

### M-2: double entry across entry types (B and C)
- **Root cause.** Each entry type was walked independently, so a fresh first-touch limit and the confirmed
  pullback of the same touch could both execute.
- **Correction.** `setups.dedupe`: one touch cycle of one zone region yields one executable setup.
  - The earliest consumption wins. Ties are broken by priority `SND_CONFIRMED_PULLBACK`, `BREAKOUT_RETEST`,
    `SND_FRESH_FIRST_TOUCH`, then by setup ID.
  - The other setup keeps its own per-type lifecycle and statistics, but is marked `duplicate_of`. It fails
    the technical check `DUPLICATE_OPPORTUNITY`, and replay never fills it.
  - The single-entry policy per symbol is unchanged.

### H-2: holdout lock bypass
- **Root cause.** The lock file lived in each run's output directory, and the default directory name contained
  the configuration hash. Changing the directory, the configuration, the checkpoint location or the
  experiment name therefore meant a fresh lock.
- **Correction** (`research/integrity.py`):
  - **One registry per user:** `$MASI_HOLDOUT_REGISTRY`, else `~/.masi/research/holdout_registry.json`.
    It sits outside the repository and every output directory.
  - **Entries** record the frozen configuration hash (run mechanics and names excluded), the per-symbol
    content fingerprints and timeframes, and the holdout bounds.
  - **Refusals:** a different frozen configuration is refused when it shares a symbol with an overlapping
    holdout period. For synthetic data the content must also match.
  - **Atomic updates:** an O_CREAT | O_EXCL lock file serialises read-modify-write, the write uses
    `os.replace`, and stale locks are broken after 120 s.
  - **Disclosure:** each decision writes a `holdout_decision.json` receipt, and the report names the registry.
- **Limitation (documented).** The registry is a research-governance safeguard, not a tamper-proof security
  boundary. It does not prevent deliberate manual deletion or manipulation. Private datasets and registry
  state stay outside the public repository.

### M-1: stale checkpoint reuse
- **Root cause.** The checkpoint key covered configuration keys only. It did not include the code, the data
  content or the effective configuration after profile resolution.
- **Correction.** The checkpoint fingerprint (schema 2) covers:
  - the dataset content hash;
  - the package version and a hash of every source file;
  - the effective configuration hash, the profile and the entry types;
  - the execution assumptions;
  - the replay settings, including lookback;
  - the split fractions and the schema version.

  A mismatch is refused, and the error lists the components that differ. A torn last line from an interrupted
  run is dropped and recomputed.

### M-3: replay semantics differed from live; full history did not scale
- **Root cause.** Replay analysed the entire prefix, while the live provider fetches the last N closed candles
  per timeframe. Per-step cost grew super-linearly with history (`structure.analyze_degree`).
- **Correction.** `lookback` setting:
  - `live` (default): the live windows from `engine candles.bars`;
  - `full`: research mode;
  - custom: `--lookback M5=1000`, with a minimum of 100 bars (D1 30).

  Short history is never silently truncated. It is disclosed per step (`lookback_short`) and per run
  (`snapshot_meta.lookback`). No market-structure rewrite was made.

### Low findings
- **L-1:** `plan.max_chase_atr` is formally deprecated. An override prints `config warning:` with migration
  advice (`setup.pullback_limit_max_atr`), and the value is never mapped silently.
- **L-2:** the packaged examples carry `config_schema: 2`. A local example copy from an older version is refused
  with the missing keys and three migration steps. User files are never modified, and `init-config --force`
  stays an explicit user action.
- **L-3:** Profile C is bounded by the live window (see section 4). The M1 limitation is documented in
  `trading-profiles.md`, and the rewrite is deferred.

## 2. Regression test evidence
**Totals:** 320 tests before, **373** now (53 added, none removed or weakened). `tests/test_safety.py`,
`tests/test_standalone.py` and the read-only allow-list are unchanged.

| file | tests | covers |
|---|---|---|
| `test_phase41_corrective_lifecycle.py` | 16 | Membership: zone expiry, invalidation, a new zone joining, split, merge (BUY and SELL). Rolling window with warm-up, restart / saved-snapshot reconstruction, historical-only membership, re-arm and no-re-arm blocking, prefix invariance, cross-type de-duplication (setup and plan level, B and C, both directions). **11 of them fail on the previous engine.** |
| `test_phase41_corrective_research.py` | 15 | Registry bypasses: output directory, default per-config directory, checkpoint location, experiment name, shifted split, different synthetic data. Registry location, disclosure, 6-process concurrent unlocks, stale lock. Checkpoint refusals for configuration / execution / splits / profile / data content / code / old schema. Serial = parallel = resumed (with a torn line). |
| `test_phase41_corrective_replay.py` | 9 | Lookback modes. Live default and disclosure, rolling-window equivalence with the live pipeline, full-mode equivalence, no future candles, prefix invariance, serial = parallel, custom-window validation, lookback in the fingerprint, no resurrection across consecutive live steps (two seeds). |
| `test_phase41_corrective_config.py` | 9 | Deprecation warning (and no silent mapping), CLI stderr output, schema in the packaged examples, a v0.4.0 local example refused with migration steps and left unmodified, missing schema, wrong override schema. |
| `test_live_compare.py` | 4 | The sanitized report has no account fields, a private-looking value makes it refuse to write, the continuity check flags an injected resurrection, no MetaTrader5 import. |

## 3. Before and after behaviour

### Rolling-window study, repeated
- **Setup:** the same study as the acceptance review. Seeds 2, 4 and 7; 650 scans each, every 10 minutes over
  the last half of a 2,600-candle series (1,950 scan times, 3,900 evaluations). Profile A1. Each scan time is
  rebuilt from the full prefix and from the live windows.

| | before (`c663230`) | after |
|---|---|---|
| setup-layer mismatches, full vs window | 0 / 1,950 | 0 / 1,950 |
| plan-layer differences, full vs window | 11 / 1,950 | 11 / 1,950 (the same REJECTED-vs-not cases on non-actionable POTENTIAL / TAPPED plans) |
| distinct ENTRY_READY setups (scans) | 3 (8) | 4 (9) |
| ended setups that came back live | 0 | 0 |
| live setups on a consumed range whose first touch predates the consumption | 2 | **0** |

- **The new ENTRY_READY setup** (seed 4, demand) shows the H-1 defect being corrected. It is not a loosened
  filter. Sequence:
  1. A lower zone was touched (setup `ST2-D-76d6…`).
  2. Its zone then merged with an upper zone whose own setup had just EXPIRED.
  3. **Before:** the merged group inherited the expired setup's identity. The live touched setup vanished;
     later the group showed a fresh POTENTIAL and a new TAPPED on the same range.
  4. **After:** the touched setup keeps its identity. It confirms (M5 structure), presents its pullback and is
     consumed once. Nothing restarts on that range afterwards.
  5. Its pullback range is the merged group's proximal zone, which had hosted the expired (not consumed)
     setup. That is the standard confirmed-pullback geometry, noted here for review.

### Benchmarks before and after
`docs/benchmarks.md` and section 4.

## 4. Replay performance

**Measured** in the cloud container (Linux, 4 CPUs, Python 3.13), synthetic data, 1 process, per step:

| M5 history | live window (new default) | full history (new) | full history (previous) |
|---|---|---|---|
| 2,040 | 139 ms | 247 ms | 215 ms |
| 4,040 | 153 ms | 550 ms | 426 ms |
| 8,040 | 164 ms | 1,459 ms | 1,149 ms |
| 16,040 | 194 ms | 6,339 ms | 5,444 ms |

- **Full-history mode** costs about 15–30 % more than before, because ended zones are now walked too. It is a
  research mode only.
- **Live-mode parallel scaling** over 667 steps, with identical results: 2 processes 1.92×, 4 processes 3.59×.
- **Profile C:**
  - live window: 182 ms per step, against 183 ms for A1;
  - full M1 history: 910 ms;
  - before the checkpoint: about 3.6 s per evaluation on the full M1 history.

**Estimate, not a measurement:** 12 months of M5 data for 14 instruments is about 350,000 steps at stride 3.
That is roughly 13–19 hours on one core, or 3.6–5.3 hours on 4 processes. Real broker data may differ, and
should be measured on the first real dataset.

## 5. Remaining limitations
- No historical calibration; all evidence so far is synthetic. The holdout stays locked until a configuration
  is frozen.
- The holdout registry is procedural, not tamper-proof.
- The synthetic higher-timeframe history is shorter than the live windows, so the H1 / M30 / D1 windows were
  exercised only in their "insufficient history" form. Real-data confirmation is part of the runbook.
- **Truncated history in live windows:**
  - zones that predate the window have unknown earlier touches;
  - the warm-up rule is conservative and can delay a legitimate new setup by up to one setup lifetime after a
    restart, or for zones older than the window;
  - it is disclosed in the scan.
- Remaining cost bottlenecks: indicator and structure computation per step (not incremental), and full-history
  replay. There is no architectural rewrite.
- **Rolling-window plan layer:** 11 / 1,950 scan times still differ, in eligibility only, for non-actionable
  plans. The cause is window-dependent context (ATR, structure, targets). Setup state and ENTRY_READY agree.

## 6. Live validation
- **Status:** not run, not passed.
- **Instructions:** `docs/live-validation-runbook.md`, updated for the corrections. The sanitized comparison is
  `scripts/live_compare.py`. It adds a `dup of` column, the setup-walk disclosures and the `--previous`
  consecutive-scan continuity check, and expects no same-zone duplicates for any profile.
- **Tested here:** on synthetic outputs only (three profiles × two modes, two consecutive scans).

## 7. Recommendation
- The corrections address every finding of the acceptance review, with regression tests. 11 of the lifecycle
  tests fail on the previous engine.
- **Merging should still wait for:**
  1. the maintainer's review of this checkpoint;
  2. the local live validation (runbook), in particular the consecutive-scan continuity check on real data.
- No merge, tag or release has been made, and Phase 5 has not been started.

## 8. Follow-up
The seed-4 entry-range case raised after this checkpoint is corrected in
[`phase-4.1-entry-integrity.md`](phase-4.1-entry-integrity.md) (Option A and a narrow Option B; 401 tests).
