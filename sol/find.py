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
import time
from typing import Any

from . import config, gmgn, store, tags, wallets
from .errors import MemeSolError, RateLimited

#: The two trade streams. Cheap - one call each - but they only show whoever
#: happened to trade in the last few minutes.
STREAMS = ("smartmoney", "kol")

GMGN_WALLET_URL = "https://gmgn.ai/{chain}/address/{address}"


def _num(value: Any, default: float = 0.0) -> float:
    if value in (None, "", "null"):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# --- 1. harvest ----------------------------------------------------------

def _remember(conn: sqlite3.Connection, address: str, source: str,
              tags_: str = "", name: str = "") -> bool:
    """Record a sighting. Returns True if this is a wallet I had not seen."""
    if not address or not wallets.valid_address(address):
        return False
    existing = store.row(
        conn, "SELECT address FROM candidates WHERE address = ?", (address,))
    if existing:
        conn.execute(
            "UPDATE candidates SET trades_seen = trades_seen + 1, last_seen = ?, "
            "tags = COALESCE(NULLIF(?, ''), tags) WHERE address = ?",
            (store.now(), tags_, address))
        return False
    store.insert(conn, "candidates", {
        "address": address, "source": source, "tags": tags_, "name": name[:60],
        "trades_seen": 1, "first_seen": store.now(), "last_seen": store.now(),
        "status": "new",
    })
    return True


def queue_trending(conn: sqlite3.Connection, s: Any) -> dict:
    """Put the tokens moving right now into the mining queue.

    One call. The expensive part - reading each token's profit ranking - is
    left to `mine_one`, which the runner works through a couple at a time.
    """
    wanted = int(s.find_trending_tokens or 0)
    if wanted <= 0:
        return {"queued": 0, "calls": 0}
    try:
        tokens = gmgn.trending(interval="24h", limit=min(wanted, 100))
    except MemeSolError:
        return {"queued": 0, "calls": 1}

    queued = 0
    for token in tokens[:wanted]:
        address = token.get("address") or token.get("token_address") or ""
        if not address:
            continue
        cursor = conn.execute(
            "INSERT OR IGNORE INTO find_queue (token_address, symbol, added_at) "
            "VALUES (?, ?, ?)",
            (address, str(token.get("symbol") or "")[:30], store.now()))
        queued += cursor.rowcount or 0
    return {"queued": queued, "calls": 1}


def mine_one(conn: sqlite3.Connection, s: Any) -> dict | None:
    """Read one queued token's profit ranking. One call. None when done."""
    pending = store.row(
        conn, "SELECT * FROM find_queue WHERE mined_at IS NULL "
              "ORDER BY added_at LIMIT 1")
    if not pending:
        return None
    try:
        traders = gmgn.token_traders(
            pending["token_address"], limit=int(s.find_traders_per_token or 50))
    except RateLimited:
        return {"rate_limited": True, "found": 0}
    except MemeSolError:
        # A token that cannot be read is marked done rather than retried
        # forever - it would block the queue behind it.
        conn.execute("UPDATE find_queue SET mined_at = ? WHERE token_address = ?",
                     (store.now(), pending["token_address"]))
        return {"found": 0, "symbol": pending["symbol"], "failed": True}

    found = 0
    for trader in traders:
        tag_list = trader.get("tags") or trader.get("wallet_tags") or []
        found += _remember(
            conn,
            trader.get("address") or trader.get("wallet_address")
            or trader.get("maker") or "",
            "trending",
            ",".join(str(t) for t in tag_list),
            str(trader.get("name") or trader.get("twitter_name") or ""))
    conn.execute(
        "UPDATE find_queue SET mined_at = ?, wallets_found = ? WHERE token_address = ?",
        (store.now(), found, pending["token_address"]))
    return {"found": found, "symbol": pending["symbol"]}


# --- 2b. the deep profile ------------------------------------------------
#
# Blended ROI cannot see a big-shot hunter. A wallet that turned $1,000 into
# $100,000 on one token and lost small on forty others has a mediocre average
# and is exactly the wallet worth finding: one 100x against fifty equal losses
# averages down to a 96% return, which looks like nothing.
#
# So the profile asks the question the average cannot: what is the *biggest
# single thing this wallet has ever done*, and how often does it do it?

