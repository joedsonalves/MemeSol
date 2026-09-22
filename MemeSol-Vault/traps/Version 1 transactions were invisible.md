# Trap — version 1 transactions were invisible

**Cost:** two days in which two of three targets had not one trade recorded.
BJu6 made hundreds. Target 1 sold half of a position and I never saw it.

The chain reader asked `getTransaction` for
`"maxSupportedTransactionVersion": 0`. Solana has a version 1 transaction
format now, and the RPC answers a v1 transaction with an error, not with the
transaction:

    -32015 Transaction version (1) is not supported by the requesting client.
    Please try the request again with ... "maxSupportedTransactionVersion": 1

Found 3idd signs v0, which is why it was the only target with chain rows.
BJu6 signs v1. Target 1 signs v1 for its swaps and v0 for everything else.

It stayed hidden because two sensible rules combined badly:

1. "One unreadable transaction is not a cycle" — the reader skipped any
   transaction it could not read and moved its cursor past it. Every v1 trade
   was dropped without a log line.
2. When I fixed the cursor to stop at an unread transaction (#66), it stopped
   at the first v1 transaction — for good, again without a log line.

Nothing on the dashboard looked wrong: a target that is not seen trading and
a target that is not trading look exactly the same.

**The fix (#69):** ask for version 1 (`MAX_TX_VERSION`). The parsed v1 shape is
the one `parse_trade` already reads. And `new_trades` now returns *why* a walk
stopped, which the runner logs — silence is what let it run for two days.

**How it was caught:** by counting, not by reading the log. Chain rows per
target, next to GMGN's own trade count for the same wallet: 9 against 0
against 0, when GMGN said 505 buys in seven days. `scripts/audit_copy.py`
now does that comparison on demand.

**Memetic has the same bug** in `metic/chain.py` and `metic/depth.py`, and it
moves its cursor on a partial read, so it loses v1 transactions silently too.
Reported to Joedson on 2026-09-22; not fixed from here.

## Related

- [[A batch that answers for one]] — the same shape: correct pieces, silent sum
- [[../decisions/ADR 005 - GMGN for judgement, public infrastructure for surveillance]]
