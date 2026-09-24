"""Watching the chain directly, because the chain is free to watch.

GMGN is the right tool for judgement - P&L, tags, holder structure, safety -
and the wrong tool for surveillance. Polling it per wallet costs 180 calls an
hour *each*, so a tenth target pushed the activity read out to four minutes
while the signal-age gate was two: the bot would have polled politely forever
and never copied a trade.

A Solana RPC has none of that problem. `getSignaturesForAddress` is one free
call per wallet, and it answers the only question that is urgent: **did this
wallet just do something?**

Three things fall out of reading the chain instead of a vendor:

1. **The fraction is exact.** A transaction carries the token balance before
   and after, so "it sold 25% of what it held" is arithmetic on two numbers in
   the same response - not a walk backwards through history hoping the
   reconstruction lines up. This is the number proportional mirroring is built
   on, and on-chain it is a fact.
2. **Airdrops disappear by themselves.** `getSignaturesForAddress(wallet)`
   returns transactions the *wallet* is an account in - the ones it signed.
   Tokens arriving at its associated token accounts do not show up, so the
   fee-share drip that buried the activity table never even arrives.
3. **It is not GMGN's rate limit.** A separate budget entirely, on an endpoint
   that answered ten rapid calls in a row at ~570ms each without complaint.

What the chain cannot give is USD. A swap is SOL in and tokens out; turning
that into "it spent $340" needs one price, cached, and that is the only GMGN
call this path makes.
"""

from __future__ import annotations

import http.client
import json
import sqlite3
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from . import store
from .errors import BadResponse, MemeSolError

#: Solana's public endpoint. It needs no key and held up fine under test, but
#: it is shared and throttled - anyone running this seriously points
#: `MEMESOL_RPC` at their own Helius/QuickNode/Triton endpoint instead.
DEFAULT_RPC = "https://api.mainnet-beta.solana.com"

WSOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
LAMPORTS = 1_000_000_000

#: What a trade is PAID WITH, never what it is a position in.
#:
#: Only WSOL was excluded at first. Then Found 3idd swapped its USDC back into
#: SOL and the reader recorded it as "sold 100% of EPjFWd": a sell of a token.
#: The reverse - parking profit in USDC - would have been recorded as a buy,
#: and the mirror copies buys. Memetic found the same thing from the other side.
STABLES = frozenset({USDC, USDT})
CURRENCIES = frozenset({WSOL}) | STABLES

#: A stablecoin leg under this is dust, not a payment.
MIN_TRADE_USD = 1.0

#: Below this, a token balance change is dust or a rounding artefact.
DUST = 1e-9

#: A swap moves SOL. Below this, whatever happened was not a trade I can copy:
#: a reward claim, a staking receipt, a token the wallet signed for but did not
#: pay for. The first live sweep returned four of these - balance changes of
#: 0.5 and 0.21 tokens against no SOL at all - and calling them buys would have
#: had me copying somebody else's airdrop with a real ticket.
MIN_TRADE_SOL = 0.005

#: The newest transaction format this reader asks for.
#:
#: It was 0, and Solana moved on: a transaction built in the version 1 format
#: comes back as an error, `-32015 Transaction version (1) is not supported by
#: the requesting client`, not as a transaction. Two of my three targets sign
#: v1 transactions. For two days the reader skipped every one of them in
#: silence - BJu6 made hundreds of trades and not one was recorded - and after
#: the cursor learned to stop at an unread transaction, it stopped there for
#: good. The parsed shape of v1 is the one `parse_trade` already reads.
MAX_TX_VERSION = 1

#: How settled a transaction must be before the reader sees it.
#:
#: It was the node's default, `finalized`, which trails `confirmed` by 32
#: slots - measured at 12.7 seconds on the public node. Every trade a target
#: made reached the mirror thirteen seconds after it could have, and on a
#: token its own buy is still pushing up, the copy pays for each of them.
#: `confirmed` means a supermajority of the cluster has voted for the block;
#: it is what a wallet shows as done.
COMMITMENT = "confirmed"

#: How long a transaction the node lists but will not serve is waited for.
#:
#: At `confirmed`, the node that answers `getTransaction` can be a moment
#: behind the one that listed the signature, and it answers null. A null was
#: read as "no such transaction" and the cursor walked past it - a trade lost
#: without a line in the log. A fresh one now stops the walk and the next pass
#: asks again; only one still missing after this long is let go, and said.
MISSING_GRACE_SEC = 120


