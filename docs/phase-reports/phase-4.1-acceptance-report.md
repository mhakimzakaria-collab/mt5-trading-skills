# MASI Phase 4.1: final acceptance and PR #1 review

> **Status of this document.** This is the acceptance review of PR #1 as it stood at `c663230`, kept unchanged as
> the record of what was found. Its findings were corrected in the corrective checkpoint: see
> [`phase-4.1-corrective-checkpoint.md`](phase-4.1-corrective-checkpoint.md). Where a correction differs from
> the proposal below, the corrective report describes what was implemented. For example, the holdout registry
> lives outside the repository (`~/.masi/research/`), not under `runs/research/`. The runbook and the sanitizer
> named in section 9 are now `docs/live-validation-runbook.md` and `scripts/live_compare.py`.
> A final SND entry-integrity correction followed (validated code commit `9aa47cc`, 401 tests): see
> [`phase-4.1-entry-integrity.md`](phase-4.1-entry-integrity.md). The live-validation acceptance criteria now also
> require a passing closed-candle check, consistent BUY/SELL order prices and an empty `BLOCKERS.txt`.


| | |
|---|---|
| Date | 2026-12-02 |
| Branch / head | `feature/phase-4.1-opportunity-calibration` @ `c663230586845a7a0161e5fea5140fee079ddd9b` |
| Base | `main` @ `b7364801532e441d55ffcec29f5ce21df246afb7` = `v0.4.0-alpha` (both untouched; 0 releases) |
| Scope | Review and verification only. Nothing was changed, merged, tagged or released. Phase 5 was not started. |

**Recommendation: CONDITIONAL APPROVAL.**
- Do not merge until H-1 (setup history rewritten when zone-group membership changes) and H-2 (holdout lock bypass) are corrected and re-reviewed.
- Merging also needs the maintainer's live validation (runbook) to have been run and reviewed. **Live validation has not been run and has not passed.**
- All other findings are Medium or Low and can be fixed in the same corrective checkpoint or tracked.

---

## 1. GitHub / CI
**PR #1:**
- open, not merged;
- `mergeable_state: clean`;
- 0 reviews, 0 comments, 0 review comments (re-checked just before this report).

**CI on head `c663230`:** 12/12 check runs succeeded. Runs 46789745861 (pull_request) and 46789667913 (push) both pass.
- **Tests:** windows / ubuntu × Python 3.12 / 3.13; every job ran **320 tests**.
- **Windows skip:** `OK (skipped=1)` is the pre-existing, intentional skip in the unchanged `tests/test_standalone.py`.
- **Packaging:** build + clean-install passes on both operating systems.

**Diff vs `v0.4.0-alpha`:** reviewed in full.
- No change to the read-only allow-list (`masi safety` output is unchanged).
- `tests/test_safety.py` and `tests/test_standalone.py` are unchanged.
- No new dependencies.

**Privacy and security scan:**
- No e-mails other than the noreply commit identity, no credentials, no account data, no local paths.
- No `runs/`, `state/`, `config/*.yaml` or logs are tracked.

**Intended behaviour changes vs v0.4.0** (all deliberate, documented, and reproducible through `scripts/baseline_compare.py`):
- the spread is paid once;
- the SELL target is no longer shifted;
- the persistent setup lifecycle;
- equity near the floor is advisory;
- execution checks bind in both modes.

No unintended behaviour change was found outside the findings below.

## 2. Findings by severity

### HIGH

**H-1: Setup history is rewritten when zone-group membership changes (possible second entry on the same move).**
- **Cause:** `engines/setups.py` reconstructs history only from zones that are *currently* active. Group membership comes from `zone_groups.include_statuses` = ACTIVE_FRESH / ACTIVE_TESTED / EXHAUSTED, and `_active_geometry()` filters only on confirmation time. When a member zone later stops being active (broken, expired, or `max_age_bars` reached) or a new zone joins, the group's member IDs and envelope change. The setup ID (a hash of the members at the touch plus the first-touch time) and the walked envelope change with them.
- **Effect:** reproduced deterministically. A CONSUMED setup disappears, and its entry candle is re-read as a *new* first touch (TAPPED). Under A1, that can later arm again on the same move. This violates "Do not allow expired or consumed setups to be resurrected."
- **Scope:** affects the live and replay paths alike, because it does not depend on the window. It needs a membership change, so it is rare on synthetic data: 0 cases in the 1,950-scan study below. It is plausible on real data around zone breaks.
- **Proposed correction (for approval):**
  1. Reconstruct each group's history with the zones active at each historical t. Include recently ended zones from `zones_by_id` that overlap the group envelope, together with their end times. `_active_geometry` then uses members with confirmation ≤ t < end.
  2. Add a region-level consumption guard: no new setup may start a touch cycle in a range that overlaps a CONSUMED / EXPIRED / INVALIDATED setup until the re-arm condition (departure ≥ `rearm_atr`) has occurred.
  3. Add regression tests: membership change after consumption; a member that expires mid-setup; a rolling window; BUY/SELL mirrored. Also add a prefix-invariance test that crosses a zone-break event.

