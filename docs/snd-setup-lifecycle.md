# SND setup lifecycle (Phase 4.1)

Source: `src/scalpkit/engines/setups.py`. Tests: `tests/test_phase41_lifecycle.py`,
`tests/test_phase41_corrective_lifecycle.py` (membership changes, rolling windows, cross-type duplicates).

## Model
A setup is reconstructed **from closed candles only**. The engine walks the walk timeframe (M5 by default;
M1 for profile C) from the moment the zone became usable up to the analysis time T. Because nothing is stored
between runs, the result is deterministic and identical for every replay window (prefix-invariant): the same
setup has the same ID at every T.

The **zone** lifecycle (`engines/snd.py`: fresh, tested, broken) and the **setup** lifecycle (this
document) are separate. One zone group can produce successive setups. A terminal setup is never resurrected.
A new setup needs a new distinct touch, and only while the zone is still alive.

```mermaid
stateDiagram-v2
    [*] --> POTENTIAL: zone usable, price within watch distance (no instance yet)
    POTENTIAL --> TAPPED: first DISTINCT touch (armed)
    [*] --> TAPPED: first distinct touch
    TAPPED --> CONFIRMED: confirmation visible (STRUCTURE / REJECTION / SWEEP_RECLAIM / M1_*), within tapped window
    TAPPED --> EXPIRED: no confirmation within tapped_valid_minutes
    CONFIRMED --> ENTRY_CANDIDATE: price in range (MARKET) or within pullback-limit distance (LIMIT)
    CONFIRMED --> AWAITING_PULLBACK: price departed beyond the pullback-limit distance
    AWAITING_PULLBACK --> ENTRY_CANDIDATE: price returns (second touch: NO new BOS needed)
    ENTRY_CANDIDATE --> AWAITING_PULLBACK: price departs again
    ENTRY_CANDIDATE --> CONSUMED: presented order fills on the next candle
    CONFIRMED --> TAPPED: confirming break later REJECTED (revocation)
    AWAITING_PULLBACK --> TAPPED: revocation
    ENTRY_CANDIDATE --> TAPPED: revocation
    CONFIRMED --> INVALIDATED: M15 close beyond frozen anchor distal / contradictory event
    AWAITING_PULLBACK --> INVALIDATED
    ENTRY_CANDIDATE --> INVALIDATED
    AWAITING_PULLBACK --> EXPIRED: confirmed window ended before entry
    ENTRY_CANDIDATE --> EXPIRED
    CONSUMED --> [*]
    EXPIRED --> [*]
    INVALIDATED --> [*]
```

The trade plan (`decision/plan.py`) adds plan-level states at the analysis time only:
`ENTRY_CANDIDATE → RISK_VALIDATED → ENTRY_READY`, or `→ REJECTED` when a binding check fails.
`REJECTED` is not persistent: the plan is re-evaluated at the next analysis time.
**`ENTRY_READY` is the only state that carries BUY/SELL.**

`PRICE_DEPARTED` is a **flag** (`departure.departed`, `departure.max_departure_atr`), not a state. In v0.4.0
`CONFIRMED_PRICE_DEPARTED` was terminal. That destroyed the confirmation exactly when the pullback was
forming, which was the root cause of the second-touch reset (assessment §3).

## Time-correct zone membership and setup identity (corrective checkpoint, H-1)
Before the corrective checkpoint, the walk used the zone group **as it exists at T**. When a member zone later
expired or was invalidated, or a zone joined, the whole history was rebuilt with the new membership: a
CONSUMED setup could disappear and its entry candle could be read as a new first touch. That allowed a second
entry on the same move. The walk is now done **per side, with the membership that was true at each candle**:

- A zone is **usable** at walk candle j when its confirmation candle closed at or before j opened and it has
  not **ended** yet. A zone ends when its own invalidation or expiry candle closes (zone engine), or when a
  setup on it is structurally invalidated. A zone that appears later is not used earlier, and a zone that ends
  later is still used before it ends.
- At every candle, the usable zones are grouped with the same linking rule as `zone_groups` (`link_gap_atr`).
  The anchor is chosen only from information fixed at confirmation: timeframe rank, the zone score at
  confirmation (`score.at_confirmation`), confirmation time, and zone ID.