@dataclass(frozen=True)
class Trade:
    """One thing a wallet did, read off the chain."""
    signature: str
    wallet: str
    side: str                 # buy / sell
    mint: str
    amount: float             # tokens moved
    balance_before: float
    balance_after: float
    fraction: float | None    # of what it held, when that is knowable
    sol_delta: float          # negative on a buy, positive on a sell
    timestamp: int
    usd_delta: float = 0.0    # stablecoins moved, when it paid in USDC/USDT
    fee_sol: float = 0.0      # the network fee it paid, priority included
    #: What paid for it: "SOL", "USDC", "USDT", or the mint of the other token
    #: in a token-for-token swap.
    quote: str = ""
    quote_amount: float = 0.0  # how much of that other token moved

    @property
    def sol_spent(self) -> float:
        return abs(self.sol_delta)

    def value_usd(self, sol_price: float) -> float:
        """What the trade was worth: the SOL leg priced, plus any stablecoin leg.

        Only what moved the way the side says counts. A buy is paid with what
        left the wallet, a sell with what came back into it. Both legs were
        taken as absolute values, so a sell that returned less than its fees -
        9s6e dumping worthless tokens, 0.028 SOL poorer each time - read as a
        sale worth $3.30, and that invented price went on into the big-bag
        rule, which values the target's bag at the price it sold at.
        """
        direction = -1.0 if self.side == "buy" else 1.0
        sol = max(0.0, direction * self.sol_delta)
        usd = max(0.0, direction * self.usd_delta)
        return sol * (sol_price or 0.0) + usd


#: `getTransaction` calls sent in one POST. Measured by the sibling project on
#: the public node against a wallet's signatures: a batch of 5 came back
#: whole, a batch of 12 came back with 3 results and 9 per-item 429s.
TX_BATCH = 5


def _post(url: str, payload: Any, what: str, timeout: int = 25) -> Any:
    """Send one JSON-RPC body - a call or a list of calls - and parse the answer."""
    body = json.dumps(payload).encode()
    # A User-Agent, because Python's default one is refused outright by the
    # nodes behind Cloudflare - PublicNode answered 403 to every request
    # without it, so pointing RPC_URL there would have blinded the reader.
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json",
                                 "User-Agent": "MemeSol/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise MemeSolError(f"RPC {what}: HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise MemeSolError(f"RPC {what}: {type(exc).__name__}: {exc}") from exc
    except (http.client.HTTPException, OSError) as exc:
        # urllib wraps a failure to connect, not a connection that drops
        # while the answer is being read: that arrives raw, as
        # RemoteDisconnected or IncompleteRead. Uncaught, it went past every
        # stage's guard and ended the cycle - exits and copies included.
        raise MemeSolError(f"RPC {what}: {type(exc).__name__}: {exc}") from exc


#: How long one listing may take. A healthy one answers in under a second,
#: a full page of a thousand in two or three. It was 25s, and one hung node
#: then stalled the whole loop - no exit, no copy - for 25 seconds per wallet:
#: four wallets in a row timed out four times on 2026-09-23/24, 100s each.
LIST_TIMEOUT = 10

#: How long a batch of `TX_BATCH` transactions may take. It was 45s.
READ_TIMEOUT = 20


def _rpc(url: str, method: str, params: list, timeout: int = LIST_TIMEOUT) -> Any:
    payload = _post(url, {"jsonrpc": "2.0", "id": 1, "method": method,
                          "params": params}, method, timeout=timeout)
    if isinstance(payload, dict) and payload.get("error"):
        raise BadResponse(f"RPC {method}: {payload['error']}")
    return payload.get("result")


#: The most signatures one `getSignaturesForAddress` call returns.
PAGE = 1000


def signatures(url: str, wallet: str, limit: int = 20,
               until: str = "", before: str = "") -> list[dict]:
    """The wallet's recent transactions, newest first.

    `until` is the last signature already seen, so a quiet wallet costs one
    call that returns an empty list rather than a page to re-read. `before`
    starts the page further back, for a backlog longer than one page.

    The limit was clamped to 100 while the backlog asked for a thousand. The
    node answers with the *newest* hundred after `until`, so a wallet more
    than a hundred transactions behind - Found 3idd, after three hours with
    the runner off - lost its oldest ones: the walk started in the middle and
    the cursor stepped over everything before it.
    """
    options: dict[str, Any] = {"limit": max(1, min(int(limit), PAGE)),
                               "commitment": COMMITMENT}
    if until:
        options["until"] = until
    if before:
        options["before"] = before
    return _rpc(url, "getSignaturesForAddress", [wallet, options]) or []


