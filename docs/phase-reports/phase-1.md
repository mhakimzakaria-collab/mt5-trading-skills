# Phase 1: Market data foundation (public summary)

**Scope**
- read-only MT5 access;
- runtime broker-clock verification;
- broker symbol resolution;
- contract specifications;
- live quotes;
- closed vs forming candles;
- reproducible snapshots.

## Design
- **Read-only proxy.** A data-reading allow-list (`scalpkit.mt5base.client`) plus `order_calc_margin` / `order_calc_profit` only. Execution, position, order-history and login functions are explicitly denied. There is no login; the proxy attaches to a running terminal and never launches one.
- **Symbol resolution.** Order: exact → case-insensitive → alias → known suffix → otherwise `AMBIGUOUS` / `NOT_FOUND`. It never guesses.
- **Broker clock.** Evidence: a live tick proven to advance, PC UTC, and the newest M1 candle on the same axis. All candidate clocks consistent with the observations are kept. Three separate claims are reported: the current offset, the DST calendar, and the historical-conversion range. UTC is written only where every candidate agrees.
- **Candles.** Forming bars are flagged and excluded from confirmed signals. Gaps are classified; holes are never filled.
- **Snapshots.** Canonical JSON with SHA-256, re-verifiable with `verify-snapshot`.

## Validation
- Offline tests with a fake MT5 module. Live read-only verification on a demo account across all 14 instruments: every symbol resolved, and quotes 1–3 s old.
- **Live run issues, all fixed with regression tests:**
  - quote age computed against a stale reference time;
  - zero quotes right after adding a symbol to Market Watch;
  - a misleading margin formula for plain-CFD instruments;
  - repeated clock observations crowding older evidence.