**H-2: The holdout lock can be bypassed (research integrity).**
- **Cause:** `research/evaluate.py::_holdout_allowed` stores `holdout.lock.json` inside the run's own `out_dir`. The CLI's default `out_dir` is `runs/research/{kind}-{config_hash[:12]}`.
- **Verified:**
  - the same directory with a second config is refused;
  - **a different directory with the second config is allowed** ("holdout unlocked for the first time");
  - any configuration change, including non-evaluation keys, produces a new default directory and therefore a fresh lock;
  - `--out` or a moved checkpoint location bypasses it the same way.
- **Proposed correction:**
  - Use a global registry (`runs/research/holdout_registry.json`) keyed by a dataset fingerprint: snapshot content hash + symbols + split bounds. It records the first unlocking `config_hash` and refuses any different config for that dataset, whatever the output directory.
  - Report in the replay output, with a warning, whether the holdout was used.
  - Document that the registry is a procedural safeguard: a local file can still be deleted.

### MEDIUM

**M-1: Checkpoint resume can mix stale results.**
- **Cause:** `evaluation_hash` covers config keys only. It contains no package version, engine source hash or snapshot content hash.
- **Effect:** resuming after a code change, or after the snapshot file at the same `source` is replaced, silently reuses old steps.
- **Proposed correction:** add `__version__`, a hash of `src/scalpkit/**.py`, and the snapshot content hash to `evaluation_hash`; refuse to resume when they differ.

**M-2: Entry-type combinations can double-enter one zone (B and C only).**
- **Cause:** `SND_FRESH_FIRST_TOUCH` is consumed on the first touch, and the same touch starts the `SND_CONFIRMED_PULLBACK` cycle. No group-level single-entry rule spans entry types within one touch cycle.
- **Scope:** A1 enables only `SND_CONFIRMED_PULLBACK` and is unaffected. The experimental types are off by default.
- **Proposed correction:** a group-level single entry per touch cycle across entry types. The first ENTRY_READY consumes the cycle for every type. Then add a cross-type test.

**M-3: Replay semantics differ from live semantics, and historical replay is not feasible on the full prefix.**
- **Cause:** replay analyses the full prefix (`analysis.align(frames, T)`), while live uses rolling windows (500 bars; D1 300). Per-evaluation cost grows super-linearly with history because of `engines/structure.py::analyze_degree`, a pre-existing v0.4.0 cost.
- **Proposed correction (no rewrite):** a replay option `lookback_bars` that defaults to the live candle counts. Replay then reproduces live inputs, and the per-step cost becomes constant. See section 7 for the runtime estimate.

### LOW

- **L-1: Old `plan.max_chase_atr` overrides are ignored.**
  - A local `plan.max_chase_atr` override no longer affects the entry decision, which now uses `setup.pullback_limit_max_atr`. It still feeds the confluence `entry_window` label.
  - Proposed: warn at config load when `plan.max_chase_atr` is overridden, and document the migration.
- **L-2: A stale local example config shadows the packaged defaults.**
  - `load_config` prefers `./config/<name>.example.yaml` over the packaged one. A copy from v0.4.0 `init-config` makes every command fail with the confusing "unknown profile 'A1'; available: A1". It fails loudly, so it is never silently wrong.
  - Proposed: always use the packaged example as the base (local files are overrides only), or detect a stale local example by schema/version and give a clear message.
- **L-3: Profile C is slow.**
  - It walks M1: about 3.6 s per evaluation on synthetic data, against about 0.3 s for M5. That is acceptable for an experimental profile, but expensive in replay.
  - Proposed: cap the M1 walk to the setup's age window.