def _tx_params(signature: str) -> list:
    # The same commitment as the listing: a transaction listed at `confirmed`
    # and asked for at the default `finalized` comes back null for thirteen
    # seconds, which is exactly the gap this reads at `confirmed` to close.
    return [signature, {"encoding": "jsonParsed", "commitment": COMMITMENT,
                        "maxSupportedTransactionVersion": MAX_TX_VERSION}]


def transaction(url: str, signature: str) -> dict | None:
    return _rpc(url, "getTransaction", _tx_params(signature))


def transactions(url: str, sigs: list[str]) -> tuple[dict[str, dict | None], str]:
    """Read several transactions, `TX_BATCH` to a POST, in the order given.

    Returns what was read, by signature, and why the reading stopped early -
    empty when it did not. It stops at the first transaction it could not
    read, so everything in the answer comes before the first gap and a caller
    walking in order never steps over one.

    **A throttled batch answers HTTP 200.** The public node puts a per-item
    error inside a successful response, `{"error": {"code": 429, ...}}` with
    no `result`. Read as "no transaction", that is a trade silently dropped;
    it is counted as unread instead. A `result` of null is different: the
    node has no such transaction, which is an answer.
    """
    read: dict[str, dict | None] = {}
    for start in range(0, len(sigs), TX_BATCH):
        chunk = sigs[start:start + TX_BATCH]
        batch = [{"jsonrpc": "2.0", "id": i, "method": "getTransaction",
                  "params": _tx_params(sig)} for i, sig in enumerate(chunk)]
        try:
            answer = _post(url, batch, "getTransaction", timeout=READ_TIMEOUT)
        except MemeSolError as exc:
            return read, str(exc)
        if not isinstance(answer, list):
            return read, "RPC getTransaction: the batch came back as one object"
        by_id = {item.get("id"): item for item in answer if isinstance(item, dict)}
        for i, sig in enumerate(chunk):
            item = by_id.get(i)
            if item is None:
                return read, f"RPC getTransaction: no answer for {sig[:8]}"
            if item.get("error"):
                return read, f"RPC getTransaction: {item['error']}"
            read[sig] = item.get("result")
    return read, ""


