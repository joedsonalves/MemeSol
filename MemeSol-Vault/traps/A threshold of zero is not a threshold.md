# Trap — a threshold of zero is not a threshold

**Cost:** caught in design, before it could cost anything. Written down so it
stays caught.

Every exit rule in MemeSol can be turned off by setting it to `0`. The obvious
implementation of each rule reads that zero as a threshold and fires
immediately:

```python
# wrong - closes every position the first moment it is red
if pnl_pct <= -settings.stoploss_pct:
    sell()

# right
if settings.stoploss_pct and pnl_pct <= -settings.stoploss_pct:
    sell()
```

The same shape applies to `STOPWIN_PCT`, `STOPWIN_USD`, `TIMESTOP_MIN` and
`TRAILING_PCT`. A disabled time-stop reads as "this position is older than zero
minutes" and sells everything on the next tick.

There is a test for each of the four in `tests/test_exits.py`, and every one of
them exists because this is the cheapest possible bug to write and one of the
most expensive to run.

## Related

- [[../rules/Zero means the rule is off]]
