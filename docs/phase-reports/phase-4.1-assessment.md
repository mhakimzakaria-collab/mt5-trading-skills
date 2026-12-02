> Archived pre-implementation audit (Phase 4.1 assessment, approved before implementation). File and line references point to v0.4.0-alpha. What was implemented is in [phase-4.1-implementation.md](phase-4.1-implementation.md).

# MASI Phase 4.1: Trading Opportunity and Filter Calibration Audit

**Status:** assessment only. No source code was changed, nothing was committed or pushed, and Phase 5 was not started.
**Baseline:** `v0.4.0-alpha` (tag → `b736480`), which is also `main`, `origin/main` and the working branch HEAD. Working tree clean.
**Environment:** cloud Linux container, Python 3.13.18, editable install, no MetaTrader 5 (as required).
**Test suite:** `python -m unittest discover -s tests -t .` gives **233 tests, OK** (41.5 s).

Evidence labels used throughout:
- **[V-code]**: verified by reading the source, with file and line.
- **[V-num]**: verified by running the code on synthetic data or the existing test helpers. This is *functional* evidence only and says nothing about market performance.
- **[H]**: hypothesis. Needs historical data to confirm or reject.
- **[R]**: reported in the Phase 4 handover; not reproducible here because there is no live MT5.

---

## 0. Executive answer

> **Is MASI too restrictive to be a practical scalping intelligence system, or are the NO TRADE results justified?**

**Both, at different layers. The evidence does not support "market conditions alone explain it", and it does not support "MASI is broken" either.**

1. **Account-Aware NO TRADE is mostly a justified consequence of the approved account policy and real costs.** [V-code + R]
   - The reference balance is USD 100, the cap is 2% (USD 2), and the lot is a fixed 0.01.
   - At that size, structural M15 stops on gold, silver and the large indices cannot fit under USD 2. This is arithmetic, not a defect, and the rules correctly refuse to tighten stops.
   - FX is blocked mainly by `COST_TOO_HIGH_VS_SL` (≤ 15%). With commission unknown, the cost model is about 2 × spread. That gate therefore requires a stop of at least about 13.3 reference spreads.
   - The cost model has measurable flaws in both directions (§6): SELL plans count the spread twice, slippage is charged on limit fills, and commission is left out. None of these is large enough on its own to explain 30–50% cost shares.
2. **Market-Intelligence NO TRADE (0 of 28 technically valid) was *not* caused by financial filters.** [V-code] Account and execution checks do not block in that mode (`plan.py:361`). The bottleneck there is the **technical entry-timing pipeline**: tap recency, the M5 confirmation trigger, the chase limit and short expiry windows.
3. **The entry-timing layer has verified mechanical issues that remove opportunities for reasons unrelated to market quality.** [V-code]
   - Departure is measured on a different price and from a different edge than the entry.
   - A re-tap of the zone erases an earlier confirmation, and that re-tap is exactly when a pullback LIMIT would fill.
   - Confirmations on groups with only higher-timeframe zones can be expired by the time they become visible.
   - Stale confirmations inflate the scores of setups that are only POTENTIAL.
   - Some expiry rules can never fire, so setups vanish silently instead of being reported as EXPIRED.
   - In a synthetic replay (6 seeds × 1,040 M5 steps), **77 of 153 (50%) M5 confirmations were already CONFIRMED_PRICE_DEPARTED the first time they became visible** [V-num]. This shows the mechanism exists. It does not measure how often it happens in real markets [H].
4. **The "major BOS two-candle acceptance" is not an entry bottleneck.** [V-code] The M5 confirmation accepts `PENDING` breaks (`confluence.py:120`). Acceptance only affects significance labels, the invalidation test and retroactive removal of a failed break.
5. **HTF alignment, volatility regime, liquidity sweeps and conflicts are already scoring-only, not gates.** [V-code] The restrictive gates are fewer than they look (§2).

**Conclusion.** MASI is too restrictive **at the entry-timing layer**, partly because of correctable mechanics. It is appropriately strict **at the risk layer**. The single live snapshot (28 plans, one time of day) cannot separate these effects. A chronological calibration study on historical data (§7–§9) is needed before Phase 5. I recommend a short Phase 4.1 implementation that fixes the verified mechanical issues, adds full-reason diagnostics, and builds the replay and ablation harness. **This needs your approval.**

---

## 1. Current trading decision flow (as implemented)

```
Provider snapshot (read-only)                         providers/*
 └─ analysis.run_symbol(T = close of last closed M5)  engines/analysis.py:67
     ├─ align(): every TF truncated to candles closed at T            :29
     ├─ structure.analyze per TF (internal k=2 / external k=5)        engines/structure.py
     ├─ volatility regime per TF, spread assessment (M15 candle spreads)
     ├─ SND zones on H1, M30, M15, M5 (formation + as-of lifecycle)   engines/snd.py
     ├─ S/R levels H1/M30/M15 + daily + session levels                engines/snr.py
     ├─ zone_groups (union of same-side zones; core; anchor = highest TF member)
     └─ confluence.assess per group → setup_state + 7-family score    engines/confluence.py:49
          NOT_NEAR | POTENTIAL_SETUP | TAPPED_AWAITING_CONFIRMATION |
          CONFIRMED_SETUP | CONFIRMED_PRICE_DEPARTED
 └─ plan.build_plan per setup (NOT_NEAR → no plan)    decision/plan.py:134
     entry type → structural SL → structural TPs → costs/money/margin →
     technical / data / account rejections → expiry → invalidation → CSS score →
     lifecycle: INVALIDATED > DEPARTED > EXPIRED > REJECTED > RISK_VALIDATED → ENTRY_READY
 └─ plan_runner.single_entry (≤ 1 ENTRY_READY per symbol)  engines/plan_runner.py:156
```

Precedence matters (`plan.py:362-375`). INVALIDATED, DEPARTED and EXPIRED hide any later rejection reasons in the lifecycle. The reasons are still listed in `technical_rejections` / `account_*`, but there is no single "all reasons" diagnostic.

