"""Live orders, from the moment they are sent until the chain has answered.

A swap that was submitted is not a fill, and a swap that has not confirmed yet
is not a failure. The old path waited up to ninety seconds and, if GMGN had not
said "confirmed" by then - or if the status check itself was rate-limited -
recorded the buy as failed. The swap could land a few seconds later: real
tokens in the wallet, no position guarding them. A sell that timed out left the
position open in the database after the tokens were gone.

So every order is written here **before** anything waits on it, and it stays
`pending` until GMGN gives a final answer - however many cycles that takes.
The runner re-checks pending orders every cycle and only then opens, grows or
closes the position. An order nobody can resolve in fifteen minutes becomes
`unknown` and goes on the dashboard: at that point a person has to look at the
wallet, and the bot saying so is the honest thing.

This module only keeps the ledger and asks GMGN. What a confirmed order does to
a position is `trade.settle`.
"""

from __future__ import annotations

import json
import sqlite3
import time

from . import gmgn, store
from .errors import MemeSolError

PENDING, CONFIRMED, FAILED, UNKNOWN = "pending", "confirmed", "failed", "unknown"

FINAL_OK = ("confirmed", "successful", "success")
FINAL_BAD = ("failed", "expired", "cancelled", "canceled")

#: How long a trade waits inline before handing the order to the runner. Short
#: on purpose: GMGN's own guidance is a few polls, and every poll is a call
#: against the hourly ceiling.
WAIT_SEC = 20
POLL_SEC = 4

#: How often the runner re-asks about an order still pending.
RECHECK_SEC = 10

#: After this long without a final answer, stop asking and tell a person.
GIVE_UP_SEC = 900


def status_of(payload: dict | None) -> str:
    """'ok', 'bad' or 'wait' for an `order get` answer."""
    status = str((payload or {}).get("status") or "").lower()
    if status in FINAL_OK:
        return "ok"
    if status in FINAL_BAD:
        return "bad"
    return "wait"


def submitted(conn: sqlite3.Connection, order_id: str, kind: str, token: str, *,
              usd: float = 0.0, percent: int = 0, position_id: int | None = None,
              reason: str = "", context: dict | None = None, chain: str = "sol") -> None:
    """Write the order down before waiting on it - with its chain, since an
    order's status is asked for on the chain it was placed on."""
    conn.execute(
        "INSERT OR IGNORE INTO orders (order_id, kind, token_address, position_id, "
        "usd, percent, reason, context, status, submitted_at, chain) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (order_id, kind, token, position_id, float(usd), int(percent), reason,
         json.dumps(context or {}), PENDING, store.now(), chain))


def get(conn: sqlite3.Connection, order_id: str) -> dict | None:
    return store.row(conn, "SELECT * FROM orders WHERE order_id = ?", (order_id,))


def context(row: dict) -> dict:
    try:
        return json.loads(row.get("context") or "{}")
    except (TypeError, ValueError):
        return {}


def finish(conn: sqlite3.Connection, order_id: str, status: str,
           detail: str = "", position_id: int | None = None) -> None:
    conn.execute(
        "UPDATE orders SET status = ?, detail = ?, settled_at = ?, "
        "position_id = COALESCE(?, position_id) WHERE order_id = ?",
        (status, detail[:500], store.now(), position_id, order_id))


def touch(conn: sqlite3.Connection, order_id: str, detail: str = "") -> None:
    conn.execute("UPDATE orders SET checked_at = ?, detail = ? WHERE order_id = ?",
                 (store.now(), detail[:500], order_id))


def open_orders(conn: sqlite3.Connection) -> list[dict]:
    return store.rows(conn, "SELECT * FROM orders WHERE status = ? "
                            "ORDER BY submitted_at", (PENDING,))


def unresolved(conn: sqlite3.Connection) -> list[dict]:
    """Orders nobody could resolve - these need a person."""
    return store.rows(conn, "SELECT * FROM orders WHERE status = ? "
                            "ORDER BY submitted_at", (UNKNOWN,))


def buying(conn: sqlite3.Connection) -> set[str]:
    """Tokens with a buy in flight - not to be bought again meanwhile."""
    return {r["token_address"] for r in store.rows(
        conn, "SELECT token_address FROM orders WHERE kind = 'buy' AND status IN (?, ?)",
        (PENDING, UNKNOWN))}


def confirming_buy(conn: sqlite3.Connection, address: str, token: str) -> bool:
    """Is a buy of this token, copied from this target, still waiting for GMGN?

    Only `pending`: an order nobody could resolve needs a person, and holding
    the target's later trades back behind it would never end.
    """
    for row in store.rows(conn, "SELECT context FROM orders WHERE kind = 'buy' "
                                "AND status = ? AND token_address = ?",
                          (PENDING, token)):
        if context(row).get("address") == address:
            return True
    return False


def selling(conn: sqlite3.Connection, position_id: int) -> dict | None:
    """A sell of this position still in flight, if there is one."""
    return store.row(
        conn, "SELECT * FROM orders WHERE kind = 'sell' AND position_id = ? "
              "AND status IN (?, ?) ORDER BY submitted_at DESC LIMIT 1",
        (position_id, PENDING, UNKNOWN))


def wait(order_id: str, seconds: float | None = None, chain: str = "") -> dict | None:
    """Poll until the order is final, or return None - never raise for 'not yet'.

    A throttled or failed status check is "not yet" too: it says nothing about
    the order, only about the question.
    """
    # Read at call time, not bound as a default when the module loads.
    deadline = time.time() + (WAIT_SEC if seconds is None else seconds)
    while True:
        try:
            answer = gmgn.order_get(order_id, chain=chain)
        except MemeSolError:
            return None
        if status_of(answer) != "wait":
            return answer
        if time.time() + POLL_SEC > deadline:
            return None
        time.sleep(POLL_SEC)


def age(row: dict) -> int:
    return store.now() - int(row["submitted_at"])


def due(row: dict) -> bool:
    checked = row.get("checked_at")
    return not checked or store.now() - int(checked) >= RECHECK_SEC


def ask(order_id: str, chain: str = "") -> tuple[dict | None, str]:
    """One status check for the runner: (answer, error)."""
    try:
        return gmgn.order_get(order_id, chain=chain), ""
    except MemeSolError as exc:
        return None, str(exc)
