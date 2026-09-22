# Trap — the paper fill charged the whole slippage tolerance

**Cost:** every paper number since the first position. The first one opened
29% above the target's price, and the market had barely moved.

`trade._slipped` filled every paper buy at `price × (1 + SLIPPAGE_PCT)` and
every sell at `price × (1 − SLIPPAGE_PCT)`. With the tolerance at 30%, that is
a 46% round trip before the market moves at all. The docstring called it
pessimism: "optimistic paper trading is worse than none".

It was not pessimism, it was a second, invented market. The PRD's first
success question is *am I filled near the target's price?* — and the answer
was being supplied by the model. App's entry shows +29% against the target;
28 seconds later the market was within a percent of the target's own price.

And the one friction that is real was missing: no paper trade paid a fee, so
the PRD's *did I lose money to friction?* had nothing to measure, and the
capital panel had no "fees paid" to show.

**The fix (#74):**

- a swap moves the price by its own impact on the pool,
  `2 × usd / liquidity`, from the liquidity Jupiter returns with the price;
  capped at the tolerance; the full tolerance only when liquidity is unknown;
- `FEE_PCT` (1%) per swap — out of the ticket on a buy, so it is in the cost
  basis, off the proceeds on a sell;
- live trades record the order report's `gas_usd`;
- a copied sell credits the operation net of its fee.

A $50 ticket into $20k of liquidity: 0.5% impact plus 1% fee.

**The general shape:** a worst case is only conservative when it is the worst
case of something that can happen. A 30% fill on a $50 ticket into a $20k
pool cannot.

The two positions opened under the old model keep their entries; the record
is not rewritten.