Gate sets by mode (`plan.py:361`):
- **MARKET_INTELLIGENCE:** technical + data rejections block.
- **ACCOUNT_AWARE:** technical + data + account rejections block. "Account" here also includes execution-quality checks.

---

## 2. Complete filter inventory

Legend for **Affects**:
- **T**: technical validity.
- **E**: execution or cost quality.
- **A**: account or financial eligibility.
- **D**: data integrity.
- **S**: score only.

**Mandatory** means it blocks ENTRY_READY in the stated mode. No threshold has been historically validated (all are labelled *provisional* in the code and docs). "Impact" is the expected effect on opportunity frequency: H = high, M = medium, L = low. These are judgements from the code, not measurements.

### 2.1 Upstream candidate generation (decides whether a setup exists at all)

| # | Filter | Where | Condition / threshold | Mand. | Affects | Dependencies / duplication | Impact |
|---|---|---|---|---|---|---|---|
| U1 | SND base / leg / departure rules | `snd.py` (docstring l.1-32, DEFAULT_PARAMS l.49) | base ≤ 0.5 body ratio and ≤ 1.0 ATR, 1–5 candles; leg ≥ 0.6 body ratio and ≥ 1.0 ATR; **departure ≥ 2.0 ATR** within 3 bars | Yes | T | Defines the candidate universe | H (departure 2.0 is strict) |
| U2 | Max zone width | `snd.py` | width ≤ 1.5 ATR(zone TF) | Yes | T | Interacts with P5 (max SL 2.5 ATR M15): an H1 zone 1.5 ATR(H1) wide is about 3 ATR(M15) | M |
| U3 | Zone invalidation | `snd.lifecycle` l.441-457 | close beyond distal by 0.10 ATR | Yes | T | Overlaps with P10 (M15 close beyond the SL anchor) | L–M |
| U4 | Zone expiry by age | `snd.lifecycle` l.459-461 | `max_age_bars` (e.g. M15 192, M5 288) | Yes | T | — | L |
| U5 | Visit re-arm | `snd.lifecycle` l.432-458 | a new visit counts only after a close ≥ 0.5 ATR(zone TF) away | Yes (timing) | T | Drives "last tap" used by C1/C2. HTF zones re-arm slowly; M5 zones re-arm fast (see C4) | M |
| U6 | Group include statuses | `zone_groups` DEFAULTS | ACTIVE_FRESH, ACTIVE_TESTED, EXHAUSTED | — | T | EXHAUSTED zones still form groups (lenient) | L |
| U7 | Group anchor and core | `zone_groups.py` l.11-16 | core = intersection; anchor = highest-TF member | Yes (geometry) | T | **Entry from the narrow core, SL from the anchor (HTF) zone's distal** gives wide stops, which feed P5 and A3 | H for metals and indices |
| U8 | S/R level rules | `snr.py` | cluster 0.35 ATR, break 0.25 ATR, etc. | No (score B, targets) | S, T via targets | Feeds the TP candidates | M (through P7) |

### 2.2 Setup state machine (`confluence.assess`)

| # | Filter | Where | Condition / threshold | Mand. | Affects | Dependencies / duplication | Impact |
|---|---|---|---|---|---|---|---|
| C1 | Watch distance | `confluence.py:150` | dist ≤ `watch_atr` 3.0 ATR(M15), else NOT_NEAR (no plan) | Yes | T | — | L |
| C2 | Tap recency | `confluence.py:70` | `asof − last_visit ≤ 8 × M15` (2 h) | Yes | T | **Same 2 h as C3 and P9b** (triplicated constant) | M |
| C3 | LTF confirmation (family E) | `confluence.py:114-125` | M5 internal or external CHoCH/BOS in the trade direction, `break_time ≥ last_visit`, ≤ 24 M5 bars after the tap, acceptance ≠ REJECTED | **Yes, primary gate** | T (+S) | Depends on M5 swings (k=2, ≥ 0.5 ATR zig-zag) and a break close ≥ 0.10 ATR(M5) beyond the **latest unbroken kept swing**. Also counted in the confluence score and the CSS | **H** |
| C4 | Re-tap resets confirmation | `confluence.py:64-70, 120` | `last_visit` = max over **all** member zones; confirmation must follow the latest visit | Yes (implicit) | T | A pullback into an M5 member zone after confirmation (the moment a LIMIT fills) reverts the setup to TAPPED | **H** [H for frequency] |
| C5 | Chase limit / departure | `confluence.py:144-147` | `dist ≤ max_chase_atr` 1.0 ATR(M15) from the **envelope proximal**, using the **last M15 close** | Yes | T | **Inconsistent with the plan**, which uses the live bid and the **core** edge (P1). The M15 close can be up to 10 min older than T | **H** |
| C6 | Families A, B, D, F, G, HTF conflicts, D1 conflicts, congestion, obstacles | `confluence.py:72-181` | scoring and listing only | No | S | HTF alignment is already a scoring factor, not a gate | — |

### 2.3 Plan construction (`plan.build_plan`)

