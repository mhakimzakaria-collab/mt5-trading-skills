# MASI Phase 4.1: implementation report (opportunity calibration)

**Branch:** `feature/phase-4.1-opportunity-calibration`, from `v0.4.0-alpha` (`b736480`). No release tag.
`main` is untouched.
**Scope:** P1–P4 as approved. Phase 5 has not been started. No REST API, MCP server or VPS work. No order
execution.
**Environment:** cloud Linux container, Python 3.13, no MetaTrader 5, no broker or account data, no private
repositories.

Evidence labels:
- **[VERIFIED FIX]**: a defect confirmed in the code and fixed, with a regression test.
- **[FUNCTIONAL]**: shown to work by tests or by synthetic runs. This says nothing about market performance.
- **[HYPOTHESIS]**: plausible but unvalidated, and needs historical data.

---

## 1. Verified issues fixed
| # | Issue (assessment reference) | Fix | Tests |
|---|---|---|---|
| 1 | A second touch reset the confirmation; departure was terminal (§3) | Persistent per-setup lifecycle (`engines/setups.py`). The confirmation survives departure and the second touch. Departure is a flag. | `test_phase41_lifecycle.py` (BUY and SELL) |
| 2 | Consecutive in-zone candles counted as new taps | Distinct-touch re-arm rule (0.5 ATR) | `test_consecutive_inside_candles_are_one_touch` |
| 3 | Departure measured on a different price and edge than the entry (§4) | One rule, `classify_position`, used by the walk, confluence and the plan | lifecycle + plan tests |
| 4 | Entry range recomputed every run | Range and anchor frozen at confirmation | `test_b_unbounded_pullback_limit_keeps_pending_limit` |
| 5 | No consumption tracking, so a filled setup could reappear | Consumption reconstructed (MARKET at the next open; LIMIT when the edge trades). The fill candle cannot start a new setup. | `test_pending_limit_fill_consumes_and_no_duplicate`, `test_market_entry_consumed_next_candle` |
| 6 | A rejected confirming break kept confirming | Revocation at the time the rejection is visible | `test_failed_confirming_break_revokes` |
| 7 | SELL plans counted the spread twice (§6) | The SELL target level no longer adds the spread; executable risk/reward pay it once on both sides | `test_phase41_execution.py` |
| 8 | Slippage charged identically on limit fills; commission silently missing (§6) | Slippage per order type (defaults preserve v0.4.0); commission CONFIGURED or UNKNOWN (NOT_EVALUATED, disclosed) | `test_slippage_and_commission_are_separate`, `test_order_type_slippage_override` |
| 9 | Execution failures did not block `ENTRY_READY` in Market Intelligence mode (§5) | The execution category binds in both modes; technical / execution / account / data are reported separately | `test_execution_infeasible_is_not_entry_ready_in_market_intelligence` |
| 10 | Higher-timeframe zones born expired; stale-confirmation timing (§7) | Explicit tapped and confirmed windows in minutes; higher-timeframe touches measured on walk candles; confirmation age reported | `test_htf_zone_confirmation_not_born_expired` |
| 11 | `EQUITY_NEAR_FLOOR` blocked on its own; no check that a trade would breach the floor (risk policy) | `EQUITY_NEAR_FLOOR` advisory; `RISK_WOULD_BREACH_FLOOR` rejects | `TestRiskPolicy` |
| 12 | Single-entry rule erased technically valid opportunities in Market Intelligence mode | Market Intelligence flags `SINGLE_ENTRY_SUPERSEDED`; Account-Aware unchanged | `test_single_entry_*` |

All fixes above are **[VERIFIED FIX]**. `FIRST_MEANINGFUL` targets are an *optional* research policy and the
default `NEAREST` is unchanged, so that item is a **[HYPOTHESIS]**, not a fix.

## 2. Root cause of the second-touch reset
In v0.4.0, confluence family E and the plan derived "confirmed" from the **latest tap** of the zone group: the
confirmation had to be an M5 break *after the most recent tap*. When price confirmed, left and came back
(the pullback, which is exactly when a limit would fill), that return was a new tap. It was later than the
confirming break, so the setup fell back to TAPPED and needed a fresh BOS.

