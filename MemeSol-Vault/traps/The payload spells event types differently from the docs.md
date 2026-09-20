# Trap — the payload spells event types differently from the docs

**Cost:** caught on the first real read, before it could copy an airdrop.

The documentation for `portfolio activity` lists the event types as `buy`,
`sell`, `transferIn`, `transferOut`. The payload returns `buy`, `sell`,
**`transfer_in`**, **`transfer_out`**.

Every rule about transfers keys off those names:

- a transfer is not a trade, and must never trigger a buy;
- a transfer must never enter a fraction calculation, or an airdrop would look
  like the target scaling into a position.

With the payload spelling them differently, those rules were comparing against
strings that never appeared. And transfers are not a rounding error on this
wallet — the first real read returned **22 transfers against 7 buys and 21
sells**. They were the largest group.

The fix normalises on the way in, so exactly one spelling exists in the
database:

```python
_EVENT_NAMES = {
    "buy": "buy", "sell": "sell",
    "transferin": "transferIn", "transfer_in": "transferIn",
    "transferout": "transferOut", "transfer_out": "transferOut",
}
```

**The general shape:** the field names in a vendor's documentation are a
hypothesis. The payload is the fact. The same read also proved the documented
`pnl`, `buys`, `sells` and `winrate` do not exist on the stats route — they are
`realized_profit_pnl`, `buy`, `sell`, and `pnl_stat.winrate` — and each of those
parsed silently as zero.

A target showing a 0% win rate and no trades looks exactly like a target to
drop.

## Related

- [[../decisions/ADR 004 - Mirroring is a mode, not a rewrite]]
