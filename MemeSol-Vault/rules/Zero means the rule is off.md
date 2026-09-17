# Zero means the rule is off

**Applies to:** every exit threshold — `STOPWIN_PCT`, `STOPWIN_USD`,
`STOPLOSS_PCT`, `TIMESTOP_MIN`, `TRAILING_PCT`.

`0` is not a threshold. `0` is **disabled**.

This is the one convention I cannot afford to get wrong, because the naive
reading of each field is catastrophic in a different way:

| Field | `0` read as a threshold would mean |
|---|---|
| `STOPLOSS_PCT` | sell at a 0% loss — every position closes on the first tick it is red |
| `STOPWIN_PCT` | the stop-win fires immediately, arming the trailing stop on an unproven position |
| `TIMESTOP_MIN` | the position is older than zero minutes, so sell now |
| `TRAILING_PCT` | any fall below the peak sells — that is every tick |

So the check is always `if value and <condition>`, never `if <condition>`, and
a threshold of zero must not even be evaluated.

The dashboard renders a disabled rule as **off**, not as `0`, so the state is
visible instead of inferred.

## Related

- [[../decisions/ADR 002 - The stop-win arms the trailing stop, it does not sell]]
- [[../traps/A threshold of zero is not a threshold]]
