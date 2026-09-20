"""The five numbers the PRD says decide whether this works.

Everything else in this project is machinery. This module is the scoreboard,
and it exists because a copy-trader can be working perfectly and still be
worthless: if I fill thirty seconds behind my target at a price it already
moved past, I have reproduced its trades and none of its edge.

    1. How late am I?          seconds between its transaction and my fill
    2. Am I filling near it?   gap between its entry price and mine
    3. Does the trail earn it? realized P&L against "the stop-win just sold"
    4. Is the target still good? its own record, which the dashboard shows daily
    5. What did friction cost? fees as a share of gross profit

Every one is computed from rows the bot already writes, and every one returns
`None` rather than a zero when there is nothing to measure yet. A zero here
would read as "no delay" and "no gap", which are the two most flattering
possible lies.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from . import store


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def fill_delay(conn: sqlite3.Connection) -> dict:
    """Seconds between the target's transaction and my position opening.

    The single most important number in the project. Copying a wallet whose
    edge lasts ten seconds, thirty seconds late, is not copying it.
    """
    rows = store.rows(
        conn,
        "SELECT opened_at - signal_at AS lag FROM positions "
        "WHERE signal_at IS NOT NULL AND signal_at > 0")
    lags = [r["lag"] for r in rows if r["lag"] is not None and r["lag"] >= 0]
    return {
        "samples": len(lags),
        "median_sec": _median(lags),
        "worst_sec": max(lags) if lags else None,
        "best_sec": min(lags) if lags else None,
        "target": 30,          # the PRD's threshold for v1 being worth it
    }


def entry_gap(conn: sqlite3.Connection) -> dict:
    """How much worse my entry price was than the target's, as a percentage.

    Positive means I paid more than it did, which is the normal direction and
    the one that eats the edge.
    """
    rows = store.rows(
        conn,
        "SELECT target_price, entry_price FROM positions "
        "WHERE target_price > 0 AND entry_price > 0")
    gaps = [(r["entry_price"] - r["target_price"]) / r["target_price"] * 100
            for r in rows]
    return {
        "samples": len(gaps),
        "median_pct": _median(gaps),
        "worst_pct": max(gaps) if gaps else None,
    }


def trailing_counterfactual(conn: sqlite3.Connection) -> dict:
    """What the trailing stop earned, against the stop-win simply selling.

    ADR 002 promised to settle this with numbers instead of opinions. For every
    position that armed its trail and then closed, compare what it actually
    realized with what it would have realized had the stop-win been an exit.
    """
    rows = store.rows(
        conn,
        "SELECT qty, initial_cost_usd, entry_cost_usd, realized_pnl, proceeds_usd, "
        "stopwin_price, exit_price, exit_reason FROM positions "
        "WHERE state = 'closed' AND stopwin_price > 0")
    actual = counterfactual = 0.0
    better = worse = 0
    for row in rows:
        # What the whole position cost, and what selling it at the stop-win
        # price would have returned.
        cost = row["initial_cost_usd"] or row["entry_cost_usd"]
        if not cost:
            continue
        # Shares are not stored per-exit, so the counterfactual is computed on
        # the position as a whole: sold entirely at the price that armed it.
        would_have = row["proceeds_usd"] and row["exit_price"] and (
            cost * row["stopwin_price"] / row["exit_price"]
            * (row["proceeds_usd"] / cost) if row["exit_price"] else 0)
        if not would_have:
            continue
        actual += row["realized_pnl"]
        counterfactual += would_have - cost
        if row["realized_pnl"] > would_have - cost:
            better += 1
        else:
            worse += 1
    if not rows:
        return {"samples": 0, "actual_usd": None, "if_stopwin_sold_usd": None,
                "difference_usd": None, "better": 0, "worse": 0}
    return {
        "samples": len(rows),
        "actual_usd": round(actual, 2),
        "if_stopwin_sold_usd": round(counterfactual, 2),
        "difference_usd": round(actual - counterfactual, 2),
        "better": better,
        "worse": worse,
    }


def friction(conn: sqlite3.Connection) -> dict:
    """Fees as a share of gross profit. The tax on being small."""
    row = store.row(
        conn,
        "SELECT COALESCE(SUM(fees_usd), 0) AS fees, "
        "COALESCE(SUM(realized_pnl), 0) AS net, COUNT(*) AS closed "
        "FROM positions WHERE state = 'closed'") or {}
    fees, net = row.get("fees", 0.0), row.get("net", 0.0)
    gross = net + fees
    return {
        "closed": row.get("closed", 0),
        "fees_usd": round(fees, 2),
        "net_usd": round(net, 2),
        "share_of_gross_pct": round(fees / gross * 100, 1) if gross > 0 else None,
    }


def refusal_cost(conn: sqlite3.Connection) -> list[dict]:
    """What my gates refused, grouped. The other half of the scoreboard.

    A bot that never loses money because it never trades is not working, and
    this table is the only place that would say so.
    """
    return store.rows(
        conn,
        "SELECT reason, COUNT(*) AS n FROM skips "
        "GROUP BY reason ORDER BY n DESC LIMIT 10")


def scorecard(conn: sqlite3.Connection) -> dict:
    """All five, plus what is blocking each from being measurable yet."""
    delay = fill_delay(conn)
    gap = entry_gap(conn)
    trail = trailing_counterfactual(conn)
    cost = friction(conn)

    blocked = []
    if not delay["samples"]:
        blocked.append("No position has been opened from a live signal yet, so "
                       "the fill delay and the entry gap cannot be measured. "
                       "That needs one trigger to land inside the signal-age "
                       "window - everything else is already in place.")
    if not trail["samples"]:
        blocked.append("No position has armed its trailing stop and closed, so "
                       "the trailing counterfactual has nothing to compare.")
    return {
        "fill_delay": delay,
        "entry_gap": gap,
        "trailing": trail,
        "friction": cost,
        "refusals": refusal_cost(conn),
        "blocked": blocked,
    }
