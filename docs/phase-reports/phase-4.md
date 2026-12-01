# Phase 4: Trade planning, risk, eligibility (public summary)

**MT5 AI Scalping Intelligence (MASI)**, engine package `scalpkit` 0.4.0. Date: 2026-12-01.

Status: **complete. 201 offline tests pass; live read-only validation ran on all 14 instruments in both modes.** No current live setup qualified, and that is reported as NO TRADE / WAIT without weakening any rule. A clearly labelled **synthetic** example demonstrates a full entry-ready plan.

Baselines preserved: tags `phase2-baseline` (`bf3e539`) and `phase3-baseline` (`58b20ac`). Every earlier test still passes. No external project was modified. MT5 access remains read-only, and nothing can place orders.

> This report avoids account identifiers, balances and broker-identifying details. Live results are summarised in counts and ATR/RR terms.

---

## 1. Files created and modified

**Created** (`src/scalpkit/…`)

| File | Purpose |
|---|---|
| `decision/plan.py` | entry, structural stop, structural targets, costs, money, margin, eligibility checks, lifecycle |
| `decision/lifecycle.py` | setup states, allowed transitions, evidence trail |
| `decision/score.py` | Current Setup Score (provisional) |
| `decision/account.py` | account state, performance balance, persistent HWM, kill switches |
| `engines/plan_runner.py` | orchestration per symbol and universe; modes, risk scenarios, single-entry rule |
| `report/plan_report.py` | text report, HTML side panel, plan charts |
| `demo.py` | offline **synthetic** demonstration (no MT5, no broker data) |
| `tests/test_phase4.py` | 40 new tests |

**Modified:**
- `engines/confluence.py`: exposes the confirmation and liquidity events.
- `report/chart_svg.py`: trade-plan layer, projection area.
- `cli.py`: `scalp`, `demo`.
- `config/engine.example.yaml`: `plan:` section.
- `config/risk.example.yaml`: `open_positions`, `costs:`.

## 2. Entry detection

Plans are built from Phase 3 confluence setups on **zone groups** (nested zones vote once). The setup types recognised come from the evidence families: zone retest, S/R confluence, breakout-retest (flipped level), liquidity sweep and reclaim, close-confirmed BOS/CHoCH, HTF alignment, LTF confirmation, volatility/spread suitability.

| State | Entry type | Price | Direction |
|---|---|---|---|
| POTENTIAL / TAPPED | CONFIRMATION_BASED | near edge of the entry range (reference) | WAIT |
| CONFIRMED, price inside the range or ≤ 0.25 ATR beyond the near edge | MARKET | current price | BUY / SELL once risk and data checks pass |
| CONFIRMED, price farther but within max chase (1 ATR of the group) | LIMIT | range edge (pullback order at the zone) | BUY / SELL once checks pass |
| CONFIRMED_PRICE_DEPARTED | none | n/a | NO TRADE (no chasing) |

- **Entry range** = the group core (the intersection of member zones, else the anchor zone).
- **Maximum deviation** = 0.25·ATR(M15), giving a tick-rounded no-chase limit.
- **Required confirmation**: an M5 candle-close CHoCH/BOS in the trade direction after the latest tap, not rejected. The confirming event (timeframe, kind, level, timestamp, acceptance) is reported.
- **Expiry**: POTENTIAL = T + 8×M15; TAPPED = tap + 24×M5; CONFIRMED = confirmation + 7×M5.
- **Invalidation**: an M15 close beyond the structural anchor, an opposite *significant* M15 CHoCH after confirmation, or zone invalidation.

All prices are on the chart (BID) basis. A BUY fills at ask; the spread is carried in the estimated net figures.

## 3. Stop-loss methodology

- **Anchor** = the most distal of:
  - the anchor zone's distal line;
  - the M15 sweep extreme since the tap (if within 1 ATR beyond it);
  - the latest confirmed M15 external swing on the protective side (if within 0.5 ATR beyond).
