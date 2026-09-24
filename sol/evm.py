"""Reading EVM targets straight off their chain's RPC - Robinhood first (ADR 006).

A Solana node answers "what did this wallet sign"; an EVM node has nothing
like it. What it has is logs: every ERC-20 transfer emits one, indexed by
sender and receiver, and one `eth_getLogs` can ask for every target at once -
transfers from any of them, then to any of them - over the blocks since the
last pass. Two calls a pass, however many targets.

A transaction they appear in becomes a trade by the rule Solana's reader
uses, with this chain's money:

- exactly one token that is not a currency moved for the wallet, and
- the wallet paid or was paid for it: ETH (native plus WETH, as SOL is
  native plus WSOL) of at least `MIN_TRADE_ETH`, or a stable of at least $1.

Two tokens moving opposite ways with no money leg is a token-for-token swap,
a sell and a buy, as on Solana. Anything else - a token arriving with no
payment is the commonest, the chain is full of airdrops - is not a trade.

**Who sent the transaction does not decide.** Three of the four Robinhood
finalists are EIP-7702 accounts, ordinary wallets with delegated code, the
shape gas sponsorship takes: their trades can be sent by another address.
The test is the wallet's own balances, never `tx.from`.

**Native ETH has no log.** A wallet selling for ETH is paid by an internal
call. Its balance at the block before and at the block itself gives the
exact figure - the public node keeps recent state, measured at minutes, and
this reads seconds behind. For a transaction older than that (a backlog after
the bot was off), the WETH the router wrapped or unwrapped in the same
transaction is the estimate, and a trade whose money leg still cannot be
seen is priced at nothing: the conviction floor reads 0 as too small to
copy, never as a reason to buy.

**The fraction** - what share of its holding the wallet sold, the number
proportional mode runs on - comes from `balanceOf` at the block before the
trade, exact while the node still has that state.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any, Iterable

from . import chain as solchain
from . import chains, store
from .chain import Trade
from .errors import BadResponse, MemeSolError

TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
#: WETH9's events: Deposit(dst, wad) when ETH is wrapped, Withdrawal(src, wad)
#: when it is unwrapped - the only trace native ETH leaves in a receipt.
WETH_DEPOSIT = "0xe1fffcc4923d04b559f4d29a8bfc6cda04eb5b0d3c460751c2402c5c5cc9109c"
WETH_WITHDRAWAL = "0x7fcf532c15f0a6db0bd6d0e038bea71d30d808c7d98cb3bf7268a95bf5081b65"
BALANCE_OF = "0x70a08231"
DECIMALS = "0x313ce567"

#: The most blocks one `eth_getLogs` is asked to cover. At ten blocks a
#: second that is 33 minutes; the public node answered 20,000 cleanly.
MAX_RANGE = 20_000

#: Where a wallet seen for the first time starts: five minutes back. Its
#: history is not mine to copy.
FIRST_LOOKBACK = 3_000

#: Calls sent in one POST. The Robinhood node took a batch of five whole.
BATCH = 5

#: A token balance change smaller than this share of a unit is rounding.
DUST = 1e-9

_decimals: dict[tuple[str, str], int] = {}


def _pad(address: str) -> str:
    return "0x" + "0" * 24 + address.lower()[2:]


def _topic_address(topic: str) -> str:
    return "0x" + topic[-40:].lower()


def _int(value: Any) -> int:
    if value in (None, "", "0x"):
        return 0
    return int(value, 16) if isinstance(value, str) else int(value)


def call(url: str, method: str, params: list, timeout: int = solchain.LIST_TIMEOUT) -> Any:
    return solchain._rpc(url, method, params, timeout=timeout)


def batch(url: str, calls: list[tuple[str, list]]) -> list[tuple[Any, Any]]:
    """(result, error) per call, in order, `BATCH` to a POST. A POST that
    fails raises; an item the node refused comes back as its error."""
    out: list[tuple[Any, Any]] = []
    for start in range(0, len(calls), BATCH):
        chunk = calls[start:start + BATCH]
        payload = [{"jsonrpc": "2.0", "id": i, "method": m, "params": p}
                   for i, (m, p) in enumerate(chunk)]
        answer = solchain._post(url, payload, "batch", timeout=solchain.READ_TIMEOUT)
        if not isinstance(answer, list):
            raise BadResponse("RPC batch: the batch came back as one object")
        by_id = {item.get("id"): item for item in answer if isinstance(item, dict)}
        for i in range(len(chunk)):
            item = by_id.get(i) or {"error": {"message": "no answer"}}
            out.append((item.get("result"), item.get("error")))
    return out


def head(url: str) -> int:
    return _int(call(url, "eth_blockNumber", []))


def logs_for(url: str, wallets: list[str], start: int, end: int) -> list[dict]:
    """Every ERC-20 transfer from or to any of the wallets, oldest first."""
    padded = [_pad(w) for w in wallets]
    found: dict[tuple[str, str], dict] = {}
    for topics in ([TRANSFER, padded], [TRANSFER, None, padded]):
        rows = call(url, "eth_getLogs", [{"fromBlock": hex(start), "toBlock": hex(end),
                                          "topics": topics}]) or []
        for log in rows:
            found[(log.get("transactionHash"), log.get("logIndex"))] = log
    return sorted(found.values(),
                  key=lambda l: (_int(l.get("blockNumber")), _int(l.get("logIndex"))))


def decimals(url: str, token: str) -> int:
    key = (url, token)
    if key not in _decimals:
        _decimals[key] = _int(call(url, "eth_call", [{"to": token, "data": DECIMALS},
                                                     "latest"])) or 18
    return _decimals[key]


def deltas(receipt: dict, wallet: str) -> dict[str, int]:
    """The wallet's net raw movement per token contract in one receipt."""
    out: dict[str, int] = {}
    for log in receipt.get("logs") or []:
        topics = log.get("topics") or []
        if len(topics) < 3 or topics[0] != TRANSFER:
            continue
        amount = _int(log.get("data"))
        token = str(log.get("address") or "").lower()
        if _topic_address(topics[1]) == wallet:
            out[token] = out.get(token, 0) - amount
        if _topic_address(topics[2]) == wallet:
            out[token] = out.get(token, 0) + amount
    return {t: d for t, d in out.items() if d}


