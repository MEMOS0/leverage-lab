# External Audit Response — Dec-31 (5 findings)

## 1. LL2-1 +$151.83 — STRATEGY-ARTIFACT CONFIRMED (not fill-artifact)
- Entry 01:06 @ 0.0761, tp trigger 0.07724 FIRST HIT 01:40 (34min after entry, candle high 0.07726).
- Position actually closed 05:02 @ 0.0827 (+8.67% underlying) because the exit path was broken
  all night (close-logging `tr['pnl']` KeyError crash, documented in evidence-log) and exits
  only executed after the fix.
- The 05:02 fill itself WAS executable (real market price), but the position lifetime violates
  the strategy design: tp+1.5% would have closed within 34 minutes.
- Honest-tp counterfactual: ~+$24.83 net. Artifact excess: ~**$127.00**.
- Treatment: trade record PRESERVED as-is (history never rewritten), flagged artifact in
  evidence-log. All performance reporting must use both as-recorded and ex-artifact numbers.

## 2. Equity logging gap 04:12:25 → 04:38:04 UTC (26 min) — CONFIRMED, explained
- Cause: host system restart at 04:12 killing all processes (same event that null-byte
  corrupted LL5-ledger and PT15-ledger). Monitor restarted 04:38.
- Liquidation risk during gap: highest leverage open at the time was 10x (liq distance ~9%);
  worst observed price move in window <1%. NO liquidation could have fired. Intraminute
  candle gap-recovery ran at restart as designed.
- Equity moved 10,162.94 → 10,087.08 across the gap: mark-to-market on open positions, not realized loss.

## 3. Equity reconciliation — identity HOLDS EXACTLY at identical timestamps
- Per-book: equity = cash + margins_locked + upl_at_live_price.
- Verified live: LL1 1901.00, LL2 2195.72, LL3 1975.50, LL4 1987.01, LL5 1963.19 → total 10,022.42.
- The apparent "-25.60 vs -8" mismatch was a PRESENTATION error in chat: realized net PnL of
  closed trades (which already deducts close fees) mixed with open upl measured at different
  timestamps, excluding open-position fees already paid from cash. Not an accounting break.
- Rule going forward: book components only ever reported at one identical timestamp with the
  cash+margins+upl decomposition.

## 4. LL4 liquidation anatomy (isolated margin)
- margin posted $20.00 | open fee $1.00 | economic loss at liq mark -$11.00 | liquidation fee -$0.99
- residual collateral returned +$8.01 → NET PORTFOLIO LOSS -$12.99 (not -$20).
- "Margin lost" language was imprecise in early reports; corrected everywhere.
- Note: engine returns residual — real OKX penalty structure may keep more; documented approximation A-serisi.

## 5. LL2 concentration + ex-winner performance
- Excluding LL2-1: realized +$42.23 over 5 trades, win rate 3/5, avg +8.45/trade.
- Asset concentration: 6/6 trades STRK = 100% single-asset. All PnL is one asset's squeeze tape.
- Verdict: LL2 is NOT yet a validated strategy — it is a single-episode beneficiary with
  small-sample positive noise ex-artifact. Needs cross-asset replication.

## Lab-wide honest tally (ex-artifact view)
- As-recorded total equity: ~10,022 (live). Ex-artifact (LL2-1 at honest tp): ~9,895.
- i.e. TRUE performance to date is slightly NEGATIVE, not positive. The artifact flips the sign.
