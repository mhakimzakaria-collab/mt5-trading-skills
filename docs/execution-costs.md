# Execution and cost convention (Phase 4.1)

Source: `src/scalpkit/decision/plan.py` (module docstring) and `src/scalpkit/research/fills.py`.
Tests: `tests/test_phase41_execution.py` (mirrored BUY/SELL) and `tests/test_phase41_research.py` (fills).

## Prices
Candles and structural levels are on the **chart (BID) basis**. `s` is the reference spread: the maximum of the
session/hour median candle spread and the live spread.

| | Entry | Stop loss / take profit triggered by | Executable order prices |
|---|---|---|---|
| **BUY** | ASK | BID | MARKET = bid + s; LIMIT = near edge + s; SL order = SL level; TP order = TP level |
| **SELL** | BID | ASK | MARKET = bid; LIMIT = near edge; SL order = SL level + s; TP order = TP level + s |

So for both directions:

- executable risk = SL distance + s
- executable reward = TP distance − s

**The spread is paid once.** v0.4.0 added the spread to the SELL target level *and* to the SELL order price,
so it charged SELL plans twice. A1 fixes this. BUY numbers are unchanged from v0.4.0.

## Costs are separate and labelled
| Component | Status labels | Default |
|---|---|---|
| Spread | `VERIFIED_LIVE` (live quote), `ESTIMATED_HISTORICAL` (candle median), `UNKNOWN` | reference spread `s` |
| Slippage | `ESTIMATED` | per order type, as a fraction of `s`: `slippage_spread_fraction_by_order` {market, limit, stop, take_profit} = 0.5 each (the v0.4.0 assumption) |
| Commission | `CONFIGURED` or `UNKNOWN` | `commission_per_lot_round_turn: null` means UNKNOWN: excluded from the figures, the check is `NOT_EVALUATED`, and it is disclosed in every plan. **It is never assumed to be zero silently.** |

- gross RR = TP distance / SL distance (chart basis, before costs).
- net RR = (reward_exec − slip_entry − slip_tp − commission) / (risk_exec + slip_entry + slip_sl + commission).
- cost share of the stop = (s + slip_entry + slip_sl + commission) / SL distance.

## Fill assumptions (research simulator)
- **MARKET**: fills at the open of the next candle after the signal, plus adverse slippage.
- **LIMIT**:
  - BUY fills when the ask low (bid low + s) reaches the order.
  - SELL fills when the bid high reaches the order.
  - A gap through the order fills at the better open.
  - An unfilled limit is cancelled at the setup expiry or after `max_pending_minutes`.
- **Stop loss**: a stop order. A gap fills at the worse open. Slippage is adverse.
- **Take profit**: a limit order at the target. Slippage is adverse when configured, never positive.
- **Intrabar ambiguity** (stop and target inside one candle):
  - `CONSERVATIVE` (default): stop first.
  - `OPEN_DISTANCE`: the level nearer the open goes first.
  - `M1`: resolved on M1 candles when they exist.
  - `OPTIMISTIC`: target first. This is reported only as an upper bound.
  - On the candle that fills a limit, a target hit is ignored under the conservative policies.

## Check categories
| Category | Binds in | Checks |
|---|---|---|
| technical | both modes | INVALID_GEOMETRY, SL_TOO_WIDE_FOR_SCALPING, NO_STRUCTURAL_TARGET, GROSS_RR_BELOW_MINIMUM, DUPLICATE_OPPORTUNITY (multi-type profiles; see snd-setup-lifecycle.md) |
| execution | **both modes** (new in 4.1) | NO_EXECUTABLE_QUOTE, TRADE_DISABLED / CLOSE_ONLY, SPREAD_SPIKE, SPREAD_ABOVE_PROFILE_GATE (profile C), COST_TOO_HIGH_VS_SL, NET_RR_BELOW_MINIMUM, COMMISSION (NOT_EVALUATED when unknown) |
| account | ACCOUNT_AWARE only (Market Intelligence lists them as limitations) | ACCOUNT_HALTED, RISK_NOT_DETERMINABLE, MIN_LOT_ABOVE_CONFIG, RISK_ABOVE_CAP, **RISK_WOULD_BREACH_FLOOR**, MARGIN_TOO_HIGH, POSITION_LIMIT, SINGLE_ENTRY_SUPERSEDED |
| data | both modes | DATA_UNAVAILABLE, DATA_STALE_QUOTE, DATA_STALE_CANDLES |

`EQUITY_NEAR_FLOOR` is an advisory warning and never blocks on its own. An actual floor breach still blocks
(`ACCOUNT_HALTED`), and a trade whose estimated loss would take the performance balance to the active floor
is rejected (`RISK_WOULD_BREACH_FLOOR`). The structural stop is never tightened to fit the risk cap.