def weth_flow(receipt: dict, weth: str) -> int:
    """ETH wrapped (negative, a buy) or unwrapped (positive, a sell) in the
    transaction - the estimate of a native leg when the balances are gone."""
    flow = 0
    for log in receipt.get("logs") or []:
        topics = log.get("topics") or []
        if str(log.get("address") or "").lower() != weth or not topics:
            continue
        if topics[0] == WETH_DEPOSIT:
            flow -= _int(log.get("data"))
        elif topics[0] == WETH_WITHDRAWAL:
            flow += _int(log.get("data"))
    return flow


def parse(receipt: dict, wallet: str, chain_id: str, *, native_wei: int | None,
          token_decimals: dict[str, int], balances_before: dict[str, int],
          timestamp: int, min_eth: float, min_usd: float = 1.0) -> list[Trade]:
    """Every trade the wallet made in this receipt, by ADR 006's rule.

    `native_wei` is the wallet's native balance change across the block, or
    None when the node no longer has that state; `balances_before` holds raw
    `balanceOf` at the block before, per token, where the node still had it.
    """
    if _int(receipt.get("status")) != 1:
        return []                                  # a failed transaction changed nothing
    ch = chains.get(chain_id)
    weth = next((a for a, s in ch.currencies.items() if s == "WETH"), "")
    moved = deltas(receipt, wallet)

    def units(token: str, raw: int) -> float:
        return raw / 10 ** token_decimals.get(token, 18)

    eth_wei = moved.get(weth, 0) if weth else 0
    if native_wei is not None:
        eth_wei += native_wei
    elif not any(t in ch.stables for t in moved):
        eth_wei += weth_flow(receipt, weth)        # the estimate, balances gone
    eth = eth_wei / 10 ** ch.native_decimals
    usd = sum(units(t, d) for t, d in moved.items() if t in ch.stables)

    tokens = [(t, d) for t, d in moved.items() if t not in ch.currencies
              and abs(units(t, d)) > DUST]
    txh = str(receipt.get("transactionHash") or "")
    fee_eth = (_int(receipt.get("gasUsed")) * _int(receipt.get("effectiveGasPrice"))
               / 10 ** ch.native_decimals
               if str(receipt.get("from") or "").lower() == wallet else 0.0)

    def fraction(token: str, raw_delta: int) -> tuple[Any, Any, float | None]:
        before_raw = balances_before.get(token)
        if before_raw is None:
            # The node no longer has that state: unknown, never "held none" -
            # the mirror would read a top-up of an old bag as a new position.
            return None, None, None
        before, delta = units(token, before_raw), units(token, raw_delta)
        after = before + delta
        if before <= 0:
            return before, after, None
        return before, after, round(min(1.0, abs(delta) / before) if delta < 0
                                    else abs(delta) / before, 8)

    paid = abs(eth) >= min_eth or abs(usd) >= min_usd
    if len(tokens) == 1 and paid:
        token, raw = tokens[0]
        before, after, frac = fraction(token, raw)
        return [Trade(signature=txh, wallet=wallet, side="buy" if raw > 0 else "sell",
                      mint=token, amount=abs(units(token, raw)), balance_before=before,
                      balance_after=after, fraction=frac, sol_delta=round(eth, 12),
                      timestamp=timestamp, usd_delta=round(usd, 6),
                      fee_sol=round(fee_eth, 12),
                      quote=ch.native if abs(eth) >= min_eth else ch.currencies.get(
                          next(t for t in moved if t in ch.stables), "USD"))]
    if len(tokens) == 2 and not paid:
        (out_t, out_raw), (in_t, in_raw) = sorted(tokens, key=lambda t: t[1])
        if not (out_raw < 0 < in_raw):
            return []                              # both one way: liquidity, not a swap
        ob, oa, of_ = fraction(out_t, out_raw)
        ib, ia, if_ = fraction(in_t, in_raw)
        return [
            Trade(signature=txh, wallet=wallet, side="sell", mint=out_t,
                  amount=abs(units(out_t, out_raw)), balance_before=ob, balance_after=oa,
                  fraction=of_, sol_delta=0.0, timestamp=timestamp, fee_sol=round(fee_eth, 12),
                  quote=in_t, quote_amount=abs(units(in_t, in_raw))),
            Trade(signature=txh, wallet=wallet, side="buy", mint=in_t,
                  amount=abs(units(in_t, in_raw)), balance_before=ib, balance_after=ia,
                  fraction=if_, sol_delta=0.0, timestamp=timestamp,
                  quote=out_t, quote_amount=abs(units(out_t, out_raw))),
        ]
    return []


