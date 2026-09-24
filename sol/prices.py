"""Prices from Jupiter, because pricing is surveillance and not judgement.

GMGN is the right door for what only GMGN knows - a wallet's P&L, its tags, a
token's rug ratio. A price is not one of those things. Asking GMGN for it was
one `token info` call per open position per cycle, the single largest use of
the hourly ceiling, and it was paced down to one sweep a minute to fit.

Jupiter's free price endpoint, measured by the sibling project and checked
again here against the two open positions:

| | |
|---|---|
| batch ceiling | **50 mints per call** - asking for more silently returns 50 |
| latency | ~0.3s for three mints |
| key | none |
| agreement with GMGN | within 0.4% on both open positions and on SOL |

Two rules come with it, both learned by the sibling at a cost:

1. **A mint with no price is absent, never zero.** A zero reads as -100% and
   fires every stop-loss at once.
2. **One tick is one reading.** A route quote through a pool that cannot fill
   a dollar once printed 15.8x for nine seconds. A move of 3x or more either
   way is held until the next tick agrees with it - see `confirmed`.

**One ruler per trade.** The feed that prices the exit prices the entry, so a
paper fill is taken from here too. Mixing feeds books the gap between them as
profit: measured on 40 tokens, 14 disagreed by more than 1.5x.
"""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Iterable

from .errors import BadResponse, MemeSolError

JUPITER = "https://lite-api.jup.ag/price/v3"
TOKENS = "https://lite-api.jup.ag/tokens/v2/search"
BATCH = 50

SOL_MINT = "So11111111111111111111111111111111111111112"

#: A move at least this violent, either way, waits for a second reading.
CONFIRM_RATIO = 3.0

#: How close the second reading must come to the first to confirm it.
CONFIRM_TOLERANCE = 2.0


@dataclass(frozen=True)
class Quote:
    mint: str
    price: float
    liquidity: float | None = None
    block_id: int | None = None


def _get(url: str, timeout: int = 20) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "MemeSol/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise MemeSolError(f"Jupiter: HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise MemeSolError(f"Jupiter: {type(exc).__name__}: {exc}") from exc
    except (http.client.HTTPException, OSError) as exc:
        # A connection dropped mid-answer arrives raw from urllib, and it
        # ended the whole cycle once (see chain._post).
        raise MemeSolError(f"Jupiter: {type(exc).__name__}: {exc}") from exc


def _number(value: Any) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def fetch(mints: Iterable[str]) -> dict[str, Quote]:
    """Price as many mints as asked, fifty per call. Only what came back."""
    wanted = [m for m in dict.fromkeys(mints) if m]
    found: dict[str, Quote] = {}
    for start in range(0, len(wanted), BATCH):
        chunk = wanted[start:start + BATCH]
        payload = _get(f"{JUPITER}?ids={','.join(chunk)}")
        if not isinstance(payload, dict):
            raise BadResponse("Jupiter price: expected an object")
        for mint, row in payload.items():
            if not isinstance(row, dict):
                continue
            price = _number(row.get("usdPrice"))
            if not price or price <= 0:
                continue
            block = _number(row.get("blockId"))
            found[mint] = Quote(mint=mint, price=price,
                                liquidity=_number(row.get("liquidity")),
                                block_id=int(block) if block is not None else None)
    return found


def quote(mint: str) -> Quote:
    """One mint's price, or raise. Never a zero."""
    found = fetch([mint]).get(mint)
    if not found:
        raise BadResponse(f"Jupiter has no price for {mint}")
    return found


def price_of(mint: str) -> float:
    return quote(mint).price


def token(mint: str) -> dict:
    """What Jupiter knows about a token: symbol, liquidity, authorities, holders.

    Raises when it knows nothing - an unknown token is not a clean one.
    """
    payload = _get(f"{TOKENS}?query={urllib.parse.quote(mint)}")
    rows = payload if isinstance(payload, list) else []
    for row in rows:
        if isinstance(row, dict) and row.get("id") == mint:
            return row
    raise BadResponse(f"Jupiter does not know {mint}")


#: (price, fetched_at). The chain reports SOL; the gates are written in USD.
_sol: tuple[float, float] = (0.0, 0.0)


def sol_price(ttl_sec: int = 300) -> float:
    """SOL in USD, cached. A stale price beats none; never-read raises."""
    global _sol
    price, fetched = _sol
    if price and (time.time() - fetched) < ttl_sec:
        return price
    try:
        price = price_of(SOL_MINT)
    except MemeSolError:
        if price:
            return price
        raise
    _sol = (price, time.time())
    return price


# --- other chains (ADR 006) --------------------------------------------------

