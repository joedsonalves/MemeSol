"""Finding wallets worth following, instead of me pasting addresses.

Phase 5 of the PRD, and the part that closes the loop: until now a target got
here because I found it by hand, which does not scale and has no record of the
wallets I looked at and rejected.

Three stages, cheapest first, because the expensive one is very expensive:

1. **Harvest** — read GMGN's Smart Money and KOL trade streams and collect the
   distinct wallets making those trades. One call returns up to 200 trades;
   the same wallet appearing repeatedly is itself a signal and is counted.
2. **Screen** — one batched `portfolio profits` call covers up to 100 wallets
   at a weight of 3, so the arithmetic gates are nearly free. Anything that
   fails them is rejected *with the reason*, same as the skip log: I want to
   know what the gates cost me.
3. **Verify** — the survivors go one at a time to `verify.py`, which is the
   slow part: a minute or two of Claude per wallet. That is why it is last and
   why it is a button rather than automatic.

**A candidate is never added as a target automatically.** The dashboard shows
the shortlist, the numbers, the verdict and a link to open the wallet on GMGN
with my own eyes; adding it is a click I make.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from . import gmgn, store, wallets
from .errors import MemeSolError

#: Where a candidate came from.
SOURCES = ("smartmoney", "kol")

GMGN_WALLET_URL = "https://gmgn.ai/sol/address/{address}"


def _num(value: Any, default: float = 0.0) -> float:
    if value in (None, "", "null"):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# --- 1. harvest ----------------------------------------------------------

def harvest(conn: sqlite3.Connection, limit: int = 200) -> dict:
    """Collect the wallets behind GMGN's Smart Money and KOL trade streams.

    A wallet appearing several times in one sweep is trading actively right
    now, which is worth more than a wallet that appeared once - so the count is
    kept rather than deduplicated away.
    """
    found, calls = 0, 0
    for source in SOURCES:
        try:
            payload = gmgn.tracked_trades(source, limit=limit)
        except MemeSolError:
            continue          # one stream failing must not lose the other
        calls += 1
        for trade in payload:
            address = trade.get("maker") or trade.get("wallet_address") or ""
            if not address or not wallets.valid_address(address):
                continue
            info = trade.get("maker_info") or {}
            tags = ",".join(str(t) for t in (info.get("tags") or []))
            name = info.get("name") or info.get("twitter_name") or ""
            existing = store.row(
                conn, "SELECT address, trades_seen FROM candidates WHERE address = ?",
                (address,))
            if existing:
                conn.execute(
                    "UPDATE candidates SET trades_seen = trades_seen + 1, "
                    "last_seen = ?, tags = COALESCE(NULLIF(?, ''), tags) "
                    "WHERE address = ?", (store.now(), tags, address))
            else:
                store.insert(conn, "candidates", {
                    "address": address, "source": source, "tags": tags,
                    "name": name[:60], "trades_seen": 1,
                    "first_seen": store.now(), "last_seen": store.now(),
                    "status": "new",
                })
                found += 1
    return {"new": found, "calls": calls}


# --- 2. screen -----------------------------------------------------------

def _gate(row: dict, s: Any) -> str:
    """Why this wallet is not worth the cost of verifying it. '' means it is."""
    if s.find_min_sells and row["sells"] < s.find_min_sells:
        return (f"only {row['sells']} sells - nothing realised yet, so the "
                f"profit is on paper")
    if s.find_min_realized_usd and row["realized_profit"] < s.find_min_realized_usd:
        return (f"${row['realized_profit']:,.0f} realised, floor "
                f"${s.find_min_realized_usd:,.0f}")
    if s.find_min_roi and row["roi"] < s.find_min_roi:
        return (f"ROI {row['roi'] * 100:.0f}%, floor {s.find_min_roi * 100:.0f}% - "
                f"profitable but not enough to be worth the friction")
    if s.find_max_buys and row["buys"] > s.find_max_buys:
        return (f"{row['buys']} buys in the period - too fast to copy; my fills "
                f"would never land where its did")
    return ""


def screen(conn: sqlite3.Connection, s: Any, batch: int = 50) -> dict:
    """Price the candidates in batches and apply the arithmetic gates."""
    pending = store.rows(
        conn, "SELECT address FROM candidates WHERE status = 'new' LIMIT ?",
        (batch,))
    if not pending:
        return {"screened": 0, "shortlisted": 0, "rejected": 0}

    addresses = [r["address"] for r in pending]
    known = {t["address"] for t in wallets.all_targets(conn)}
    try:
        rows = gmgn.wallet_profits(addresses, period=s.find_period)
    except MemeSolError as exc:
        raise MemeSolError(f"could not price the candidates: {exc}") from exc

    priced = {r.get("wallet_address"): r for r in rows}
    shortlisted = rejected = 0

    for address in addresses:
        data = priced.get(address)
        if not data:
            conn.execute(
                "UPDATE candidates SET status = 'rejected', reject_reason = ?, "
                "screened_at = ? WHERE address = ?",
                ("GMGN returned no P&L for it", store.now(), address))
            rejected += 1
            continue

        cost = _num(data.get("realized_profit_cost"))
        realized = _num(data.get("realized_profit"))
        measured = {
            "realized_profit": realized,
            "total_profit": _num(data.get("total_profit")),
            "total_cost": _num(data.get("total_cost")),
            "roi": (realized / cost) if cost > 0 else 0.0,
            "buys": int(_num(data.get("buy"))),
            "sells": int(_num(data.get("sell"))),
        }

        reason = "already a tracked target" if address in known else _gate(measured, s)
        conn.execute(
            "UPDATE candidates SET status = ?, reject_reason = ?, screened_at = ?, "
            "realized_profit = ?, total_profit = ?, total_cost = ?, roi = ?, "
            "buys = ?, sells = ?, period = ? WHERE address = ?",
            ("rejected" if reason else "shortlisted", reason, store.now(),
             measured["realized_profit"], measured["total_profit"],
             measured["total_cost"], measured["roi"], measured["buys"],
             measured["sells"], s.find_period, address))
        if reason:
            rejected += 1
        else:
            shortlisted += 1

    return {"screened": len(addresses), "shortlisted": shortlisted,
            "rejected": rejected}


# --- reading it back -----------------------------------------------------

def shortlist(conn: sqlite3.Connection, limit: int = 40) -> list[dict]:
    """The candidates worth my attention, best first.

    Ordered by realised profit rather than ROI: a 900% return on $30 is noise,
    and ROI alone puts it above a wallet that made real money.
    """
    rows = store.rows(
        conn,
        "SELECT * FROM candidates WHERE status IN ('shortlisted', 'added') "
        "ORDER BY realized_profit DESC LIMIT ?", (limit,))
    for row in rows:
        row["gmgn_url"] = GMGN_WALLET_URL.format(address=row["address"])
    return rows


def rejected(conn: sqlite3.Connection, limit: int = 25) -> list[dict]:
    """What the gates cost me, with the reason for each."""
    return store.rows(
        conn,
        "SELECT address, tags, realized_profit, roi, buys, sells, reject_reason "
        "FROM candidates WHERE status = 'rejected' AND reject_reason != '' "
        "ORDER BY realized_profit DESC LIMIT ?", (limit,))


def counts(conn: sqlite3.Connection) -> dict:
    rows = store.rows(
        conn, "SELECT status, COUNT(*) AS n FROM candidates GROUP BY status")
    tally = {r["status"]: r["n"] for r in rows}
    return {
        "new": tally.get("new", 0),
        "shortlisted": tally.get("shortlisted", 0),
        "rejected": tally.get("rejected", 0),
        "added": tally.get("added", 0),
        "dismissed": tally.get("dismissed", 0),
        "total": sum(tally.values()),
    }


def dismiss(conn: sqlite3.Connection, address: str) -> None:
    """Take a candidate off the shortlist without forgetting I saw it."""
    conn.execute(
        "UPDATE candidates SET status = 'dismissed' WHERE address = ?",
        (address.strip(),))


def adopt(conn: sqlite3.Connection, address: str, label: str = "",
          allocation_usd: float = 0.0, mirror_mode: str = "newest_buy") -> None:
    """Promote a candidate to a tracked target. Always a deliberate click."""
    candidate = store.row(conn, "SELECT * FROM candidates WHERE address = ?",
                          (address.strip(),))
    if not candidate:
        raise MemeSolError("that address is not on the candidate list")
    wallets.add(conn, address,
                label=label or candidate["name"] or f"Found {address[:4]}",
                allocation_usd=allocation_usd, mirror_mode=mirror_mode,
                note=(f"Found by the finder on "
                      f"{store.now()} from the {candidate['source']} stream; "
                      f"${candidate['realized_profit']:,.0f} realised over "
                      f"{candidate['period']} at {candidate['roi'] * 100:.0f}% ROI."))
    conn.execute("UPDATE candidates SET status = 'added' WHERE address = ?",
                 (address.strip(),))


def sweep(conn: sqlite3.Connection, s: Any) -> dict:
    """Harvest then screen, in one go. What the FIND button runs."""
    found = harvest(conn)
    screened = screen(conn, s)
    return {**found, **screened, "counts": counts(conn)}