| # | Filter | Where | Condition / threshold | Mand. | Affects | Dependencies / duplication | Impact |
|---|---|---|---|---|---|---|---|
| P0 | Missing ATR, tick or quote | `plan.py:151` | INSUFFICIENT_DATA | Yes | D | — | L |
| P1 | Entry type | `plan.py:167-179` | CONFIRMED: inside the range or ≤ `entry_dev_atr` 0.25 ATR → MARKET; farther → LIMIT at the edge; beyond the range on the stop side → CONFIRMATION_BASED (no entry) | Yes | T | LIMIT has **no upper distance check against the live bid**; it relies on C5 | M |
| P2 | INVALID_GEOMETRY | `plan.py:206` | SL distance ≤ 0 | Yes | T | — | L |
| P3 | Broker minimum stop | `plan.py:200-204` | widen to stops_level + spread | (widens only) | T | Can push P5 | L |
| P4 | SL construction | `plan.py:181-199` | anchor = most distal of the anchor-zone distal, the sweep extreme (≤ 1 ATR) and the M15 external swing (≤ 0.5 ATR); buffer = max(0.15 ATR, **2 × spread**) | Yes (geometry) | T | The spread is in the buffer (protective, legitimate) | M |
| P5 | SL_TOO_WIDE_FOR_SCALPING | `plan.py:208` | SL > 2.5 ATR(M15) | Yes | T | Driven by U2 and U7 | M (H1 anchors) |
| P6 | NO_STRUCTURAL_TARGET | `plan.py:226`, `_targets` l.94-131 | no candidate ≥ 0.5 ATR beyond both the entry and the price | Yes | T | — | L–M |
| P7 | GROSS_RR_BELOW_MINIMUM | `plan.py:251` | **TP1** (nearest candidate ≥ 0.5 ATR) gross RR < 1.5 | Yes | T | TP1 is the *nearest* obstacle of **any** source: M5/M15 zone groups, M15 swings, session levels. TP2 may have a far better RR but is ignored by the gate. For SELL, TP1 also already includes the spread (§6) | **H** (16% of synthetic confirmations) |
| P8 | Invalidation | `plan.py:344-351` | last M15 close beyond the **SL anchor**, or an opposite significant M15 CHoCH after confirmation | Yes | T | Overlaps U3 | L–M |
| P9a | POTENTIAL expiry | `plan.py:333-334` | `T + 8 × M15`: **always in the future, never fires** (dead rule) | — | — | — | — |
| P9b | TAPPED expiry | `plan.py:335-336` | `tap + 24 × M5` = 2 h: **unreachable**, because C2 already drops the tap at 2 h. The setup silently reverts to POTENTIAL or NOT_NEAR instead of being reported EXPIRED | — | — | Duplicate of C2 | — |
| P9c | CONFIRMED expiry | `plan.py:337-338` | `break_open + 300 + 6 × 300` = **30 min after the confirming candle closes** | Yes | T | Anchored to the break time, not the visibility time (C7) | M |
| C7 | HTF-tap visibility latency | combination of U5, C3 and P9c | an H1-only group's tap is known only at H1 close, but stamped at H1 open. An M5 break inside that hour can already be > 30 min old when it becomes visible, so the setup is born EXPIRED | Implicit | T | 2 of 153 synthetic events (both H1) [V-num] | L–M |
| P10 | Data freshness | `plan.py:323-331` | quote age > 60 s; tick − T > 660 s; symbol unavailable | Yes (both modes) | D | — | L (live) |

### 2.4 Execution and account checks (binding only in ACCOUNT_AWARE; listed as `account_limitations` in MI)

| # | Filter | Where | Condition / threshold | Affects | Duplication / notes | Impact |
|---|---|---|---|---|---|---|
| A1 | MIN_LOT_ABOVE_CONFIG | `plan.py:299` | broker min lot > 0.01 | A | — | L (Brent) |
| A2 | RISK_NOT_DETERMINABLE | `:301` | no tick value | A/D | — | L |
| A3 | RISK_ABOVE_CAP | `:303` | risk + estimated cost > 2% × balance basis (USD 2 at the reference) | A | Cost also appears in E1 and E2 | **H** (metals, indices) |
| A4 | MARGIN_TOO_HIGH | `:305` | margin > 50% of free margin | A | — | L |
| E1 | NET_RR_BELOW_MINIMUM | `:307` | TP1 net RR < 1.5 | E (classed as account) | **Subsumes most of P7.** With cost share c, net ≥ 1.5 needs gross ≥ 1.5 + 2.5c (≥ 1.875 at c = 0.15). Cost is also in CSS `net_rr` | H |
| E2 | COST_TOO_HIGH_VS_SL | `:309` | (spread + 2 × slippage + commission) / SL > 0.15 | E (classed as account) | Correlated with E1 and with CSS `execution` (the same 0.15 constant) | **H** (FX) |
| E3 | SPREAD_SPIKE | `:312` | live ≥ 2 × session/hour median | E | Also in CSS `execution` | L–M |
| A5 | TRADE_DISABLED / CLOSE_ONLY | `:314` | broker trade mode | A/E | — | L |
| A6 | ACCOUNT_HALTED | `:316` | kill switch | A | — | situational |
| A7 | EQUITY_NEAR_FLOOR | `:318` | equity − NCF ≤ floor | A | **Docs call it advisory** (`account.py` note, AGENTS §4), but `plan.py` makes it **blocking** | situational |
| A8 | POSITION_LIMIT | `:320` | declared open positions ≥ 1 | A | — | situational |
| A9 | SINGLE_ENTRY_SUPERSEDED | `plan_runner.py:156` | > 1 ENTRY_READY per symbol | A (policy) | **Applied in MI mode too**: it sets lifecycle REJECTED / NO TRADE on a technically valid plan | L |

Unused or inert configuration [V-code]: `plan.max_chase_atr` is never read (only `confluence.max_chase_atr` is used). P9a and P9b cannot fire.

### 2.5 Hard safety gates vs candidate scoring factors (recommendation)

**Keep as hard gates in every profile:**
- read-only access;
- data freshness (P0, P10);
- INVALID_GEOMETRY (P2);
- structural SL never tightened (P4);
- broker minimum stop (P3);
- NO_STRUCTURAL_TARGET (P6);
- structural invalidation (P8, U3);
- the no-chase principle (P1/C5), but measured consistently;
- a minimum *net* RR on the chosen structural target;
- account checks A1–A8 in Account-Aware mode.

**Candidates for conversion to scoring, or for profile-specific thresholds (only after the ablation evidence):**

| Filter | Proposed treatment |
|---|---|
| C2 (2 h tap recency) | Profile-specific window |
| C3 (single M5 trigger type) | Allow additional causal trigger types |
| C4 (re-tap reset) | Keep confirmation across a re-tap that does not close beyond the distal |
| P7 (gross RR on TP1 only) | Either remove (E1 already covers costed RR) or evaluate on the first target that is not a minor obstacle |
| P9c (30 min) | Anchor to visibility; profile-specific |
| E2 (15% cost share) | Keep, but as an execution gate distinct from account. Its threshold should be calibrated, because E1 already covers most of it |
| U1 departure 2.0 ATR | Research variable |

