# Engine v2 audit — inaccuracies found, fixed, and remaining known approximations

## Fixed (v1 -> v2)
1. **Spot prices as perp proxy** — v1 executed and liquidated on spot prices. v2: execution on
   USDT-SWAP last price, liquidation evaluated on mark price. Spot-perp basis (premium) can be
   several bp and diverges violently in cascades — v1 entries/liqs were mispriced.
2. **Continuous prorated funding** — v1 accrued funding hourly as if continuous. Real funding
   settles discretely at 8h (some instruments 4h) boundaries at the REALIZED rate, which can differ
   from the forecast. v2: settlement only at real timestamps using funding-rate-history realized rates,
   funding settles INTO isolated margin (affecting liquidation distance) as on OKX.
3. **Fixed 0.5% MMR** — wrong in both directions: BTC tier1 is 0.4%, TAO 0.65%, and tiers scale
   with size. v2: real position-tiers cached per instrument, dynamic liquidation evaluation
   `margin + upl <= notional*mmr + liq_fee` instead of static price approximation.
4. **No leverage caps** — v1 allowed 100x on everything. Real: TAO maxes at 50x (tier1), small caps lower.
   v2 enforces per-tier maxLever; violation returns error.
5. **Minute-close liquidation blindness** — v1 checked liq once per minute at close prices;
   intraminute wicks through liq were missed (fatal for high leverage: at 100x a 0.5% wick is death).
   v2: 1m candle high/low scan every cycle + gap recovery replaying missed candles after downtime.
   Documented approximation: swap candle extremes as mark-price proxy (mark candles not public).
6. **Gross/net conflation** — v1 reported a single pnl number. v2 separates gross_pnl, fees,
   slippage, funding, net_pnl in every trade and aggregates in dashboard totals.
7. **No concurrency control** — v1 read-modify-write ledger cycles raced between monitor and
   strategy daemons (both write ledgers every minute). v2: lockfile mutual exclusion + atomic
   replace on write.

## Remaining known approximations (honesty registry)
A1. Slippage model is a fixed 2bp schedule scaled by leverage — real slippage depends on orderbook
    depth and volatility regime. Positions are small, so error is minor, but degen-100x in fast
    markets would slip worse in reality.
A2. Liquidation uses candle extremes of LAST price as mark proxy. Mark price lags/smooths last;
    in reality some wicks that trigger our sim liquidation would not trigger real liquidation,
    and vice versa. Direction of bias: slightly conservative (more liquidations than reality).
A3. Partial liquidation and ADL are not modeled — OKX liquidates in steps; we take full-margin loss.
    Conservative bias.
A4. Taker fee assumed 0.05% both sides; real tiered fees may be lower for high volume. Minor.
A5. Funding settlement uses the realized rate of the nearest settlement record; if API history
    lags, we fall back to most recent realized — small timing approximation.
A6. Cross-margining not modeled — all positions isolated.
A7. Bankruptcy price vs liquidation price: residual return to cash is approximate.

## Reconciliation of v1-era records (item 8)
- LL3 TAO long 3x opened 23:44 UTC under v1: entry used SPOT price 157.002 instead of swap price;
  measured basis at the time ~0.0-0.1% — error < $1.20 on notional. Position migrated to v2 with
  `engine_version: v1-opened` flag preserved. Funding accrual v1 (~5 min prorated) was immaterial
  (<$0.01) and is carried as `funding_settled` seed. NOT rewritten — flagged.
- No v1 trades were closed or liquidated, so no historical pnl is affected.
- All v1 equity snapshots remain in equity-timeseries.jsonl unmodified; v2 rows are distinguishable
  by the presence of total_net_pnl/total_fees/total_funding keys.
