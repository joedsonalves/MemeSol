# Trap — a dropped connection arrived raw

**Cost:** three cycles that stopped halfway - 2026-09-22 21:06, 2026-09-23
12:52 and 22:32 - each without pricing, exiting or copying after the point
it died. Fixed in #117.

Every network call in MemeSol is supposed to fail as a `MemeSolError`, and
every stage of the cycle guards exactly that, so one failed read is one
skipped wallet and the cycle goes on. The chain reader and the Jupiter client
caught what urllib raises:

```python
except urllib.error.HTTPError: ...
except (urllib.error.URLError, TimeoutError, json.JSONDecodeError): ...
```

urllib wraps a failure **to connect** in `URLError`. A connection that drops
**while the answer is being read** is not wrapped: `http.client` raises
`RemoteDisconnected` (an `OSError`) or `IncompleteRead` (an `HTTPException`)
straight through. Neither was caught, so it went past every stage's guard to
the loop's last-resort handler, which logged "unexpected" and started the
next cycle - leaving the rest of this one undone.

**The fix:** both clients also catch `http.client.HTTPException` and
`OSError` and turn them into a failed read like any other.

**Its twin, the same night:** a listing was allowed 25 seconds and a batch
45, and the loop waits on each. Four times the public node hung on four
wallets in a row and the whole bot stood still for about 100 seconds - enough
to push a fresh buy past the 120s age gate. Listings get 10 seconds now,
batches 20.

**The general shape:** "every failure becomes a typed error" is a promise
about the library's exceptions, and the library does not keep one list of
them. Catch the base classes at the one boundary where the network is
touched.

## Related

- [[The heartbeat error that would not go away]]
- [[A successful response that contains 429]]