Separately, a confirmed setup whose live price moved more than 1 ATR away became `CONFIRMED_PRICE_DEPARTED`, a
terminal state, so the confirmation was destroyed even before the pullback. Both came from storing no setup
state: everything was recomputed from "the latest tap".

The fix reconstructs an explicit setup per zone group from its **first distinct touch**. The confirmation, the
frozen entry range and the departure history are attached to that setup, and later touches only increment the
touch count.

## 3. Lifecycle before and after
| | v0.4.0-alpha (Profile A) | Phase 4.1 (A1) |
|---|---|---|
| Identity | none (group ID only) | stable `setup_id` (`ST1/ST2/ST3-…`), identical across replay windows |
| Touches | "latest tap" | first touch, distinct-touch count, touch times |
| Confirmation | an M5 break after the latest tap | an event attached to the setup, with latency and age; revocable |
| Departure | `CONFIRMED_PRICE_DEPARTED`, terminal | `AWAITING_PULLBACK`, a flag with maximum departure and return time |
| Second touch | needs a new BOS | `ENTRY_CANDIDATE` (MARKET / LIMIT) on the original confirmation |
| Endings | EXPIRED / INVALIDATED (recomputed) | CONSUMED / EXPIRED / INVALIDATED, persistent, never resurrected |
| Plan states | ENTRY_READY / REJECTED | the same, on top of the technical state; REJECTED is non-persistent |

The state diagram is in [`docs/snd-setup-lifecycle.md`](../snd-setup-lifecycle.md).

## 4. Files modified
- **New:**
  - source: `engines/setups.py`, `decision/diagnostics.py`, `core/profiles.py`, and the `research/`
    package (`config`, `replay`, `fills`, `evaluate`, `ablation`);
  - scripts: `scripts/baseline_compare.py`, `scripts/benchmark_replay.py`;
  - tests: `tests/scenarios.py` and `tests/test_phase41_{lifecycle,diagnostics,profiles,execution,research}.py`;
  - docs: `snd-setup-lifecycle.md`, `entry-types.md`, `trading-profiles.md`, `execution-costs.md`,
    `replay-and-ablation.md`, `benchmarks.md`, `examples/research-synthetic.json`, and the phase-4.1
    assessment and implementation reports.
- **Modified:**
  - engine: `decision/plan.py` (rewritten around the setup and the cost convention), `decision/lifecycle.py`,
    `engines/analysis.py`, `engines/confluence.py`, `engines/plan_runner.py`, `engines/analysis_runner.py`;
  - CLI, reports and data: `cli.py`, `report/plan_report.py`, `demo.py`, `providers/{__init__,synthetic}.py`;
  - packaged config: `engine.example.yaml`, `risk.example.yaml`;
  - tests: `tests/test_phase4.py` (two tests, with documented rationale);
  - top-level docs: `README.md`, `CHANGELOG.md`, `AGENTS.md`, `CLAUDE.md`, `docs/cli.md`.
- **Unchanged:** the read-only adapter and allow-list, `tests/test_safety.py`, `tests/test_standalone.py`, and
  the risk defaults (USD 100, 1:500, 0.01 lot, 2%, USD 50 / USD 300 / 25%).

## 5. Intentional differences from v0.4.0-alpha
A1 is **not** claimed to be identical to A. The differences:

- **Lifecycle:** a persistent setup lifecycle; the departure flag instead of a terminal state.
- **Costs and execution:** the SELL spread is paid once; execution checks bind in Market Intelligence mode.
- **Account rules:** in Market Intelligence mode single entry flags instead of rejecting;
  `RISK_WOULD_BREACH_FLOOR` and advisory `EQUITY_NEAR_FLOOR`.
- **Touches and timing:** a distinct touch is needed after the zone becomes usable; explicit time windows.
- **Demo pin:** moved from (2, 2094) to (2, 2468).

Baseline evidence from `python scripts/baseline_compare.py` (20 synthetic cases, packaged defaults):

| | Profile A (tag) | A1 |
|---|---|---|
| identical per-symbol plan sets | 8 of 20 | |
| differing | 12 of 20 | |
| ENTRY_READY plans | 3 | 1 |