- **SL** = anchor ∓ max(0.15·ATR(M15), 2 × reference spread), rounded **away** from the entry to the broker tick size.
- **Broker minimum stop** (`trade_stops_level` + spread): the stop is only ever **widened** to meet it.
- **Never tightened to fit risk.** If the natural stop exceeds the cap, the technical setup is retained and eligibility is rejected (`RISK_ABOVE_CAP`); this is tested. Stops wider than 2.5 ATR(M15) are technically invalid for scalping (`SL_TOO_WIDE_FOR_SCALPING`).

## 4. Take-profit methodology

- **Candidates in the trade direction**, beyond **both** the entry and the current price:
  - opposing zone groups (near edge);
  - active opposing S/R levels (near band edge);
  - previous-day and verified session levels;
  - confirmed external swings on M15 and H1.
- Candidates within 0.25 ATR are merged, keeping all their sources.
- **TP** = candidate front-run by 0.05 ATR (SELL also + spread, since SELL exits fill at ask), rounded toward the entry.
- **TP1** = nearest ≥ 0.5 ATR; **TP2** = next ≥ 0.5 ATR beyond TP1; **TP3** = only when a further candidate comes from a higher timeframe (H1/D1/PDH/PDL).
- No candidate gives `NO_STRUCTURAL_TARGET`; **targets are never invented** to reach a preferred RR.
- Targets are alternative exits for **one** entry. No layering, grid or martingale.
- **RR**: gross = reward/risk. Net (estimated) = (reward − cost)/(risk + cost), with cost = reference spread + 2 × slippage (0.5 × spread per side) + commission. Commission is **unknown** by default and disclosed in every plan.
- **Minimums**: gross RR ≥ 1.5 is a technical requirement; net RR ≥ 1.5 is an execution requirement.

## 5. Risk and margin calculations

- **Lots**: fixed 0.01, rounded down to the volume step. Broker minimum above it → `MIN_LOT_ABOVE_CONFIG`; e.g. Brent's minimum lot.
- **Monetary risk** = |entry−SL| / tick_size × tick_value_loss × lots, using **verified broker values**. Reward uses tick_value_profit. Costs in money are **estimated** and labelled.
- In live runs, every plan is verified with `order_calc_profit` (loss at SL, profit at TP1) and `order_calc_margin` (margin at entry), calculation only. **Live check: 28/28 plans, median deviation 0%, max 2.3%** (cross-currency tick values).
- Margin otherwise = snapshot calculator margin scaled to the entry (labelled as an estimate).
- **Checks**:
  - risk + estimated cost vs cap (2% default; 3% / 5% only via `--risk-scenario moderate|wide`, never automatic);
  - margin ≤ 50% of free margin;
  - minimum lot / lot step;
  - net RR;
  - cost share of the stop ≤ 15%;
  - spread spike;
  - trade mode;
  - kill switches;
  - declared open positions vs max 1;
  - single entry per symbol.
- **Kill switches**: performance balance = realized balance − net deposits/withdrawals (manual cash-flow ledger). Before the HWM first reaches 300 the floor is the $50 hard stop. After that, a **persistent** HWM gives a 25% trailing floor, which applies even below 300. Floating equity only raises `EQUITY_NEAR_FLOOR`. Account state is persisted locally (gitignored).

## 6. Current Setup Score (0–100, provisional)

| Family | Weight | Source |
|---|---|---|
| zone_quality | 15 | confluence A |
| snr_confluence | 10 | confluence B (max level, breakout-retest bonus) |
| market_structure | 15 | **max**(setup-TF break, liquidity sweep), merged because they are correlated |
| htf_alignment | 15 | H1 external structure |
| entry_confirmation | 15 | M5 confirmation after the tap |
| volatility | 10 | M15 regime |
| execution | 10 | 1 − cost/(0.15·SL); ×0.5 when ELEVATED, 0 when SPIKE |
| net_rr | 10 | clip((net RR TP1 − 1)/2, 0, 1) |

All weights and thresholds are **provisional** until historical validation. The score is not a win probability. **Hard rejections are evaluated independently** and override any score (tested: a score above 80 with `RISK_ABOVE_CAP` → NO TRADE). It is kept separate from the Phase 5 Asset Behaviour Score.

## 7. Setup lifecycle

