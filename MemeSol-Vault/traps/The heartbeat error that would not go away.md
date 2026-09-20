# Trap — the heartbeat error that would not go away

**Cost:** ten minutes of debugging something that had already fixed itself.

`store.beat()` recorded the cycle's error, and only wrote to `last_error` when
there *was* one:

```python
# wrong - a recovered bot still shows the old failure
if error:
    conn.execute("UPDATE heartbeat SET last_error = ?, error_at = ? WHERE id = 1", ...)
```

So the last error ever seen stayed on the dashboard permanently. I fixed the
underlying problem, ran a clean cycle, looked at the screen, and saw the same
red message — and went looking for a bug that no longer existed.

The clear is as important as the record:

```python
conn.execute(
    "UPDATE heartbeat SET last_error = ?, error_at = ? WHERE id = 1",
    (error[:1000], now() if error else None),
)
```

**The general shape:** a status display has two jobs, and the second one is
*stopping* saying things. Anything that shows a failure must be able to show
recovery, or it is not a status display — it is a log line that happens to be
pinned to the top of the screen.

## Related

- [[A successful response that contains 429]]
