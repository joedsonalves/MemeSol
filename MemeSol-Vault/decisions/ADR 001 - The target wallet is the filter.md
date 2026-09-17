# ADR 001 — The target wallet is the filter

**Status:** accepted · **Date:** 2026-09-17

## Context

MemeAlpha and MemeOmega both try to judge a token from the token's own data:
liquidity, holders, bundlers, first-minute volume, launchpad. Two projects of
evidence say the same thing — in the first minutes, the winners and the dead
look identical on almost every field. MemeOmega only found one signal that
separated them, and it was *people are trading this, from minute zero*.

That signal is a crowd. A profitable wallet is a specific member of that crowd,
identifiable, with a track record I can measure before I decide to trust it.

## Decision

**MemeSol does not score tokens.** The decision to buy is delegated entirely to
the target wallet. My job is the three things the target cannot do for me:

1. **Choose the target**, from its own realized P&L and win rate.
2. **Size the ticket**, against a $1,000 bankroll.
3. **Exit**, on rules the target does not know about.

A thin safety floor stays before buying — honeypot and rug-ratio, from the
fields GMGN already ships inline — because a target wallet can be sniped or
tricked too, and that check costs one field read.

## What was refused

Re-implementing a scoring engine here. It would duplicate MemeAlpha, add a
second opinion that can only ever disagree with the target, and every
disagreement would be a trade I did not take for a reason I could not measure.

## Consequences

- Choosing targets badly is now the single largest risk in the project. The
  dashboard must show each target's own profitability every day, not once at
  the moment I added it.
- The bot is only as fast as its polling. Being right and late is the same as
  being wrong — see the fill-delay success criterion in the PRD.
- If a target turns bad, the fix is to pause it, not to patch the code.
