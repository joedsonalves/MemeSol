"""Following a target in and out of a position, fraction for fraction.

`newest_buy` copies an entry and then thinks for itself. The two modes here
hand the *exits* back to the target as well:

| mode | what it copies |
|---|---|
| `follow_exit` | the entry, plus the moment the target leaves the token completely |
| `proportional` | the entry, and then every scale-in and scale-out, at the same fraction |

**The fraction is measured against the target's holding immediately before its
transaction**, never against its original entry. If it holds 1,000 tokens and
sells 250, that is 25% — regardless of whether it once held ten times that. The
tracker reconstructs those balances; where it could not, the fraction is `None`
and nothing is copied, because a guessed fraction eventually sells something it
should not have.

## The operation envelope

A mimicked position is an **operation**, not a trade. It is given a capital
envelope once — the stake — and after that it funds itself:

- a copied sell returns its proceeds to `envelope_free_usd`;
- a copied re-buy spends *from that idle cash*, never from a new stake.

That is the difference between following a wallet and paying to follow it
twice. When the target sells half and buys back in an hour later, it is one
operation breathing, and treating the re-entry as a fresh signal would double
the capital committed to a position I already had.

The envelope is released back to the bankroll only when the operation closes.

**My own exits keep running underneath all of this.** Even in `proportional`, a
stop-loss still fires. If the target rides a token to zero, I am not obliged to
follow it there.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from . import positions, store

#: Below this, a copied sell is noise - dust left behind by a rounding
#: difference between its balance and mine, not an exit worth paying gas for.
MIN_FRACTION = 0.01

#: At or above this, the target is out. Exchanges and routers leave dust
#: behind, so "sold everything" almost never reconstructs as exactly 1.0.
EXIT_FRACTION = 0.985


@dataclass(frozen=True)
class SellOrder:
    position_id: int
    percent: int            # of what I currently hold, for GMGN's --percent
    reason: str
    detail: str
    tx_hash: str = ""
    #: The exact share, which `percent` rounds. Paper sells this; live has to
    #: round because the swap takes a whole percentage.
    fraction: float | None = None


@dataclass(frozen=True)
class AddOrder:
    position_id: int
    usd: float              # spent from the operation's idle cash
    fraction: float
    detail: str
    tx_hash: str = ""


def open_position_for(conn: sqlite3.Connection, address: str,
                      token_address: str) -> dict | None:
    """My open position in this token, opened by this target."""
    return store.row(
        conn,
        "SELECT * FROM positions WHERE source_address = ? AND token_address = ? "
        "AND state IN ('open', 'trailing') ORDER BY opened_at DESC LIMIT 1",
        (address, token_address))


def fund(conn: sqlite3.Connection, position_id: int, envelope_usd: float) -> None:
    """Give a freshly opened operation its capital envelope."""
    store.update(conn, "positions", {"envelope_usd": float(envelope_usd)},
                 "id = ?", (position_id,))


def credit(conn: sqlite3.Connection, position_id: int, usd: float) -> None:
    """Return the proceeds of a copied sell to the operation's idle cash."""
    position = positions.get(conn, position_id)
    if not position:
        return
    store.update(conn, "positions",
                 {"envelope_free_usd": position["envelope_free_usd"] + float(usd)},
                 "id = ?", (position_id,))


def debit(conn: sqlite3.Connection, position_id: int, usd: float) -> None:
    """Spend from the operation's idle cash on a copied re-buy."""
    position = positions.get(conn, position_id)
    if not position:
        return
    remaining = max(0.0, position["envelope_free_usd"] - float(usd))
    store.update(conn, "positions", {"envelope_free_usd": remaining},
                 "id = ?", (position_id,))


def sell_order(conn: sqlite3.Connection, event: dict, position: dict,
               mode: str) -> tuple[SellOrder | None, str]:
    """What to sell because the target sold. Returns (order, refusal reason)."""
    fraction = event.get("fraction")
    if fraction is None:
        return None, "the target's balance could not be reconstructed"

    leaving = fraction >= EXIT_FRACTION

    if mode == "follow_exit":
        if not leaving:
            return None, ""          # follow_exit only copies the full exit
        return SellOrder(position["id"], 100, "target_exited",
                         f"the target left {event['symbol'] or 'the token'} "
                         f"completely", event["tx_hash"], 1.0), ""

    # proportional
    if leaving:
        return SellOrder(position["id"], 100, "target_exited",
                         f"the target sold {fraction * 100:.0f}% - treating that "
                         f"as the exit", event["tx_hash"], 1.0), ""
    if fraction < MIN_FRACTION:
        return None, f"{fraction * 100:.2f}% is dust"
    return SellOrder(position["id"], max(1, round(fraction * 100)), "target_sold",
                     f"the target sold {fraction * 100:.1f}% of its holding",
                     event["tx_hash"], fraction), ""


def add_order(conn: sqlite3.Connection, event: dict, position: dict,
              price_now: float) -> tuple[AddOrder | None, str]:
    """What to buy because the target added to a position I am already in.

    The amount is my position's current value times the fraction the target
    added - and it is capped by the operation's idle cash, because a re-entry
    inside a running operation is not a new signal deserving new capital.
    """
    fraction = event.get("fraction")
    if fraction is None:
        return None, "the target's balance could not be reconstructed"
    if fraction < MIN_FRACTION:
        return None, f"{fraction * 100:.2f}% is dust"

    idle = position["envelope_free_usd"]
    if idle <= 0:
        return None, ("the operation has no idle cash - it is already fully "
                      "deployed, and a re-buy does not get a new stake")

    value = (price_now or position["last_price"] or position["entry_price"]) * position["qty"]
    wanted = value * fraction
    spend = min(wanted, idle)
    if spend <= 0:
        return None, "nothing to spend"

    detail = f"the target added {fraction * 100:.0f}%"
    if spend < wanted:
        detail += f" - ${wanted:,.2f} wanted, ${idle:,.2f} idle in the operation"
    return AddOrder(position["id"], round(spend, 2), fraction, detail,
                    event["tx_hash"]), ""


def envelope(conn: sqlite3.Connection, position: dict) -> dict:
    """The operation's capital, for the dashboard."""
    total = position["envelope_usd"] or position["initial_cost_usd"]
    idle = position["envelope_free_usd"]
    return {
        "total": total,
        "idle": idle,
        "deployed": max(0.0, total - idle),
        "idle_pct": (idle / total * 100) if total else 0.0,
    }
