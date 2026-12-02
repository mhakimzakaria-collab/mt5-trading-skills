# Entry types (Phase 4.1)

Every setup and every trade plan carries `entry_type`, and setup IDs encode it: `ST1-…`, `ST2-…`, `ST3-…`.
Entry types can be combined freely, and enabling one never changes another type's setups
(`tests/test_phase41_profiles.py::test_adding_a_type_does_not_change_another_types_plans`).

| # | Entry type | Status | Trigger | Entry |
|---|---|---|---|---|
| 1 | `SND_FRESH_FIRST_TOUCH` | experimental, off by default | Fresh zone scoring ≥ `fresh_min_zone_score` (70), price within `fresh_limit_max_atr` (1.5 ATR) | Pending limit at the near edge before the first touch. The first touch fills it (consumed) or ends it. |
| 2 | `SND_CONFIRMED_PULLBACK` | **primary** (A1) | Distinct first touch, then a confirmation (STRUCTURE by default; others per profile) | The pullback into the entry range frozen at confirmation. A later touch does **not** need a new BOS unless `require_reconfirmation: true`. |
| 3 | `BREAKOUT_RETEST` | experimental, off by default | Accepted external M15 break (`retest_require_accepted`) | Retest of the broken level within a ±0.25 ATR band, within 180 minutes. |

All types share the same departure rule (`setups.classify_position`):

- **MARKET**: price inside the range, or ≤ `entry_dev_atr` beyond the near edge.
- **LIMIT**: price departed but within `pullback_limit_max_atr`. A pending limit sits at the near edge.
- **AWAIT_PULLBACK**: price departed further than that. No order.
- **AWAIT_RECLAIM**: price is beyond the range on the stop side.

All types also share the structural stop, the target selection, the cost model and the risk checks.
