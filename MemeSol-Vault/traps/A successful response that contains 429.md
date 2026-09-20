# Trap — a successful response that contains "429"

**Cost:** about half an hour of believing an IP ban was still running while the
API was answering normally.

The rate-limit check was a substring search over the whole CLI output:

```python
# wrong
blob = f"{done.stdout}\n{done.stderr}"
if "429" in blob or "RATE_LIMIT" in blob:
    raise _note_rate_limit(blob)
```

A page of fifty Solana transactions contains base58 addresses, transaction
hashes, prices and timestamps. `429` appears in that text constantly. So a
complete, successful read was classified as a ban, a sixty-second cooldown was
set, and the bot sat out a punishment that did not exist — while the error
recorded in the heartbeat was the successful payload itself, which is what
eventually gave it away.

The fix is two-part, and both halves matter:

1. **Only a failed run is inspected at all.** A successful payload is never
   scanned for rate-limit markers.
2. **The match is narrow**: `HTTP 429`, `code=429`, `RATE_LIMIT_<SOMETHING>`, or
   a JSON `"code": 429`.

```python
_RATE_LIMITED = re.compile(r"HTTP 429|code=429|RATE_LIMIT_[A-Z]+|\"code\"\s*:\s*429")

if done.returncode != 0:
    if _looks_rate_limited(blob):
        raise _note_rate_limit(blob)
```

**The general shape:** never pattern-match free text against a payload that
contains arbitrary user data. On this chain, arbitrary user data includes every
digit sequence there is.

## Related

- [[../decisions/ADR 003 - gmgn-cli is the only door to GMGN]]
- [[The heartbeat error that would not go away]]