## 3. SND lifecycle: verified
Covered by `tests/scenarios.py` and the Phase 4.1 tests (BUY/SELL mirrored):
- setup identity;
- first touch vs second touch;
- confirmation persistence;
- departure and return-pullback (no chase beyond `pullback_limit_max_atr`);
- duplicate prevention within a group;
- consumed handling, including no same-candle respawn (`ended_here`);
- expiry and invalidation;
- full-history prefix invariance.

Exception: **H-1** (the membership-change rewrite).

### Rolling-window study (empirical)
- **Setup:** 3 synthetic seeds × 650 consecutive scans, every 10 minutes over about 4.5 days (1,950 scan times, 4,299 plans). Profile A1. Each scan time was reconstructed twice: from the full prefix, and from live-like windows (last N closed candles per timeframe, from `candles.bars`).
- **Setup layer:** **0 / 1,950 mismatches** in setup ID, group, entry type, setup state, first-touch time, touch count, confirmation time and members.
- **Plan layer:** 11 / 1,950 scan times (0.6 %) differ, and only in the plan's final lifecycle (REJECTED vs not REJECTED) for non-actionable POTENTIAL / TAPPED plans. That is eligibility computed from window-dependent context (ATR / structure / targets), not setup state.
- **ENTRY_READY:** identical. There were 8 ENTRY_READY scans across 3 distinct setups under both methods: 0 full-only and 0 window-only.
- **Resurrection:** no consumed or expired setup was resurrected by windowing.
- **Reasoning on the window:**
  - Live setups last at most about 4 h (A1; about 5 h for B), while the M5 window covers about 41.7 h. The confirmation and first-touch candles therefore remain inside the window for any setup that can still be acted on.
  - For older zones, the walk starts at the window edge, so history before the window is truncated, but not in a way that can make an expired setup actionable again.
  - Restarts and saved-snapshot runs reproduce the same result, because state is reconstructed from candles and nothing is persisted.
- **Limitation:** synthetic H1 / M30 / D1 history is shorter than the live window counts, so only M5 and M15 truncation was exercised. Real-data confirmation is part of the runbook (step 7).

## 4. Execution and risk: verified
- **Spread and fills:**
  - BUY/SELL bid/ask symmetry is exact (mirrored tests); the spread is paid exactly once.
  - Market and limit order prices are correct; fills enter at ask for BUY and at bid for SELL.
  - Stops and targets trigger on the correct side.
- **Commission:** unknown commission is reported as `NOT_EVALUATED` / `EXCLUDES_UNKNOWN_COMMISSION`, never assumed to be zero.
- **Structural stop:** the structural SL is never tightened to fit the cap; the trade is rejected instead (`RISK_ABOVE_CAP`).
- **Account floor:**
  - `EQUITY_NEAR_FLOOR` is advisory only.
  - `RISK_WOULD_BREACH_FLOOR` rejects in Account-Aware mode and is flagged in Market Intelligence mode.
  - `ACCOUNT_HALTED` blocks.
- **Eligibility layers:** technical and execution and data checks bind in both modes; account checks bind only in Account-Aware mode.
- **Risk defaults unchanged:** USD100, 1:500, 0.01 lot, 2 % cap, USD50 floor / USD300 / 25 %. The 15 % cost-to-stop threshold is unchanged. The 35 % result is a synthetic research observation only.
- **Conclusion:** no approved risk policy was weakened, and no execution path exists.

## 5. Profiles and entry types: verified
- **Profiles:**
  - A1 is the default: `[SND_CONFIRMED_PULLBACK]`, `profile_experimental: false`.
  - B (+ BREAKOUT_RETEST) and C (+ SND_FRESH_FIRST_TOUCH) are flagged experimental in the output.
  - Profile A exists only as the v0.4.0-alpha tag, via `baseline_compare.py`.
- **Identifiability:** entry types are identifiable through the `ST1 / ST2 / ST3` setup-ID prefixes and the `entry_type` field.
- **Defaults:** experimental types are not enabled by default.
- **Duplicates:** combinations can duplicate entries on one zone (**M-2**); A1 cannot.

## 6. Replay: verified, with exceptions
**Verified:**
- no look-ahead: closed candles ≤ T, quote rebuilt from the candle open;
- full-history prefix invariance;
- serial / parallel equivalence (spawn pool);
- checkpoint resume equivalence on unchanged code and data;
- intrabar ambiguity policies (CONSERVATIVE default; OPTIMISTIC is for sensitivity only; a target on the limit-fill candle is not counted);
- realistic fills: gaps fill at the worse open for stops and at the better open for limits; adverse slippage; never positive slippage;
- reproducible result hashes.

