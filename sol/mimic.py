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
from .errors import MemeSolError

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


#: The modes that copy the target's sells, and so the only ones the big-bag
#: rule can act in. newest_buy leaves the exits to me entirely.
FOLLOWS_SELLS = ("proportional", "follow_exit")


def bag_share(event: dict, position: dict, liquidity: float | None) -> float | None:
    """What the target held before this sell, as a share of the pool's liquidity.

    None when any of the three numbers is unknown - the rule then cannot
    judge, and the sell is copied the ordinary way.
    """
    held = event.get("balance_before")
    price = event.get("price_usd") or position.get("last_price") or 0.0
    if held is None or held <= 0 or price <= 0 or not liquidity or liquidity <= 0:
        return None
    return float(held) * float(price) / float(liquidity)


def sell_order(conn: sqlite3.Connection, event: dict, position: dict,
               mode: str, liquidity: float | None = None,
               big_bag_pct: float = 0.0) -> tuple[SellOrder | None, str]:
    """What to sell because the target sold. Returns (order, refusal reason).

    **A big bag leaves first.** When the target's holding is worth more than
    `big_bag_pct` of the pool's liquidity, its first sell closes my whole
    position, whatever fraction it sold. Copying 10% of a sell that is itself
    moving the price 17% means selling the next 90% into the drop it made -
    and the copy always lands after the target's own transaction.
    """
    if big_bag_pct and mode in FOLLOWS_SELLS:
        share = bag_share(event, position, liquidity)
        if share is not None and share * 100 > big_bag_pct:
            sold = event.get("fraction")
            bag_usd = share * float(liquidity)
            return SellOrder(
                position["id"], 100, "target_bag_too_big",
                f"the target held ${bag_usd:,.0f} of "
                f"{event.get('symbol') or 'the token'}, {share * 100:.1f}% of its "
                f"${float(liquidity):,.0f} liquidity, and sold "
                f"{(sold or 0) * 100:.0f}% - a bag that size moves the price on "
                f"its own, so I leave on its first sell", event["tx_hash"], 1.0), ""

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


#: At or under this share of what it last held, the target is out of a token.
UNSEEN_EXIT_SHARE = 0.01

#: Two readings at least this far apart must agree before a position follows
#: an exit nobody saw: one empty answer from a node is not a sale.
UNSEEN_CONFIRM_SEC = 60


class UnseenExits:
    """Positions whose target left the token without a sell I saw.

    Every exit I copy comes from a transaction the chain reader parsed. One it
    could not - a swap through a route it does not read, a stretch it never
    listed, a bag moved to another wallet and sold from there - leaves my
    position following a target that is already gone, with nothing to ever
    take it out; every exit rule is at 0 on purpose. So the target's balance
    of each token I copied from it is read off the chain now and then, for
    free, and the position leaves once it is gone.

    It acts only in the modes that copy the target's exits, only when the
    target holds at most 1% of what it was last seen holding, only after a
    second reading a minute later agrees, and never while a sell of the
    target's is recorded and still waiting for the mirror.
    """

    def __init__(self) -> None:
        self.checked: dict[int, float] = {}
        self.out_since: dict[int, float] = {}

    def check(self, conn: sqlite3.Connection, balance_of: Any, every_sec: float,
              now: float) -> list[SellOrder]:
        from . import wallets              # wallets does not import this module
        orders: list[SellOrder] = []
        for position in positions.open_positions(conn):
            pid = position["id"]
            target = wallets.get(conn, position["source_address"] or "")
            if not target or target["mirror_mode"] not in FOLLOWS_SELLS:
                continue
            suspect = pid in self.out_since
            wait = UNSEEN_CONFIRM_SEC if suspect else every_sec
            if now - self.checked.get(pid, 0.0) < wait:
                continue
            if _sell_pending(conn, position):
                continue                   # the reader saw it; the mirror will copy it
            self.checked[pid] = now
            try:
                # Read on the position's own chain (ADR 006).
                held = float(balance_of(position["source_address"],
                                        position["token_address"],
                                        position.get("chain") or "sol"))
            except MemeSolError:
                continue                   # no answer is not an empty wallet
            last = _last_held(conn, position)
            if held > (last or 0.0) * UNSEEN_EXIT_SHARE:
                self.out_since.pop(pid, None)
                continue
            first = self.out_since.setdefault(pid, now)
            if now - first < UNSEEN_CONFIRM_SEC:
                continue
            self.out_since.pop(pid, None)
            who = target.get("label") or position["source_address"][:6]
            was = f"down from {last:,.6g}" if last else "and nothing on record"
            orders.append(SellOrder(
                pid, 100, "target_left_unseen",
                f"{who} holds {held:,.6g} of {position['symbol'] or 'the token'}, "
                f"{was}, and I never saw it sell - it left by a route the reader "
                f"does not follow, so I follow it out", "", 1.0))
        return orders


def _last_held(conn: sqlite3.Connection, position: dict) -> float | None:
    """The target's balance after its newest recorded trade in this token."""
    row = store.row(
        conn, "SELECT balance_after FROM target_activity WHERE address = ? "
              "AND token_address = ? AND balance_after IS NOT NULL "
              "AND event_type IN ('buy', 'sell') ORDER BY timestamp DESC LIMIT 1",
        (position["source_address"], position["token_address"]))
    return float(row["balance_after"]) if row else None


def _sell_pending(conn: sqlite3.Connection, position: dict) -> bool:
    """A sell of the target's in this token, recorded and not yet decided on -
    or a sell of mine already on its way."""
    from . import orders
    if orders.selling(conn, position["id"]):
        return True
    return bool(store.row(
        conn, "SELECT 1 FROM target_activity WHERE address = ? AND token_address = ? "
              "AND event_type = 'sell' AND handled = 0 LIMIT 1",
        (position["source_address"], position["token_address"])))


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
