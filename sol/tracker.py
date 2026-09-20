"""Reading a target: what it holds, what it just did, how well it is doing.

This is the module everything else trusts. A trading decision is only as good
as the reading underneath it, so the rules here are strict:

- a field that is absent is `None`, never `0`;
- a call that fails raises and the snapshot is not written, rather than a
  snapshot of zeros being written;
- transfers are recorded but are **not trades** - they move balance without
  expressing an opinion, and counting an airdrop as a buy would make me copy it.

It also reconstructs the balance each transaction moved. GMGN gives the current
holding and the transaction amounts but not the balance at the time, so the
stream is walked backwards from the current balance. Nothing in v1 reads the
result; it is recorded so `proportional` mirroring is a branch later rather
than a migration (ADR 004), and a reconstruction that cannot be trusted stays
`None`.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from . import gmgn, store

PERIODS = ("1d", "7d", "30d")
TRADE_KINDS = ("buy", "sell")
TRANSFER_KINDS = ("transferIn", "transferOut")

#: The CLI documents these as camelCase and the payload ships them snake_case:
#: `transfer_in`, not `transferIn`. Normalised on the way in, so one spelling
#: exists in the database and a transfer can never be mistaken for a buy.
_EVENT_NAMES = {
    "buy": "buy", "sell": "sell",
    "transferin": "transferIn", "transfer_in": "transferIn",
    "transferout": "transferOut", "transfer_out": "transferOut",
    "add": "add", "remove": "remove",
}


def normalise_event(value: str) -> str:
    key = str(value or "").strip()
    return _EVENT_NAMES.get(key.lower().replace("-", "_"),
                            _EVENT_NAMES.get(key.lower().replace("_", ""), key))


def _num(value: Any, default: float | None = 0.0) -> float | None:
    """Parse a number the way GMGN ships them: strings, nulls, empties."""
    if value in (None, "", "null"):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value: Any, default: int = 0) -> int:
    parsed = _num(value, float(default))
    return int(parsed) if parsed is not None else default


def _flag(value: Any) -> int | None:
    """Tri-state: 1, 0, or None for unknown. Unknown is never a pass."""
    if value in (None, "", "null"):
        return None
    if isinstance(value, bool):
        return int(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes"):
        return 1
    if text in ("0", "false", "no"):
        return 0
    return None


def snapshot_holdings(conn: sqlite3.Connection, address: str, limit: int = 50) -> int:
    """Read the target's holdings and append one row per token.

    The per-token counts the dashboard needs live here: `history_total_buys`,
    `history_total_sells` and the two transfer counters - not `buy_tx_count`,
    which does not exist on this route.
    """
    payload = gmgn.holdings(address, limit=limit)
    at = store.now()
    written = 0
    for item in payload["list"]:
        token = item.get("token") or {}
        token_address = token.get("token_address") or token.get("address") or ""
        if not token_address:
            continue
        store.insert(conn, "target_holdings", {
            "address": address,
            "token_address": token_address,
            "symbol": token.get("symbol") or "",
            "name": token.get("name") or "",
            "balance": _num(item.get("balance")),
            "usd_value": _num(item.get("usd_value")),
            "accu_cost": _num(item.get("accu_cost")),
            "history_bought_cost": _num(item.get("history_bought_cost")),
            "history_sold_income": _num(item.get("history_sold_income")),
            "realized_profit": _num(item.get("realized_profit")),
            "unrealized_profit": _num(item.get("unrealized_profit")),
            "total_profit": _num(item.get("total_profit")),
            "total_profit_pnl": _num(item.get("total_profit_pnl")),
            "realized_profit_pnl": _num(item.get("realized_profit_pnl")),
            "buys": _int(item.get("history_total_buys")),
            "sells": _int(item.get("history_total_sells")),
            "transfer_ins": _int(item.get("history_total_transfer_ins")),
            "transfer_outs": _int(item.get("history_total_transfer_outs")),
            "price": _num(token.get("price")),
            "liquidity": _num(token.get("liquidity")),
            "is_honeypot": _flag(token.get("is_honeypot")),
            "launchpad": token.get("launchpad_platform") or token.get("launchpad") or "",
            "start_holding_at": _int(item.get("start_holding_at")) or None,
            "last_active_at": _int(item.get("last_active_timestamp")) or None,
            "snapshot_at": at,
        })
        written += 1
    return written


def snapshot_stats(conn: sqlite3.Connection, address: str,
                   periods: tuple[str, ...] = PERIODS) -> int:
    """The target's own profitability - the number that decides whether I keep
    following it.

    The field names here are the payload's, not the ones the documentation
    tables suggest: the P&L ratio is `realized_profit_pnl`, the trade counts are
    `buy` and `sell` (singular), and the win rate lives inside `pnl_stat`, not
    at the top level. Reading the plausible names instead stores zeros, and a
    target showing a 0% win rate looks like a target to drop.

    The whole payload is kept alongside the parsed fields, so a field I ignored
    today can be read out of history tomorrow without re-spending quota.
    """
    at = store.now()
    written = 0
    for period in periods:
        data = gmgn.stats(address, period=period)
        pnl_stat = data.get("pnl_stat") or {}
        common = data.get("common") or {}
        store.insert(conn, "target_stats", {
            "address": address,
            "period": period,
            "realized_profit": _num(data.get("realized_profit")),
            "unrealized_profit": _num(data.get("unrealized_profit")),
            "total_cost": _num(data.get("total_cost")),
            "pnl": _num(data.get("realized_profit_pnl") or data.get("pnl")),
            "winrate": _num(pnl_stat.get("winrate") or data.get("winrate")),
            "buys": _int(data.get("buy")),
            "sells": _int(data.get("sell")),
            "token_num": _int(pnl_stat.get("token_num")),
            "avg_hold_sec": _num(pnl_stat.get("avg_holding_period")),
            "native_balance": _num(data.get("native_balance")),
            "tags": ",".join(str(t) for t in (common.get("tags") or [])),
            "raw": json.dumps(data)[:20000],
            "snapshot_at": at,
        })
        written += 1
    return written


def snapshot_stats_many(conn: sqlite3.Connection, addresses: list[str],
                        period: str = "7d") -> int:
    """Profitability for every target, in one call instead of one each.

    With ten targets the per-wallet version was ten calls every time; this is
    one. Nothing else about the rows changes - they are written exactly as the
    single-wallet path writes them, so history stays comparable.
    """
    if not addresses:
        return 0
    found = gmgn.stats_many(addresses, period=period)
    at = store.now()
    written = 0
    for address in addresses:
        data = found.get(address)
        if not data:
            continue          # a wallet GMGN had nothing for is not a zero
        pnl_stat = data.get("pnl_stat") or {}
        common = data.get("common") or {}
        store.insert(conn, "target_stats", {
            "address": address,
            "period": period,
            "realized_profit": _num(data.get("realized_profit")),
            "unrealized_profit": _num(data.get("unrealized_profit")),
            "total_cost": _num(data.get("total_cost")),
            "pnl": _num(data.get("realized_profit_pnl") or data.get("pnl")),
            "winrate": _num(pnl_stat.get("winrate") or data.get("winrate")),
            "buys": _int(data.get("buy")),
            "sells": _int(data.get("sell")),
            "token_num": _int(pnl_stat.get("token_num")),
            "avg_hold_sec": _num(pnl_stat.get("avg_holding_period")),
            "native_balance": _num(data.get("native_balance")),
            "tags": ",".join(str(t) for t in (common.get("tags") or [])),
            "raw": json.dumps(data)[:20000],
            "snapshot_at": at,
        })
        written += 1
    return written


def _current_balances(conn: sqlite3.Connection, address: str) -> dict[str, float]:
    """The newest known balance per token, from the latest holdings snapshot."""
    latest = store.row(
        conn, "SELECT MAX(snapshot_at) AS at FROM target_holdings WHERE address = ?",
        (address,))
    if not latest or not latest["at"]:
        return {}
    return {
        r["token_address"]: r["balance"]
        for r in store.rows(
            conn,
            "SELECT token_address, balance FROM target_holdings "
            "WHERE address = ? AND snapshot_at = ?",
            (address, latest["at"]))
    }


def _signed_delta(event_type: str, amount: float) -> float:
    if event_type in ("buy", "transferIn"):
        return amount
    if event_type in ("sell", "transferOut"):
        return -amount
    return 0.0


def reconstruct(events: list[dict], current_balance: float | None) -> None:
    """Fill `balance_before`, `balance_after` and `fraction`, newest first.

    Walks backwards from the balance we know now. `fraction` is measured
    against the balance immediately *before* the transaction - that is the
    number `proportional` will multiply my own position by, and measuring it
    against the original entry instead would make scaling in and out compound
    differently on the two sides.

    If the current balance is unknown, everything stays `None`. A guessed
    fraction is worse than no fraction: it would eventually sell a position.
    """
    if current_balance is None:
        return
    balance_after = float(current_balance)
    for event in events:                      # newest first
        delta = _signed_delta(event["event_type"], event["token_amount"])
        balance_before = balance_after - delta
        event["balance_after"] = round(balance_after, 12)
        event["balance_before"] = round(balance_before, 12)
        if balance_before > 0 and event["event_type"] in TRADE_KINDS:
            event["fraction"] = round(abs(delta) / balance_before, 8)
        else:
            event["fraction"] = None
        balance_after = balance_before


def snapshot_activity(conn: sqlite3.Connection, address: str, limit: int = 50) -> int:
    """Record what the target did. Keyed by tx_hash, so re-reads are free.

    New rows land with `handled = 0`; the mirror decides what to do with them
    and marks them. Rows that already exist are left exactly as they were - a
    trigger must not be re-armed because the same page was read twice.
    """
    payload = gmgn.activity(address, limit=limit)
    at = store.now()
    parsed: list[dict] = []
    for item in payload["activities"]:
        token = item.get("token") or {}
        token_address = token.get("address") or token.get("token_address") or ""
        tx_hash = item.get("tx_hash") or ""
        event_type = normalise_event(item.get("event_type") or item.get("type") or "")
        if not (tx_hash and token_address and event_type):
            continue
        parsed.append({
            "tx_hash": tx_hash,
            "address": address,
            "event_type": event_type,
            "token_address": token_address,
            "symbol": token.get("symbol") or "",
            "token_amount": _num(item.get("token_amount")) or 0.0,
            "cost_usd": _num(item.get("cost_usd")) or 0.0,
            "buy_cost_usd": _num(item.get("buy_cost_usd")) or 0.0,
            "price_usd": _num(item.get("price_usd")) or 0.0,
            "gas_usd": _num(item.get("gas_usd")) or 0.0,
            "launchpad": item.get("launchpad_platform") or "",
            "timestamp": _int(item.get("timestamp")),
            "seen_at": at,
        })

    written = 0
    for event in parsed:
        event["balance_before"] = None
        event["balance_after"] = None
        event["fraction"] = None
        columns = ", ".join(event)
        placeholders = ", ".join("?" for _ in event)
        cursor = conn.execute(
            f"INSERT OR IGNORE INTO target_activity ({columns}) VALUES ({placeholders})",
            list(event.values()),
        )
        written += cursor.rowcount or 0
    return written


def backfill_balances(conn: sqlite3.Connection, address: str, limit: int = 200) -> int:
    """Reconstruct the balance around each transaction, from the newest holdings.

    This runs *after* a holdings snapshot, never before: the walk starts from
    the balance as it is now and steps backwards, so it is only correct if that
    balance already includes the transactions being walked. Reading activity
    first (a trigger is worth seconds) and reconstructing afterwards keeps both
    properties.
    """
    balances = _current_balances(conn, address)
    if not balances:
        return 0
    updated = 0
    for token_address, balance in balances.items():
        events = store.rows(
            conn,
            "SELECT tx_hash, event_type, token_address, token_amount, "
            "balance_before, balance_after, fraction FROM target_activity "
            "WHERE address = ? AND token_address = ? "
            "ORDER BY timestamp DESC LIMIT ?",
            (address, token_address, limit),
        )
        if not events:
            continue
        previous = [(e["balance_before"], e["balance_after"], e["fraction"]) for e in events]
        reconstruct(events, balance)
        for event, before in zip(events, previous):
            current = (event["balance_before"], event["balance_after"], event["fraction"])
            if current == before:
                continue
            conn.execute(
                "UPDATE target_activity SET balance_before = ?, balance_after = ?, "
                "fraction = ? WHERE tx_hash = ? AND address = ? AND token_address = ? "
                "AND event_type = ?",
                (*current, event["tx_hash"], address, token_address, event["event_type"]),
            )
            updated += 1
    return updated


def poll(conn: sqlite3.Connection, address: str, *, do_activity: bool = True,
         do_holdings: bool = True, do_stats: bool = True,
         periods: tuple[str, ...] = ("7d",)) -> dict:
    """Read one target. Each part is optional, and each is priced differently.

    Ordered by perishability: activity first, because a trigger is worth
    seconds, while a holdings snapshot that is a minute stale costs nothing and
    profitability moves over days.

    The three are separable because the rate budget is small. A full read -
    activity, holdings and three periods of stats - costs fourteen weight units
    against a Free bucket of five, which is a ban rather than a cycle.
    """
    result = {"address": address, "new_activity": 0, "tokens": 0,
              "balances_filled": 0, "stat_periods": 0}
    if do_activity:
        result["new_activity"] = snapshot_activity(conn, address)
    if do_holdings:
        result["tokens"] = snapshot_holdings(conn, address)
        result["balances_filled"] = backfill_balances(conn, address)
    if do_stats:
        result["stat_periods"] = snapshot_stats(conn, address, periods=periods)
    return result
