# MASI Phase 4.1: final SND entry-integrity correction

| | |
|---|---|
| Date | 2026-12-02 |
| Branch | `feature/phase-4.1-opportunity-calibration` (PR #1, not merged) |
| Baseline | `2302819` (373 tests, 12 CI checks) |
| Validated code commit | `9aa47cc` (later commits change documentation only) |
| Approved scope | Option A (touched-zone integrity) and a narrow Option B (EXHAUSTED zones never anchor a default A1 entry). Option C (re-arm ledger on entry ranges) was **not** approved and is not implemented. |
| Not done | No merge, no tag, no release, Phase 5 not started. No historical calibration. All evidence below is synthetic. |

## 1. What was wrong
In the flagged synthetic case (seed 4, demand), setup `ST2-D-76d6…` started on zone **Z-B**
(`M5-RBR-1798985400`, 1969.13–1969.55): first touch, identity and stop anchor all came from Z-B. A later zone
**Z-C** bridged Z-B to the higher-timeframe zone **Z-A** (`M15-DBR-1799015400`, 1969.76–1970.72). The group core
had no common overlap, so it fell back to the anchor zone, which is chosen higher timeframe first. The frozen
entry range therefore became **Z-A's range**, a zone that was not touched and was already EXHAUSTED.

## 2. What changed (Type 2 only; `engines/setups.py`, `decision/plan.py`)
- **Original touched zone.** At the first touch the setup records `touched_zone_id` and `touched_zone_range`
  (the usable member whose proximal edge was reached), the members at touch and the structural anchor.
- **Frozen entry range** = the touched zone intersected with the zones that were members at the first touch,
  are still members, strictly overlap it and are not EXHAUSTED; otherwise the touched zone itself. Zones that
  join later (bridges, adjacent higher-timeframe zones) are context and confluence only. The range can never
  move to an untouched zone or widen. Timeframe priority never replaces the anchor.
- **Later touches** count only at the touched zone's own proximal edge. A return to an adjacent zone only is
  not a second touch.
- **Touched zone no longer eligible** (broken, expired or EXHAUSTED before the entry): the setup ends
  INVALIDATED or EXPIRED with the reason `original touched zone … ended: …`. No zone is substituted. Another
  zone can later host a new setup only at its own first touch, with its own identity.
- **EXHAUSTED policy (default A1).** EXHAUSTED zones stay in context, structure, grouping, confluence and
  diagnostics. They never anchor or define a Type 2 entry: an EXHAUSTED touched zone opens no setup
  (`exhausted_touch_skips`), and an EXHAUSTED overlapping member is excluded from the intersection.
  `setup.exhausted_entry_anchor` (default `false`, experimental, not approved) keeps them and flags the result
  (`exhausted_entry_anchor: true`, basis note "EXPERIMENTAL").
- The plan shows `touched_zone_id`, `touched_zone_range` and, before confirmation, the touched-zone reference
  range ("not frozen until confirmation").
- **Unchanged:** Type 1 and Type 3, invalidation and expiry rules, the single-entry policy, the 2 % risk cap,
  0.01 lot, USD 100 reference balance, the floor and drawdown protections, the 15 % cost-to-stop threshold, A1 as
  default with B and C experimental, and the read-only MT5 allow-list.

## 3. Seed-4 trace, before and after
Synthetic server times (scan time T = close of the last M5 candle). Both modes give identical technical states.

| Item | Before (`2302819`) | After (`9aa47cc`) |
|---|---|---|
| Setup identity | `ST2-D-76d6…`, first touch 03:10 | same identity, same first touch |
| Touched zone | Z-B (not recorded) | **Z-B**, `touched_zone_id` recorded |
| Group membership | Z-B alone until 03:25; Z-A + Z-B + Z-C from 03:30 | same (Z-C and Z-A are context only) |
| Confirmation | M5 external CHoCH up, visible 03:45, accepted | same |
| Range before confirmation | 1969.13–1969.55, then **1969.76–1970.72** from 03:30 (group core) | 1969.13–1969.55 throughout (touched zone) |
| Frozen range | **1969.76–1970.72** (Z-A) | **1969.13–1969.55** (Z-B) |
| Stop | 1968.79–1968.83 (beyond Z-B) | 1968.79–1968.85 (beyond Z-B; unchanged anchor) |
| Readiness | ENTRY_READY 04:20–04:30 (LIMIT 1970.72), Market Intelligence mode | never ENTRY_READY; LIMIT 1969.55 presented 04:50–05:10, MARKET 1969.96 at 05:15, each REJECTED |
| Gross / net RR to T1 at the decision | 1.963 / 1.631 | LIMIT: 5.581 / 3.969; MARKET: 3.207 / 2.486 |
| Monetary risk gross / net (0.01 lot) | USD 1.90 / 2.14 | LIMIT: USD 0.74 / 0.98; MARKET: USD 1.16 / 1.40 |
| Execution feasibility | FEASIBLE_WITH_UNKNOWN_COSTS | INFEASIBLE: `COST_TOO_HIGH_VS_SL` (costs above 15 % of the tight Z-B stop) |
| Account eligibility | INELIGIBLE: `RISK_ABOVE_CAP` (2.14 % of USD 100) | ELIGIBLE |
| Account-Aware mode | REJECTED (`RISK_ABOVE_CAP`) | REJECTED (`COST_TOO_HIGH_VS_SL`) |
| Return 04:45 to Z-A only | counted as the second touch; MARKET fill → CONSUMED 04:55 | **not** a touch (Z-A is not the touched zone) |
| Final state | CONSUMED 04:55, touches 03:10, 04:45 | CONSUMED 05:20 on a genuine second touch of Z-B (05:15), touches 03:10, 05:15 |
| Z-A's own setup `c98aad…` | EXPIRED 03:25 (tapped window) | EXPIRED 03:15 (Z-A became EXHAUSTED: no executable anchor) |

No duplicate, no resurrection, and no live setup re-opens on the consumed range afterwards. ENTRY_READY was not
forced: the corrected setup is technically valid but not executable at this spread, which is the intended result.

## 4. Rolling-window study (synthetic, repeated)
Same method as the corrective checkpoint: seeds 2, 4 and 7, every 10 minutes over the last half of a
2,600-candle series (1,950 scan times, 3,900 evaluations), Profile A1, rolling live window against the full
history at each scan time.

| Measure | Before | After |
|---|---|---|
| Setup-layer mismatches (window vs full history) | 0 / 1,950 | 0 / 1,950 |
| Plan-layer differences | 11 / 1,950 | 13 / 1,950 |
| Distinct ENTRY_READY setups (scans) | 4 (9) | 2 (4) |
| Ended setups reappearing live | 0 | 0 |
| Live setups on a consumed range | 0 | 0 |

Intentional changes:
- **Seed 4, `76d6…`:** the flagged case (section 3). No longer ENTRY_READY.
- **Seed 7, `ST2-D-3b85…`:** the H1 zone `H1-DBR-1798815600` (2044.10–2046.43) was EXHAUSTED (visits at
  1799013600, 1799128800, 1799143200) before the 1799169300 touch, so no setup opens (policy B). Its old frozen
  range 2044.97–2045.52 came from an M5 zone formed after the touch (policy A).
- **Two new plan-layer differences** (seed 2, `ST2-S-196c…`, at 1799187900 and 1799189700): full history gives
  REJECTED (gross RR 1.40 < 1.5, `RISK_ABOVE_CAP`); the window gives AWAITING_PULLBACK (net RR 1.49,
  `RISK_ABOVE_CAP`). The cause is window-dependent target context. Neither is actionable; the setup state agrees.

Fewer ENTRY_READY signals are expected. Synthetic results are not evidence of edge, and nothing here is a
profitability claim.

## 5. Tests
- 373 → **401** (none removed or weakened): 18 in `tests/test_phase41_entry_integrity.py`, 10 in
  `tests/test_check_snapshot_candles.py`.
- Entry-integrity tests, BUY and SELL mirrored:
  - touched-zone preservation, adjacent higher-timeframe zone joining, bridge formation after the touch;
  - core not overlapping the touched zone, valid overlap never widened;
  - EXHAUSTED zone trying to anchor, and the experimental flag;
  - touched zone invalidated before confirmation, or ineligible before the pullback (no substitution);
  - return only to an adjacent zone, genuine second touch;
  - no duplicate or resurrection candle by candle, rolling and restart consistency, prefix invariance;
  - Type 3 independent, Type 1 basis unchanged;
  - the seed-4 regression.
- Run against the previous engine, 13 of the first 17 entry-integrity tests fail (9 failures, 4 errors).
- `tests/test_safety.py` and `tests/test_standalone.py` are unchanged; the allow-list is unchanged.

## 6. Live-validation handover corrections (`docs/live-validation-runbook.md`)
- New validated code commit `9aa47cc` and test count 401.
- The second scan writes its own `scan2_symbols.txt`.
- Failed tests, a failed `verify-snapshot`, any non-zero analysis exit code and a failed closed-candle check are
  recorded as blockers in `BLOCKERS.txt`.
- Candle closure is verified by `scripts/check_snapshot_candles.py` against the snapshot's observation time and
  each timeframe, not by a timestamp being divisible by 300.
- BUY/SELL and closed-candle outputs are saved in the evidence folder, which is reviewed for private data before
  sharing.

## 7. Status
Live validation has not been run. PR #1 should not be merged until the maintainer has reviewed this correction
and run the updated runbook.
