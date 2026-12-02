# SND setup lifecycle (Phase 4.1)

Source: `src/scalpkit/engines/setups.py`. Tests: `tests/test_phase41_lifecycle.py`.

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

## Distinct touches
A touch is a walk candle reaching the near edge (DEMAND: low ≤ edge; SUPPLY: high ≥ edge). It counts as
**distinct** only while the setup is **armed**:

- The walk starts armed if the first usable candle opens at least `rearm_atr` (0.5 × ATR(M15)) away from the edge.
- Any touch disarms it.
- A later close at least `rearm_atr` beyond the edge re-arms it.

So consecutive candles inside the zone count as one touch. Touch count and touch times are recorded, and later
touches never extend the expiry.

## Tracked fields (per setup)
- Identity and zone:
  - `setup_id` (stable hash of entry type, side, member zones and first-touch time)
  - `entry_type`, `zone_id`, `member_zone_ids`, `group_id`
  - `zone_formation_time_raw`, `zone_available_time_raw`
- Touches:
  - `first_touch_time_raw`, `touch_times_raw`, `distinct_touch_count`
- Confirmation:
  - `confirmation` (type, timeframe, kind, level, `time_raw`, `visible_time_raw`, value)
  - `confirmation_latency_seconds`, `confirmation_age_seconds`
- Entry geometry:
  - `entry_range` (frozen at confirmation: low/high/near/far edge and basis)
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
  invalidates the setup, and the zone group is dead for new setups. A contradictory event (an accepted
  significant opposite M15 CHoCH; any opposite M5 CHoCH for profile C) after the confirmation invalidates the
  setup but not the zone.
- **Expiry**:
  - `tapped_valid_minutes` (120): from the first touch to the confirmation.
  - `confirmed_valid_minutes` (120): from confirmation visibility to the entry, awaiting pullback included.
  - A higher-timeframe zone is not born expired: its touches are measured on walk candles as soon as it exists.
- Terminal setups stay visible for `terminal_display_minutes` (60), so the reason for NO TRADE can be explained.

All thresholds are ATR-normalised and provisional until historical validation (`replay-and-ablation.md`).
