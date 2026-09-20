# Trap — a half-sold position shrinks the day's spending

**Cost:** caught in testing, before any money existed. It would never have
looked like a bug.

`entry_cost_usd` is the cost basis of what is **still held**, so a partial sell
reduces it. That is correct — the P&L on the remainder depends on it.

The daily spend cap was summing the same field:

```python
# wrong - the day's spending shrinks every time I take profit
"SELECT COALESCE(SUM(entry_cost_usd), 0) FROM positions WHERE opened_at >= ?"
```

So taking half a position off the table made the day look cheaper than it was,
and the cap would have let me commit money I had already spent. With a $1,000
bankroll and a $300 daily cap, three partial exits and the cap means nothing —
and it would have failed *open*, silently, on exactly the busy day the cap
exists for.

The fix is a second column, `initial_cost_usd`, written once when the position
opens and never touched again. The cap reads that one; the P&L keeps reading
`entry_cost_usd`.

**The general shape:** one number cannot serve both "what did this cost me" and
"what is this worth now". A field that is allowed to move cannot also be the
historical record, and a guard that reads a moving field fails in the direction
that lets more through.

There is a test for it in `tests/test_mirror.py`:
`test_the_daily_cap_counts_what_was_spent_not_what_is_still_held`.
