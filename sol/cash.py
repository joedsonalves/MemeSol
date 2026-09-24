"""Where the money is, chain by chain, and moving it (ADR 006).

**One bankroll.** The compounding is measured against the universal bankroll:
the starting figure, plus everything realised on every chain, less what the
bridges kept. A stake is a share of that, whatever chain it will be spent on.

**Cash per chain.** Money cannot pay on a chain it is not on - an ETH buy on
Robinhood is not paid with SOL on Solana. So each chain has its own free
cash, read off the book:

    what started there (the whole bankroll starts on Solana, where the SOL is)
    + what was moved in, net of the bridge fee
    - what was moved out
    + what was realised there
    - what is deployed there (open positions, buys still confirming)

A buy is sized on the universal bankroll and then clipped by the free cash on
its own chain.

**The Robinhood floor.** Robinhood keeps at least `ROBINHOOD_CASH_PCT` of the
universal bankroll as free cash, so its targets' buys can be copied. When it
runs short by at least one stake, cash moves over from the chain holding the
most. It only does so while Robinhood is switched on and has a target to
copy: a floor kept for nobody is a third of the bankroll idle.

In paper the move is made - the conversion goes into the book, less
`BRIDGE_FEE_PCT` - exactly when live would need it. In live it cannot be:
GMGN swaps inside one chain and does not bridge, and this code never reads a
private key. The plan is then a warning on the dashboard saying how much to
bridge and from where, and Robinhood's buys wait for the cash.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from . import chains, positions, store

#: The chain the rebalancer tops up.
FLOOR_CHAIN = "robinhood"


def conversion_fees(conn: sqlite3.Connection) -> float:
    """What the bridges kept, all time - a cost, like any fee."""
    return store.row(conn, "SELECT COALESCE(SUM(fee_usd), 0) AS total FROM conversions "
                           "WHERE status = 'done'")["total"]


def by_chain(conn: sqlite3.Connection, s: Any) -> dict[str, dict[str, float]]:
    """Free cash, deployed and realised per chain, from the book."""
    book = {c: {"cash": 0.0, "deployed": 0.0, "realized": 0.0, "moved_in": 0.0,
                "moved_out": 0.0} for c in chains.CHAINS}
    book[chains.DEFAULT]["cash"] = float(s.bankroll_usd)
    for row in store.rows(conn, "SELECT chain, COALESCE(SUM(realized_pnl), 0) AS realized, "
                                "COALESCE(SUM(CASE WHEN state IN ('open', 'trailing') "
                                "THEN entry_cost_usd ELSE 0 END), 0) AS deployed "
                                "FROM positions GROUP BY chain"):
        entry = book[row["chain"] if row["chain"] in book else chains.DEFAULT]
        entry["realized"] += row["realized"]
        entry["deployed"] += row["deployed"]
    for row in store.rows(conn, "SELECT chain, COALESCE(SUM(usd), 0) AS usd FROM orders "
                                "WHERE kind IN ('buy', 'add') AND status IN ('pending', 'unknown') "
                                "GROUP BY chain"):
        book[row["chain"] or chains.DEFAULT]["deployed"] += row["usd"]
    for row in store.rows(conn, "SELECT from_chain, to_chain, usd, fee_usd FROM conversions "
                                "WHERE status = 'done'"):
        book[row["from_chain"]]["moved_out"] += row["usd"]
        book[row["to_chain"]]["moved_in"] += row["usd"] - row["fee_usd"]
    for entry in book.values():
        entry["cash"] += (entry["moved_in"] - entry["moved_out"] + entry["realized"]
                          - entry["deployed"])
    return book


def _has_targets(conn: sqlite3.Connection, chain_id: str) -> bool:
    return bool(store.row(conn, "SELECT 1 FROM targets WHERE chain = ? AND active = 1 LIMIT 1",
                          (chain_id,)))


def plan(conn: sqlite3.Connection, s: Any) -> dict | None:
    """The move the Robinhood floor asks for right now, or None.

    None when the floor is off, the chain is paused or has nobody to copy, or
    it is short by less than one stake - topping it up by crumbs every cycle
    is a bridge fee each time for nothing a buy could use.
    """
    from . import sizing
    pct = float(s.robinhood_cash_pct or 0)
    if not pct or not chains.active(s, FLOOR_CHAIN) or not _has_targets(conn, FLOOR_CHAIN):
        return None
    universal = sizing.effective_bankroll(conn, s)
    book = by_chain(conn, s)
    floor = universal * pct / 100
    have = book[FLOOR_CHAIN]["cash"]
    short = floor - have
    chunk = max(1.0, sizing.base_stake(conn, s))
    if short < chunk:
        return None
    others = [(c, e["cash"]) for c, e in book.items() if c != FLOOR_CHAIN and e["cash"] > 0]
    if not others:
        return {"from": "", "to": FLOOR_CHAIN, "usd": 0.0, "fee_usd": 0.0, "floor": floor,
                "had": have, "short": short, "universal": universal}
    source, available = max(others, key=lambda o: o[1])
    fee_share = float(s.bridge_fee_pct or 0) / 100
    gross = short / (1 - fee_share) if fee_share < 1 else short
    move = min(gross, available)
    return {"from": source, "to": FLOOR_CHAIN, "usd": round(move, 2),
            "fee_usd": round(move * fee_share, 2), "floor": floor, "had": have,
            "short": short, "universal": universal}


def describe(p: dict) -> str:
    target = chains.get(p["to"]).name
    if not p["from"]:
        return (f"{target} has ${p['had']:,.2f} of cash and its floor is ${p['floor']:,.2f}, "
                f"but no other chain has free cash to move")
    return (f"{target} had ${p['had']:,.2f} of cash, under its floor of ${p['floor']:,.2f} "
            f"({p['floor'] / p['universal'] * 100:.0f}% of ${p['universal']:,.0f}) - "
            f"${p['usd']:,.2f} from {chains.get(p['from']).name}, "
            f"${p['fee_usd']:,.2f} to the bridge")


def rebalance(conn: sqlite3.Connection, s: Any) -> list[str]:
    """Paper: make the move. Live: say it - this code cannot bridge."""
    from . import trade
    p = plan(conn, s)
    if not p or not p["from"] or p["usd"] <= 0:
        return []
    if trade.live_allowed(s)[0]:
        return []                     # the dashboard carries it as a warning
    store.insert(conn, "conversions", {
        "at": store.now(), "from_chain": p["from"], "to_chain": p["to"],
        "usd": p["usd"], "fee_usd": p["fee_usd"], "paper": 1, "status": "done",
        "detail": describe(p)})
    return [f"moved {describe(p)}"]


def live_warning(conn: sqlite3.Connection, s: Any) -> str:
    """What to bridge by hand, in live, when the floor asks for a move."""
    from . import prices, trade
    if not trade.live_allowed(s)[0]:
        return ""
    p = plan(conn, s)
    if not p:
        return ""
    target = chains.get(p["to"])
    try:
        amount = f"about {p['short'] / prices.native_price(target.id):.4f} {target.native}"
    except Exception:                 # a price is a courtesy here, not a reason to fail
        amount = f"${p['short']:,.2f}"
    source = chains.get(p["from"]).name if p["from"] else "another chain"
    return (f"{target.name} is short of cash for new buys: it has ${p['had']:,.2f} and its "
            f"floor is ${p['floor']:,.2f}. GMGN cannot bridge and MemeSol never holds a key, "
            f"so move {amount} to the {target.name} wallet from {source} by hand. Its buys "
            f"are clipped to the cash it has until then.")


def positions_capital(conn: sqlite3.Connection, s: Any) -> dict:
    """The dashboard's view: the universal numbers and the book per chain."""
    from . import sizing
    universal = sizing.effective_bankroll(conn, s)
    return {**positions.capital(conn, universal), "universal": universal,
            "conversion_fees": conversion_fees(conn), "chains": by_chain(conn, s),
            "floor_pct": float(s.robinhood_cash_pct or 0)}