def parse_trade(tx: dict, wallet: str, min_sol: float = MIN_TRADE_SOL,
                min_usd: float = MIN_TRADE_USD) -> Trade | None:
    """Turn a transaction into a trade, or None if it was not one.

    The token balance the wallet held before and after is in the transaction
    metadata, so the fraction is exact rather than inferred. A transaction that
    moved no token, or moved several, is skipped: a multi-token swap is not a
    position change I know how to mirror, and guessing which leg mattered is
    how a mirror sells the wrong thing.

    **What paid for it** is SOL, wherever the SOL sat, or a stablecoin:

    - the SOL leg is the wallet's native balance *plus* its wrapped SOL. A
      wallet that keeps a standing WSOL account pays out of that, and its
      native balance moves by the fee alone - which read as "no SOL moved, not
      a trade", so every such swap was skipped;
    - a token bought or sold against USDC or USDT carries its value in that
      leg, and was skipped the same way.

    Switching between currencies - SOL to USDC and back - is not a position
    and is never returned.
    """
    meta = (tx or {}).get("meta") or {}
    if meta.get("err"):
        return None            # a failed transaction changed nothing

    message = (tx.get("transaction") or {}).get("message") or {}
    keys = [k.get("pubkey") if isinstance(k, dict) else k
            for k in message.get("accountKeys") or []]
    if wallet not in keys:
        return None
    index = keys.index(wallet)

    pre_native = meta.get("preBalances") or []
    post_native = meta.get("postBalances") or []
    if index >= len(pre_native) or index >= len(post_native):
        return None
    native_delta = (post_native[index] - pre_native[index]) / LAMPORTS

    def balances(rows: list) -> dict[str, float]:
        """Per mint, summed: a wallet can hold one mint in several accounts."""
        out: dict[str, float] = {}
        for row in rows or []:
            if row.get("owner") != wallet:
                continue
            mint = row.get("mint")
            amount = (row.get("uiTokenAmount") or {}).get("uiAmount")
            if mint:
                out[mint] = out.get(mint, 0.0) + float(amount or 0)
        return out

    before = balances(meta.get("preTokenBalances"))
    after = balances(meta.get("postTokenBalances"))

    def moved_by(mint: str) -> float:
        return after.get(mint, 0.0) - before.get(mint, 0.0)

    sol_delta = native_delta + moved_by(WSOL)
    usd_delta = sum(moved_by(m) for m in STABLES)

    moved = []
    for mint in (set(before) | set(after)) - CURRENCIES:
        delta = moved_by(mint)
        if abs(delta) > DUST:
            moved.append((mint, delta))
    if len(moved) != 1:
        return None            # nothing moved, only currency did, or too much did

    mint, delta = moved[0]

    # A trade is paid for. Without SOL or a stablecoin changing hands this is
    # a claim, a receipt or a transfer the wallet happened to sign, and none
    # of those are positions to mirror.
    if abs(sol_delta) < min_sol and abs(usd_delta) < min_usd:
        return None

    held_before = before.get(mint, 0.0)
    held_after = after.get(mint, 0.0)
    fraction = None
    if delta < 0 and held_before > 0:
        fraction = min(1.0, abs(delta) / held_before)
    elif delta > 0 and held_before > 0:
        fraction = abs(delta) / held_before

    # Only the fee payer pays the fee, and the fee payer is the first key.
    fee_sol = (float(meta.get("fee") or 0) / LAMPORTS) if index == 0 else 0.0

    if abs(sol_delta) >= min_sol:
        quote = "SOL"
    else:
        quote = "USDT" if abs(moved_by(USDT)) > abs(moved_by(USDC)) else "USDC"

    return Trade(
        signature=tx.get("transaction", {}).get("signatures", [""])[0]
                  or tx.get("signature", ""),
        wallet=wallet,
        side="buy" if delta > 0 else "sell",
        mint=mint,
        amount=abs(delta),
        balance_before=held_before,
        balance_after=held_after,
        fraction=round(fraction, 8) if fraction is not None else None,
        sol_delta=round(sol_delta, 9),
        timestamp=int(tx.get("blockTime") or 0),
        usd_delta=round(usd_delta, 6),
        fee_sol=round(fee_sol, 9),
        quote=quote,
    )


def _fraction(delta: float, held_before: float) -> float | None:
    if held_before <= 0:
        return None
    if delta < 0:
        return round(min(1.0, abs(delta) / held_before), 8)
    return round(abs(delta) / held_before, 8)