- **Setup identity is separate from the mutable group ID.** `setup_id` = hash(entry type, side, zones usable
  at the first touch, first-touch time). A setup **follows its zones** (`lineage_zone_ids`) across group
  changes; `group_changes` records each change. At T it is shown on the current group that holds most of its
  zones (`current_group_id`).
  - **Split:** the setup stays with the part holding most of its zones.
  - **Merge:** when two live setups of one type end up in the same group, the older one keeps it and the
    other ends as EXPIRED with `merged_into`.
  - **All zones ended:** a live setup becomes INVALIDATED (a zone failed) or EXPIRED (zones expired).
- **Re-arm ledger.** When a type-2 setup ends (consumed, expired or invalidated), its price region is recorded.
  A new setup whose group overlaps that region is opened only after a close at least `rearm_atr` beyond the
  region's near edge. That close is new market evidence. A changed group ID, or a new zone appearing in the
  consumed range, is not enough (`rearm_blocks` lists the refusals). This is **not** a ban on the zone: after a
  genuine re-arm, a new first touch starts a new setup with a new ID.
- **Truncated evidence (rolling live windows).** If zones were usable before the first walk candle (the usual
  live case: H1 zones are older than the 500-candle M5 window), a touch cycle may have started out of view.
  Arming and touches are tracked from the first walk candle. No new setup opens until one full setup lifetime
  (`tapped_valid_minutes` + `confirmed_valid_minutes`) has been observed. A touch seen during that warm-up
  blocks its region, as an unknown cycle, for one lifetime, and then a re-arm is needed. Zones older than the
  window are never treated as fresh (type 1). The result discloses the truncation in `history_truncated` and
  in the lifecycle note. A live M5 window (500 candles, 41.7 h) is far longer than the warm-up (4 h for A1).

### Cross-type de-duplication (M-2)
When several entry types are enabled (profiles B and C), one underlying opportunity can qualify under two
types. For example, a fresh first-touch limit fills on the same touch that starts the confirmed-pullback cycle.
`setups.dedupe` marks the later one `duplicate_of` when all of these hold:

- the two setups are on the same side;
- their price regions overlap;
- the other setup's entry was consumed while this one's touch cycle had already started.

The rules for the outcome:

- The earliest consumption wins. Simultaneous consumptions are ordered by `ENTRY_TYPE_PRIORITY`
  (SND_CONFIRMED_PULLBACK, BREAKOUT_RETEST, SND_FRESH_FIRST_TOUCH), then by `setup_id`.
- The duplicate keeps its own lifecycle, so per-type research statistics stay independent.
- The plan fails the technical check `DUPLICATE_OPPORTUNITY`, so a duplicate is never ENTRY_READY. Replay
  signals skip it, so it never produces a second simulated fill.
- Concurrent ENTRY_READY candidates that are not yet consumed are resolved by the existing single-entry rule
  (highest Current Setup Score; `SINGLE_ENTRY_SUPERSEDED`). Replay signals also skip superseded plans.
- Profile A1 enables a single entry type and is unaffected.

## Type 2 entry integrity: the original touched zone (final correction)
A Type 2 setup is the causal chain **first touch → confirmation → pullback** on one zone. That zone is the
**original touched zone**: the usable member whose proximal edge the first-touch candle reached
(`touched_zone_id`, `touched_zone_range`). It is fixed at the first touch, together with its touch evidence and
the structural stop anchor.

- **Entry range at confirmation** = the touched zone, intersected with the zones that
  1. were already members of the group at the first touch,
  2. are still members at the confirmation close,
  3. strictly overlap the touched zone, and
  4. are not EXHAUSTED at that close.

  If those zones share no common range with the touched zone, the entry range is the touched zone itself. The
  basis text says which case applied ("original touched zone …").
- **Merges do not move the entry.** A zone that joins the group after the touch (a bridge, an adjacent
  higher-timeframe zone, a later M5 zone) is context and confluence only. It never replaces the touched zone,
  never moves the range onto an untouched zone, and never widens it. Timeframe priority never replaces the anchor.
- **Second touches** count only at the touched zone's own proximal edge, while that zone is armed. A return that
  reaches only an adjacent zone of the group is not a second touch.
- **Touched zone no longer eligible.** When the touched zone is broken, expires or becomes EXHAUSTED before the
  entry, the setup ends (INVALIDATED or EXPIRED, with `original touched zone … ended: …` as the reason). No other
  zone is substituted. Another zone of the group can later host a new setup only at its own first distinct touch,
  with a new identity and no inherited touch or confirmation evidence.
- The invalidation (frozen anchor distal) and expiry rules are unchanged.
- Before confirmation, the plan shows `reference_range`: the touched-zone range that would be frozen. It is
  marked "not frozen until confirmation".

