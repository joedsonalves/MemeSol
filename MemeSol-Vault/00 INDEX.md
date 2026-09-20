# MemeSol — index

The brain of the project. Read before touching an area; update in the same
delivery that produced the learning.

## What this is

A Solana-only copy-trader with one question: **if I follow a wallet that
actually makes money, does its edge survive the trip to my wallet?** It watches
one or two hand-picked targets, buys the newest token each of them bought, and
exits on rules I control — a stop-win that arms a 30% trailing stop, a
stop-loss, a time-stop, and a sell button that always wins.

Bankroll is **$1,000**. Live trading is **off by default** — read
[[rules/The line that changes when the money is real]] before turning it on.

## Current state (2026-09-20)

- **Phases 0 and 1 are done.** The bot reads its target, the dashboard shows
  everything, the exit engine is written and covered by 33 tests.
- First target `83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN` is read live:
  +$89,328 realized over 7d, 100% win rate, **60h average hold** — which is why
  the time-stop ships off. See
  [[sessions/2026-09-20 - The first real read of a target]].
- **The API key is read-only.** Enable Trading needs 2FA bound to a fixed IP,
  which is not available yet, so live orders and the sell button cannot fire.
  Paper mode runs the identical decisions.
- Nothing has traded yet. Seven triggers were refused as `too_late` — every buy
  the target made was days old by the time the bot first looked, and the age
  gate dropped them rather than chasing.
- Mirror mode `newest_buy` is the only one shipping; the balance fractions
  `proportional` needs are already recorded correctly — my target's exit from
  PAID reconstructs as 10% → 25% → 25% → 25% → 50% → 100%. See
  [[decisions/ADR 004 - Mirroring is a mode, not a rewrite]].

## Current priority

**Catch a live signal inside the age gate**, then measure the two numbers that
decide everything: how many seconds behind the target I fill, and how far my
entry price is from its own. The ticket size stays a placeholder until those
numbers exist.

## Map

- `decisions/` — what was decided, and the alternative that was refused
- `rules/` — the few rules that govern everything
- `traps/` — mistakes that already happened; each one cost something
- `sessions/` — what a working session changed, newest last

## Decisions

- [[decisions/ADR 001 - The target wallet is the filter]]
- [[decisions/ADR 002 - The stop-win arms the trailing stop, it does not sell]]
- [[decisions/ADR 003 - gmgn-cli is the only door to GMGN]]
- [[decisions/ADR 004 - Mirroring is a mode, not a rewrite]]

## Rules

- [[rules/Zero means the rule is off]]
- [[rules/The line that changes when the money is real]]

## Traps

- [[traps/A threshold of zero is not a threshold]]
- [[traps/A successful response that contains 429]]
- [[traps/The payload spells event types differently from the docs]]
- [[traps/A half-sold position shrinks the day's spending]]
- [[traps/The heartbeat error that would not go away]]