def classify(best_multiple: float, hold_hours: float, moonshots: int,
             moonshot_x: float) -> str:
    """A style label, from how long it holds and how big it swings."""
    if hold_hours and hold_hours < 1:
        speed = "scalper"
    elif hold_hours and hold_hours < 24:
        speed = "day trader"
    elif hold_hours:
        speed = "swing trader"
    else:
        speed = "unknown pace"
    if moonshots >= 2 and best_multiple >= moonshot_x:
        return f"repeat big shots, {speed}"
    if best_multiple >= moonshot_x:
        return f"one big shot, {speed}"
    if best_multiple >= 3:
        return f"solid winners, {speed}"
    return f"grinder, {speed}"


def profile_one(conn: sqlite3.Connection, s: Any) -> dict | None:
    """Read one shortlisted wallet's per-token results. One call. None when done.

    `portfolio holdings` carries `total_profit_pnl` per token, which is the
    multiple - the field that makes a 54x visible where the blended ROI showed
    28%. It is one call per wallet, so this runs in the background like the
    mining does.
    """
    pending = store.row(
        conn,
        "SELECT address, chain FROM candidates WHERE status = 'shortlisted' "
        "AND profiled_at IS NULL ORDER BY realized_profit DESC LIMIT 1")
    if not pending:
        return None
    address = pending["address"]

    try:
        # On the wallet's own chain: the bank keeps wallets from chains this
        # bot does not copy yet, and profiling them later is what it is for.
        payload = gmgn.holdings(address, limit=50, include_closed=True,
                                chain=pending["chain"] or config.CHAIN)
    except RateLimited:
        return {"rate_limited": True}
    except MemeSolError:
        # Mark it profiled with nothing rather than retrying forever and
        # blocking every wallet behind it in the queue.
        conn.execute(
            "UPDATE candidates SET profiled_at = ?, style = ? WHERE address = ?",
            (store.now(), "could not read", address))
        return {"address": address, "failed": True}

    moonshot_x = float(s.find_moonshot_x or 10)
    best = best_realized = 0.0
    best_symbol = ""
    moonshots = 0
    rows = payload["list"]
    for item in rows:
        token = item.get("token") or {}
        total = _num(item.get("total_profit_pnl")) + 1
        realized = _num(item.get("realized_profit_pnl")) + 1
        if total > best:
            best, best_symbol = total, str(token.get("symbol") or "")[:20]
        best_realized = max(best_realized, realized)
        if total >= moonshot_x:
            moonshots += 1

    # How long it holds, computed from the same response rather than spending a
    # second call on `portfolio stats`. Only closed positions count: a token it
    # is still holding has no holding *period* yet, and including one would
    # make every open position look like a short hold.
    spans = []
    for item in rows:
        start = _num(item.get("start_holding_at"))
        end = _num(item.get("end_holding_at"))
        if start and end and end > start:
            spans.append(end - start)
    hold_hours = (sum(spans) / len(spans) / 3600) if spans else 0.0

    conn.execute(
        "UPDATE candidates SET profiled_at = ?, best_multiple = ?, "
        "best_realized = ?, best_symbol = ?, moonshots = ?, "
        "tokens_profiled = ?, avg_hold_hours = ?, style = ? WHERE address = ?",
        (store.now(), round(best, 2), round(best_realized, 2), best_symbol,
         moonshots, len(rows), round(hold_hours, 1),
         classify(best, hold_hours, moonshots, moonshot_x), address))

    # The profile can disqualify a wallet the cheap gates let through.
    reason = ""
    if s.find_min_best_multiple and best < float(s.find_min_best_multiple):
        reason = (f"best single token was {best:.1f}x, floor "
                  f"{float(s.find_min_best_multiple):.0f}x - it grinds, it does "
                  f"not swing")
    elif (s.find_min_hold_hours and hold_hours
          and hold_hours < float(s.find_min_hold_hours)):
        reason = (f"holds {hold_hours:.1f}h on average, floor "
                  f"{float(s.find_min_hold_hours):.0f}h - too fast to be "
                  f"hunting big shots")
    if reason:
        conn.execute(
            "UPDATE candidates SET status = 'rejected', reject_reason = ? "
            "WHERE address = ?", (reason, address))

    return {"address": address, "best_multiple": best, "symbol": best_symbol,
            "moonshots": moonshots, "rejected": bool(reason)}


