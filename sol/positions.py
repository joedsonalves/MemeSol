"""My positions: opening them, pricing them, closing them, counting the money.

A position is the only thing in this project that is updated in place, because
the exit engine reads its current state every few seconds. Everything that
happens to it is appended to `position_events`, so the row can change without
the story being lost.

Two invariants:

- **Nothing is a position until it is paid for.** `open_position` is called
  after a fill, never before a submission. A failed swap that became a row
  would leave the exit engine guarding something I do not own.
- **A price of zero is not a price.** An unknown price leaves `last_price`
  untouched, because a zero would read as -100% and fire every stop-loss at
  once.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from . import store

OPEN_STATES = ("open", "trailing")


def log(conn: sqlite3.Connection, position_id: int, kind: str,
        price: float = 0.0, detail: str = "") -> None:
    store.insert(conn, "position_events", {
        "position_id": position_id, "at": store.now(), "kind": kind,
        "price": float(price or 0), "detail": detail[:500],
    })


def open_position(conn: sqlite3.Connection, *, token_address: str, symbol: str,
                  qty: float, entry_price: float, entry_cost_usd: float,
                  source_address: str = "", source_tx_hash: str = "",
                  target_price: float = 0.0, signal_at: int | None = None,
                  paper: bool = True, order_id: str = "",
                  fees_usd: float = 0.0, chain: str = "sol") -> int:
    """Record a filled buy. Called after the fill, never before."""
    at = store.now()
    position_id = store.insert(conn, "positions", {
        "chain": chain,
        "token_address": token_address, "symbol": symbol,
        "source_address": source_address, "source_tx_hash": source_tx_hash,
        "target_price": float(target_price or 0), "signal_at": signal_at,
        "qty": float(qty), "entry_price": float(entry_price),
        "entry_cost_usd": float(entry_cost_usd),
        "initial_cost_usd": float(entry_cost_usd), "opened_at": at,
        "state": "open", "peak_price": float(entry_price),
        "last_price": float(entry_price), "last_priced_at": at,
        "paper": 1 if paper else 0, "order_id": order_id,
        "fees_usd": float(fees_usd or 0),
    })
    lag = (at - signal_at) if signal_at else None
    detail = f"{qty:.6g} {symbol or token_address[:6]} for ${entry_cost_usd:.2f}"
    if lag is not None:
        detail += f", {lag}s behind the target"
    if target_price and entry_price:
        detail += f", target paid {target_price:.8g} vs my {entry_price:.8g}"
    log(conn, position_id, "opened", entry_price, detail)
    return position_id


def open_positions(conn: sqlite3.Connection) -> list[dict]:
    return store.rows(
        conn,
        "SELECT * FROM positions WHERE state IN ('open', 'trailing') "
        "ORDER BY opened_at DESC")


def get(conn: sqlite3.Connection, position_id: int) -> dict | None:
    return store.row(conn, "SELECT * FROM positions WHERE id = ?", (position_id,))


def held_tokens(conn: sqlite3.Connection) -> set[str]:
    return {p["token_address"] for p in open_positions(conn)}


def set_price(conn: sqlite3.Connection, position_id: int, price: float,
              liquidity: float | None = None) -> None:
    """Record a new price. A falsy price is ignored, not stored as zero.

    A price that is recorded is a confirmed one, so any reading being held for
    a second opinion is cleared with it. The pool's liquidity comes in the same
    answer and is kept too - it is what decides whether the target's own sell
    can move the price before my copy of it lands.
    """
    if not price or price <= 0:
        return
    values = {"last_price": float(price), "last_priced_at": store.now(),
              "suspect_price": 0.0}
    if liquidity and liquidity > 0:
        values["last_liquidity"] = float(liquidity)
    store.update(conn, "positions", values, "id = ?", (position_id,))


def hold_suspect(conn: sqlite3.Connection, position_id: int, price: float) -> None:
    """Keep a violent reading aside until the next tick confirms or refutes it."""
    store.update(conn, "positions", {"suspect_price": float(price)},
                 "id = ?", (position_id,))
    log(conn, position_id, "suspect", price,
        "a move of 3x or more - waiting for a second reading before acting")


def arm_trailing(conn: sqlite3.Connection, position_id: int, price: float,
                 reason: str = "") -> None:
    """The stop-win fired. This does not sell - it starts the trail (ADR 002).

    `stopwin_price` is kept so the counterfactual can be measured later: what
    this position would have made had the stop-win simply sold.
    """
    at = store.now()
    store.update(conn, "positions", {
        "state": "trailing", "armed_at": at,
        "peak_price": float(price), "stopwin_price": float(price),
    }, "id = ?", (position_id,))
    log(conn, position_id, "armed", price, reason or "stop-win reached; trailing armed")


def raise_peak(conn: sqlite3.Connection, position_id: int, price: float) -> None:
    """A new high while trailing. Only ever moves up."""
    store.update(conn, "positions", {"peak_price": float(price)}, "id = ?", (position_id,))
    log(conn, position_id, "peak", price, "new high while trailing")


def add_to(conn: sqlite3.Connection, position_id: int, *, qty: float,
           cost_usd: float, price: float, detail: str = "",
           fees_usd: float = 0.0) -> dict | None:
    """Scale into a position I already hold.

    The entry price becomes the weighted average, so every percentage the exit
    engine computes afterwards is measured against what the whole position
    actually cost. `initial_cost_usd` grows too - the money was spent, and the
    daily cap has to keep seeing it.

    The trailing peak is deliberately left alone. A position that armed its
    trail at a high and then scaled in has not stopped being that position, and
    resetting the peak would hand back the floor the trail was holding.
    """
    position = get(conn, position_id)
    if not position or position["state"] == "closed":
        return None
    new_qty = position["qty"] + float(qty)
    new_cost = position["entry_cost_usd"] + float(cost_usd)
    store.update(conn, "positions", {
        "qty": new_qty,
        "entry_cost_usd": new_cost,
        "initial_cost_usd": position["initial_cost_usd"] + float(cost_usd),
        "entry_price": (new_cost / new_qty) if new_qty else position["entry_price"],
        "last_price": float(price) or position["last_price"],
        "last_priced_at": store.now(),
        # Recorded, not charged again: the fee is inside `cost_usd` already.
        "fees_usd": position["fees_usd"] + float(fees_usd or 0),
    }, "id = ?", (position_id,))
    log(conn, position_id, "added", price,
        detail or f"scaled in {qty:.6g} for ${cost_usd:,.2f}")
    return get(conn, position_id)


def close(conn: sqlite3.Connection, position_id: int, *, price: float,
          proceeds_usd: float, reason: str, fees_usd: float = 0.0,
          qty_sold: float | None = None) -> dict | None:
    """Close a position, whole or in part.

    A partial sell keeps the position open with the remaining quantity and
    proportional cost basis, so the trailing peak and the time-stop keep
    meaning what they meant. Only a full exit sets `closed`.
    """
    position = get(conn, position_id)
    if not position:
        return None
    at = store.now()
    sold = position["qty"] if qty_sold is None else min(float(qty_sold), position["qty"])
    partial = sold < position["qty"] - 1e-12

    share = (sold / position["qty"]) if position["qty"] else 1.0
    cost_out = position["entry_cost_usd"] * share
    realized = proceeds_usd - cost_out - float(fees_usd or 0)

    if partial:
        store.update(conn, "positions", {
            "qty": position["qty"] - sold,
            "entry_cost_usd": position["entry_cost_usd"] - cost_out,
            "realized_pnl": position["realized_pnl"] + realized,
            "proceeds_usd": position["proceeds_usd"] + proceeds_usd,
            "fees_usd": position["fees_usd"] + float(fees_usd or 0),
            "last_price": float(price) or position["last_price"],
            "last_priced_at": at,
        }, "id = ?", (position_id,))
        log(conn, position_id, "sold",
            price, f"partial {share * 100:.0f}% - {reason} - ${realized:+.2f}")
    else:
        store.update(conn, "positions", {
            "qty": 0.0, "state": "closed", "closed_at": at,
            "exit_reason": reason, "exit_price": float(price),
            "proceeds_usd": position["proceeds_usd"] + proceeds_usd,
            "realized_pnl": position["realized_pnl"] + realized,
            "fees_usd": position["fees_usd"] + float(fees_usd or 0),
            "last_price": float(price) or position["last_price"],
            "last_priced_at": at,
        }, "id = ?", (position_id,))
        log(conn, position_id, "sold", price, f"{reason} - ${realized:+.2f}")
    return get(conn, position_id)


def mark(conn: sqlite3.Connection, position: dict, price: float | None = None) -> dict:
    """The position with its live numbers attached. Pure - writes nothing."""
    current = float(price or position["last_price"] or position["entry_price"] or 0)
    value = current * position["qty"]
    cost = position["entry_cost_usd"]
    pnl = value - cost
    pnl_pct = (pnl / cost * 100) if cost else 0.0
    peak = position["peak_price"] or current
    drawdown = ((peak - current) / peak * 100) if peak else 0.0
    return {
        **position,
        "price_now": current,
        "value_usd": value,
        "pnl_usd": pnl,
        "pnl_pct": pnl_pct,
        "peak_drawdown_pct": drawdown,
        "age_sec": store.now() - position["opened_at"],
    }


def capital(conn: sqlite3.Connection, bankroll: float) -> dict[str, Any]:
    """Where the money is: deployed, free, realized to date, spent today."""
    live = [mark(conn, p) for p in open_positions(conn)]
    deployed = sum(p["entry_cost_usd"] for p in live)
    # Buys still waiting for confirmation are money already out of the account.
    deployed += store.row(
        conn, "SELECT COALESCE(SUM(usd), 0) AS total FROM orders "
              "WHERE kind = 'buy' AND status IN ('pending', 'unknown')")["total"]
    value = sum(p["value_usd"] for p in live)
    realized = store.row(
        conn, "SELECT COALESCE(SUM(realized_pnl), 0) AS total FROM positions")["total"]
    # Every fee is already inside a cost basis or out of a proceeds figure, so
    # this total is shown, never subtracted a second time.
    fees = store.row(
        conn, "SELECT COALESCE(SUM(fees_usd), 0) AS total FROM positions")["total"]
    day_ago = store.now() - 86400
    spent_today = spent_since(conn, day_ago)
    return {
        "bankroll": bankroll,
        "deployed": deployed,
        "open_value": value,
        "unrealized": value - deployed,
        "free": bankroll - deployed,
        "realized_total": realized,
        "fees_total": fees,
        "spent_24h": spent_today,
        "open_count": len(live),
    }


def committed_to(conn: sqlite3.Connection, address: str) -> float:
    """Capital currently tied up in open positions from one target."""
    return store.row(
        conn,
        "SELECT COALESCE(SUM(entry_cost_usd), 0) AS total FROM positions "
        "WHERE source_address = ? AND state IN ('open', 'trailing')",
        (address,))["total"]


def spent_since(conn: sqlite3.Connection, since: int) -> float:
    """What was actually spent in the window, for the daily cap.

    Reads `initial_cost_usd`, never `entry_cost_usd`: the latter is reduced by
    every partial sell, so summing it would make the day's spending shrink each
    time I took profit and quietly let me spend past the cap.
    """
    opened = store.row(
        conn,
        "SELECT COALESCE(SUM(initial_cost_usd), 0) AS total FROM positions "
        "WHERE opened_at >= ?", (since,))["total"]
    # A live buy still waiting for confirmation has spent its money already.
    in_flight = store.row(
        conn,
        "SELECT COALESCE(SUM(usd), 0) AS total FROM orders "
        "WHERE kind IN ('buy', 'add') AND status IN ('pending', 'unknown') "
        "AND submitted_at >= ?", (since,))["total"]
    return opened + in_flight
