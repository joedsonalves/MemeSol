# Rule — a big bag leaves first

**Setting:** `BIG_BAG_EXIT_PCT`, 5% by default, 0 = off. **Since:** 2026-09-22 (#87).

When what the target still holds in a token is worth more than 5% of that
token's liquidity, **the target's first sell closes my whole position** — even
if it sells only 10%.

## Why

A copy always lands after the target's own transaction. When the target's
bag is small against the pool, that costs a few seconds of price. When it is
big, the target's sell *is* the price move: Found 3idd held about $1,460 of
avatar against $17,400 of liquidity, so its whole sell would drop the price
around 17% by itself. Copying 10% of its first trim, fraction for fraction,
means keeping the other 90% to sell later into the drop it made.

Joedson asked for it when he saw that number on the avatar report.

## How it is measured

- **the bag** — the target's balance immediately before the sell, exact from
  the chain, times the price it sold at;
- **the liquidity** — from Jupiter, returned with every price the runner
  already fetches, kept on the position as `last_liquidity`;
- unknown either way → the rule cannot judge, and the sell is copied the
  ordinary way.

It acts only in `proportional` and `follow_exit`, the modes that copy the
target's sells. `newest_buy` leaves the exits to me.

The dashboard says when it is armed on a position:
*"its bag is 9% of the liquidity - all out on its first sell"*.

## Related

- [[../decisions/ADR 004 - Mirroring is a mode, not a rewrite]]
- [[Zero means the rule is off]]