def parse_swap(tx: dict, wallet: str, min_sol: float = MIN_TRADE_SOL,
               min_usd: float = MIN_TRADE_USD) -> list[Trade]:
    """Every trade in a transaction, including a token-for-token swap.

    `parse_trade` reads a swap against SOL or a stablecoin and nothing else.
    A wallet that swaps one token straight into another - a memecoin into
    PEPE, into a tokenized stock, into another memecoin - was invisible: two
    tokens moved, so it was "too much moved" and skipped. Found Hpo7 and
    Found CAcP do a large share of their trading that way. The trade that
    matters most there is the sell: if a target leaves a position I copied by
    swapping it into another token, proportional mode never saw it leave.

    A clean token-for-token swap is exactly two tokens moving in opposite
    directions with no SOL or stablecoin leg worth the name - only the fee.
    It becomes two trades: the sell of what went out, and the buy of what came
    in, each with its exact fraction and the other token as its quote. Any
    other shape - three tokens, two moving the same way (liquidity), a real
    SOL leg beside two tokens - is still not a trade I know how to mirror.
    """
    single = parse_trade(tx, wallet, min_sol=min_sol, min_usd=min_usd)
    if single:
        return [single]

    meta = (tx or {}).get("meta") or {}
    if meta.get("err"):
        return []
    message = (tx.get("transaction") or {}).get("message") or {}
    keys = [k.get("pubkey") if isinstance(k, dict) else k
            for k in message.get("accountKeys") or []]
    if not keys or keys[0] != wallet:
        return []                      # a swap is something the wallet signs
    pre_native = meta.get("preBalances") or []
    post_native = meta.get("postBalances") or []
    if not pre_native or not post_native:
        return []

    def balances(rows: list) -> dict[str, float]:
        out: dict[str, float] = {}
        for row in rows or []:
            if row.get("owner") != wallet:
                continue
            mint = row.get("mint")
            amount = (row.get("uiTokenAmount") or {}).get("uiAmount")
            if mint:
                out[mint] = out.get(mint, 0.0) + float(amount or 0)
        return out

    before = balances(meta.get("preTokenBalances"))
    after = balances(meta.get("postTokenBalances"))

    def moved_by(mint: str) -> float:
        return after.get(mint, 0.0) - before.get(mint, 0.0)

    sol_delta = (post_native[0] - pre_native[0]) / LAMPORTS + moved_by(WSOL)
    usd_delta = sum(moved_by(m) for m in STABLES)
    if abs(sol_delta) >= min_sol or abs(usd_delta) >= min_usd:
        return []                      # a real currency leg too: ambiguous
    moved = [(m, moved_by(m)) for m in (set(before) | set(after)) - CURRENCIES
             if abs(moved_by(m)) > DUST]
    if len(moved) != 2:
        return []
    (out_mint, out_delta), (in_mint, in_delta) = sorted(moved, key=lambda m: m[1])
    if not (out_delta < 0 < in_delta):
        return []                      # both the same way: liquidity, not a swap

    signature = (tx.get("transaction") or {}).get("signatures", [""])[0] \
        or tx.get("signature", "")
    at = int(tx.get("blockTime") or 0)
    fee_sol = float(meta.get("fee") or 0) / LAMPORTS
    sell = Trade(
        signature=signature, wallet=wallet, side="sell", mint=out_mint,
        amount=abs(out_delta), balance_before=before.get(out_mint, 0.0),
        balance_after=after.get(out_mint, 0.0),
        fraction=_fraction(out_delta, before.get(out_mint, 0.0)),
        sol_delta=round(sol_delta, 9), timestamp=at, usd_delta=0.0,
        fee_sol=round(fee_sol, 9),          # the fee once, on the sell leg
        quote=in_mint, quote_amount=abs(in_delta))
    buy = Trade(
        signature=signature, wallet=wallet, side="buy", mint=in_mint,
        amount=abs(in_delta), balance_before=before.get(in_mint, 0.0),
        balance_after=after.get(in_mint, 0.0),
        fraction=_fraction(in_delta, before.get(in_mint, 0.0)),
        sol_delta=0.0, timestamp=at, usd_delta=0.0, fee_sol=0.0,
        quote=out_mint, quote_amount=abs(out_delta))
    return [sell, buy]


#: How many pages back a backlog is followed: five thousand transactions,
#: about a week of Found 3idd, which is 99% fee-share traffic signed by others.
BACKLOG_PAGES = 5


def unread(url: str, wallet: str, since: str,
           pages: int = BACKLOG_PAGES) -> tuple[list[dict], bool]:
    """Every signature after `since`, newest first, and whether that is all.

    One page is the usual answer. A wallet further behind than one page is
    followed back a page at a time until `since` is reached - the oldest
    unread transactions are the ones the walk must start from, and they are
    exactly the ones a single page leaves out.
    """
    found: list[dict] = []
    before = ""
    for _ in range(max(1, pages)):
        page = signatures(url, wallet, limit=PAGE, until=since, before=before)
        found.extend(page)
        if len(page) < PAGE or not page[-1].get("signature"):
            return found, True
        before = page[-1]["signature"]
    return found, False


def _window(ordered: list[dict], reads: int) -> list[dict]:
    """The next stretch to walk, oldest first: up to `reads` transactions that
    must be read, and every failed one among and before them.

    A failed transaction changed nothing and is never read, but it took a
    place in the window all the same. A2Dn's bot fired 164 transactions in one
    minute, 162 of them failed; ten places a pass drained them in sixteen
    passes, and the sell it made in the middle of them reached the mirror 137
    seconds late. Passing a failed transaction costs nothing, so it costs no
    place.
    """
    window: list[dict] = []
    wanted = 0
    for row in ordered:
        if not row.get("signature"):
            continue
        if not row.get("err"):
            if wanted == reads:
                break
            wanted += 1
        window.append(row)
    return window