def profile_state(conn: sqlite3.Connection) -> dict:
    row = store.row(
        conn,
        "SELECT COUNT(*) AS total, COALESCE(SUM(profiled_at IS NOT NULL), 0) "
        "AS done FROM candidates WHERE status IN ('shortlisted', 'added')") or {}
    return {"total": row.get("total", 0), "done": row.get("done", 0),
            "pending": (row.get("total", 0) or 0) - (row.get("done", 0) or 0)}


def queue_state(conn: sqlite3.Connection) -> dict:
    row = store.row(
        conn,
        "SELECT COUNT(*) AS total, "
        "COALESCE(SUM(mined_at IS NOT NULL), 0) AS mined, "
        "COALESCE(SUM(wallets_found), 0) AS wallets FROM find_queue") or {}
    return {"total": row.get("total", 0), "mined": row.get("mined", 0),
            "pending": (row.get("total", 0) or 0) - (row.get("mined", 0) or 0),
            "wallets": row.get("wallets", 0)}


#: When the finder last did anything, in this process. The cycle is seconds
#: long and finding is not urgent, so the two need different clocks.
_last_tick: float = 0.0


def tick(conn: sqlite3.Connection, s: Any) -> dict:
    """A little bit of finding, once per cycle.

    Screening first: it is one call for up to a hundred wallets, so it is by
    far the best use of a call. Mining second. Both are bounded by
    `FIND_CALLS_PER_CYCLE`, because copying a trade is always more urgent than
    finding a new wallet to copy.
    """
    global _last_tick
    if not s.find_background:
        return {"screened": 0, "profiled": 0, "mined": 0}

    # Bounded by the clock, not by the cycle. A cycle is a few seconds long;
    # this is background work that should take hours and cost nothing.
    interval = float(s.find_interval_sec or 0)
    now = time.monotonic()
    if interval and now - _last_tick < interval:
        return {"screened": 0, "profiled": 0, "mined": 0}
    _last_tick = now

    budget_left = max(0, int(s.find_calls_per_cycle or 0))
    done = {"screened": 0, "shortlisted": 0, "profiled": 0, "mined": 0, "found": 0}

    while budget_left and counts(conn)["new"]:
        try:
            batch = screen(conn, s, batch=100)
        except MemeSolError:
            break
        if not batch["screened"]:
            break
        done["screened"] += batch["screened"]
        done["shortlisted"] += batch["shortlisted"]
        budget_left -= 1

    # Profiling before mining: knowing what the wallets I already have are
    # actually like beats finding more wallets I know nothing about.
    while budget_left:
        result = profile_one(conn, s)
        if result is None or result.get("rate_limited"):
            break
        done["profiled"] += 1
        budget_left -= 1

    while budget_left:
        result = mine_one(conn, s)
        if result is None or result.get("rate_limited"):
            break
        done["mined"] += 1
        done["found"] += result.get("found", 0)
        budget_left -= 1

    return done


def harvest_trending(conn: sqlite3.Connection, s: Any) -> dict:
    """Mine the wallets that made the most money on the tokens moving now.

    This is the deep source. The trade streams only show whoever happened to
    trade in the last few minutes; this asks, token by token, *who did well on
    it* - which is the actual question. It costs one call per token, so it is
    the part of a sweep that takes time, and the local rate budget paces it.
    """
    wanted = int(s.find_trending_tokens or 0)
    if wanted <= 0:
        return {"tokens": 0, "new": 0, "calls": 0}

    try:
        tokens = gmgn.trending(interval="24h", limit=min(wanted, 100))
    except MemeSolError:
        return {"tokens": 0, "new": 0, "calls": 1, "stopped_early": True}

    found, calls, mined = 0, 1, 0
    for token in tokens[:wanted]:
        address = token.get("address") or token.get("token_address") or ""
        if not address:
            continue
        try:
            traders = gmgn.token_traders(
                address, limit=int(s.find_traders_per_token or 50))
        except RateLimited:
            # Out of budget. Stop rather than grind through the remaining
            # tokens failing - every attempt during a cooldown extends it, and
            # what was harvested so far is already saved.
            break
        except MemeSolError:
            continue          # one token failing must not end the sweep
        calls += 1
        for trader in traders:
            wallet = (trader.get("address") or trader.get("wallet_address")
                      or trader.get("maker") or "")
            tag_list = trader.get("tags") or trader.get("wallet_tags") or []
            found += _remember(
                conn, wallet, "trending",
                ",".join(str(t) for t in tag_list),
                str(trader.get("name") or trader.get("twitter_name") or ""))
        mined += 1
    return {"tokens": mined, "new": found, "calls": calls,
            "stopped_early": mined < len(tokens[:wanted])}


