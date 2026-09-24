"""The chains MemeSol follows, as data (ADR 006).

A chain is not a fork of the code. What differs between Solana and Robinhood
Chain - what a trade is paid with, where a price comes from, what an address
looks like, which node to read - lives here, and every target, trade,
position and order carries the id of its chain. The ids are GMGN's, because
`--chain` is where they end up.

Addresses on an EVM chain are case-insensitive and come back from nodes and
APIs in either case; they are kept lowercase, so the same wallet is never two
rows. Solana addresses are case-sensitive and kept exactly as given.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .errors import MemeSolError

_BASE58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
_HEX20 = re.compile(r"^0x[0-9a-fA-F]{40}$")


@dataclass(frozen=True)
class Chain:
    id: str                         # GMGN's name for it, e.g. "robinhood"
    name: str
    kind: str                       # "solana" or "evm"
    native: str                     # the gas currency's symbol
    native_decimals: int
    native_token: str               # the address a GMGN swap spends from
    #: What a trade is PAID WITH, by address: never a position in itself.
    currencies: dict[str, str] = field(default_factory=dict)
    stables: frozenset[str] = frozenset()   # the dollar ones among them
    default_rpc: str = ""
    rpc_setting: str = ""           # the setting that overrides default_rpc
    active_setting: str = ""        # the setting that pauses the chain
    min_trade_setting: str = ""     # the dust floor for a native leg
    price_source: str = ""          # "jupiter" or "dexscreener"
    explorer_tx: str = ""
    explorer_address: str = ""
    explorer_token: str = ""


SOL = Chain(
    id="sol", name="Solana", kind="solana", native="SOL", native_decimals=9,
    native_token="So11111111111111111111111111111111111111112",
    currencies={"So11111111111111111111111111111111111111112": "SOL",
                "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
                "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT"},
    stables=frozenset({"EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
                       "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"}),
    default_rpc="https://api.mainnet-beta.solana.com", rpc_setting="RPC_URL",
    active_setting="CHAIN_SOL", min_trade_setting="MIN_TRADE_SOL",
    price_source="jupiter",
    explorer_tx="https://solscan.io/tx/{tx}",
    explorer_address="https://solscan.io/account/{address}",
    explorer_token="https://solscan.io/token/{address}",
)

#: Robinhood's Arbitrum L2: chain id 4663, gas in ETH, no token of its own.
#: The currencies are the quote tokens DexScreener shows on its memecoin
#: pairs, measured 2026-09-24: USDG, WETH and native ETH. Tokenized stocks
#: are quoted against too (META, PLTR...) - those are positions, not money.
ROBINHOOD = Chain(
    id="robinhood", name="Robinhood Chain", kind="evm", native="ETH",
    native_decimals=18,
    native_token="0x0000000000000000000000000000000000000000",
    currencies={"0x0bd7d308f8e1639fab988df18a8011f41eacad73": "WETH",
                "0x5fc5360d0400a0fd4f2af552add042d716f1d168": "USDG"},
    stables=frozenset({"0x5fc5360d0400a0fd4f2af552add042d716f1d168"}),
    default_rpc="https://rpc.mainnet.chain.robinhood.com",
    rpc_setting="ROBINHOOD_RPC_URL", active_setting="CHAIN_ROBINHOOD",
    min_trade_setting="MIN_TRADE_ETH", price_source="dexscreener",
    explorer_tx="https://robinhoodchain.blockscout.com/tx/{tx}",
    explorer_address="https://robinhoodchain.blockscout.com/address/{address}",
    explorer_token="https://robinhoodchain.blockscout.com/token/{address}",
)

CHAINS: dict[str, Chain] = {c.id: c for c in (SOL, ROBINHOOD)}
DEFAULT = SOL.id


def get(chain_id: str | None) -> Chain:
    """The chain by id; an empty id is the default one, an unknown one raises."""
    found = CHAINS.get((chain_id or DEFAULT).strip().lower())
    if not found:
        raise MemeSolError(f"{chain_id!r} is not a chain MemeSol follows - "
                           f"it knows {', '.join(CHAINS)}")
    return found


def valid_address(chain_id: str | None, address: str) -> bool:
    pattern = _HEX20 if get(chain_id).kind == "evm" else _BASE58
    return bool(pattern.match((address or "").strip()))


def normalise(chain_id: str | None, address: str) -> str:
    """The one spelling kept for an address: lowercase on EVM, as given on Solana."""
    address = (address or "").strip()
    return address.lower() if get(chain_id).kind == "evm" else address


def active(s: Any, chain_id: str | None) -> bool:
    """Is the chain taking new entries? A paused one still follows its exits."""
    return bool(s[get(chain_id).active_setting])


def rpc_url(s: Any, chain_id: str | None) -> str:
    chain = get(chain_id)
    return (str(s[chain.rpc_setting] or "").strip() or chain.default_rpc)


def min_trade(s: Any, chain_id: str | None) -> float:
    """The smallest native leg that counts as paying for a trade."""
    return float(s[get(chain_id).min_trade_setting] or 0)


def is_currency(chain_id: str | None, address: str) -> bool:
    chain = get(chain_id)
    return normalise(chain.id, address) in chain.currencies