### EXHAUSTED zones (default A1)
A zone is EXHAUSTED from the close of its `max_retests`-th visit candle (snd default 3). EXHAUSTED zones stay in
the context, structure, grouping, confluence and diagnostics layers; they are not removed globally. In default A1
they never anchor or define a Type 2 entry:

- an EXHAUSTED touched zone opens no setup (recorded in `exhausted_touch_skips`);
- a touched zone that becomes EXHAUSTED before the entry ends the setup EXPIRED (a fill in the same candle takes
  precedence);
- an EXHAUSTED overlapping member is left out of the intersection (`excluded_exhausted_zone_ids`).

`setup.exhausted_entry_anchor: true` is an **experimental, off-by-default, not approved** switch that keeps such
zones. Any entry it produces carries `exhausted_entry_anchor: true`, `entry_range.exhausted_zone_ids` and an
"EXPERIMENTAL" basis note, so research statistics can separate it.

Type 1 (fresh first touch) and Type 3 (breakout retest) are not affected.

## Distinct touches
A touch is a walk candle reaching the near edge (DEMAND: low ≤ edge; SUPPLY: high ≥ edge). It counts as
**distinct** only while the zone defining that edge (the outermost usable member at the first touch; afterwards
the original touched zone of a Type 2 setup) is **armed**. Arming is
tracked per zone, so it survives group changes:

- A zone starts armed if its first usable candle opens at least `rearm_atr` (0.5 × ATR(M15)) away from its edge.
- Any touch disarms it.
- A later close at least `rearm_atr` beyond the edge re-arms it.

So consecutive candles inside the zone count as one touch. Touch count and touch times are recorded, and later
touches never extend the expiry.

## Tracked fields (per setup)
- Identity and zone:
  - `setup_id` (stable hash of entry type, side, member zones usable at the first touch and first-touch time)
  - `entry_type`, `zone_id`, `member_zone_ids`, `group_id` (the group at the first touch)
  - `lineage_zone_ids`, `current_group_id`, `group_changes`, `region` (first-touch envelope)
  - `duplicate_of` / `merged_into` when applicable
  - `zone_formation_time_raw`, `zone_available_time_raw`
- Touches:
  - `first_touch_time_raw`, `touch_times_raw`, `distinct_touch_count`
- Confirmation:
  - `confirmation` (type, timeframe, kind, level, `time_raw`, `visible_time_raw`, value)
  - `confirmation_latency_seconds`, `confirmation_age_seconds`
- Entry geometry:
  - `touched_zone_id`, `touched_zone_range` (Type 2: the original touched zone), `reference_range` (before confirmation)
  - `entry_range` (frozen at confirmation: low/high/near/far edge, basis, `touched_zone_id`, `zone_ids`,
    `excluded_exhausted_zone_ids`)
  - `exhausted_entry_anchor` (true only with the experimental switch)
  - `anchor` (frozen structural zone and distal)
- Departure:
  - `departure` (departed, first departure time, maximum departure in ATR, returned to range, return time)
- Endings:
  - `expiry_time_raw`, `invalidation`, `consumption`, `revocations`, `terminal_reason`
- `history`: the full transition path, with a time and a reason for every step.

## Timing rules (no look-ahead)
- **Confirmation** counts from `visible_time_raw` = break candle open + its timeframe (the candle has closed).
  A confirmation from a higher timeframe is used only once that higher-timeframe candle has closed.
- **Revocation**: a confirming break later marked `REJECTED` revokes the confirmation from the time that
  rejection became visible. Before that time the setup stays confirmed.
- **Consumption**: an order presented at a close is filled on the next walk candle. MARKET fills at its open.
  LIMIT fills if the candle reaches the near edge. The candle that consumes a setup cannot also start the next one.
- **Invalidation**: an M15 close beyond the frozen anchor distal by `invalidation_close_atr` (0.1 ATR)
  invalidates the setup, and the zones of that group end (they host no new setups). A contradictory event (an accepted
  significant opposite M15 CHoCH; any opposite M5 CHoCH for profile C) after the confirmation invalidates the
  setup but not the zone.
- **Expiry**:
  - `tapped_valid_minutes` (120): from the first touch to the confirmation.
  - `confirmed_valid_minutes` (120): from confirmation visibility to the entry, awaiting pullback included.
  - A higher-timeframe zone is not born expired: its touches are measured on walk candles as soon as it exists.
- Terminal setups stay visible for `terminal_display_minutes` (60), so the reason for NO TRADE can be explained.

All thresholds are ATR-normalised and provisional until historical validation (`replay-and-ablation.md`).
