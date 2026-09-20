# What the EMBER transfers actually are

**Question:** my target kept receiving EMBER, over and over, and never bought or
sold a single one of them. Is it a pool? An LP position? Something DeFi?

**Answer: none of those. It is holder fee-sharing, and the payouts are on a
timer.**

## What the data said first

Before looking anything up, the on-chain shape was already distinctive:

| | |
|---|---|
| Events | **39 transfers in, 0 buys, 0 sells** |
| Size | $0.02 to $0.09 each |
| Total | about **$16** |
| Spacing | roughly **every 15 minutes**, around the clock |

Nothing about that looks like trading. Amounts that small, that regular, and
in one direction only are a *distribution*, not a decision.

## What it is

EMBER is [embercurve](https://embercurve.fun) — a Solana launchpad built on
Meteora's dynamic bonding curve. Its whole pitch is that the trading tax does
not disappear: a large share of every trade's fee is routed back to holders,
burns, a lottery or the launching team, **paid out on-chain every fifteen
minutes**. The published share differs by source (the site says 40%, secondary
write-ups say up to 80%), but the fifteen-minute cadence is exactly the spacing
in my data, which is what settles it.

So my target is not farming anything and has no position to manage. It **holds
EMBER**, and the drip is its cut of the fees the platform collected.

The same shape explains the 95 `MET` transfers — Meteora's own token, same kind
of stream.

It also explains something that had been puzzling me separately: the target
holds `PLTR`, `BRK.B` and other tokenised stocks that GMGN flags as honeypots.
Ember lets a coin be paired with tokenised stocks, so those holdings come from
the same ecosystem — and the honeypot flag on them is a transfer-restricted RWA
contract tripping a naive simulator, not a scam.

## Why this matters to the bot

1. **It confirms the rule.** Transfers are recorded and never traded on. Had the
   mirror treated a `transferIn` as a buy, my target's EMBER drip alone would
   have triggered roughly a hundred copied buys of a token it never chose to
   buy — at $50 a ticket, that is the entire bankroll, several times over,
   spent on an airdrop.
2. **It is why the flow table needed filtering.** 69 transfers against 34
   trades, on a screen showing the newest 25 rows. The trades were invisible.
3. **A wallet on a fee-share token generates transfer noise forever.** Any
   future "is this target still active?" measurement has to count trades, not
   events, or a silent wallet holding EMBER will look busy.

## Related

- [[../traps/The payload spells event types differently from the docs]]
- [[../decisions/ADR 004 - Mirroring is a mode, not a rewrite]]