---

## 3. Potential bottlenecks (ranked)

1. **[V-code, V-num] Confirmation trigger vs chase limit (C3 × C5).**
   - The M5 trigger is a close beyond the *latest kept* M5 swing, with zig-zag ≥ 0.5 ATR(M5), plus 0.10 ATR.
   - After a deep pullback with no qualifying lower high, that swing is the origin of the pullback. Price must travel most of the way back before confirmation.
   - Departure is then measured from the **far side** of the group: the envelope proximal, not the core edge where the LIMIT would rest.
   - Synthetic result: 50% of confirmations were first seen as DEPARTED, and 65% were DEPARTED at some point in their window.
2. **[V-code] Re-tap resets confirmation (C4).** A post-confirmation pullback into any member zone, including tiny M5 zones with fast re-arm, makes the confirmation void. That pullback is the LIMIT fill event, so the system withdraws the order exactly when it would fill.
3. **[V-code] Price-basis inconsistency (C5 vs P1).**
   - The setup state uses the last **M15 close** against the **envelope**; the plan uses the **live bid** against the **core**.
   - False DEPARTED is possible when price has already returned. A LIMIT is possible when the live price is far beyond 1 ATR (harmless, but inconsistent).
4. **[V-code, R] TP1-only gross RR (P7).** TP1 is the nearest structural obstacle of any timeframe. 25 of 153 synthetic confirmations (16%) were technically rejected here. The live run had 5 `GROSS_RR_BELOW_MINIMUM` [R].
5. **[V-code, R] Cost share (E2) and net RR (E1)** dominate Account-Aware rejections: 19 and 9 of 28 [R]. They test the same quantity twice, and the CSS penalises it twice more.
6. **[V-code, R] Risk cap at USD 2 with a fixed 0.01 lot (A3)** for metals and indices: 9 of 28 [R]. This is a policy constraint, correctly enforced.
7. **[V-code] Short or unreachable windows (P9a, P9b, P9c, C7).** The effect on frequency is small, but they distort the reporting: setups vanish instead of being reported EXPIRED.

---

## 4. Confirmation latency assessment

### 4.1 Timeline [V-code]

| Step | Rule | Earliest knowable time | Notes |
|---|---|---|---|
| Zone formation | leg-out confirmation candle c closes; departure ≥ 2 ATR within ≤ 3 bars | close of c (zone TF) | Immutable afterwards |
| Zone availability | from the close of c, on the zone TF | H1 zone: the next H1 close | — |
| First retest (tap) | wick touches the proximal after re-arm | **close of the touching candle on the zone's own TF**, stamped with its **open** time | M5 member: ≤ 5 min latency. H1-only group: ≤ 60 min |
| Sweep / rejection | family D (structure sweep or level SWEEP_RECLAIM) | close of the sweeping candle | **Scoring only**; not a trigger |
| Structure confirmation | M5 close ≥ 0.10 ATR beyond the latest kept unbroken swing (k=2 needs 2 right-side candles to confirm the swing) | close of the break candle | `PENDING` accepted. **The two-candle acceptance does not delay entry** |
| Entry eligibility | CONFIRMED, within chase, checks pass | T = close of the break candle | MARKET if ≤ 0.25 ATR beyond the core edge, else LIMIT |
| Price departure | dist > 1.0 ATR(M15) from the envelope proximal using the M15 close | each evaluation | Recomputed statelessly; can recover |
| Expiry | 30 min after the break candle closes; tap dropped 2 h after the visit | — | — |

### 4.2 Two-candle acceptance (specific question)

[V-code] Acceptance (`structure.py:84-101`) does three things:
- labels *external* breaks SIGNIFICANT or FAILED;
- reverts the break state on REJECTED;
- removes a confirmation retroactively when a close returns through the level within 2 bars.

It is **not** required for the M5 entry trigger (`confluence.py:120`). The latency the user suspected therefore does **not** exist for entries. Its only entry-side effect is that the opposite-CHoCH invalidation (P8) needs a *significant* (accepted) M15 CHoCH. That makes invalidation 2 M15 bars slower, which is a protective-side latency.

The actual latency comes from **which swing must be broken** (the latest kept swing after the zig-zag filter), not from acceptance.

### 4.3 Synthetic replay measurements [V-num: functional only]

6 seeds × 1,040 consecutive M5 cut points, default configuration, both modes:

| Metric | Value |
|---|---|
| Unique M5 confirmation events | 153 |
| First state when visible | 77 DEPARTED (50%), 42 ENTRY_READY, 18 REJECTED, 13 POTENTIAL, 2 INVALIDATED, 1 EXPIRED |
| Ever ENTRY_READY / ever DEPARTED | 48 (31%) / 99 (65%) |
| Tap → confirmation (M5 bars, median per seed) | 7–13 (35–65 min) |
| Born expired | 2 (both H1-anchored) |
| Confirmation type | mostly internal CHoCH, mostly PENDING at first visibility |
| MI snapshots with ENTRY_READY | 94 of 6,240 (1.5%) |
| Account-Aware snapshots with ENTRY_READY | 2 of 6,240 |

The account result is dominated by COST_TOO_HIGH_VS_SL, which is driven by the arbitrary synthetic spread and is **not meaningful**.

Synthetic prices are a random walk with occasional impulses. These numbers show that the mechanisms in §3 occur. They **do not** estimate real-market frequencies [H].

### 4.4 HTF structure vs LTF trigger

[V-code] MASI already separates the two:
- HTF (H1) structure is score family C only;
- M15 structure is family F, a score only;
- M5 is the only mandatory trigger.

So HTF confirmation is not what makes it late. The design question is whether the LTF trigger should be:
- (a) the break of the latest kept M5 swing (current);
- (b) an M5 reclaim of the zone proximal or a swept swing (earlier, still close-based);
- (c) an M1 CHoCH or sweep-and-reclaim (earliest).

