# Trading profiles (Phase 4.1)

Profiles and entry types are **two independent dimensions**. A profile is a named set of overrides for the
engine sections `setup`, `plan` and `confluence` (see `engine.example.yaml` → `profiles`). Entry types are
selected per profile and can be overridden with `--entry-types` without touching any other profile parameter.
Profiles never change the account risk policy (`risk.yaml`).

```bash
masi scalp --provider synthetic                         # A1 (default)
masi scalp --provider synthetic --profile B             # experimental
masi scalp --provider synthetic --source 2:2468:m1 --profile C     # experimental, synthetic M1 candles
masi scalp --provider synthetic --entry-types SND_CONFIRMED_PULLBACK,BREAKOUT_RETEST
```

| Profile | Status | Entry types | What differs |
|---|---|---|---|
| **A** | frozen baseline | (v0.4.0 behaviour) | Not a live code path. Reproduce it from the release tag `v0.4.0-alpha` (commit `b736480`): `python scripts/baseline_compare.py`. Asking for `--profile A` is refused. |
| **A1** | **default** (corrected conservative) | `SND_CONFIRMED_PULLBACK` | v0.4.0 thresholds plus the verified Phase 4.1 correctness fixes. |
| **B** | experimental (balanced) | `SND_CONFIRMED_PULLBACK`, `BREAKOUT_RETEST` | Confirmation also by a zone rejection candle or a sweep-and-reclaim; pending pullback limit however far price departed; 180-minute confirmed window; `FIRST_MEANINGFUL` target policy. |
| **C** | experimental (aggressive M1) | `SND_CONFIRMED_PULLBACK`, `SND_FRESH_FIRST_TOUCH` | Walks M1 candles (falls back to M5, disclosed, when there is no M1 data); M1 structure / sweep triggers; contradiction on any opposite M5 CHoCH; 45-minute windows; spread gate `NORMAL_ONLY`; maximum stop 1.5 ATR. |

## A1 is not identical to A
A1 is *not* claimed to reproduce v0.4.0-alpha. The intentional differences:

1. Confirmation is persistent per setup. A second touch no longer resets it, and leaving the entry range is
   a flag rather than the terminal state `CONFIRMED_PRICE_DEPARTED` (setup lifecycle: `snd-setup-lifecycle.md`).
2. Execution checks (`COST_TOO_HIGH_VS_SL`, `NET_RR_BELOW_MINIMUM`, spread spike, quote, trade mode) block
   `ENTRY_READY` in Market Intelligence mode too. In v0.4.0 they were account-only checks.
3. SELL targets no longer add the spread a second time (`execution-costs.md`). BUY figures are unchanged.
4. In Market Intelligence mode the single-entry rule flags the lower-ranked plan (`SINGLE_ENTRY_SUPERSEDED`)
   instead of rejecting it. Account-aware mode is unchanged.
5. A trade whose estimated loss would take the performance balance to the active floor is rejected
   (`RISK_WOULD_BREACH_FLOOR`). `EQUITY_NEAR_FLOOR` is an advisory warning.
6. A setup needs a distinct touch after its zone became usable. Consecutive candles inside the zone count as one touch.

Run `python scripts/baseline_compare.py` to see A and A1 side by side on the same inputs.

## Invariants (every profile)
- Structural stop loss, never tightened to fit the risk cap.
- Structural, cost-aware targets.
- Cost-aware execution checks.
- The approved account risk controls (USD100 reference, 0.01 lot, 2% cap, USD50 hard stop / 25% HWM drawdown).
- Explicit invalidation and expiry.
- Closed-candle evidence only (no look-ahead).
- A single entry per setup and per symbol.
- Read-only market access.

`tests/test_phase41_profiles.py` checks profile isolation, entry-type isolation, determinism, and that no
profile touches the risk policy.

## Profile C and M1 (known limitation)
- C walks **M1**. The live provider fetches the last 500 closed M1 candles (about 8.3 hours), and replay uses the
  same window by default (`lookback: live`). A C setup lives at most 90 minutes (45 tapped + 45 confirmed), so
  every setup that can still be acted on lies inside the window.
- Zones from higher timeframes can predate the M1 window. Their earlier touches are then unknown: the setup walk
  waits for the evidence warm-up before it starts new setups and discloses this in `setup_walk_note`.
- Cost (measured on synthetic `2:1500:m1`, one process): with the live window C costs about the same per step as
  A1 (about 180 ms); on the full M1 history it costs about 910 ms per step. Most of the remaining time is in
  indicator and structure computation, which is not incremental. Making it incremental is an architectural
  change and was deferred.
- Without M1 data (most CSV sets, synthetic sources without `:m1`), C falls back to the M5 walk and says so.
- With cross-entry-type de-duplication, a fresh first touch and the confirmed pullback of the same touch cycle
  never both execute: see `snd-setup-lifecycle.md`.

## Status
B and C are **research hypotheses**. They are not calibrated and never the default. No profile has been
validated on historical data yet; see `replay-and-ablation.md` for the framework that will do it.