def _balance_calls(wallet: str, block: int, tokens: Iterable[str]) -> list[tuple[str, list]]:
    return [("eth_getBalance", [wallet, hex(block - 1)]),
            ("eth_getBalance", [wallet, hex(block)])] + [
        ("eth_call", [{"to": t, "data": BALANCE_OF + _pad(wallet)[2:]}, hex(block - 1)])
        for t in tokens]


def read(url: str, wallets: list[str], chain_id: str, start: int, end: int,
         min_eth: float) -> list[Trade]:
    """Every trade the wallets made in [start, end], oldest first. Raises when
    the node cannot answer what the walk needs - the caller keeps its cursor."""
    ch = chains.get(chain_id)
    wallets = [w.lower() for w in wallets]
    watching = set(wallets)
    logs = logs_for(url, wallets, start, end)
    # Only a transaction where a token that is not money moved for a target
    # can be a trade; money moving alone (paying a friend) cannot.
    candidates: dict[str, dict[str, Any]] = {}
    for log in logs:
        token = str(log.get("address") or "").lower()
        if token in ch.currencies:
            continue
        topics = log.get("topics") or []
        for side in topics[1:3]:
            who = _topic_address(side)
            if who in watching:
                entry = candidates.setdefault(log["transactionHash"], {
                    "block": _int(log.get("blockNumber")), "wallets": set(), "tokens": set()})
                entry["wallets"].add(who)
                entry["tokens"].add(token)
    if not candidates:
        return []

    hashes = list(candidates)
    receipts = batch(url, [("eth_getTransactionReceipt", [h]) for h in hashes])
    blocks = sorted({c["block"] for c in candidates.values()})
    headers = dict(zip(blocks, batch(url, [("eth_getBlockByNumber", [hex(b), False])
                                           for b in blocks])))
    trades: list[Trade] = []
    for txh, (receipt, error) in zip(hashes, receipts):
        if error or not receipt:
            raise MemeSolError(f"RPC eth_getTransactionReceipt: {error or 'no receipt yet'} "
                               f"for {txh[:10]}")
        info = candidates[txh]
        block = info["block"]
        header, _ = headers.get(block, (None, None))
        timestamp = _int((header or {}).get("timestamp")) or int(time.time())
        for wallet in sorted(info["wallets"]):
            moved = deltas(receipt, wallet)
            tokens = [t for t in moved if t not in ch.currencies]
            answers = batch(url, _balance_calls(wallet, block, tokens))
            (pre, pre_err), (post, post_err) = answers[0], answers[1]
            native = (_int(post) - _int(pre)) if not (pre_err or post_err) else None
            before = {t: _int(r) for t, (r, e) in zip(tokens, answers[2:]) if not e}
            token_decimals = {t: decimals(url, t) for t in moved}
            trades.extend(parse(receipt, wallet, chain_id, native_wei=native,
                                token_decimals=token_decimals, balances_before=before,
                                timestamp=timestamp, min_eth=min_eth))
    trades.sort(key=lambda t: t.timestamp)
    return trades