All three of A's ENTRY_READY plans were checked:

- `2:2094`: the plan's `COST_TOO_HIGH_VS_SL` and the departure now bind, so it is AWAITING_PULLBACK.
- `4:2300`: `COST_TOO_HIGH_VS_SL` and `NET_RR_BELOW_MINIMUM` bind, and the persistent walk records no
  distinct touch since availability, so it is POTENTIAL.
- `2:2468`: still ENTRY_READY (the new demo pin).

In every case the cause is an intentional change, not a regression.

## 6. Classification changes
Every plan now has an `opportunity_class`:

- ENTRY_READY;
- TECHNICALLY_VALID_ACCOUNT_INELIGIBLE / TECHNICALLY_VALID_EXECUTION_INELIGIBLE;
- AWAITING_FIRST_TOUCH / AWAITING_CONFIRMATION / AWAITING_PULLBACK / PRICE_DEPARTED;
- EXPIRED / INVALIDATED / CONSUMED;
- INSUFFICIENT_DATA / NO_VALID_SETUP.

It also gets:

- a `primary_reason` and `all_reasons` (binding vs advisory);
- `checks_failed` vs `checks_not_evaluated`;
- a flat `candidate` record with every field listed in P2.

Each symbol gets a `diagnostics.explanation`, and each run gets a `funnel`. The old `technical_status` values
stay, and the new `execution_feasibility` and `account_eligibility` fields are added.

## 7. BUY/SELL symmetry results
**[FUNCTIONAL]** `tests/test_phase41_execution.py` builds exact mirror images (price → 200 − price). It asserts:

- equal stop distances, gross RR, net RR, cost share and total cost;
- executable risk = SL distance + spread and executable reward = TP distance − spread, for both sides;
- the SELL target level mirrors the BUY level exactly (no extra spread);
- order prices: BUY at the ask; SELL at the bid with ask-triggered SL/TP orders; limits at the near edge;
- commission: UNKNOWN leaves the check NOT_EVALUATED, and a configured commission lowers net RR equally on
  both sides.

The fill simulator has a mirrored test (`test_market_buy_sell_mirrored_spread_paid_once`) with identical P&L.
BUY numbers are unchanged from v0.4.0; SELL net RR is higher than v0.4.0 by the double-counted spread.

## 8. Second-touch regression results
**[VERIFIED FIX]** `tests/test_phase41_lifecycle.py` (22 tests), each for BUY and SELL where relevant:

- the full path first touch → confirmation → departure → second touch → ENTRY_CANDIDATE (MARKET), with
  the original confirmation timestamp, a touch count of 2, no second BOS, and the history
  TAPPED → CONFIRMED → AWAITING_PULLBACK → ENTRY_CANDIDATE;
- the plan at the second touch is ENTRY_READY;
- reconfirmation only when configured;
- consecutive candles count as one touch; third and later touches neither change identity nor extend expiry;
- expiry before the pullback, then a new setup on a later touch (no resurrection);
- an explicit tapped expiry;
- structural invalidation (and a dead zone afterwards), contradiction, and revocation;
- pending-limit consumption with no duplicate, and market consumption;
- a persistent ID across windows;
- candle-by-candle prefix invariance (BUY and SELL);
- higher-timeframe zones not born expired, and no use before availability.

## 9. Profile A1 / B / C comparison (synthetic only)
Replays of `synthetic 2:2600` and `4:2600` (334 evaluations each, stride 6, train + validation only, base
costs; C also on synthetic M1 for seed 2):

| Profile | Signals (seed 2 / 4) | Filled | Leading sole blocker | Notable classes |
|---|---|---|---|---|
| A1 | 0 / 0 | 0 / 0 | COST_TOO_HIGH_VS_SL (457 / 607) | AWAITING_FIRST_TOUCH 444, AWAITING_CONFIRMATION 91, PRICE_DEPARTED 62 (seed 2) |
| B | 5 / 3 | 3 / 2 | COST_TOO_HIGH_VS_SL (592 / 776) | TECHNICALLY_VALID_EXECUTION_INELIGIBLE 141 / 192 |
| C (M5 fallback) | 1 / 2 | 1 / 2 | COST_TOO_HIGH_VS_SL (1324 / 1145) | AWAITING_FIRST_TOUCH 1411 / 1447 |
| C (synthetic M1, seed 2, stride 12) | 1 | 1 | COST_TOO_HIGH_VS_SL (659) | |