def harvest(conn: sqlite3.Connection, limit: int = 200) -> dict:
    """Collect the wallets behind GMGN's Smart Money and KOL trade streams.

    A wallet appearing several times in one sweep is trading actively right
    now, which is worth more than a wallet that appeared once - so the count is
    kept rather than deduplicated away.
    """
    found, calls = 0, 0
    for source in STREAMS:
        try:
            payload = gmgn.tracked_trades(source, limit=limit)
        except MemeSolError:
            continue          # one stream failing must not lose the other
        calls += 1
        for trade in payload:
            info = trade.get("maker_info") or {}
            found += _remember(
                conn,
                trade.get("maker") or trade.get("wallet_address") or "",
                source,
                ",".join(str(t) for t in (info.get("tags") or [])),
                str(info.get("name") or info.get("twitter_name") or ""))
    return {"new": found, "calls": calls}


# --- 2. screen -----------------------------------------------------------

def _gate(row: dict, s: Any) -> str:
    """Why this wallet is not worth the cost of verifying it. '' means it is."""
    if tags.worst(row.get("tags", "")) == "bad":
        bad = [t for t in (row.get("tags") or "").split(",")
               if tags.describe(t)["verdict"] == "bad"]
        return (f"tagged {', '.join(bad)} - that is a description of the "
                f"wallet, not of its luck")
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
    # Only this bot's chain: the batch below is priced with `--chain` set to
    # it, and a wallet from another chain in the same batch fails the call.
    pending = store.rows(
        conn, "SELECT address FROM candidates WHERE status = 'new' AND chain = ? "
              "LIMIT ?", (config.CHAIN, batch))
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

#: What "best first" means. Realised money is the safe default - a 900% return
#: on $30 is noise and pure ROI would put it on top - but when the hunt is for
#: big shots rather than steady grinding, the multiple is the ranking that
#: finds them.
RANKINGS = {
    "realized": "realized_profit DESC",
    "roi": "roi DESC",
    "best_multiple": "best_multiple DESC, realized_profit DESC",
    "moonshots": "moonshots DESC, best_multiple DESC",
}


def shortlist(conn: sqlite3.Connection, limit: int = 40,
              rank_by: str = "realized") -> list[dict]:
    """The candidates worth my attention, best first."""
    order = RANKINGS.get(str(rank_by).strip().lower(), RANKINGS["realized"])
    rows = store.rows(
        conn,
        "SELECT * FROM candidates WHERE status IN ('shortlisted', 'added') "
        f"ORDER BY {order} LIMIT ?", (limit,))
    for row in rows:
        row["gmgn_url"] = GMGN_WALLET_URL.format(chain=row.get("chain") or config.CHAIN,
                                                 address=row["address"])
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


