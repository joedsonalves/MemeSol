# Trap — a listing capped at a hundred skipped the oldest

**Cost:** caught in the audit of 2026-09-23 (#103), before it cost a trade
that anyone could name. It had been open since #82 was merged the evening
before.

#82 made the chain reader drain a backlog in order - oldest first, nothing
skipped - so that a sell made while the runner was off is still copied. It
asked the node for up to a thousand signatures after the cursor:

```python
rows = signatures(url, wallet, limit=BACKLOG, until=since)   # BACKLOG = 1000
```

and `signatures()` quietly clamped that to a hundred:

```python
options = {"limit": max(1, min(int(limit), 100))}
```

`getSignaturesForAddress` walks **backwards from the newest**. Asked for a
hundred, it answers with the hundred *newest* after the cursor. So a wallet
more than a hundred transactions behind did not start its walk at its oldest
unread transaction; it started in the middle, and the cursor then stepped
over everything before that point for good.

Found 3idd sends about thirty transactions an hour - 99% of them fee-share
drops other wallets sign. Three hours with the runner off was enough. If 3idd
had sold one of my copied positions in the first part of that gap, the sell
would never have been listed, and proportional mode would have held the
position forever.

**Why no test caught it:** the test for the backlog replaced `signatures()`
with a stub. The clamp lived in the function the test did not run.

**The fix:** the listing takes the node's real page, a thousand, and a wallet
further behind than that is followed back a page at a time with `before`, up
to five pages. Past that, the walk says the rest is out of reach instead of
starting from the middle in silence. The new tests drive the real function
against a stub of the *node*, which pages the way Solana does.

**The general shape:** a stub replaces the thing it stands in for, bugs
included. Stub the boundary - the network - and let the code under test run
all the way to it. And a limit asked of an API that answers "newest first" is
not a window onto the oldest.

## Related

- [[Version 1 transactions were invisible]] — the same reader, silent the
  same way
- [[../measurements/Four entries in two days - is the bot following]]