States: POTENTIAL, TAPPED, CONFIRMED, CONFIRMED_PRICE_DEPARTED, RISK_VALIDATED, ENTRY_READY, REJECTED, EXPIRED, INVALIDATED.

**Allowed transitions:**
- start → POTENTIAL | TAPPED;
- POTENTIAL → TAPPED;
- TAPPED → CONFIRMED;
- CONFIRMED → RISK_VALIDATED | CONFIRMED_PRICE_DEPARTED;
- RISK_VALIDATED → ENTRY_READY;
- any non-terminal state → REJECTED | EXPIRED | INVALIDATED.

DEPARTED, REJECTED, EXPIRED and INVALIDATED are terminal; illegal transitions raise an error (tested). Each step records its timestamp, reason and evidence. **Only ENTRY_READY carries BUY/SELL.** Every other state is WAIT or NO TRADE, so stale, expired or superseded setups can never be shown as actionable.

The technical status (VALID / WAITING / INVALID) is kept separate from trade eligibility:
- ACCOUNT_AWARE mode: ELIGIBLE or REJECTED, with reasons;
- MARKET_INTELLIGENCE mode: "NOT_EVALUATED", with `account_limitations` listed.

## 8. Automated test results

**201 tests, all pass** (`python -m unittest discover -s tests -t .`, about 100 s).

By phase: Phases 1–3 total 161; Phase 4 (`test_phase4`) 40.

Phase 4 coverage:
- BUY and SELL entries: market inside the range, market within deviation, limit beyond deviation, confirmation-based when tapped;
- price-departed → NO TRADE;
- structural SL with ATR buffer and with spread buffer; tick rounding (0.01 / 0.00001 / 0.25 ticks); broker minimum stop only widens; swing protection; too-wide stop invalid; stop never tightened under a tiny cap;
- TP merge / separation / HTF-only TP3; no TP3 without HTF; no target → no fabrication; wrong role and behind-price levels ignored;
- net RR formula and commission disclosure;
- broker tick-value money; margin estimate vs calculator override; minimum lot and lot step; margin too high;
- drawdown: hard stop, persistent HWM, trailing floor below 300, deposits excluded, equity advisory, halt blocks plans;
- single entry per symbol; position limit; stale quote blocks both modes; modes; explicit risk scenarios only;
- lifecycle valid and illegal transitions, every generated path valid with timestamps; expiry;
- score weights, max-merge, spike; hard rejection beats a high score;
- **plan candle-by-candle prefix invariance**; synthetic demo; fake-MT5 pipeline in both modes with zero trading calls.

## 9. No-look-ahead validation

- **Plans, candle by candle**: for 20 consecutive M5 cut points, plans computed from the truncated data equal plans computed from a longer series analysed at the same time T (same symbol metadata). Identical.
- All Phase 2–3 replay and multi-timeframe look-ahead tests still pass. Higher-timeframe candles not closed at T are excluded, and altering future HTF values leaves results unchanged.

## 10. Live multi-asset results (read-only)

Market Intelligence run and Account-Aware run, about 14:21 UTC, 14/14 instruments.

| | Market Intelligence | Account-Aware |
|---|---|---|
| plans | 28 | 28 |
| technically VALID (confirmed, entry possible) | **0** | **0** |
| ENTRY_READY | **0** | **0** |
| account-eligible | n/a (limitations listed) | 1 (an SPX500 potential setup that would pass the account checks if triggered) |
| states | 19 POTENTIAL, 1 TAPPED, 3 CONFIRMED_PRICE_DEPARTED, 4 REJECTED, 1 INVALIDATED | 23 REJECTED, 3 DEPARTED, 1 POTENTIAL, 1 INVALIDATED |
| decisions | WAIT 12 · NO TRADE 2 | WAIT 1 (SPX500) · NO TRADE 13 |

Most frequent findings (account mode, counts of plans):
- `COST_TOO_HIGH_VS_SL` 19;
- `RISK_ABOVE_CAP` 9;
- `NET_RR_BELOW_MINIMUM` 9;
- `GROSS_RR_BELOW_MINIMUM` 5;
- `MIN_LOT_ABOVE_CONFIG` 1 (Brent).

