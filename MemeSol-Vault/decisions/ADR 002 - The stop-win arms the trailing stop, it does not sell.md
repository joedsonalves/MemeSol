# ADR 002 — The stop-win arms the trailing stop, it does not sell

**Status:** accepted · **Date:** 2026-09-17

## Context

A stop-win that sells is a ceiling. On this kind of token the distribution is
not symmetric: most positions go to nothing, and the whole result of a month
comes from the two or three that run several hundred percent. Selling those at
+100% because a rule said so converts the only trades that matter into small
ones.

But holding with no floor is how a +400% position becomes a -20% position while
I am asleep.

## Decision

The stop-win **fires but does not sell**. When unrealized profit reaches
`STOPWIN_PCT` of entry cost, or `STOPWIN_USD` in absolute gain, the position
changes state to `trailing`:

- the peak price seen since that moment is recorded and updated every tick;
- the position is sold when the price falls `TRAILING_PCT` (default **30%**)
  below that peak.

The upside stays open; the profit gets a floor.

**Precedence**, when more than one rule fires in the same tick:
`manual > stop_loss > trailing > time_stop`. A stop-loss that loses a tick to a
time-stop sells at a worse price for no reason.

## What was refused

- **Selling at the stop-win.** The ceiling problem above.
- **Trailing from entry, from the start.** A 30% trail on a position that has
  not proven anything gets hit by ordinary noise within minutes and turns every
  trade into a small loss.
- **Only the native GMGN `loss_stop_trace`.** It survives my machine being off,
  which is worth having, but it trails on GMGN's tick, not mine, and I cannot
  reproduce its decisions afterwards. The plan is both: mine as the primary,
  the native one as a safety net once live trading is on.

## Consequences

- A position has states, not just a price: `open` → `trailing` → `closed`. The
  peak price is part of the position, persisted, and survives a restart.
- `TRAILING_PCT` is wide on purpose. 30% of a peak is noise on a memecoin; 10%
  would sell the winners on the way up.
- The counterfactual is worth recording: what the position would have made if
  the stop-win had simply sold. That number tells me whether this decision was
  right, instead of me arguing about it.

## Related

- [[rules/Zero means the rule is off]]