Every filled synthetic trade lost about −1 R. With n ≤ 3 per profile this is **meaningless statistically**,
and synthetic candles are random walks with no edge by construction. The **[FUNCTIONAL]** finding is the
attribution: on synthetic data with a 0.12 spread, the cost-share gate dominates every profile. B and C mainly
raise the number of candidates that are technically valid but execution-ineligible.

## 10. Entry Type 1 / 2 / 3 comparison (synthetic only, A1 parameters)
| Entry type | Signals (seed 2 / 4) | Leading sole blocker | Notable classes |
|---|---|---|---|
| 1 `SND_FRESH_FIRST_TOUCH` | 0 / 1 | COST_TOO_HIGH_VS_SL (882 / 572) | AWAITING_FIRST_TOUCH 914 / 880 |
| 2 `SND_CONFIRMED_PULLBACK` | 0 / 0 | COST_TOO_HIGH_VS_SL (457 / 607) | AWAITING_CONFIRMATION 91 / 83 |
| 3 `BREAKOUT_RETEST` | 0 / 2 | COST_TOO_HIGH_VS_SL (85 / 122) | PRICE_DEPARTED 54 / 94, CONSUMED 46 / 34 |

Isolation is verified: adding types 1 and 3 leaves type 2's setups byte-identical
(`test_adding_a_type_does_not_change_another_types_plans`, `test_profiles_and_entry_types_isolated_in_replay`).

## 11. Synthetic replay results
Single-factor ablation on A1 (seeds 2 / 4; signals excluding the holdout):

- **Changes the sole-blocker count a lot:**
  - `max_cost_share_0.25`: sole `COST_TOO_HIGH_VS_SL` 457 → 235 and 607 → 322;
  - `max_cost_share_0.35`: 457 → 64 and 607 → 128. `NET_RR_BELOW_MINIMUM` then becomes the next blocker
    (42 / 50), and there are 2 / 1 signals.
- **Adds a few signals:**
  - `pullback_limit_unbounded`: 4 / 0 signals; it turns PRICE_DEPARTED candidates into pending limits;
  - `confirm_add_rejection`: 1 / 2;
  - `confirm_add_sweep_reclaim`: 1 / 0;
  - `no_revoke_on_failed_break`: 0 / 1.
- **Reshuffles classes, no signals:** `confirmed_window_60m` (more EXPIRED), `confirmed_window_240m` (more
  PRICE_DEPARTED), `target_first_meaningful` and `min_rr_net_1.2`, because the cost gate still binds.
- **Marginal:** `rearm_0.3atr` / `rearm_0.8atr` and `require_reconfirmation`.

Full relaxed-cost report (`max_cost_share 0.35`, seed 2):

| Measure | Result |
|---|---|
| signals | 2 |
| fills | 2 |
| outcome | 2 SL exits, expectancy −1.06 R (base), −1.16 R (stressed) |
| random-entry benchmark | 40 random trades, expectancy +0.08 R (base), −0.31 R (stressed) |
| bootstrap | correctly declined ("too few trades") |
| ambiguity policies | no ambiguous candles in these trades, so all four agree |
| holdout | stayed locked |

**No profitability claim of any kind follows from these numbers.**

## 12. Test results
`python -m unittest discover -s tests -t .` gives **320 tests, OK** (233 at v0.4.0-alpha; 87 new).

- `tests/test_safety.py` and `tests/test_standalone.py` are byte-identical to the tag.
- Two v0.4.0 tests changed, with docstrings explaining the verified bug they encoded:
  - `test_departed_is_no_trade`;
  - `test_single_entry_per_symbol`, now ACCOUNT_AWARE, plus a new Market Intelligence test.
- The demo and synthetic-provider pin moved to (2, 2468).

New tests: 86 in the new modules below, plus 1 in `tests/test_phase4.py`:

- lifecycle: 22
- diagnostics: 13
- profiles: 17
- execution: 10
- research: 24

## 13. Benchmarks
See [`docs/benchmarks.md`](../benchmarks.md). Replay step time:

| Variant | Time per step | Speed-up |
|---|---|---|
| naive per-step pipeline | 212 ms | 1.00× |
| optimised serial (frame reuse, no replay-only hash) | 134 ms | 1.59× |
| optimised, 4 workers | 47 ms | 4.55× |

Results are identical across all three, asserted by the benchmark and by the equivalence tests. Profiling showed
indicators (~31%), structure (~23%) and hashing (~16%) dominate. Incremental indicators and structure, and
faster M1 for profile C (~3.6 s per evaluation), would need an architectural change. Not done; awaiting approval.

## 14. Dataset requirements
To calibrate, the framework needs, for all **14 instruments**:

- **History:** M1, M5, M15, M30, H1 and D1 candles with spread, ≥ 12 months (24+ preferred), across volatility
  regimes, sessions and DST changes.
- **Metadata:** the broker clock-offset history, symbol specifications, and the real commission per lot.
- **Format:** the CSV provider format or saved snapshots.
- **Excluded:** credentials, account numbers and personal paths.

Details: [`docs/replay-and-ablation.md`](../replay-and-ablation.md#dataset-requirements-for-real-calibration-not-available-in-the-cloud-environment).

## 15. Limitations
- **No historical calibration has been done.** Every threshold and every profile B / C is a **[HYPOTHESIS]**.
  Synthetic data has no edge, so its metrics mean nothing beyond showing that the machinery works.
- **Costs are partly assumed:** commission is UNKNOWN unless configured, slippage is estimated, and candle
  spreads understate real cost.
- **The fill simulator is candle-based.** Intrabar ordering is unknown without M1; the default is conservative,
  and the alternatives are reported as sensitivities.
- **Profile C on M1 is slow,** and session labels need the broker offset (otherwise raw hours, disclosed).
- **Regime grouping** uses the M15 regime at signal time only.
- **Cost scenarios** change fills, not plan eligibility; eligibility is evaluated at base costs.
- **Live behaviour** (MT5 on Windows) could not be exercised in this environment. The plan code path is shared
  and covered by the fake-MT5 tests.

## 16. Git branch and commit details
- **Branch:** `feature/phase-4.1-opportunity-calibration`, from `v0.4.0-alpha` (`b7364801532e441d55ffcec29f5ce21df246afb7`).
- **Commits:**
  1. CP1: persistent SND setup lifecycle and P1 correctness fixes;
  2. CP2: opportunity diagnostics and rejection funnel;
  3. CP3: trading profiles B/C, entry-type selection, synthetic M1;
  4. CP4: offline replay / ablation framework, benchmarks, documentation.
- **Author identity:** the repository's GitHub noreply address.
- **Not done:** no history rewrite, no merge to `main`, no new tag.
- **Pull request:** targets `main`; it is not merged.

## 17. Proposed Phase 5 research plan (requires approval; not started)
1. **Data.** Acquire the dataset in §14 for the 14 instruments, with verified clock offsets and real commission.
2. **Baseline.** Replay A (via the tag) and A1 on train + validation. Report the funnel, attribution, fills and
   metrics by instrument, session, regime and entry type, with stressed costs and every ambiguity policy.
3. **Ablation on real data.** Start with the cost gate (`max_cost_share_of_sl`, by asset class), the pullback
   limit, the confirmation types and the confirmed window. Accept a change only if it holds on validation,
   across instruments, against the random-entry benchmark and with bootstrap intervals excluding 0.
4. **Profile decision.** Promote B or C elements into A1 only on that evidence. Then freeze the configuration
   and unlock the holdout **once**.
5. **Asset Behaviour Profiling** (the original Phase 5): de-clustered event statistics per instrument, with
   placebo baselines and reliability intervals, and an Asset Behaviour Score kept separate from the Current
   Setup Score.
6. **Performance,** only if needed: incremental indicators and structure for long replays and M1. That is an
   architectural change and needs approval.