Interpretation: with a fixed 0.01 lot and a 2% cap on the reference balance, structural M15 stops on gold, silver and the large indices exceed the cap. On FX pairs the estimated cost (about 2× spread) is 30–50% of a structural M15 stop. The engine reports this rather than tightening stops or loosening thresholds.

## 11. Technical vs account-eligible setups

- **Technical** (Market Intelligence): every plan shows entry, SL, TPs, RR, money and margin regardless of affordability, with `account_limitations`. At the time of the run no setup was confirmed and within reach: 3 confirmed setups had already departed (> 1 ATR), and the rest were potential or tapped.
- **Account-Aware**: the same plans with binding checks. 23 plans were rejected with explicit reasons; the one eligible plan is still POTENTIAL (WAIT).
- **No profitability is claimed.** No live opportunity was fabricated.

## 12. Annotated trading-plan charts

Charts are SVG (static) and HTML (interactive, responsive, with **10 layer toggles including "Trade plan"**, hover details and a side panel). They show:
- the entry range band and exact entry (with its type);
- SL with its ATR distance;
- TP1/TP2/TP3 with gross and net RR;
- red risk and green reward regions in a projection area right of the last candle;
- current bid/ask;
- a confirmation marker (★) and the invalidation line;
- a header with direction, lifecycle state, technical status, eligibility, the provisional score and the issues.

- **Live**: plan charts for all 14 instruments (M15, M5) from actual MT5 candles. Kept local (not published).
- **Synthetic** (labelled `SYNTHETIC`, fictitious symbol, generated data): `python -m scalpkit demo` reproduces an ENTRY_READY **BUY LIMIT** plan.
  - Path: TAPPED → CONFIRMED (M5 CHoCH up) → RISK_VALIDATED → ENTRY_READY.
  - SL 0.48 ATR beyond the structural anchor; TP1/TP2/TP3 at structural levels (TP3 from H1).
  - Provisional score 79.9.
  - Account limitation shown: `COST_TOO_HIGH_VS_SL`.

## 13. Known limitations

1. No historical validation yet: weights, thresholds and RR minimums are provisional. Zone, level and plan accuracy is unmeasured (Phase 5/7).
2. Commission is unknown unless configured. Slippage is a fixed assumption. Candle spreads understate cost.
3. Account limits use a manually declared `open_positions`; position and deal queries stay blocked by design.
4. Session-based spread and levels depend on the verified UTC conversion range (DST calendar still unverified).
5. The 500-candle live window limits higher-timeframe context.
6. M5 confirmation accepts PENDING (not yet accepted) breaks; only REJECTED ones are excluded.
7. Entry-ready setups are rare by construction (strict no-chase, structural stops, cost checks). This is intended, but it means live demonstrations often show WAIT / NO TRADE.
8. No economic-news filter (MacroPulse integration deferred). News status is always reported as UNAVAILABLE, never as low risk.

## 14. Recommended Phase 5 implementation (Asset Behaviour Profiling)

1. **History**: deeper read-only history per instrument (e.g. 6–12 months M5–H1) into a local, gitignored store; validation with the gap classifier.
2. **Replay runner**: candle-by-candle replay of zones, levels, structure and plans using only data available at each step (the existing harness).
3. **Event statistics** per symbol × timeframe × session (UTC-verified only) × regime: zone reaction/failure rate, fresh vs retested, MFE/MAE, time to reaction, breakout-retest success, false-breakout rate, spread/ATR, gross and net RR of hypothetical structural trades.
4. **Bias controls**: de-clustered overlapping events, block bootstrap by day, Wilson intervals, `n_effective`, placebo levels (lift over random), frozen definitions with out-of-sample windows.
5. **Asset Behaviour Score**, separate from the Current Setup Score, with reliability flags (`INSUFFICIENT_SAMPLE`). No probabilities unless calibrated.
6. A `/mt5-scan`-style ranking (ABS × current opportunities) as an engine command first, with Claude skills afterwards.

## 15. Git commit and publication readiness

- Phase 4 is committed locally on `main` (hash in the hand-over message). No remote has been pushed.
- Publication preparation and the pre-publication security audit follow in a separate step. **No public push happens without explicit approval.**
