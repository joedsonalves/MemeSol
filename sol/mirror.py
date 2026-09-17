"""Turning what the target did into what I should do.

This module decides *whether* to copy a buy, never how to execute it. It reads
the unhandled transactions of the active targets, applies the gates in the
order that costs the least to check, and returns triggers. `trade.py` submits
them.

**Every refusal is recorded with its reason.** The `skips` table is the only
record of what my rules cost me: a month from now, "how many of the trades I
skipped for thin liquidity would have worked" is a question I can answer from
the database instead of arguing about.

**Transfers are not trades.** `transferIn` looks exactly like a buy in the
activity stream and means nothing about what the target thinks - it is an
airdrop or a wallet moving its own funds. Copying one would buy whatever
somebody decided to send my target.

Mirror modes (ADR 004): only `newest_buy` is implemented. `follow_exit` and
`proportional` are recognised and refused loudly rather than silently treated
as the default, because a mode that quietly degrades into something else is how
I end up holding a position I believed was being managed.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from . import gmgn, positions, store, wallets
from .errors import MemeSolError


@dataclass(frozen=True)
class Trigger:
    address: str            # the target that did it
    tx_hash: str
    token_address: str
    symbol: str
    target_price: float     # what the target paid
    target_cost_usd: float  # what the target spent
    signal_at: int          # when the target traded
    ticket_usd: float       # what I will spend
    mode: str


def _mark_handled(conn: sqlite3.Connection, event: dict) -> None:
    conn.execute(
        "UPDATE target_activity SET handled = 1 WHERE tx_hash = ? AND address = ? "
        "AND token_address = ? AND event_type = ?",
        (event["tx_hash"], event["address"], event["token_address"], event["event_type"]),
    )


def _refuse(conn: sqlite3.Connection, event: dict, reason: str, detail: str = "") -> None:
    store.skip(conn, reason, address=event["address"], token_address=event["token_address"],
               symbol=event.get("symbol", ""), tx_hash=event["tx_hash"], detail=detail)
    _mark_handled(conn, event)


def unhandled(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    """Transactions the mirror has not looked at yet, oldest first.

    Oldest first so that a burst is processed in the order it happened - if the
    target bought two tokens and I can only afford one, I want the one it
    bought first, not the one that happened to sort last.
    """
    return store.rows(
        conn,
        "SELECT a.* FROM target_activity a "
        "JOIN targets t ON t.address = a.address "
        "WHERE a.handled = 0 AND t.active = 1 "
        "ORDER BY a.timestamp ASC LIMIT ?", (limit,))


def safety_verdict(token_address: str, s: Any) -> tuple[bool, str]:
    """The thin floor before buying. Unknown is never a pass.

    Deliberately small: the target wallet is the filter (ADR 001). This exists
    because a good wallet can be sniped or tricked too, and the two fields it
    reads ship inline with data I am already fetching.
    """
    try:
        info = gmgn.token_info(token_address)
    except MemeSolError as exc:
        return False, f"could not read the token: {exc}"

    honeypot = info.get("is_honeypot")
    if honeypot in (True, 1, "1", "true"):
        return False, "honeypot"

    if s.min_liquidity_usd:
        liquidity = info.get("liquidity")
        if liquidity in (None, "", "null"):
            return False, "liquidity unknown"
        if float(liquidity) < s.min_liquidity_usd:
            return False, f"liquidity ${float(liquidity):,.0f} < ${s.min_liquidity_usd:,.0f}"

    if s.max_rug_ratio:
        rug = info.get("rug_ratio")
        if rug not in (None, "", "null") and float(rug) > s.max_rug_ratio:
            return False, f"rug ratio {float(rug):.2f} > {s.max_rug_ratio:g}"

    return True, "ok"


def scan(conn: sqlite3.Connection, s: Any, *, check_safety: bool = True) -> list[Trigger]:
    """Read the unhandled activity and return the buys worth copying.

    The gates run cheapest-first: everything that can be settled from the local
    database is settled before a single call goes out for a safety check.
    """
    triggers: list[Trigger] = []
    now = store.now()
    held = positions.held_tokens(conn)
    open_count = len(positions.open_positions(conn))
    spent_24h = positions.spent_since(conn, now - 86400)

    for event in unhandled(conn):
        target = wallets.get(conn, event["address"])
        if not target:
            _mark_handled(conn, event)
            continue

        mode = target["mirror_mode"]
        if mode not in wallets.SHIPPED_MODES:
            _refuse(conn, event, "mode_not_implemented",
                    f"{mode} is specified but not built yet - see ADR 004")
            continue

        # Transfers move balance without expressing an opinion.
        if event["event_type"] != "buy":
            _mark_handled(conn, event)
            continue

        age = now - event["timestamp"]
        if s.max_signal_age_sec and age > s.max_signal_age_sec:
            _refuse(conn, event, "too_late",
                    f"{age}s old, limit {s.max_signal_age_sec}s")
            continue

        if event["token_address"] in held:
            _refuse(conn, event, "already_holding",
                    "newest_buy does not scale into a position it already has")
            continue

        if s.max_open_positions and open_count >= s.max_open_positions:
            _refuse(conn, event, "position_cap",
                    f"{open_count} open, limit {s.max_open_positions}")
            continue

        ticket = float(s.ticket_usd)
        if ticket <= 0:
            _refuse(conn, event, "no_ticket", "TICKET_USD is 0")
            continue

        if s.max_daily_spend_usd and spent_24h + ticket > s.max_daily_spend_usd:
            _refuse(conn, event, "daily_cap",
                    f"${spent_24h:,.0f} spent in 24h, cap ${s.max_daily_spend_usd:,.0f}")
            continue

        capital = positions.capital(conn, float(s.bankroll_usd))
        if ticket > capital["free"]:
            _refuse(conn, event, "no_free_capital",
                    f"${capital['free']:,.2f} free, ticket ${ticket:,.2f}")
            continue

        if target["allocation_usd"]:
            committed = store.row(
                conn,
                "SELECT COALESCE(SUM(entry_cost_usd), 0) AS total FROM positions "
                "WHERE source_address = ? AND state IN ('open', 'trailing')",
                (event["address"],))["total"]
            if committed + ticket > target["allocation_usd"]:
                _refuse(conn, event, "target_allocation",
                        f"${committed:,.0f} committed to this target, "
                        f"allocation ${target['allocation_usd']:,.0f}")
                continue

        if check_safety:
            passed, why = safety_verdict(event["token_address"], s)
            if not passed:
                _refuse(conn, event, "safety", why)
                continue

        triggers.append(Trigger(
            address=event["address"],
            tx_hash=event["tx_hash"],
            token_address=event["token_address"],
            symbol=event["symbol"],
            target_price=event["price_usd"],
            target_cost_usd=event["cost_usd"],
            signal_at=event["timestamp"],
            ticket_usd=ticket,
            mode=mode,
        ))
        # Counted as committed the moment it becomes a trigger, so a burst in
        # one cycle cannot spend the same free capital twice.
        held.add(event["token_address"])
        open_count += 1
        spent_24h += ticket
        _mark_handled(conn, event)

    return triggers


def newest_buys(conn: sqlite3.Connection, address: str, limit: int = 10) -> list[dict]:
    """What the target most recently bought - the dashboard's headline list."""
    return store.rows(
        conn,
        "SELECT * FROM target_activity WHERE address = ? AND event_type = 'buy' "
        "ORDER BY timestamp DESC LIMIT ?", (address, limit))


def recent_skips(conn: sqlite3.Connection, limit: int = 25) -> list[dict]:
    return store.rows(conn, "SELECT * FROM skips ORDER BY at DESC LIMIT ?", (limit,))