### 4.5 Can M1/M5 give earlier confirmation without look-ahead?

**Yes, in principle** [V-code for feasibility, H for value]. The requirements:
- Each trigger must be defined on **closed candles** of its own timeframe.
- Swings are usable only after their k right-side bars close (`swings.py` already enforces this).
- The analysis time stays the close of the entry TF.

Practical constraints:
- M1 is already fetched (500 bars) but used only for a preliminary timing flag (`market.py:183`).
- Confluence and structure would need `entry_tf` = M1 support. Profile C must run T on M1 closes.
- That is a cadence change, and it multiplies compute by 5.
- Each new trigger needs a prefix-invariance replay test (AGENTS §4.2).

---

## 5. Technical vs financial eligibility assessment

### 5.1 Verified behaviour [V-code]

- Technical status `VALID / WAITING / INVALID` is computed independently of account checks (`plan.py:380-385`).
- In MI mode, `account_limitations` are listed but never block (`:361`). **Balance, fixed lot, margin, risk cap and drawdown do not suppress technical opportunities in MI mode.**
- Money is computed in MI mode for information against the configured reference balance. It is not binding.

### 5.2 Defects and leaks

1. **Execution quality is classified as "account".**
   - `NET_RR_BELOW_MINIMUM`, `COST_TOO_HIGH_VS_SL` and `SPREAD_SPIKE` are market and execution properties, independent of the account.
   - Because they sit in `reasons_acct`, MI mode shows a setup with net RR 0.4 as RISK_VALIDATED / ENTRY_READY ("technical only"). That overstates MI opportunities. Account mode lumps them in with balance problems, which understates diagnostic clarity.
2. **The single-entry rule acts in MI mode** (`plan_runner.py:156-168`). It rewrites the lifecycle to REJECTED / NO TRADE on technically valid plans. That is a portfolio or account policy leaking into the technical view. `technical_status` stays VALID.
3. **EQUITY_NEAR_FLOOR** is documented as advisory but blocks in account mode.
4. **The CSS mixes technical and execution factors** (execution, net_rr). That is acceptable for ranking, but it should be reported as separate sub-scores.

### 5.3 Proposed explicit classification (one field per plan, e.g. `opportunity_class`)

| Class | Definition (deterministic) |
|---|---|
| INSUFFICIENT_DATA | P0 or P10 fails |
| AWAITING_CONFIRMATION | POTENTIAL or TAPPED, not invalidated |
| PRICE_DEPARTED | confirmed, beyond the chase limit (consistent price basis) |
| EXPIRED | confirmed window elapsed, **or tap window elapsed (now reported, not silent)** |
| TECHNICALLY_INVALID | INVALIDATED, or any technical rejection (P2, P5, P6, P7) |
| TECH_VALID_EXECUTION_INELIGIBLE | technically valid; fails E1, E2 or E3 (new distinct class) |
| TECH_VALID_ACCOUNT_INELIGIBLE | technically and execution valid; fails A1–A9 |
| TECH_VALID_ACCOUNT_ELIGIBLE | all pass (in MI mode: "account not evaluated") |

---

## 6. Trading cost calculation assessment

### 6.1 What the code does [V-code]

| Item | Implementation |
|---|---|
| Price basis | All prices on the BID (chart) basis (`plan.py:3-6`) |
| Reference spread | max(session/hour median of **M15 candle spreads**, live spread) (`plan.py:80-91`). Candle spreads are often the bar minimum, so they understate cost; taking the max with live partly offsets this |
| Cost in price | spread + 2 × (0.5 × spread) slippage + commission (null → 0, disclosed) ≈ **2 × spread** (`:233-239`) |
| Gross RR | (TP − entry) / SL distance |
| Net RR | (reward − cost) / (risk + cost) (`:248`) |
| SL | includes the buffer max(0.15 ATR, 2 × spread); the broker minimum stop adds the spread |
| SELL TPs | moved closer by one spread, because the exit fills at ask (`:127`) |
| Money | broker tick values (loss / profit sides); broker calculator authoritative; risk and cost rounded up, rewards down (`:62-69`); cross-currency +2% when estimated |
| Tick rounding | SL away from the entry, TP toward the entry (conservative). Entry rounded down for BUY and up for SELL: a sub-tick, very slightly optimistic, negligible |

### 6.2 Findings

1. **[V-code, V-num] SELL counts the spread twice, and BUY/SELL are asymmetric.**
   - For SELL, the TP is already shifted by the spread, so its *gross* reward is net of the spread. Then `cost_price` subtracts the spread again in net RR and adds it to risk.
   - Mirrored geometry, same spread (test helper, `make`):
     - spread 0.02: BUY gross/net 1.758 / 1.692; SELL 1.745 / 1.680;
     - spread 0.10: BUY 1.706 / 1.421; SELL 1.647 / 1.368.
   - SELL is penalised on both the technical gate (P7) and the execution gate (E1).
   - Strictly, a SELL position's SL and TP trigger on ask. If the plan's prices are entered literally as order prices, the SELL spread is absorbed once by the trigger and should not be charged again. **The price-basis convention for orders needs to be written down and applied symmetrically.**
2. **[V-code] Slippage is charged on limit fills.**
   - 0.5 × spread per side is applied to every plan.
   - LIMIT entries and TP limit exits normally have no adverse slippage. Market entries and stop exits do.
   - For limit-in / TP-out paths, the modelled cost is about 2 × the spread where a limit-aware model would be about 1 × spread plus commission.
   - **I do not recommend reducing it without evidence.** The ablation should measure slippage on stops and market orders from tick data.
3. **[V-code] Commission is excluded by default.** On raw or ECN accounts the cost is *understated*. It is disclosed, but the cost share and net RR then look better than reality.
4. **[V-code] Is the spread counted more than once?**
   - Once in cost (correct for BUY market entries).
   - Once in the SL buffer (protective distance, not a cost: legitimate).
   - Once in the broker minimum stop (legitimate).
   - Twice for SELL reward (defect, item 1).
   - Cost also enters A3 (risk + cost vs cap). That is correct and conservative.