def new_trades(url: str, wallet: str, since: str = "",
               max_transactions: int = 10,
               min_sol: float = MIN_TRADE_SOL) -> tuple[list[Trade], str, str, int]:
    """What the wallet did next after `since`: the trades, the signature to
    resume from, why the walk stopped early (empty when it did not), and how
    many transactions are still waiting behind this pass.

    **Nothing is left behind.** Each pass used to read only the ten newest
    transactions and skip everything older - "the newest ones are the only
    ones still worth copying". That is true of a buy and false of a sell. The
    runner was off for eleven hours one morning; Found 3idd made two buys in
    that time, and on restart they were beyond the ten newest, behind a stream
    of fee-share transactions, and were never read. Had they been sells of a
    position I hold, proportional mode would have kept that position forever,
    following a target that had already left.

    So a pass takes the *oldest* unread transactions, `max_transactions` at a
    time, and the backlog drains in the order it happened, one pass per
    cycle. A buy that comes out of it late is refused `too_late` by the
    mirror, with its age on the record; a sell is still copied. Only a wallet
    seen for the first time starts from its newest transactions, because its
    history is not mine to copy.

    Inside the window, the cursor only moves past what was actually read. It
    used to jump to the newest signature whatever happened, and a
    `getTransaction` that failed was skipped with it - on the public endpoint
    that is an HTTP 429, several times an hour, and each one was a trade of
    the target's that I would never see. The window is now walked oldest
    first and the walk stops at the first read that fails, leaving the cursor
    just before it for the next pass.

    **Why it stopped is returned, never swallowed.** A transaction that cannot
    be read is either a throttle that will pass or a format this reader does
    not understand, and the second one does not pass: it cost two days of two
    wallets before anyone looked. The caller logs it.
    """
    complete = True
    if since:
        rows, complete = unread(url, wallet, since)
        ordered = list(reversed(rows))                 # oldest first
    else:
        rows = signatures(url, wallet, limit=max(max_transactions, 20))
        ordered = list(reversed(rows[:max_transactions]))
    if not rows:
        return [], since, "", 0

    window = _window(ordered, max_transactions)
    behind = max(0, len(ordered) - len(window))
    read, why = transactions(url, [r["signature"] for r in window
                                   if not r.get("err")])

    newest = since
    # Further behind than the pages reach: the walk starts from the oldest one
    # it can see, and whatever lies before that is said, not skipped quietly.
    stuck = ("" if complete else
             f"more than {len(rows)} transactions behind: the ones before "
             f"{ordered[0]['signature'][:8]} are out of reach")
    trades: list[Trade] = []
    for row in window:
        signature = row["signature"]
        if not row.get("err"):
            if signature not in read:
                # Not read, so not passed: the next pass retries it.
                stuck = f"stopped before {signature[:8]}: {why}"[:300]
                break
            tx = read[signature]
            if tx is None:
                listed_ago = int(time.time()) - int(row.get("blockTime") or time.time())
                if listed_ago < MISSING_GRACE_SEC:
                    # Listed, not served yet: wait for it rather than pass it.
                    # One wording for every such wait, so the log says it once
                    # in five minutes and not once per transaction.
                    stuck = (f"waiting for the node: {signature[:8]} is listed "
                             f"but not served yet")
                    break
                stuck = (f"gave up on {signature[:8]}: the node listed it "
                         f"{listed_ago}s ago and never served it")
            if tx:
                trades.extend(parse_swap(tx, wallet, min_sol=min_sol))
        newest = signature
    trades.sort(key=lambda t: t.timestamp)
    return trades, newest, stuck, behind


def token_balance(url: str, owner: str, mint: str) -> float:
    """How much of `mint` the wallet holds right now, summed over its accounts.

    Read off the chain, because the question is whether tokens left the
    wallet without this bot sending them - and that is exactly what the bot's
    own book cannot answer.
    """
    result = _rpc(url, "getTokenAccountsByOwner",
                  [owner, {"mint": mint}, {"encoding": "jsonParsed"}]) or {}
    total = 0.0
    for account in result.get("value") or []:
        info = (((account.get("account") or {}).get("data") or {})
                .get("parsed") or {}).get("info") or {}
        total += float((info.get("tokenAmount") or {}).get("uiAmount") or 0)
    return total


def cursor(conn: sqlite3.Connection, wallet: str) -> str:
    row = store.row(conn, "SELECT last_signature FROM targets WHERE address = ?",
                    (wallet,))
    return (row or {}).get("last_signature") or ""


