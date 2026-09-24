# Trap — a failed transaction held a place in the window

**Cost:** one copied position sold 137 seconds after its target did
(#7 TRIAL, 2026-09-23 16:24), into the drop the target's own sell had made.
Fixed in #116.

The chain reader walks a wallet's unread transactions oldest first, ten a
pass, so that a backlog drains in order and nothing is skipped
([[A listing capped at a hundred skipped the oldest]]). A failed transaction
changed nothing, and the reader never asks the node for it - but it was
still counted as one of the ten.

At 16:20 A2Dn's bot fired **164 transactions in one minute, 162 of them
failed** - a sniper retrying. Ten places a pass meant sixteen passes to walk
over them, four minutes at the cycle's pace, and the sell A2Dn made in the
middle of them waited its turn behind 150 transactions that needed no
reading at all.

**The fix:** a failed transaction costs no place. A pass still reads at most
ten, and walks straight over every failed one among and before them - the
burst would have drained in one pass.

**The general shape:** a budget should be counted in the thing that costs.
The window existed to bound reads against the node; counting rows that are
never read spent it on nothing, and the cheapest rows were exactly the ones
that arrive by the hundred.

## Related

- [[Version 1 transactions were invisible]]
- [[../measurements/Four entries in two days - is the bot following]]