**Exceptions:**
- **H-2** (holdout bypass);
- **M-1** (stale checkpoint);
- **M-3** (full prefix vs live window).

## 7. Performance
- **Workload:** `docs/benchmarks.md`.
  - **Input:** synthetic `2:1200`, Profile A1, 100 steps, stride 6.
  - **Machine:** Linux, 4 CPUs, Python 3.13.18.
  - **Result:** identical across all three configurations.

| configuration | runtime | per step |
|---|---|---|
| Before optimisation, serial | 21.23 s | 212.3 ms |
| After optimisation, serial | 13.39 s | 133.9 ms |
| After optimisation, 4 workers | 4.66 s | 46.6 ms |

- **The 4.55× claim:**
  - It is arithmetically correct (21.23 / 4.66), but it **combines** two effects: a 1.59× algorithmic gain and a 2.87× parallel gain on 4 workers.
  - Proposed: state both factors in the docs, so that 4.55× is not read as a parallel speedup.
- **Scaling with history** (measured per evaluation):

| history (bars) | 1k | 2k | 4k | 8k | 16k |
|---|---|---|---|---|---|
| time per evaluation | 0.14 s | 0.22 s | 0.43 s | 1.15 s | 4.43 s |

  - Memory (RSS) was 74 to 117 MB per process.
  - Super-linear growth comes from `structure.analyze_degree`.
- **Historical replay estimate:**
  - Full prefix: 12 months of M5 (about 75k bars) is infeasible, at about 80 s or more per evaluation.
  - With the proposed live-length lookback (M-3): about 14 instruments × 25k steps ≈ 14.6 h on one core, about 3.7 h on 4 workers. This is an estimate, not a measurement.
- **Profile C:** about 3.6 s per evaluation on synthetic M1 (L-3).
- **Remaining bottlenecks:**
  - `structure.analyze_degree` (history length);
  - the Profile C M1 walk;
  - per-step frame slicing.

  None requires an architectural rewrite.

## 8. Research limitations
- Nothing is historically calibrated. Every replay and ablation result so far is synthetic: it tests the machinery, not an edge.
- The holdout must remain locked until a configuration is frozen. Fix H-2 first, so that the lock is actually binding.
- Scores are rankings, not probabilities.
- The rolling-window study used synthetic data with short higher-timeframe history.

## 9. Live validation
- **Status:** not run, not passed.
- **Runbook:** `LIVE_VALIDATION_RUNBOOK.md`, with the sanitizer `masi_live_compare.py`, delivered alongside this report. It covers:
  - a separate clone and venv, pinned with `MASI_HOME` / `MASI_CONFIG_DIR`;
  - offline tests and `masi safety`;
  - one `masi market` snapshot across all 14 instruments;
  - A1 / B / C × intelligence / account on that same snapshot;
  - a sanitized report with funnel, failed checks, per-symbol lifecycle / entry type / rejections, mode consistency and same-zone duplicate checks;
  - a consecutive-scan continuity check for H-1;
  - the optional baseline comparison;
  - a results table left blank on purpose.
- **Tested:** the sanitizer was tested here on synthetic outputs (six runs). Its privacy scan was confirmed to refuse an e-mail, a Windows path, a user directory and an account-like digit run.

## 10. Proposed corrective checkpoint (awaiting approval; nothing implemented)
1. H-1: time-correct group membership plus a region-level consumption guard, with regression tests.
2. H-2: global holdout registry keyed by dataset fingerprint, with tests for directory, config and checkpoint changes.
3. M-1: code version, source hash and snapshot hash added to `evaluation_hash`.
4. M-2: cross-type single entry per touch cycle (B and C).
5. M-3: replay `lookback_bars` defaulting to the live counts, plus a rolling-window prefix-invariance test.
6. Lows:
   - a warning for a legacy `max_chase_atr` override;
   - packaged-base config loading, or a clear stale-example message;
   - the benchmark wording;
   - optionally the Profile C M1 cap.
7. Update CHANGELOG and docs, re-run the full suite and CI, and re-review.

Optional extra deliverable: commit the runbook and `scripts/live_compare.py` to the feature branch as documentation and tooling (no engine change).