5. **[V-code] Gate redundancy.** E2 (≤ 15%), E1 (net ≥ 1.5), CSS execution (the same 0.15 constant) and CSS net_rr all penalise the same cost/SL ratio.

### 6.3 Why FX costs are 30–50% of the M15 structural stop

With cost ≈ 2s (s = reference spread):
- cost share = 2s / SL;
- 30–50% means SL ≈ 4–6.7 × s;
- E2 requires SL ≥ 13.3 × s.

SL = (core edge → anchor distal) + max(0.15 ATR, 2s). For FX, 2s often exceeds 0.15 ATR(M15), so the buffer alone is 2s. Anchor zones from M5/M15 are typically 0.3–1.0 ATR(M15) wide. If s/ATR(M15) is about 0.07–0.15 (plausible for standard accounts or quiet sessions [H]), the cost share is 30–60%.

**Assessment:** this most likely reflects **real market and account conditions for M5/M15-sized structural stops** [H], with a modest conservative inflation from slippage on limit fills and, for SELL, the double count. It is **not** primarily an over-tight stop *bug*: stops are structural and never tightened.

It does show a design mismatch: M15-ATR-based zones on FX produce stops of only a few spreads. FX may be viable only:
- in high-ATR sessions;
- with H1/M30 anchors;
- on raw-spread accounts.

This must be measured per instrument × session using real bid/ask tick data (§8), not assumed.

---

## 7. Research profiles (design only, not implemented)

**Common invariants for A, B and C:**
- structural SL, never tightened;
- structural targets only;
- a cost-aware *net* RR gate on the selected target;
- explicit invalidation;
- closed-candle triggers;
- swings usable only after k right-side bars;
- prefix-invariance tests;
- no forced trades;
- read-only MT5 with an unchanged allow-list;
- the account policy unchanged (USD 100 reference, 0.01 lot, 2% cap, kill switches);
- the score is never a probability.

**Recommended prerequisite for all profiles:** the verified mechanical fixes in §10 P1. Otherwise every profile inherits the same artefacts. Profile A should still be kept bit-identical to v0.4.0-alpha as `A0` for the control.

### Profile A: Conservative (control)

The v0.4.0-alpha rules exactly:
- tap ≤ 2 h;
- M5 CHoCH/BOS beyond the latest kept swing;
- chase ≤ 1.0 ATR;
- MARKET ≤ 0.25 ATR beyond the edge, else LIMIT;
- confirmed window 30 min;
- TP1 gross ≥ 1.5, net ≥ 1.5, cost ≤ 15%, SL ≤ 2.5 ATR.

Variant **A1** = A plus the §10 P1 correctness fixes only. This isolates the effect of the fixes from any rule change.

### Profile B: Balanced

| Element | Proposal |
|---|---|
| Zone quality | zone score ≥ threshold (e.g. top tercile of the historical distribution) **or** SND + S/R confluence (family B ≥ x) |
| Trigger (any one, closed M5 candles) | (i) current CHoCH/BOS; (ii) **reclaim**: an M5 close back inside or above the proximal after a penetration, with body ratio ≥ 0.5; (iii) **sweep & reclaim** of an M5 swing inside or at the zone |
| Confirmation persistence | a re-tap that does not close beyond the distal **keeps** the confirmation, and a resting LIMIT counts as filled |
| Entry | LIMIT at the core edge allowed while the confirmation is valid, even if price is beyond the chase; MARKET still bounded by 0.25 ATR. Departure is measured on the live bid from the **core** edge |
| Expiry | confirmation window anchored to visibility time; 6–12 M5 bars (ablation) |
| HTF | H1 alignment scoring only (as now). Optionally, opposite H1 *and* D1 lowers the score; never a hard gate |
| Target RR | gross gate on the **first non-minor target** (exclude M5-sourced obstacles closer than X ATR from TP1 selection, but report them as obstacles), plus the net RR gate kept |
| Correlated confirmations | one structure family: max(sweep, setup break, LTF trigger), so no double counting in the CSS |

### Profile C: Aggressive scalping

| Element | Proposal |
|---|---|
| Analysis cadence | T = close of each **M1** candle (needs M1 history and compute) |
| Trigger | M1 or M5 liquidity sweep of a swing at or inside the zone, then an M1 close back above it (reclaim), **or** an M1 internal CHoCH (k=2) after the tap |
| Stop | structural: sweep extreme + max(0.15 ATR(M5), 2s). M15-ATR caps replaced with M5-ATR caps, documented |
| Targets | nearest structural M5/M15 levels; net RR gate kept |
| Latency | confirmation window 3–10 M1 bars from visibility |
| Session / spread suitability (hard gate) | spread/ATR(M1) ≤ 0.10 (the existing `m1_max_spread_to_atr`) and spread status NORMAL; only UTC-verified sessions where measured median s/ATR(M5) is below a threshold |
| Expectation | the highest frequency, the highest cost share and probably the most rejections from E1/E2 on FX. **Do not assume it is more profitable** |

---

## 8. Filter ablation experiment design

### 8.1 Principles

- **Chronological replay:** step T over every entry-TF close, with candles closed at T only. Reuse `analysis.run_symbol(..., T=...)` and the CSV provider's `--asof` semantics.
- **Episodes:** deduplicate by `(symbol, group_id, tap_time)`. Report candidate, confirmed, ready and traded counts per episode, not per snapshot.
- **Full-reason evaluation:** at each step compute **every** filter's pass/fail. This adds a diagnostic path; no gate changes. Record:
  - sole-blocker counts (the filter is the only reason a setup is not ready);
  - overlap (UpSet) matrices;
  - first-failing filter in pipeline order.

### 8.2 Single-factor ablations against Profile A1

Change exactly one factor at a time. Run pairwise interactions only for the coupled sets {C3, C5, P9c} and {E1, E2, P7}.

