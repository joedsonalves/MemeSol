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

## Current state (2026-09-17)

- Phase 0. The PRD is written ([[../PRD.md|PRD]]), the repository has its floor.
- First target: `83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN`, added by hand.
- Mirror mode `newest_buy` is the only one shipping in v1; `follow_exit` and
  `proportional` are specified and deliberately deferred — see
  [[decisions/ADR 004 - Mirroring is a mode, not a rewrite]].
- Nothing has traded yet, on paper or otherwise.

## Current priority

**Get the target's numbers on screen and trust them.** Holdings with quantities,
buy/sell/transfer counts per token, and the wallet's own profitability. Every
trading decision downstream is only as good as that reading.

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