def bank(conn: sqlite3.Connection, rows: list[dict], *, chain: str, period: str,
         source: str) -> int:
    """Keep screened wallets, from any chain, in the bank as shortlisted.

    Each row is what a screen measured: `address`, `realized_profit`,
    `total_profit`, `total_cost`, `roi`, `buys`, `sells`, and optionally
    `tags`. They are stored unprofiled on purpose: the background profiler
    takes shortlisted, unprofiled wallets of every chain one at a time, on the
    wallet's own chain - which is the second look they are banked for.

    A wallet already in the bank gets its numbers refreshed and keeps its
    status: a dismissal or an adoption is not undone by being seen again.
    Returns how many were new.
    """
    now = store.now()
    added = 0
    for row in rows:
        address = str(row.get("address") or "").strip()
        if not address:
            continue
        measured = {
            "realized_profit": float(row.get("realized_profit") or 0),
            "total_profit": float(row.get("total_profit") or 0),
            "total_cost": float(row.get("total_cost") or 0),
            "roi": float(row.get("roi") or 0),
            "buys": int(row.get("buys") or 0),
            "sells": int(row.get("sells") or 0),
            "period": period, "screened_at": now, "last_seen": now,
        }
        if store.row(conn, "SELECT address FROM candidates WHERE address = ?",
                     (address,)):
            store.update(conn, "candidates", measured, "address = ?", (address,))
            conn.execute("UPDATE candidates SET trades_seen = trades_seen + 1 "
                         "WHERE address = ?", (address,))
            continue
        store.insert(conn, "candidates", {
            **measured, "address": address, "chain": chain, "source": source,
            "tags": str(row.get("tags") or ""), "trades_seen": 1,
            "first_seen": now, "status": "shortlisted",
        })
        added += 1
    return added


def dismiss(conn: sqlite3.Connection, address: str) -> None:
    """Take a candidate off the shortlist without forgetting I saw it."""
    conn.execute(
        "UPDATE candidates SET status = 'dismissed' WHERE address = ?",
        (address.strip(),))


def adopt(conn: sqlite3.Connection, address: str, label: str = "",
          allocation_usd: float = 0.0, mirror_mode: str = wallets.DEFAULT_MODE) -> None:
    """Promote a candidate to a tracked target. Always a deliberate click."""
    candidate = store.row(conn, "SELECT * FROM candidates WHERE address = ?",
                          (address.strip(),))
    if not candidate:
        raise MemeSolError("that address is not on the candidate list")
    if (candidate.get("chain") or config.CHAIN) != config.CHAIN:
        raise MemeSolError(
            f"this wallet trades on {candidate['chain']} - MemeSol copies "
            f"{config.CHAIN} wallets only, so it stays in the bank until "
            f"copying {candidate['chain']} is built")
    wallets.add(conn, address,
                label=label or candidate["name"] or f"Found {address[:4]}",
                allocation_usd=allocation_usd, mirror_mode=mirror_mode,
                note=(f"Found by the finder on "
                      f"{store.now()} from the {candidate['source']} stream; "
                      f"${candidate['realized_profit']:,.0f} realised over "
                      f"{candidate['period']} at {candidate['roi'] * 100:.0f}% ROI."))
    conn.execute("UPDATE candidates SET status = 'added' WHERE address = ?",
                 (address.strip(),))


def screen_all(conn: sqlite3.Connection, s: Any, max_batches: int = 20) -> dict:
    """Keep screening until nothing is left unscreened.

    One batched call prices up to 100 wallets, so a sweep that finds 600
    candidates costs six calls to price - the screening is never the slow part.
    """
    totals = {"screened": 0, "shortlisted": 0, "rejected": 0, "pending": 0}
    for _ in range(max_batches):
        try:
            batch = screen(conn, s, batch=100)
        except MemeSolError:
            # Out of rate budget, or GMGN refused. Everything not yet screened
            # keeps its 'new' status and is picked up by the next sweep, so a
            # cut-short sweep loses nothing but time.
            break
        if not batch["screened"]:
            break
        for key in ("screened", "shortlisted", "rejected"):
            totals[key] += batch[key]
    totals["pending"] = counts(conn)["new"]
    return totals


def sweep(conn: sqlite3.Connection, s: Any) -> dict:
    """The whole thing. What the FIND button runs.

    Streams first because they are one call each and return instantly, then the
    trending-token mining, which is where the depth comes from and where the
    time goes.
    """
    streams = harvest(conn)
    queued = queue_trending(conn, s)
    screened = screen_all(conn, s, max_batches=3)
    return {
        "new": streams["new"],
        "queued_tokens": queued["queued"],
        "calls": streams["calls"] + queued["calls"],
        **screened,
        "queue": queue_state(conn),
        "counts": counts(conn),
    }