| ID | Factor | Levels |
|---|---|---|
| X1 | tap recency C2 | 1 h / **2 h** / 4 h |
| X2 | re-tap reset C4 | **reset** / persist |
| X3 | trigger types C3 | **CHoCH/BOS** / + reclaim / + sweep-reclaim / M1 CHoCH |
| X4 | chase basis and limit C5 | **envelope + M15 close, 1.0** / core + bid, 1.0 / 1.5 / LIMIT unbounded while valid |
| X5 | confirmed window P9c | 3 / **6** / 12 M5 bars; anchor = break vs visibility |
| X6 | MARKET deviation P1 | 0.1 / **0.25** / 0.5 ATR |
| X7 | gross RR gate P7 | **TP1 ≥ 1.5** / first non-minor TP ≥ 1.5 / removed (net only) |
| X8 | max SL P5 | 2.0 / **2.5** / 3.0 ATR |
| X9 | cost share E2 | 0.10 / **0.15** / 0.25 / removed (net only) |
| X10 | net RR E1 | 1.2 / **1.5** / 2.0 |
| X11 | slippage model | **0.5 s per side, all** / market and stop only / measured |
| X12 | SL anchor U7 | **highest TF** / tightest structural member, still structural |
| X13 | SND departure U1 | 1.5 / **2.0** / 2.5 ATR |
| X14 | SELL spread convention | **current** / symmetric |

### 8.3 Execution simulation (realistic, no look-ahead)

- **MARKET:** fill at the next tick, or the next M1 open as a fallback. BUY at ask (bid + measured spread); SELL at bid.
- **LIMIT:** BUY fills when ask ≤ limit; SELL fills when bid ≥ limit. Expires with the setup window. Cancelled on invalidation before the fill.
- **SL/TP:** evaluated on M1 or ticks. If SL and TP are hit in the same bar, **assume SL first** (conservative).
  - BUY SL and TP trigger on bid; SELL SL and TP trigger on ask.
  - Stop slippage taken from the measured distribution.
- **Single entry:** one position at a time per the policy. Optionally run a portfolio view of all 14 instruments with a max of 1 open position.
- **Time stop:** close at session end or after N bars. This is a research parameter; report it.
- **Costs:** real spread (tick data where available; candle spread × a calibrated understatement factor otherwise) and the configured commission.

### 8.4 Metrics (per profile, ablation level, instrument, session and regime)

**Funnel:**
- candidate, confirmed, entry-ready, filled and traded counts;
- rejection counts by filter, sole-blocker counts and overlap matrix;
- confirmation latency (tap → trigger, trigger → visibility);
- price-departed frequency;
- missed opportunity (see below);
- trades per session.

"Missed opportunity" = an episode not traded where a hypothetical entry at the first tap with the structural SL would have reached TP1 before the SL. It is computed only as an **evaluation label**, never used to select entries.

**Outcome (in R and in account currency):**
- gross and net expectancy;
- win rate (Wilson 95% interval);
- profit factor;
- maximum drawdown (R and USD at 0.01 lot);
- MFE and MAE distributions (R and ATR);
- average holding time.

**Uncertainty:**
- n trades and effective n (de-clustered by day);
- block bootstrap by trading day for expectancy, PF and drawdown CIs;
- number of configurations tested (multiple-comparison disclosure; deflated or adjusted significance);
- placebo baseline: random zone or random time entries with the same SL/TP geometry and costs.

### 8.5 Data splits and governance

- **Development:** the first ~60% of history. All exploration and ablations.
- **Validation:** the next ~20%. Select at most a few frozen candidate profiles.
- **Holdout:** the final ~20%. **Locked.** The harness refuses to run on it unless a frozen config hash is supplied, and logs every access. One evaluation per frozen profile.
- Walk-forward re-runs on development and validation for stability. Report per-instrument and per-class results; do not pool away heterogeneity.
- Stopping rule: no profile is promoted on validation unless the net expectancy CI lower bound is above the placebo, the sample meets §9 minimums, and the holdout confirms the sign.

---

## 9. Historical dataset requirements

All 14 instruments are retained: XAUUSD, XAGUSD, EURUSD, GBPUSD, USDJPY, AUDUSD, USDCHF, USDCAD, NAS100, US30, SPX500, GER40, WTI, BRENT.

| Data | Minimum | Preferred | Why |
|---|---|---|---|
| M5, M15, M30, H1 candles (OHLC, tick_volume, spread, time_raw) | 12 months | 18–24 months | Episodes are sparse; three chronological splits; several regimes |
| D1 | 12 months + 120 warm-up bars | 24 months | daily levels, D1 structure |
| M1 candles | 6 months (last part of the period) | 12 months | fill and path simulation (all profiles); Profile C triggers |
| Bid/ask tick data | 4 weeks per instrument covering all sessions | 3 months | real spread distribution by session; candle-spread understatement factor; stop slippage |
| Symbol specs | current | historical changes if any | tick size and value (loss/profit), contract size, stops level, volume min/step, trade mode, currencies |
| Commission schedule | the actual account type | — | net costs (currently unknown) |
| Broker clock / UTC offset history | the full period | — | session tagging (only UTC-verified sessions used) |
| Gap / closure classification | — | — | via the existing `core/gaps.py`; never fill candles |

**Format:** the existing CSV provider layout (`<SYMBOL>_<TF>.csv` + `symbols.yaml`), stored locally and gitignored (`runs/` or a new ignored data directory).

**Rough minimum sample:**
- ≥ 30 trades per instrument class per profile before any class-level statement;
- ≥ 100–200 trades pooled per profile before an expectancy CI is informative;
- if A produces fewer than that over 12 months, extend the history rather than loosen the rules.

**Synthetic fixtures:** for functional validation only (harness correctness, look-ahead tests, determinism). No performance claims.

**Practical constraint [V-num]:** a full analysis takes about 0.25–0.3 s per evaluation (synthetic, 2,600 M5 bars). A naive per-M5 replay of 14 instruments × 12 months is about 1M evaluations, roughly 80 CPU-hours per configuration. Feasible options:
- rolling 500-bar windows, to match the live window;
- evaluating only when a group is within the watch distance;
- parallelism.