#: DexScreener prices every chain Jupiter does not - Robinhood Chain among
#: them, checked 2026-09-24: its memecoins and its tokenized stocks, with the
#: liquidity of each pair. Thirty tokens per call.
DEXSCREENER = "https://api.dexscreener.com/latest/dex/tokens/"
DEX_BATCH = 30


def dex_pairs(chain_id: str, tokens: Iterable[str]) -> dict[str, dict]:
    """The deepest pair on `chain_id` for each token, keyed by lowercase address.

    A token trades in several pools; the one with the most liquidity is the
    price a swap would actually meet, and the liquidity the fill model needs.
    """
    wanted = [t.lower() for t in dict.fromkeys(tokens) if t]
    best: dict[str, dict] = {}
    for start in range(0, len(wanted), DEX_BATCH):
        chunk = wanted[start:start + DEX_BATCH]
        payload = _get(DEXSCREENER + ",".join(chunk))
        for pair in (payload or {}).get("pairs") or []:
            if not isinstance(pair, dict) or pair.get("chainId") != chain_id:
                continue
            base = str((pair.get("baseToken") or {}).get("address") or "").lower()
            if base not in chunk:
                continue
            liquidity = _number((pair.get("liquidity") or {}).get("usd")) or 0.0
            held = best.get(base)
            if held is None or liquidity > (_number((held.get("liquidity") or {}).get("usd")) or 0.0):
                best[base] = pair
    return best


def fetch_on(chain_id: str, mints: Iterable[str]) -> dict[str, Quote]:
    """Prices from the source the chain is priced by - one ruler per chain."""
    from . import chains
    if chains.get(chain_id).price_source == "jupiter":
        return fetch(mints)
    found: dict[str, Quote] = {}
    for address, pair in dex_pairs(chain_id, mints).items():
        price = _number(pair.get("priceUsd"))
        if price and price > 0:
            found[address] = Quote(mint=address, price=price,
                                   liquidity=_number((pair.get("liquidity") or {}).get("usd")))
    return found


def quote_on(chain_id: str, mint: str) -> Quote:
    """One token's price on its chain, or raise. Never a zero."""
    from . import chains
    key = chains.normalise(chain_id, mint)
    found = fetch_on(chain_id, [key]).get(key)
    if not found:
        raise BadResponse(f"no price for {mint} on {chain_id}")
    return found


def token_on(chain_id: str, mint: str) -> dict:
    """What the chain's price source knows about a token, in Jupiter's shape
    where it can: `symbol`, `liquidity` - enough for the safety check. Raises
    when it knows nothing: an unknown token is not a clean one."""
    from . import chains
    if chains.get(chain_id).price_source == "jupiter":
        return token(mint)
    pair = dex_pairs(chain_id, [mint]).get(mint.lower())
    if not pair:
        raise BadResponse(f"DexScreener does not know {mint} on {chain_id}")
    return {"id": mint.lower(), "symbol": (pair.get("baseToken") or {}).get("symbol") or "",
            "liquidity": _number((pair.get("liquidity") or {}).get("usd")),
            "dex": pair.get("dexId") or ""}


#: (price, fetched_at) per chain: the native currency in USD. The readers
#: see native amounts - SOL, ETH - and every gate is written in dollars.
_natives: dict[str, tuple[float, float]] = {}


def native_price(chain_id: str, ttl_sec: int = 300) -> float:
    """The chain's native currency in USD, cached. Stale beats none."""
    from . import chains
    ch = chains.get(chain_id)
    if ch.id == "sol":
        return sol_price(ttl_sec)
    price, fetched = _natives.get(ch.id, (0.0, 0.0))
    if price and (time.time() - fetched) < ttl_sec:
        return price
    wrapped = next((a for a, sym in ch.currencies.items() if sym == "W" + ch.native), "")
    try:
        price = quote_on(ch.id, wrapped).price
    except MemeSolError:
        if price:
            return price
        raise
    _natives[ch.id] = (price, time.time())
    return price


def confirmed(last: float, price: float, suspect: float) -> bool:
    """Act on this price now, or hold it for one tick?

    A filter on evidence, not on size: a violent move is usually real, and a
    real one is still acted on - one polling interval later, when a second
    reading agrees. What it stops is a quote nobody could trade at setting a
    trailing peak (so the next ordinary tick reads as a collapse and sells a
    healthy position) or booking a collapse that did not happen.
    """
    if last <= 0 or price <= 0:
        return True
    if max(price / last, last / price) < CONFIRM_RATIO:
        return True
    if suspect <= 0:
        return False           # first sighting: hold, wait for a second
    return max(price / suspect, suspect / price) <= CONFIRM_TOLERANCE
