# Trap — a top-up is not a new position

**Cost:** my first paper position.

Every mirror mode promises the same entry: *one stake when the target buys a
token it did not hold*. The code never checked the second half. Any buy of a
token I was not in became a trigger.

App was exactly that: Found 3idd held 13.8M tokens and added 35%. It was
managing an old trade, most of its position sat at a price I would never get,
and I entered as if it had just called the token.

The chain gives the balance before every buy exactly, so the mirror refuses
a top-up as `scale_in` (#72). Dust under 1% of what it just bought does not
count as holding. `COPY_SCALE_INS` turns top-ups back into entries if that is
ever wanted; off by default, because it is not what the modes promise.

Positions I already hold still follow the target's scale-ins through
`proportional`.