def watch(conn: sqlite3.Connection, url: str, chain_id: str, targets: list[dict],
          eth_price: float, min_eth: float,
          quote_prices_for: Any = None) -> dict:
    """One pass over every target on an EVM chain.

    Each target keeps a block cursor (`targets.last_block`); the pass reads
    from the oldest cursor to the chain head, at most `MAX_RANGE` blocks, and
    moves every cursor only when the whole range was read - recording is
    idempotent, so a range read twice costs calls, never a double trade.
    Returns what it saw, and why it stopped when it did.
    """
    if not targets:
        return {"new": 0, "seen": 0, "stuck": "", "behind": 0}
    tip = head(url)
    cursors = {t["address"].lower(): int(t.get("last_block") or 0) for t in targets}
    for address, block in list(cursors.items()):
        if block <= 0:
            cursors[address] = max(0, tip - FIRST_LOOKBACK)
    start = min(cursors.values()) + 1
    end = min(tip, start + MAX_RANGE - 1)
    if start > end:
        return {"new": 0, "seen": 0, "stuck": "", "behind": 0}
    try:
        trades = read(url, list(cursors), chain_id, start, end, min_eth)
    except MemeSolError as exc:
        return {"new": 0, "seen": 0, "stuck": f"stopped at block {start}: {exc}"[:300],
                "behind": tip - start}
    # One range for every target, from the oldest cursor: a target already
    # past some of it sees those blocks again, and recording them again is a
    # no-op - the same transaction is the same row.
    quote_prices: dict[str, float] = {}
    others = {t.quote for t in trades if t.quote not in solchain.CURRENCY_QUOTES and t.quote}
    if others and quote_prices_for:
        try:
            quote_prices = quote_prices_for(others)
        except MemeSolError:
            quote_prices = {}
    written = 0
    for trade in trades:
        written += solchain.record(conn, trade, eth_price, quote_prices=quote_prices,
                                   chain=chain_id)
    for target in targets:
        conn.execute("UPDATE targets SET last_block = ? WHERE address = ?",
                     (end, target["address"]))
        solchain.note_read(conn, target["address"],
                           f"catching up, {tip - end} blocks to read" if end < tip else "")
    return {"new": written, "seen": len(trades), "stuck": "", "behind": tip - end}


def token_balance(url: str, owner: str, token: str) -> float:
    """What the wallet holds of `token` now - the EVM side of
    `chain.token_balance`, for the unseen-exit check and `sold_outside`."""
    raw = _int(call(url, "eth_call", [{"to": token, "data": BALANCE_OF + _pad(owner)[2:]},
                                      "latest"]))
    return raw / 10 ** decimals(url, token)
