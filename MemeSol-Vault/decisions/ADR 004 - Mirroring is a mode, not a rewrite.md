# ADR 004 — Mirroring is a mode, not a rewrite

**Status:** accepted · **Date:** 2026-09-17

## Context

There are three degrees of following a wallet, and I want the third one
eventually:

1. **`newest_buy`** — it buys something new, I buy a fixed ticket. My exits are
   my own.
2. **`follow_exit`** — plus: when it leaves a token completely, I leave too.
3. **`proportional`** — it sells 20% of its holding, I sell 20% of mine; it
   adds 10%, I add 10%. *Seguir igual cordeiro.*

Only the first is worth shipping now — the other two need the target's balance
history to be trustworthy before I hand them control of my sells, and I have
not watched a single target for a full day yet.

## Decision

Mirror mode is **a per-target setting**, and the storage schema is built for the
third mode from day one even though only the first is implemented.

Every recorded target transaction therefore carries:

- the target's **holding balance before** the transaction and **after** it;
- the **fraction** that implies (`delta / balance_before`) — the number
  `proportional` will multiply my own position by;
- a link from each of my positions to the **target position it mirrors**.

The fraction is computed against the balance immediately before the
transaction, never against the target's original entry, so scaling in and out
compound the same way on both sides.

## What was refused

Shipping `proportional` now. A mode that sells my position because of a
misparsed balance is a bug that costs money, and the balance fields are exactly
the ones I have not yet seen behave across a full day of a real wallet.

Also refused: making my exits subordinate to the target's. Even in
`proportional`, my stop-loss and trailing stop keep running underneath. If the
target rides a token to zero, I am not obliged to follow it there.

## Consequences

- `sol/mirror.py` reads the mode and dispatches; adding a mode adds a branch,
  not a schema migration.
- Transfers (`transferIn` / `transferOut`) are **not trades** and must never
  enter a fraction calculation. They move balance without expressing an
  opinion, and counting them would make me sell on an airdrop.
- The dashboard shows the mode per target, so I can see at a glance how much
  control I have handed over.