An incremental engine would be an architectural change and needs approval.

---

## 10. Proposed implementation changes (for approval; none made)

### P1: Correctness fixes (no rule loosening; Profile A1)

1. **Single price basis for departure:** the same price (live bid, or the last M5 close when replaying) and the same edge (the core near edge) in `confluence` and `plan`.
2. **Symmetric spread convention:** document how plan prices map to order prices. Remove the SELL double count, either in the TP shift or in the cost (§6.2.1).
3. **Visibility-anchored windows:** compute the confirmed expiry from max(break close, time the tap became knowable). Report EXPIRED when the tap window lapses instead of silently reverting.
4. **Remove or repair dead rules:** P9a POTENTIAL expiry; P9b duplicate; the unused `plan.max_chase_atr`.
5. **Bound family E by tap recency,** so stale confirmations do not inflate the confluence score or the CSS of POTENTIAL setups. In replay, POTENTIAL plans carried confirmation events up to 574 M5 bars old.
6. **Decide EQUITY_NEAR_FLOOR:** advisory (as documented) or blocking (as coded), and align the docs. This needs your decision, because it is risk policy.
7. **Single-entry rule in MI mode:** flag only; do not rewrite the lifecycle.

### P2: Diagnostics (behaviour unchanged)

8. Add a deterministic `opportunity_class` (§5.3). Split `execution_rejections` from `account_rejections`. Keep the old keys for compatibility.
9. Add a full-reason filter vector per plan (pass/fail and values for every filter in §2) for the funnel and ablation analysis.

### P3: Profiles (configuration-driven; default stays A)

10. `plan.profile: conservative | balanced | aggressive` with parameter sets. New causal triggers (M5 reclaim, sweep-reclaim, M1 CHoCH), each with a replay / prefix-invariance test. Profiles B and C are labelled RESEARCH and are never the default without approval.

### P4: Research harness (Phase 4.1 tooling; read-only; offline)

11. A `masi replay` / `masi ablate` command over CSV history:
    - episode extraction;
    - execution simulation (§8.3);
    - metrics and CIs;
    - holdout lock;
    - config-hash provenance.
    Outputs go to gitignored `runs/`.

Every change requires: the full suite passing, no weakened tests, new replay tests for engine changes, and README / CHANGELOG / docs updates.

---

## 11. Acceptance criteria

1. **Baseline preserved:** `v0.4.0-alpha` untouched. All 233 existing tests pass unchanged. Profile A0 outputs are identical (result hashes) to v0.4.0-alpha on the synthetic demo and on the test fixtures.
2. **A1 fixes:** each fix has a targeted test. For example:
   - mirrored BUY/SELL give equal gross and net RR for mirrored geometry;
   - departure is consistent between confluence and plan;
   - an HTF-tap confirmation is not born expired;
   - an EXPIRED tap is reported;
   - a stale family E does not score.
   The effect of A1 versus A0 on the funnel is reported before any profile work.
3. **No look-ahead:** each new trigger and profile passes candle-by-candle prefix invariance and future-mutation tests (altering candles after T changes nothing at T).
4. **Taxonomy:** every plan carries exactly one `opportunity_class`. In MI mode a technically valid plan is never hidden by account or policy checks. Account-Aware mode still rejects it with explicit reasons.
5. **Safety:** the read-only allow-list, the deny-list tests and the risk policy are unchanged. No order functions. `test_safety` and `test_standalone` are untouched.
6. **Harness:**
   - deterministic and reproducible from a config hash plus data hash;
   - holdout lock enforced;
   - every metric in §8.4 reported with intervals;
   - funnel and sole-blocker tables per instrument and session.
7. **Promotion rule for B or C** (research → selectable default), all of which must hold:
   - net expectancy CI on validation above the placebo and above zero;
   - sample ≥ the §9 minimums;
   - maximum drawdown within the account policy at 0.01 lot;
   - the holdout confirms the sign;
   - the results are documented without probability claims.
   If none qualifies, A (or A1) remains, and the honest outcome is "infrequent by design".

---

## 12. Risks and limitations

- **No historical data here.** Every frequency statement about real markets is a hypothesis. The live counts come from one snapshot at one time of day [R].
- **Synthetic replay** is a random walk with impulses. It validates mechanisms, not magnitudes.
- **Overfitting and multiple testing:** 14 ablation factors × levels × 14 instruments × sessions is many comparisons. Mitigations: pre-register the factor list, disclose the count, use the holdout lock and the placebo.
- **Frequency ≠ profitability:** looser timing raises counts and may lower expectancy. Costs scale with frequency, and costs per trade rise as stops shrink (Profile C).
- **Cost model uncertainty:**
  - candle spreads understate cost;
  - commission is unknown;
  - slippage is assumed;
  - tick data is needed to calibrate;
  - per AGENTS §4, no cost reduction without evidence.
- **Execution simulation bias:** intrabar ordering on M1 (SL-first is the conservative choice), limit queue position, gaps through stops, weekend and holiday closures.
- **Non-stationarity:** spreads, ATR and session behaviour drift; broker conditions change.
- **Compute cost** of a faithful replay (§9). Speedups may need architectural work, which needs approval.
- **Session tagging** is limited to the UTC-verified range (the DST calendar may be unverified).
- **Account policy is fixed:** at USD 100 and 0.01 lot, metals and indices will remain mostly account-ineligible under any technical profile. That is a policy outcome, not a calibration target.
- **Scope:** this assessment proposes changes but makes none. Starting the Phase 4.1 implementation, and later Phase 5, requires your approval.

---

## Appendix: reproduction (scratchpad scripts; not committed)

- `funnel.py <seeds> <start:stop:step>`: synthetic chronological replay of `plan_runner.run` in both modes, recording states, rejections and confirmation-event timelines.
  - Run: seeds 1–6, cuts 1600–2640 step 1, default config.
- `mirror.py`: mirrored BUY/SELL plans via `tests/test_phase4.make` at spreads 0.02 and 0.10.