def set_cursor(conn: sqlite3.Connection, wallet: str, signature: str) -> None:
    conn.execute("UPDATE targets SET last_signature = ? WHERE address = ?",
                 (signature, wallet))


def note_read(conn: sqlite3.Connection, wallet: str, note: str = "",
              read: bool = True) -> None:
    """Say how the last read of this wallet went, where the dashboard can see it.

    `read` is False when the node refused the listing itself: the time of the
    last good read stays where it was, so a wallet nobody has been able to
    read for ten minutes shows ten minutes, not "just now".
    """
    if read:
        conn.execute("UPDATE targets SET chain_read_at = ?, chain_note = ? "
                     "WHERE address = ?", (store.now(), note[:300], wallet))
    else:
        conn.execute("UPDATE targets SET chain_note = ? WHERE address = ?",
                     (note[:300], wallet))


#: The symbols a trade's `quote` carries when it was paid in money rather
#: than in another token - on every chain (ADR 006).
CURRENCY_QUOTES = frozenset({"SOL", "USDC", "USDT", "ETH", "USDG"})


def record(conn: sqlite3.Connection, trade: Trade, sol_price: float,
           symbol: str = "", quote_prices: dict[str, float] | None = None,
           chain: str = "sol") -> bool:
    """Write a chain-read trade in the same shape the GMGN reader uses.

    Deliberately the same table and the same column names: the mirror should
    not know or care which eye saw the trade. The difference is that
    `fraction` arrives exact instead of reconstructed.

    A token-for-token leg is worth what the other token was worth, priced by
    Jupiter (`quote_prices`); unknown stays 0, which the conviction floor
    reads as too small to copy - never as a reason to buy.

    `sol_price` is the price of the chain's native currency - SOL here, ETH
    for the EVM reader, which shares this function and passes its `chain`.
    """
    if trade.quote and trade.quote not in CURRENCY_QUOTES:
        cost_usd = trade.quote_amount * (quote_prices or {}).get(trade.quote, 0.0)
    else:
        cost_usd = trade.value_usd(sol_price)
    price_usd = (cost_usd / trade.amount) if trade.amount else 0.0
    fee_usd = trade.fee_sol * sol_price if sol_price else 0.0
    cursor_ = conn.execute(
        "INSERT OR IGNORE INTO target_activity "
        "(tx_hash, address, event_type, token_address, symbol, token_amount, "
        " cost_usd, buy_cost_usd, price_usd, gas_usd, launchpad, "
        " balance_before, balance_after, fraction, timestamp, seen_at, handled, "
        " quote, chain) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 'chain', ?, ?, ?, ?, ?, 0, ?, ?)",
        (trade.signature, trade.wallet, trade.side, trade.mint, symbol,
         trade.amount, round(cost_usd, 6), round(price_usd, 12), round(fee_usd, 6),
         trade.balance_before, trade.balance_after, trade.fraction,
         trade.timestamp, store.now(), trade.quote, chain))
    return bool(cursor_.rowcount)


def watch(conn: sqlite3.Connection, url: str, wallet: str,
          sol_price: float, max_transactions: int = 10,
          min_sol: float = MIN_TRADE_SOL) -> dict:
    """One wallet, one pass. Returns what it saw."""
    trades, newest, stuck, behind = new_trades(
        url, wallet, since=cursor(conn, wallet),
        max_transactions=max_transactions, min_sol=min_sol)
    # The other side of a token-for-token swap is priced once per pass.
    others = {t.quote for t in trades if t.quote not in ("", "SOL", "USDC", "USDT")}
    quote_prices: dict[str, float] = {}
    if others:
        try:
            from . import prices
            quote_prices = {m: q.price for m, q in prices.fetch(others).items()}
        except MemeSolError:
            quote_prices = {}
    written = sum(record(conn, t, sol_price, quote_prices=quote_prices) for t in trades)
    if newest:
        set_cursor(conn, wallet, newest)
    note_read(conn, wallet, stuck or (f"catching up, {behind} to read" if behind else ""))
    lag = (int(time.time()) - trades[-1].timestamp) if trades else None
    return {"wallet": wallet, "seen": len(trades), "new": written,
            "newest_lag_sec": lag, "stuck": stuck, "behind": behind}
