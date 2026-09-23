# Trap — a sell judged before its buy existed

**Cost:** caught in the audit of 2026-09-23 (#105), before any target
flipped fast enough to trigger it. Every target sell so far had arrived well
after my copy opened.

The mirror decides a whole batch before anything is bought. `plan()` reads
every unhandled trade and returns what to do; only afterwards does
`run_triggers` open the positions. Two sensible pieces:

1. a buy of a new token becomes a trigger, and is marked handled;
2. a sell of a token I do not hold is not mine to copy, and is marked handled.

Put a target that buys and sells the same token inside one batch - a flip
inside fifteen seconds, or one cycle's worth of backlog - and the sell is
judged against the book, where the copy of that buy does not exist yet.
It is marked handled as "not held". Then the buy is copied anyway.

- a full exit left me holding a token the target had already left - with
  every exit rule at 0 on purpose, nothing would ever sell it;
- a partial one left my position a fraction too heavy, for good;
- live, the gap is wider: a copied buy only becomes a position when GMGN
  confirms it, cycles later, and a sell in between was dropped the same way.

**The fix:** the plan remembers the buys it is about to copy. A full exit of
one of them takes the copy back before it is placed and logs
`target_already_left`. A partial one stays unhandled for a cycle, until the
position exists. A sell behind a live buy still confirming waits for it too,
but only while the order is `pending` - one nobody could resolve needs a
person, and waiting behind it forever would starve the mirror's queue.

**The general shape:** when decisions are made in a batch and carried out
after it, every decision in the batch sees the world as it was *before* the
batch. A later decision that depends on an earlier one has to read the
earlier one's intent, not the book.

## Related

- [[A top-up is not a new position]] — the other rule about what the target
  held before
- [[../measurements/Four entries in two days - is the bot following]]
