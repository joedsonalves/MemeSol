"""The dashboard: one page, a JSON endpoint, and the buttons that sell.

`http.server` and no framework, no build step, no bundle. The dashboard must
never be the reason the bot stops trading, so it is a separate process that
only reads the database - except for the four things it is allowed to change:
sell a position, edit a setting, add or pause a target.

It binds to localhost. A trading dashboard on `0.0.0.0` is someone else's sell
button.

    python -m sol.web        # http://127.0.0.1:8600
"""

from __future__ import annotations

import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import (budget, cash, chains, config, exits, find, gmgn, mimic, mirror, orders,
               positions, settings, sizing, store, tags, trade, verify, wallets)
from .errors import MemeSolError

_lock = threading.Lock()


# --- what the page is told ----------------------------------------------

def latest_holdings(conn: sqlite3.Connection, address: str) -> list[dict]:
    """The most recent snapshot only - one row per token, never a history dump."""
    newest = store.row(
        conn, "SELECT MAX(snapshot_at) AS at FROM target_holdings WHERE address = ?",
        (address,))
    if not newest or not newest["at"]:
        return []
    return store.rows(
        conn,
        "SELECT * FROM target_holdings WHERE address = ? AND snapshot_at = ? "
        "ORDER BY usd_value DESC", (address, newest["at"]))


def latest_stats(conn: sqlite3.Connection, address: str) -> dict:
    row = store.row(
        conn,
        "SELECT * FROM target_stats WHERE address = ? "
        "ORDER BY snapshot_at DESC, id DESC LIMIT 1", (address,))
    return row or {}


#: What each filter button means in SQL. Transfers are grouped because the
#: question is always "trades or not trades" - on a wallet collecting fee-share
#: drips every fifteen minutes, transfers bury everything else.
FLOW_KINDS = {
    "all": (),
    "trades": ("buy", "sell"),
    "buy": ("buy",),
    "sell": ("sell",),
    "transfer": ("transferIn", "transferOut"),
}


def flow(conn: sqlite3.Connection, address: str, kind: str = "all",
         limit: int = 25, offset: int = 0) -> dict:
    """A page of a target's activity, filtered by kind.

    Paged rather than capped: the table only ever showed the newest 25 rows,
    and a wallet receiving a fee-share drip every fifteen minutes fills those
    25 rows with transfers before a single trade appears.
    """
    kinds = FLOW_KINDS.get(kind, ())
    where, args = "address = ?", [address]
    if kinds:
        where += f" AND event_type IN ({', '.join('?' for _ in kinds)})"
        args += list(kinds)
    limit = max(1, min(int(limit), 200))
    rows = store.rows(
        conn,
        f"SELECT * FROM target_activity WHERE {where} "
        f"ORDER BY timestamp DESC LIMIT ? OFFSET ?",
        (*args, limit + 1, int(offset)))
    page = rows[:limit]
    verdicts(conn, address, page)
    return {
        "rows": page,
        "more": len(rows) > limit,
        "kind": kind,
        "offset": int(offset),
    }


#: How long after a trade was seen my copy of its buy can still be opening.
SAME_BATCH_SEC = 60


def verdicts(conn: sqlite3.Connection, address: str, rows: list[dict]) -> None:
    """Say, on each of the target's trades, what I did about it.

    The flow table listed what the target did and nothing about the bot, so
    "is it following?" meant holding the refused-trades list - every target
    mixed, twenty rows deep - against this one by eye. Each row now carries
    `verdict` and `verdict_detail`, from what the book already records:

    - a buy that opened a position: `copied`, and which one;
    - anything refused: the reason, and the detail the skip log kept;
    - a sell while I held its token from this target: `followed` (or `my
      exits` under newest_buy, which does not copy sells);
    - a sell of something I never held from it: `not held`;
    - a buy into a position I already had and no refusal: `added`;
    - not looked at yet: `waiting` - or `paused`, which never will be.

    Keyed by transaction AND token: a token-for-token swap is two rows with
    one hash, and a refusal of its buy leg says nothing about its sell leg.
    """
    if not rows:
        return
    target = wallets.get(conn, address) or {}
    hashes = sorted({r["tx_hash"] for r in rows})
    marks = ", ".join("?" for _ in hashes)
    refused = {(s["tx_hash"], s["token_address"]): s for s in store.rows(
        conn, f"SELECT tx_hash, token_address, reason, detail FROM skips "
              f"WHERE address = ? AND tx_hash IN ({marks}) ORDER BY at, id",
        (address, *hashes))}
    opened = {p["source_tx_hash"]: p["id"] for p in store.rows(
        conn, f"SELECT id, source_tx_hash FROM positions WHERE source_address = ? "
              f"AND source_tx_hash IN ({marks})", (address, *hashes))}
    mine = store.rows(conn, "SELECT id, token_address, opened_at, closed_at "
                            "FROM positions WHERE source_address = ?", (address,))

    def held_then(row: dict) -> int | None:
        at = row["seen_at"]
        for p in mine:
            # A sell seen in the same batch as its buy waits a cycle for my
            # position to open (#105), so it is seen just before it exists.
            if (p["token_address"] == row["token_address"]
                    and p["opened_at"] <= at + SAME_BATCH_SEC
                    and (p["closed_at"] is None or p["closed_at"] >= at)):
                return p["id"]
        return None

    for row in rows:
        verdict, detail = "", ""
        skip = refused.get((row["tx_hash"], row["token_address"]))
        if row["event_type"] not in ("buy", "sell"):
            pass                                    # a transfer is not a trade
        elif row["event_type"] == "buy" and row["tx_hash"] in opened:
            verdict, detail = "copied", f"#{opened[row['tx_hash']]}"
        elif skip:
            verdict, detail = skip["reason"], skip["detail"]
        elif not row["handled"]:
            verdict = "waiting" if target.get("active") else "paused"
        elif (position := held_then(row)) is not None:
            if row["event_type"] == "buy":
                verdict = "added"
            else:
                verdict = ("my exits" if target.get("mirror_mode") == "newest_buy"
                           else "followed")
            detail = f"#{position}"
        elif row["event_type"] == "sell":
            verdict = "not held"
        else:
            verdict = "handled"
        row["verdict"], row["verdict_detail"] = verdict, detail


def flow_counts(conn: sqlite3.Connection, address: str) -> dict:
    counted = {r["event_type"]: r["n"] for r in store.rows(
        conn,
        "SELECT event_type, COUNT(*) AS n FROM target_activity "
        "WHERE address = ? GROUP BY event_type", (address,))}
    return {
        "all": sum(counted.values()),
        "trades": counted.get("buy", 0) + counted.get("sell", 0),
        "buy": counted.get("buy", 0),
        "sell": counted.get("sell", 0),
        "transfer": counted.get("transferIn", 0) + counted.get("transferOut", 0),
    }


#: Below this share of its volume in SOL, a target's card warns. It is the
#: line I picked targets by after Found CAcP turned out to trade a tokenized
#: Microsoft share against USDC and MSFTx - a display threshold, not a rule
#: that moves money.
SOL_SHARE_WARN = 80.0


def currency_mix(conn: sqlite3.Connection, address: str, days: int = 7) -> dict:
    """What a target paid with, by volume, over its chain-read trades.

    SOL, a stablecoin, or another token (a token-for-token swap). Measured
    from the chain rows that carry their quote, so it covers only trades read
    since the quote was recorded and fills in as the target trades.
    """
    rows = store.rows(
        conn,
        "SELECT quote, cost_usd, tx_hash FROM target_activity WHERE address = ? "
        "AND launchpad = 'chain' AND quote != '' AND event_type IN ('buy', 'sell') "
        "AND timestamp >= ?", (address, store.now() - days * 86400))
    volume = {"sol": 0.0, "stable": 0.0, "token": 0.0}
    trades: set[str] = set()
    for row in rows:
        # The chain's own currency - SOL, or ETH on Robinhood - counts as the
        # "paid in" share; a stable is a stable on either chain (ADR 006).
        kind = ("sol" if row["quote"] in ("SOL", "ETH")
                else "stable" if row["quote"] in ("USDC", "USDT", "USDG") else "token")
        volume[kind] += float(row["cost_usd"] or 0)
        trades.add(row["tx_hash"])
    total = sum(volume.values())
    share = {k: (v / total * 100 if total else None) for k, v in volume.items()}
    return {"trades": len(trades), "days": days, "sol_pct": share["sol"],
            "stable_pct": share["stable"], "token_pct": share["token"],
            "warn": bool(total) and share["sol"] < SOL_SHARE_WARN,
            "warn_below": SOL_SHARE_WARN}


def target_view(conn: sqlite3.Connection, target: dict) -> dict:
    holdings = latest_holdings(conn, target["address"])
    stats = latest_stats(conn, target["address"])
    return {
        **target,
        "stats": stats,
        "holdings": holdings,
        "totals": {
            "tokens": len(holdings),
            "value": sum(h["usd_value"] for h in holdings),
            "unrealized": sum(h["unrealized_profit"] for h in holdings),
            "realized": sum(h["realized_profit"] for h in holdings),
            "buys": sum(h["buys"] for h in holdings),
            "sells": sum(h["sells"] for h in holdings),
            "transfer_ins": sum(h["transfer_ins"] for h in holdings),
            "transfer_outs": sum(h["transfer_outs"] for h in holdings),
        },
        "flow": flow(conn, target["address"], "trades", 25),
        "flow_counts": flow_counts(conn, target["address"]),
        "modes": list(wallets.MODES),
        "mode_help": dict(wallets.MODE_HELP),
        "verification": verify.latest(conn, target["address"]),
        "currency": currency_mix(conn, target["address"]),
    }


#: A target with no trade for longer than this is quiet: nothing it does is
#: going to become an entry. A display threshold, not a rule that moves money.
QUIET_AFTER_SEC = 86400


def following(conn: sqlite3.Connection, targets: list[dict]) -> list[dict]:
    """Per target: is its chain being read, is it trading, and what became of it.

    Four entries in two days, and the page could not say whether the bot was
    not following or the targets were not buying. Both look like an empty
    positions table. This is the answer in one row per target: when its
    wallet was last read and whether that read got stuck, when it last traded,
    what it did in the last day, and what I did about each of those trades -
    copied, followed out, or refused and why.
    """
    now = store.now()
    day = now - 86400
    out: list[dict] = []
    for target in targets:
        address = target["address"]
        last = store.row(
            conn, "SELECT MAX(timestamp) AS at FROM target_activity WHERE address = ? "
                  "AND event_type IN ('buy', 'sell')", (address,))["at"]
        seen = {r["event_type"]: r["n"] for r in store.rows(
            conn, "SELECT event_type, COUNT(*) AS n FROM target_activity "
                  "WHERE address = ? AND event_type IN ('buy', 'sell') "
                  "AND timestamp >= ? GROUP BY event_type", (address, day))}
        entries = store.row(
            conn, "SELECT COUNT(*) AS all_time, "
                  "COALESCE(SUM(opened_at >= ?), 0) AS day FROM positions "
                  "WHERE source_address = ?", (day, address))
        # A copied sell closes with the target's reason on it: target_sold,
        # target_exited or target_bag_too_big. My own exits carry theirs.
        exits = store.row(
            conn, "SELECT COUNT(*) AS n FROM position_events e JOIN positions p "
                  "ON p.id = e.position_id WHERE p.source_address = ? "
                  "AND e.kind = 'sold' AND e.at >= ? AND e.detail LIKE '%target_%'",
            (address, day))["n"]
        refused = store.rows(
            conn, "SELECT reason, COUNT(*) AS n FROM skips WHERE address = ? "
                  "AND at >= ? GROUP BY reason ORDER BY n DESC", (address, day))
        holding = store.row(
            conn, "SELECT COUNT(*) AS n FROM positions WHERE source_address = ? "
                  "AND state IN ('open', 'trailing')", (address,))["n"]
        out.append({
            "address": address,
            "chain": target.get("chain") or chains.DEFAULT,
            "label": target.get("label") or address[:6],
            "active": bool(target.get("active")),
            "mode": target.get("mirror_mode") or "",
            "watched": bool(target.get("active")) or holding > 0,
            "read_at": target.get("chain_read_at"),
            "note": target.get("chain_note") or "",
            "last_trade": last,
            "quiet": not last or now - last > QUIET_AFTER_SEC,
            "buys": seen.get("buy", 0),
            "sells": seen.get("sell", 0),
            "entries_day": entries["day"],
            "entries_all": entries["all_time"],
            "exits_day": exits,
            "refused": refused,
            "holding": holding,
        })
    return out


def target_bag_pct(conn: sqlite3.Connection, position: dict) -> float | None:
    """What the source target still holds of this token, as % of liquidity.

    The balance is the one the chain gave after its last trade in the token -
    exact - or GMGN's latest holdings snapshot when no chain row exists. None
    when either number is missing.
    """
    source, token = position.get("source_address"), position.get("token_address")
    liquidity = position.get("last_liquidity") or 0
    if not source or not token or liquidity <= 0:
        return None
    row = store.row(
        conn,
        "SELECT balance_after AS balance FROM target_activity WHERE address = ? "
        "AND token_address = ? AND balance_after IS NOT NULL "
        "AND event_type IN ('buy', 'sell') ORDER BY timestamp DESC LIMIT 1",
        (source, token)) or store.row(
        conn,
        "SELECT balance FROM target_holdings WHERE address = ? AND token_address = ? "
        "ORDER BY snapshot_at DESC LIMIT 1", (source, token))
    if not row or row["balance"] is None:
        return None
    return float(row["balance"]) * float(position.get("price_now") or 0) / liquidity * 100


def state(conn: sqlite3.Connection) -> dict:
    s = settings.load(conn)
    all_targets = wallets.all_targets(conn)
    live, why = trade.live_allowed(s)
    open_rows = [positions.mark(conn, p) for p in positions.open_positions(conn)]
    for row in open_rows:
        row["trailing_floor"] = (
            row["peak_price"] * (1 - s.trailing_pct / 100)
            if row["state"] == "trailing" and s.trailing_pct else 0.0)
        row["timestop_left_sec"] = (
            max(0, int(s.timestop_min * 60 - row["age_sec"])) if s.timestop_min else 0)
        row["envelope"] = mimic.envelope(conn, row)
        source = wallets.get(conn, row["source_address"] or "") or {}
        row["target_bag_pct"] = target_bag_pct(conn, row)
        # The big-bag rule is a tag beside the name, not more words in the
        # line under it: that line does not wrap in a table cell, and the
        # sentence pushed the sell buttons off the right edge of the page.
        row["bag_note"] = exits.bag_note(s, source.get("mirror_mode", ""),
                                         row["target_bag_pct"])
        row["watching"] = exits.watching(
            row, s, mode=source.get("mirror_mode", ""),
            source=source.get("label") or (row["source_address"] or "")[:6],
            paused=bool(source) and not source.get("active", 1))
    return {
        # The universal bankroll and the book per chain (ADR 006).
        "capital": {**cash.positions_capital(conn, s),
                    "started_at": float(s.bankroll_usd)},
        "chains": [{"id": c.id, "name": c.name, "native": c.native,
                    "active": chains.active(s, c.id), "explorer_token": c.explorer_token,
                    "explorer_address": c.explorer_address}
                   for c in chains.CHAINS.values()],
        "live": live,
        "mode_reason": why,
        "targets": [target_view(conn, t) for t in all_targets],
        "following": following(conn, all_targets),
        "positions": open_rows,
        "closed": store.rows(
            conn,
            "SELECT * FROM positions WHERE state = 'closed' "
            "ORDER BY closed_at DESC LIMIT 20"),
        "skips": mirror.recent_skips(conn, 20),
        "rules": exits.describe(s),
        "warnings": exits.warnings(s, all_targets) + [
            f"A live {o['kind']} order ({o['order_id']}) never got a final answer from "
            f"GMGN. Check the wallet on gmgn.ai: if it went through, the position "
            f"is not in this book." for o in orders.unresolved(conn)]
            + [w for w in [cash.live_warning(conn, s)] if w],
        "settings": s.as_dict(),
        "fields": settings.describe(),
        "groups": list(settings.GROUPS),
        "sizing": sizing.describe(conn, s),
        "tag_glossary": tags.glossary(),
        "find": {
            "shortlist": [{**c, "verification": verify.latest(conn, c["address"])}
                          for c in find.shortlist(conn, limit=150,
                                                  rank_by=s.find_rank_by)],
            "rank_by": s.find_rank_by,
            "chain": config.CHAIN,
            "copied_chains": list(chains.CHAINS),
            "moonshot_x": float(s.find_moonshot_x or 10),
            "profile": find.profile_state(conn),
            "rejected": find.rejected(conn),
            "counts": find.counts(conn),
            "queue": find.queue_state(conn),
            "running": _sweeping,
        },
        "api": {**store.call_usage(conn), "plan": s.gmgn_plan,
                "budget_headroom": budget.headroom(),
                "hourly_limit": int(s.max_calls_per_hour or 0),
                "cooldown": gmgn.cooldown_remaining()},
        "heartbeat": store.row(conn, "SELECT * FROM heartbeat WHERE id = 1") or {},
        "now": store.now(),
    }


# --- the page ------------------------------------------------------------

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>MemeSol</title>
<style>
  :root {
    color-scheme: light;
    --bg:#f5f6f8; --card:#fff; --line:#e4e7ec; --text:#141922; --dim:#6b7583;
    --up:#0f7a45; --down:#c0392b; --warn:#b26a00; --accent:#6d3bd6; --accent-soft:#f1ecfd;
    --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  html[data-theme="dark"] {
    color-scheme: dark;
    --bg:#0d1117; --card:#151b23; --line:#262d38; --text:#e6edf3; --dim:#8b949e;
    --up:#3fb950; --down:#f85149; --warn:#d29922; --accent:#a371f7; --accent-soft:#1d1a2e;
  }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--text);
         font:13px/1.5 var(--mono); }
  .wrap { max-width:1280px; margin:0 auto; padding:20px 16px 72px; }
  header { display:flex; align-items:center; gap:12px; flex-wrap:wrap; margin-bottom:14px; }
  h1 { font-size:18px; margin:0; letter-spacing:.06em; }
  h1 span { color:var(--accent); }
  h2 { font-size:13px; margin:26px 0 10px; letter-spacing:.1em; text-transform:uppercase;
       color:var(--dim); font-weight:600; }
  .grow { flex:1; }
  button { font:inherit; cursor:pointer; border:1px solid var(--line);
           background:var(--card); color:var(--text); border-radius:7px;
           padding:5px 10px; }
  button:hover { border-color:var(--accent); }
  button.sell { border-color:var(--down); color:var(--down); font-weight:600; }
  button.sell:hover { background:var(--down); color:#fff; }
  button.ghost { color:var(--dim); padding:4px 7px; font-size:11px; }
  a.btn { display:inline-block; text-decoration:none; border:1px solid var(--line);
          border-radius:7px; padding:4px 8px; font-size:11px; color:var(--dim); }
  a.btn:hover { border-color:var(--accent); color:var(--accent); }
  a.tlink { display:inline-block; text-decoration:none; border:1px solid var(--line);
            border-radius:5px; padding:0 5px; margin-left:5px; font-size:10px;
            color:var(--dim); font-weight:400; vertical-align:1px; }
  a.tlink:hover { border-color:var(--accent); color:var(--accent); }
  button[disabled] { opacity:.55; cursor:default; }
  button.ghost.on { color:var(--accent); border-color:var(--accent);
                    background:var(--accent-soft); }
  .pill { border-radius:999px; padding:3px 10px; font-size:11px; border:1px solid var(--line);
          letter-spacing:.04em; }
  .pill.live { background:var(--down); color:#fff; border-color:var(--down); }
  .pill.paper { background:var(--accent-soft); color:var(--accent); border-color:transparent; }
  .cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:11px; padding:12px 14px; }
  .card .k { color:var(--dim); font-size:11px; letter-spacing:.06em; text-transform:uppercase; }
  .card .v { font-size:19px; margin-top:4px; font-variant-numeric:tabular-nums; }
  table { width:100%; border-collapse:collapse; background:var(--card);
          border:1px solid var(--line); border-radius:11px; overflow:hidden; }
  th, td { text-align:right; padding:8px 10px; border-bottom:1px solid var(--line);
           font-variant-numeric:tabular-nums; white-space:nowrap; }
  th:first-child, td:first-child { text-align:left; }
  th { color:var(--dim); font-weight:600; font-size:11px; letter-spacing:.06em;
       text-transform:uppercase; }
  tr:last-child td { border-bottom:none; }
  tbody tr:hover { background:var(--accent-soft); }
  .up { color:var(--up); } .down { color:var(--down); } .dim { color:var(--dim); }
  .warn { color:var(--warn); }
  .tag { font-size:10px; border:1px solid var(--line); border-radius:5px; padding:1px 5px;
         color:var(--dim); margin-left:6px; }
  .chip { display:inline-flex; align-items:center; font-size:10px; border-radius:5px;
          padding:1px 4px 1px 6px; border:1px solid var(--line); margin:0 3px 3px 0;
          white-space:nowrap; }
  .chip.up { border-color:var(--up); color:var(--up); }
  .chip.down { border-color:var(--down); color:var(--down); }
  .chip .info { width:12px; height:12px; margin-left:3px; border:none; }
  .tag.armed { color:var(--accent); border-color:var(--accent); }
  .tag.warn { color:var(--warn); border-color:var(--warn); cursor:help; }
  /* The line under a token is prose; it wraps rather than widening the column. */
  td .sub { white-space:normal; max-width:340px; font-size:11px; line-height:1.35;
            margin-top:3px; }
  /* Sell buttons stay on one line; a squeezed table used to stack them. */
  td.actions { white-space:nowrap; }
  td.actions button { margin-left:4px; }
  .scroll { overflow-x:auto; }
  form.settings { display:grid; grid-template-columns:repeat(auto-fit,minmax(230px,1fr));
                  gap:12px; }
  .field { background:var(--card); border:1px solid var(--line); border-radius:9px; padding:10px 12px; }
  .field label { display:block; font-size:11px; color:var(--dim); text-transform:uppercase;
                 letter-spacing:.06em; margin-bottom:5px; }
  .field select { width:100%; font:inherit; padding:5px 7px; border-radius:6px;
                  border:1px solid var(--line); background:var(--bg); color:var(--text); }
  .field label { display:flex; align-items:center; }
  .field input[type=text], .field input[type=number] {
      width:100%; font:inherit; padding:5px 7px; border-radius:6px;
      border:1px solid var(--line); background:var(--bg); color:var(--text); }
  .field .help, .help { font-size:11px; color:var(--dim); margin-top:5px; line-height:1.5; }
  .help b { color:var(--text); font-weight:600; }
  .field .off { color:var(--warn); }
  .row { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
  .empty { color:var(--dim); padding:14px; background:var(--card);
           border:1px dashed var(--line); border-radius:11px; }
  .bar { height:5px; border-radius:3px; background:var(--line); overflow:hidden; margin-top:7px; }
  .bar > i { display:block; height:100%; background:var(--accent); }
  .info { display:inline-flex; width:15px; height:15px; border-radius:50%;
          border:1px solid var(--line); color:var(--dim); font-size:10px;
          font-style:italic; align-items:center; justify-content:center;
          cursor:help; position:relative; vertical-align:middle; margin-left:5px;
          flex:none; }
  .info:hover { border-color:var(--accent); color:var(--accent); }
  .info .tip { display:none; position:absolute; bottom:135%; left:-8px;
               width:290px; max-width:70vw; background:var(--card);
               border:1px solid var(--accent); border-radius:9px;
               padding:9px 11px; font-size:11px; font-style:normal;
               line-height:1.55; color:var(--text); text-align:left; z-index:60;
               box-shadow:0 10px 28px rgba(0,0,0,.22); white-space:normal; }
  .info:hover .tip { display:block; }
  .info.right .tip { left:auto; right:-8px; }
  /* The verified seal. Gradient rather than a flat colour because it has to
     read as a badge at 16px, next to a label, without a caption. */
  .seal { display:inline-flex; width:17px; height:17px; border-radius:50%;
          align-items:center; justify-content:center; color:#fff; font-size:10px;
          font-weight:700; margin-left:6px; vertical-align:middle; flex:none;
          cursor:help; position:relative;
          background:linear-gradient(135deg,#ff4ecd 0%,#a855f7 55%,#6d3bd6 100%);
          box-shadow:0 0 0 2px var(--card), 0 2px 8px rgba(168,85,247,.45); }
  .seal.caution { background:linear-gradient(135deg,#f59e0b,#b26a00);
                  box-shadow:0 0 0 2px var(--card); }
  .seal.fail { background:linear-gradient(135deg,#f87171,#c0392b);
               box-shadow:0 0 0 2px var(--card); }
  .seal .tip { display:none; position:absolute; top:135%; left:-8px; width:330px;
               max-width:78vw; background:var(--card); border:1px solid var(--accent);
               border-radius:10px; padding:10px 12px; font-size:11px; font-weight:400;
               line-height:1.55; color:var(--text); text-align:left; z-index:70;
               box-shadow:0 10px 28px rgba(0,0,0,.22); }
  .seal:hover .tip { display:block; }
  .verdict { font-size:11px; letter-spacing:.04em; }
  .spin { display:inline-block; width:11px; height:11px; border-radius:50%;
          border:2px solid var(--line); border-top-color:var(--accent);
          animation:spin .8s linear infinite; margin-right:6px; vertical-align:-1px; }
  @keyframes spin { to { transform:rotate(360deg); } }
  /* The verdict is far too long for a hover bubble - and a bubble inside a
     horizontally scrolling table gets clipped by the scroll container, which
     is exactly how it ended up unreadable. It opens as a panel instead. */
  #modal { position:fixed; inset:0; background:rgba(10,12,18,.55); z-index:200;
           display:none; align-items:flex-start; justify-content:center;
           padding:40px 16px; overflow-y:auto; }
  #modal.on { display:flex; }
  #modal .sheet { background:var(--card); border:1px solid var(--line);
                  border-radius:13px; max-width:660px; width:100%;
                  padding:20px 22px; box-shadow:0 24px 60px rgba(0,0,0,.35); }
  #modal h3 { margin:0 0 4px; font-size:15px; }
  #modal .close { float:right; }
  #modal .block { margin-top:14px; }
  #modal .block .k { margin-bottom:6px; }
  #modal ul { margin:0; padding-left:18px; }
  #modal li { margin-bottom:6px; line-height:1.55; }
  th.sortable { cursor:pointer; user-select:none; }
  th.sortable:hover { color:var(--accent); }
  th.sorted { color:var(--accent); }
  .filters { display:flex; gap:6px; flex-wrap:wrap; align-items:center; }
  .warn-box { background:var(--card); border:1px solid var(--warn);
              border-left:4px solid var(--warn); border-radius:9px;
              padding:11px 14px; margin-bottom:12px; }
  .warn-box b { color:var(--warn); }
  #toast { position:fixed; right:16px; bottom:16px; background:var(--card);
           border:1px solid var(--accent); border-radius:9px; padding:9px 13px;
           opacity:0; transition:opacity .2s; max-width:340px; }
  #toast.on { opacity:1; }
  @media (max-width:640px){ .wrap{padding:14px 12px 60px} h1{font-size:16px} }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>Meme<span>Sol</span></h1>
    <span id="mode" class="pill paper">paper</span>
    <span id="beat" class="dim"></span>
    <span class="grow"></span>
    <button class="ghost" onclick="toggleTheme()">theme</button>
    <button class="ghost" onclick="load()">refresh</button>
  </header>

  <div id="warnings"></div>

  <div class="cards" id="capital"></div>

  <div id="sizing"></div>

  <div id="api"></div>

  <h2>My positions</h2>
  <div id="positions"></div>

  <h2>Following</h2>
  <div id="following"></div>

  <h2>Exit rules</h2>
  <div class="scroll"><table id="rules"></table></div>
  <div class="dim" style="font-size:11px;margin-top:6px">Every one of these is a
    setting: change it in <b>Settings</b> below, group <b>Exit</b>. 0 switches it off.</div>

  <h2>Targets</h2>
  <div id="targets"></div>

  <h2>Settings</h2>
  <div id="settings"></div>

  <h2>Find <span id="find-count" class="dim"></span></h2>
  <div id="find"></div>

  <h2>Refused trades</h2>
  <div id="skips"></div>

  <h2>Closed positions</h2>
  <div id="closed"></div>
</div>
<div id="modal" onclick="if(event.target===this)closeModal()"><div class="sheet" id="modal-body"></div></div>
<div id="toast"></div>

<script>
const $ = (id) => document.getElementById(id);
let S = null;

const usd = (v, d = 2) => (v < 0 ? "-$" : "$") + Math.abs(Number(v) || 0)
    .toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const pct = (v) => (Number(v) >= 0 ? "+" : "") + (Number(v) || 0).toFixed(1) + "%";
const sign = (v) => Number(v) > 0 ? "up" : Number(v) < 0 ? "down" : "dim";
const qty = (v) => {
  v = Number(v) || 0;
  if (v >= 1e9) return (v / 1e9).toFixed(2) + "B";
  if (v >= 1e6) return (v / 1e6).toFixed(2) + "M";
  if (v >= 1e3) return (v / 1e3).toFixed(2) + "K";
  return v.toFixed(v < 1 ? 6 : 2);
};
const ago = (t) => {
  if (!t) return "-";
  const s = Math.max(0, S.now - t);
  if (s < 60) return s + "s";
  if (s < 3600) return Math.floor(s / 60) + "m";
  if (s < 86400) return Math.floor(s / 3600) + "h";
  return Math.floor(s / 86400) + "d";
};
const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g,
    c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const short = (a) => a ? a.slice(0, 4) + "…" + a.slice(-4) : "-";

// Every token gets the same two doors wherever it appears: its chart on GMGN,
// and its contract on Solscan. The title carries the full address, so a
// hover is enough to check which of two same-named tokens this one is.
// Each chain has its own GMGN page and its own explorer (ADR 006).
function chainOf(id) {
  return (S.chains || []).find(c => c.id === (id || "sol")) || { id: "sol", name: "Solana",
    native: "SOL", explorer_token: "https://solscan.io/token/{address}" };
}
function chainTag(id) {
  return (id && id !== "sol") ? '<span class="tag">' + esc(chainOf(id).name) + '</span>' : '';
}
function tokenLinks(mint, chain) {
  if (!mint) return "";
  const c = chainOf(chain);
  const m = encodeURIComponent(mint);
  return '<a class="tlink" href="https://gmgn.ai/' + c.id + '/token/' + m + '" target="_blank" '
      + 'rel="noopener noreferrer" title="Chart on GMGN">chart \u2197</a>'
    + '<a class="tlink" href="' + esc(c.explorer_token.replace("{address}", m)) + '" target="_blank" '
      + 'rel="noopener noreferrer" title="Contract ' + esc(mint) + ' on ' + esc(c.name)
      + '\'s explorer">contract \u2197</a>';
}

// Every setting and control gets one of these. 26 fields with their help text
// permanently on screen is a wall nobody reads; the same text behind a hover
// is there at the moment the question is actually being asked.
function info(text, align) {
  return '<span class="info' + (align === 'right' ? ' right' : '') + '">i'
    + '<span class="tip">' + esc(text) + '</span></span>';
}

// Inside a scrolling table a styled bubble gets clipped, so anything in a cell
// uses the browser's own tooltip - it never clips and never overlaps a row.
function hint(text) {
  return '<span class="info" title="' + esc(text) + '">i</span>';
}

function openModal(html) {
  $("modal-body").innerHTML = html;
  $("modal").classList.add("on");
}
function closeModal() { $("modal").classList.remove("on"); }
document.addEventListener("keydown", e => { if (e.key === "Escape") closeModal(); });

function toast(message) {
  const el = $("toast");
  el.textContent = message;
  el.classList.add("on");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove("on"), 3200);
}

function toggleTheme() {
  const dark = document.documentElement.getAttribute("data-theme") === "dark";
  document.documentElement.setAttribute("data-theme", dark ? "light" : "dark");
  try { localStorage.setItem("memesol-theme", dark ? "light" : "dark"); } catch (e) {}
}
try {
  const saved = localStorage.getItem("memesol-theme");
  if (saved) document.documentElement.setAttribute("data-theme", saved);
  else if (matchMedia("(prefers-color-scheme: dark)").matches)
    document.documentElement.setAttribute("data-theme", "dark");
} catch (e) {}

async function post(path, body) {
  const response = await fetch(path, {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok || data.error) throw new Error(data.error || ("HTTP " + response.status));
  return data;
}

async function sell(id, percent, symbol) {
  const what = percent === 100 ? "all of" : percent + "% of";
  if (!confirm("Sell " + what + " " + symbol + "?")) return;
  try {
    await post("/api/sell", { position_id: id, percent });
    toast("Sold " + what + " " + symbol);
    load();
  } catch (e) { toast("Could not sell: " + e.message); }
}

function renderCapital() {
  const c = S.capital;
  $("mode").className = "pill " + (S.live ? "live" : "paper");
  $("mode").textContent = S.live ? "LIVE" : "paper";
  $("mode").title = S.mode_reason || "";
  const beat = S.heartbeat || {};
  $("beat").innerHTML = beat.last_cycle
    ? "cycle " + ago(beat.last_cycle) + " ago · " + (beat.cycles || 0) + " total"
      + (beat.last_error ? ' <span class="down">· ' + esc(beat.last_error.slice(0, 90)) + "</span>" : "")
    : '<span class="warn">the runner has not completed a cycle yet</span>';

  const deployedPct = c.bankroll ? Math.min(100, c.deployed / c.bankroll * 100) : 0;
  $("capital").innerHTML = [
    ['Universal bankroll', usd(c.bankroll, 0),
     '<div class="dim" style="font-size:11px">started at ' + usd(c.started_at || 0, 0)
       + ' \u00b7 the base of the compounding</div>'],
    ['Deployed', usd(c.deployed), '<div class="bar"><i style="width:' + deployedPct + '%"></i></div>'],
    ['Free', usd(c.free), ''],
    ['Open value', usd(c.open_value), ''],
    ['Unrealized', '<span class="' + sign(c.unrealized) + '">' + usd(c.unrealized) + '</span>', ''],
    ['Realized', '<span class="' + sign(c.realized_total) + '">' + usd(c.realized_total) + '</span>', ''],
    ['Fees paid', usd(c.fees_total || 0), '<div class="dim" style="font-size:11px">already inside the P&amp;L</div>'],
    ['Spent 24h', usd(c.spent_24h), ''],
    ['Open', c.open_count, ''],
  ].concat(
    // Money pays only on the chain it is on: one card per chain, with the
    // floor the rebalancer keeps on Robinhood (ADR 006).
    Object.entries(c.chains || {}).map(([id, b]) => {
      const floor = id === "robinhood" && c.floor_pct ? c.bankroll * c.floor_pct / 100 : 0;
      return ['Cash on ' + chainOf(id).name,
        '<span class="' + (floor && b.cash < floor ? 'warn' : '') + '">' + usd(b.cash) + '</span>',
        '<div class="dim" style="font-size:11px">' + usd(b.deployed) + ' deployed'
          + (floor ? ' · floor ' + usd(floor, 0) + ' (' + c.floor_pct + '%)' : '')
          + (chainOf(id).active === false ? ' · paused' : '') + '</div>'];
    })
  ).map(([k, v, extra]) =>
    '<div class="card"><div class="k">' + k + '</div><div class="v">' + v + '</div>' + extra + '</div>'
  ).join("");
}

function renderWarnings() {
  $("warnings").innerHTML = (S.warnings || []).map(w =>
    '<div class="warn-box"><b>&#9888; Check this</b><div style="margin-top:4px">'
    + esc(w) + '</div></div>').join("");
}

function renderSizing() {
  const z = S.sizing || {};
  const grew = z.effective_bankroll - z.started_at;
  $("sizing").innerHTML = '<div class="card" style="margin-top:10px"><div class="row">'
    + '<span class="k">Next stake</span>'
    + '<b style="font-size:17px">' + usd(z.next_stake) + '</b>'
    + '<span class="dim">' + esc(z.basis) + '</span>'
    + (z.limited_by ? '<span class="warn">limited by ' + esc(z.limited_by) + '</span>' : '')
    + '<span class="grow"></span>'
    + (z.compounding
        ? '<span class="dim">compounding on ' + usd(z.effective_bankroll, 0)
          + ' <span class="' + sign(grew) + '">(' + (grew >= 0 ? '+' : '') + usd(grew, 0)
          + ')</span></span>'
        : '<span class="dim">flat sizing</span>')
    + (z.ceiling ? '<span class="tag">ceiling ' + usd(z.ceiling, 0) + '</span>' : '')
    + '</div></div>';
}

function renderApi() {
  const a = S.api || {};
  const day = a.day || {}, hour = a.hour || {}, total = a.total || {};
  const tip = "GMGN's limit is a leaky bucket measured per second, not per day - "
    + "on the free plan, 5 weight units per second with a burst of 5. There is no "
    + "published daily cap. What a day's count tells me is whether my polling "
    + "cadence is sane, and the rate-limited count tells me whether the local "
    + "budget is doing its job: every one of those is a five-minute ban that "
    + "every retry would have extended. Routes cost 2-3 weight each; one full "
    + "read of a target costs about 8.";
  $("api").innerHTML = '<div class="card" style="margin-top:10px"><div class="row">'
    + '<span class="k">GMGN</span>' + info(tip)
    + '<span class="tag">' + esc(a.plan || 'free') + ' plan</span>'
    + '<span class="' + (a.hourly_limit && hour.calls > a.hourly_limit * 0.8
        ? 'warn' : 'dim') + '">' + (hour.calls || 0) + ' calls this hour'
      + (a.hourly_limit ? ' of ' + a.hourly_limit : '')
      + ' \u00b7 ' + (day.calls || 0) + ' today \u00b7 '
      + (day.weight || 0) + ' weight</span>'
    + '<span class="grow"></span>'
    + (day.limited
        ? '<span class="down">' + day.limited + ' rate-limited today</span>'
        : '<span class="up">never rate-limited today</span>')
    + (total.limited ? '<span class="dim">' + total.limited + ' all time</span>' : '')
    + (a.cooldown ? '<span class="warn">cooling down ' + a.cooldown + 's</span>' : '')
    + '</div></div>';
}

function renderPositions() {
  if (!S.positions.length) {
    $("positions").innerHTML = '<div class="empty">No open positions. '
      + 'The bot opens one when a target buys something new.</div>';
    return;
  }
  const rows = S.positions.map(p => {
    const armed = p.state === "trailing";
    const exit = armed
      ? 'trailing from ' + Number(p.peak_price).toPrecision(4)
        + ' · floor ' + (p.trailing_floor ? Number(p.trailing_floor).toPrecision(4) : "off")
        + ' · ' + pct(-p.peak_drawdown_pct) + ' from peak'
      : (p.watching || '');
    const timestop = p.timestop_left_sec
      ? ' · time-stop in ' + Math.ceil(p.timestop_left_sec / 60) + 'm' : '';
    const env = p.envelope || {};
    const envelope = env.idle > 0
      ? ' · ' + usd(env.idle) + ' idle in the operation, ready for a copied re-buy'
      : '';
    return '<tr>'
      + '<td><b>' + esc(p.symbol || short(p.token_address)) + '</b>'
        + tokenLinks(p.token_address, p.chain) + chainTag(p.chain)
        + (armed ? '<span class="tag armed">trailing</span>' : '')
        + (p.paper ? '<span class="tag">paper</span>' : '')
        + (p.bag_note ? '<span class="tag warn" title="' + esc(p.bag_note) + '">'
            + 'all out on 1st sell</span>' : '')
        + (p.net_order_id ? '<span class="tag" title="GMGN holds a stop-loss for this '
            + 'position on its own servers (' + esc(p.net_order_id) + '), so it acts '
            + 'even with this PC off.">GMGN stop</span>' : '')
        + '<div class="dim sub">' + esc(exit) + esc(timestop) + esc(envelope) + '</div></td>'
      + '<td>' + qty(p.qty) + '</td>'
      + '<td>' + Number(p.entry_price).toPrecision(4) + '</td>'
      + '<td>' + Number(p.price_now).toPrecision(4) + '</td>'
      + '<td>' + usd(p.entry_cost_usd) + '</td>'
      + '<td>' + usd(p.value_usd) + '</td>'
      + '<td class="' + sign(p.pnl_usd) + '">' + usd(p.pnl_usd) + '</td>'
      + '<td class="' + sign(p.pnl_pct) + '">' + pct(p.pnl_pct) + '</td>'
      + '<td class="dim">' + usd(p.fees_usd || 0) + '</td>'
      + '<td class="dim">' + ago(p.opened_at) + '<div class="dim">'
        + (p.source_address ? 'from ' + short(p.source_address) : '') + '</div></td>'
      + '<td class="actions">'
        + [25, 50, 75].map(n => '<button class="ghost" onclick="sell(' + p.id + ',' + n
            + ',\'' + esc(p.symbol || 'this') + '\')">' + n + '%</button>').join("")
        + '<button class="sell" onclick="sell(' + p.id + ',100,\''
          + esc(p.symbol || 'this') + '\')">SELL</button>'
      + '</td></tr>';
  }).join("");
  $("positions").innerHTML = '<div class="scroll"><table><thead><tr>'
    + ['Token', 'Qty', 'Entry', 'Now', 'Cost', 'Value', 'P&L', 'P&L %', 'Fees', 'Age', '']
        .map(h => '<th>' + h + '</th>').join("")
    + '</tr></thead><tbody>' + rows + '</tbody></table></div>';
}

// An empty positions table means one of two things: the bot is not reading
// its targets, or its targets are not buying. Only this table tells them
// apart - one row per target: is its chain being read, when did it last
// trade, and what became of what it did in the last day.
function renderFollowing() {
  const rows = S.following || [];
  if (!rows.length) { $("following").innerHTML = ''; return; }
  const watched = rows.filter(f => f.watched);
  const trading = watched.filter(f => !f.quiet).length;
  const entries = rows.reduce((n, f) => n + f.entries_day, 0);
  const exits = rows.reduce((n, f) => n + f.exits_day, 0);
  const summary = 'Last 24h: ' + trading + ' of ' + watched.length + ' targets traded'
    + (watched.length - trading ? ', ' + (watched.length - trading) + ' quiet' : '')
    + ' · I copied ' + entries + ' entr' + (entries === 1 ? 'y' : 'ies')
    + ' and followed ' + exits + ' exit' + (exits === 1 ? '' : 's') + '.';
  const body = rows.map(f => {
    let chain;
    if (!f.watched) chain = '<span class="dim">not read - paused, nothing open</span>';
    else if (!f.read_at) chain = '<span class="warn">not read yet</span>';
    else chain = '<span class="' + (S.now - f.read_at > 120 ? 'down' : 'up') + '">read '
      + ago(f.read_at) + ' ago</span>'
      + (f.note ? '<div class="warn sub" title="' + esc(f.note) + '">'
          + esc(f.note.slice(0, 70)) + '</div>' : '');
    const last = f.last_trade
      ? '<span class="' + (f.quiet ? 'warn' : '') + '">' + ago(f.last_trade) + ' ago'
        + (f.quiet ? ' · quiet' : '') + '</span>'
      : '<span class="warn">no trade seen</span>';
    const refused = f.refused.length
      ? f.refused.map(r => esc(r.reason) + ' <b>' + r.n + '</b>').join(' · ')
      : '<span class="dim">-</span>';
    return '<tr>'
      + '<td><b title="' + esc(f.mode) + '">' + esc(f.label) + '</b>' + chainTag(f.chain)
        + (f.active ? '' : '<span class="tag warn">paused</span>') + '</td>'
      + '<td>' + chain + '</td>'
      + '<td>' + last + '</td>'
      + '<td>' + f.buys + ' / ' + f.sells + '</td>'
      + '<td>' + f.entries_day + ' in · ' + f.exits_day + ' out'
        + '<div class="dim sub">' + f.entries_all + ' in all time</div></td>'
      // The one cell that may wrap: a sentence in a cell that does not is how
      // the positions table once pushed its sell buttons off the page.
      + '<td class="dim" style="text-align:left;white-space:normal;min-width:180px">'
        + refused + '</td>'
      + '</tr>';
  }).join("");
  $("following").innerHTML = '<div class="dim" style="margin:-4px 0 8px">' + summary + '</div>'
    + '<div class="scroll"><table><thead><tr>'
    + ['Target', 'Chain', 'Last trade', '24h buys / sells', 'Copied 24h', 'Refused 24h']
        .map((h, i) => '<th' + (i === 5 ? ' style="text-align:left"' : '') + '>' + h + '</th>')
        .join("")
    + '</tr></thead><tbody>' + body + '</tbody></table></div>';
}

function renderRules() {
  $("rules").innerHTML = '<thead><tr><th>Rule</th><th>Setting</th><th>Note</th></tr></thead><tbody>'
    + S.rules.map(r => '<tr><td>' + esc(r.rule) + '</td><td class="'
        + (r.on ? '' : 'warn') + '">' + esc(r.value) + '</td><td class="dim">'
        + esc(r.note) + '</td></tr>').join("")
    + '</tbody></table>';
}

// What a target paid with, from the chain, over the last week. Warns under
// the line targets are picked by: a wallet that pays in USDC or swaps token
// for token is not the SOL memecoin trader this bot is built to follow.
function paidIn(c) {
  if (!c || !c.trades) return '<span class="dim" title="Measured from the chain as the '
    + 'target trades; nothing read yet since the quote was recorded.">measuring</span>';
  const tip = 'Last ' + c.days + ' days, ' + c.trades + ' trade(s) read off the chain: SOL '
    + Math.round(c.sol_pct) + '%, stablecoin ' + Math.round(c.stable_pct) + '%, '
    + 'token-for-token ' + Math.round(c.token_pct) + '% of volume. Targets are picked at '
    + Math.round(c.warn_below) + '% SOL or more.';
  return '<span class="' + (c.warn ? 'warn' : '') + '" title="' + esc(tip) + '">'
    + Math.round(c.sol_pct) + '%</span> <span class="dim" style="font-size:11px">'
    + c.trades + ' trade' + (c.trades === 1 ? '' : 's') + '</span>';
}

function renderTargets() {
  if (!S.targets.length) {
    $("targets").innerHTML = '<div class="empty">No targets yet.</div>' + targetForm();
    return;
  }
  $("targets").innerHTML = S.targets.map(t => {
    const st = t.stats || {}, tot = t.totals;
    const cards = [
      ['Realized ' + (st.period || ''), '<span class="' + sign(st.realized_profit) + '">'
        + usd(st.realized_profit || 0, 0) + '</span>'],
      ['P&L ratio', st.pnl ? pct(st.pnl * 100) : '-'],
      ['Win rate', st.winrate != null ? (st.winrate * 100).toFixed(0) + '%' : '-'],
      ['Buys / sells', (st.buys || 0) + ' / ' + (st.sells || 0)],
      ['Avg hold', st.avg_hold_sec ? (st.avg_hold_sec / 3600).toFixed(1) + 'h' : '-'],
      ['SOL left', st.native_balance ? Number(st.native_balance).toFixed(1) : '-'],
      ['Holding now', usd(tot.value, 0)],
      ['Unrealized', '<span class="' + sign(tot.unrealized) + '">' + usd(tot.unrealized, 0) + '</span>'],
      ['Paid in ' + chainOf(t.chain).native, paidIn(t.currency)],
    ].map(([k, v]) => '<div class="card"><div class="k">' + k + '</div><div class="v">'
        + v + '</div></div>').join("");

    const holdings = tot.tokens ? '<div class="scroll"><table><thead><tr>'
      + ['Token', 'Quantity held', 'Value', 'Cost', 'Realized', 'Unrealized', 'Total P&L',
         'Buys', 'Sells', 'Xfer in', 'Xfer out', 'Last']
          .map(h => '<th>' + h + '</th>').join("")
      + '</tr></thead><tbody>' + t.holdings.map(h => '<tr>'
        + '<td><b>' + esc(h.symbol || short(h.token_address)) + '</b>'
          + tokenLinks(h.token_address, t.chain)
          + (h.is_honeypot === 1 ? '<span class="tag down">honeypot</span>' : '')
          + (h.launchpad ? '<span class="tag">' + esc(h.launchpad) + '</span>' : '') + '</td>'
        + '<td>' + qty(h.balance) + '</td>'
        + '<td>' + usd(h.usd_value, 0) + '</td>'
        + '<td>' + usd(h.accu_cost, 0) + '</td>'
        + '<td class="' + sign(h.realized_profit) + '">' + usd(h.realized_profit, 0) + '</td>'
        + '<td class="' + sign(h.unrealized_profit) + '">' + usd(h.unrealized_profit, 0) + '</td>'
        + '<td class="' + sign(h.total_profit) + '">' + usd(h.total_profit, 0)
          + ' <span class="dim">' + (h.total_profit_pnl ? pct(h.total_profit_pnl * 100) : '') + '</span></td>'
        + '<td>' + h.buys + '</td><td>' + h.sells + '</td>'
        + '<td class="dim">' + h.transfer_ins + '</td><td class="dim">' + h.transfer_outs + '</td>'
        + '<td class="dim">' + ago(h.last_active_at) + '</td>'
        + '</tr>').join("") + '</tbody></table></div>'
      : '<div class="empty">No holdings snapshot yet - the runner has not read this target.</div>';

    const flow = '<div id="flow-' + t.address + '">' + flowInner(t.address) + '</div>';

    return '<div class="card" style="margin-bottom:16px">'
      + '<div class="row"><b>' + esc(t.label || short(t.address)) + '</b>' + chainTag(t.chain)
      + sealFor(t.verification, t.address)
      + '<span class="dim">' + esc(t.address) + '</span>'
      + info((t.modes || []).map(m => m.toUpperCase() + ' \u2014 '
          + ((t.mode_help || {})[m] || '')).join('\n\n'))
      + '<select onchange="setMode(&quot;' + t.address + '&quot;, this.value)" '
        + 'style="font:inherit;font-size:11px;padding:2px 6px;border-radius:6px;'
        + 'border:1px solid var(--line);background:var(--bg);color:var(--text)">'
        + (t.modes || []).map(m => '<option value="' + m + '"'
            + (m === t.mirror_mode ? ' selected' : '') + '>' + m + '</option>').join("")
        + '</select>'
      + (st.tags ? tagList(st.tags) : '')
      + (t.active ? '' : '<span class="tag warn">paused</span>')
      + '<span class="grow"></span>'
      + '<button class="ghost" onclick="pause(\'' + t.address + '\',' + (t.active ? 'false' : 'true')
        + ')">' + (t.active ? 'pause' : 'resume') + '</button>'
      + verifyLine(t)
      + '<button class="ghost" onclick="removeTarget(\'' + t.address + '\')">remove</button>'
      + '</div>'
      + (t.note ? '<div class="dim" style="margin:6px 0 10px">' + esc(t.note) + '</div>' : '')
      + '<div class="cards" style="margin:12px 0">' + cards + '</div>'
      + '<div class="k dim">Tokens it holds, with quantity and counts</div>'
      + holdings
      + '<div class="row" style="margin-top:14px">'
        + '<span class="k dim">Recent flow</span>'
        + '<span data-flowbtns="' + t.address + '">'
        + flowButtons(t.address, t.flow_counts) + '</span>'
      + '</div>'
      + flow
      + '</div>';
  }).join("") + targetForm();
}

// Flow is paged per target, because a wallet collecting a fee-share drip every
// fifteen minutes buries its actual trades - 69 transfers against 34 trades on
// mine. The default filter is therefore trades, not everything.
const FLOW = {};

function flowButtons(address, counts) {
  const active = (FLOW[address] || {}).kind || "trades";
  return [["trades", "trades"], ["buy", "buys"], ["sell", "sells"],
          ["transfer", "transfers"], ["all", "all"]]
    .map(([kind, label]) => '<button class="ghost' + (kind === active ? ' on' : '')
      + '" onclick="setFlow(&quot;' + address + '&quot;,&quot;' + kind + '&quot;)">'
      + label + ' <span class="dim">' + ((counts || {})[kind] || 0) + '</span></button>')
    .join("");
}

// What I did about one of the target's trades. Copies and follows in green,
// refusals in amber with the skip log's own detail on hover, the rest dim.
const DID_WELL = ["copied", "followed", "added"];
const DID_NOTHING = ["not held", "handled", "paused", "my exits", ""];
function verdictCell(a) {
  const v = a.verdict || "";
  const cls = DID_WELL.includes(v) ? "up" : DID_NOTHING.includes(v) ? "dim"
    : v === "waiting" ? "" : "warn";
  const shown = v + (a.verdict_detail && a.verdict_detail.startsWith("#")
    ? " " + a.verdict_detail : "");
  return '<td class="' + cls + '"'
    + (a.verdict_detail && !a.verdict_detail.startsWith("#")
        ? ' title="' + esc(a.verdict_detail) + '"' : '')
    + '>' + (esc(shown) || '<span class="dim">-</span>') + '</td>';
}

function flowInner(address) {
  const state = FLOW[address] || { rows: [], more: false };
  if (!state.rows.length)
    return '<div class="empty">Nothing of this kind recorded yet.</div>';
  return '<div class="scroll"><table><thead><tr>'
    + ['When', 'What', 'Token', 'Amount', 'USD', 'Price', 'Fee paid', 'Fraction of its position',
       'What I did']
        .map(h => '<th>' + h + '</th>').join("")
    + '</tr></thead><tbody>' + state.rows.map(a => '<tr>'
      + '<td class="dim">' + ago(a.timestamp) + ' ago</td>'
      + '<td class="' + (a.event_type === 'buy' ? 'up' : a.event_type === 'sell' ? 'down' : 'dim')
        + '">' + esc(a.event_type) + '</td>'
      + '<td>' + esc(a.symbol || short(a.token_address)) + tokenLinks(a.token_address, a.chain) + '</td>'
      + '<td>' + qty(a.token_amount) + '</td>'
      + '<td>' + usd(a.cost_usd, 0) + '</td>'
      + '<td>' + (a.price_usd ? Number(a.price_usd).toPrecision(4) : '-') + '</td>'
      + '<td class="dim">' + (a.gas_usd ? usd(a.gas_usd, 3) : '-') + '</td>'
      + '<td class="' + (a.fraction != null ? '' : 'dim') + '">'
        + (a.fraction != null ? (a.fraction * 100).toFixed(0) + '%' : '-') + '</td>'
      + verdictCell(a)
      + '</tr>').join("") + '</tbody></table></div>'
    + (state.more ? '<div class="row" style="margin-top:8px">'
        + '<button class="ghost" onclick="moreFlow(&quot;' + address + '&quot;)">load older</button>'
        + '<span class="dim">' + state.rows.length + ' shown</span></div>' : '');
}

async function loadFlow(address, kind, offset, append) {
  const response = await fetch("/api/flow?address=" + encodeURIComponent(address)
    + "&kind=" + kind + "&limit=25&offset=" + offset);
  const page = await response.json();
  const previous = FLOW[address] || { rows: [] };
  FLOW[address] = {
    kind,
    rows: append ? previous.rows.concat(page.rows) : page.rows,
    more: page.more,
  };
  const holder = $("flow-" + address);
  if (holder) holder.innerHTML = flowInner(address);
  const buttons = document.querySelector('[data-flowbtns="' + address + '"]');
  const target = (S.targets || []).find(t => t.address === address);
  if (buttons && target) buttons.innerHTML = flowButtons(address, target.flow_counts);
}

function setFlow(address, kind) { loadFlow(address, kind, 0, false); }
function moreFlow(address) {
  const state = FLOW[address];
  loadFlow(address, state.kind, state.rows.length, true);
}

async function setMode(address, mode) {
  try { await post("/api/targets/mode", { address, mode }); toast("Mode: " + mode); load(); }
  catch (e) { toast(e.message); }
}

// A pass is a reason to look closer, never a reason to stop looking - so the
// tooltip carries the reasoning and the caveat, not just the word.
function sealFor(v, address) {
  if (!v || v.status !== "done" || !v.verdict) return "";
  const mark = v.verdict === "pass" ? "\u2713" : v.verdict === "caution" ? "!" : "\u2715";
  const klass = v.verdict === "pass" ? "" : " " + v.verdict;
  return '<span class="seal' + klass + '" title="' + esc(v.verdict.toUpperCase())
    + ' \u00b7 ' + v.score + '/100 \u2014 click to read the full audit" '
    + 'onclick="event.stopPropagation();openVerdict(&quot;' + address + '&quot;)">'
    + mark + '</span>';
}

function openVerdict(address) {
  const w = ((S.find || {}).shortlist || []).find(x => x.address === address)
    || (S.targets || []).find(x => x.address === address);
  const v = w && w.verification;
  if (!v) return;
  const colour = v.verdict === "pass" ? "up" : v.verdict === "fail" ? "down" : "warn";
  const list = (rows) => '<ul>' + rows.map(r => '<li>' + esc(r) + '</li>').join("") + '</ul>';
  openModal(
    '<button class="ghost close" onclick="closeModal()">close</button>'
    + '<h3>' + short(address) + ' \u00b7 <span class="' + colour + '">'
      + esc(v.verdict.toUpperCase()) + ' ' + v.score + '/100</span></h3>'
    + '<div class="dim" style="font-size:11px">audited ' + ago(v.at)
      + ' ago by Claude, from on-chain evidence</div>'
    + '<div class="block"><b>' + esc(v.headline) + '</b></div>'
    + ((v.reasons || []).length
        ? '<div class="block"><div class="k dim">What it found</div>'
          + list(v.reasons) + '</div>' : '')
    + ((v.red_flags || []).length
        ? '<div class="block"><div class="k warn">Red flags</div>'
          + '<div class="warn">' + list(v.red_flags) + '</div></div>' : '')
    + (v.would_change_my_mind
        ? '<div class="block"><div class="k dim">What would change this verdict</div>'
          + '<div style="line-height:1.6">' + esc(v.would_change_my_mind) + '</div></div>'
        : '')
    + '<div class="block dim" style="font-size:11px;line-height:1.6">A heuristic '
      + 'read of on-chain behaviour by a language model \u2014 not an audit, and '
      + 'it cannot see an off-chain arrangement. A pass is a reason to look '
      + 'closer, never a reason to stop looking.</div>');
}

function verifyLine(t) {
  const v = t.verification;
  if (v && v.status === "running")
    return '<span class="dim"><span class="spin"></span>auditing this wallet\u2026 '
      + 'this takes a minute or two</span>'
      + '<button class="ghost" title="If it has been longer than that the audit '
      + 'process is gone - this starts a fresh one." '
      + 'onclick="verifyWallet(&quot;' + t.address + '&quot;, true)">restart</button>';
  const label = v && v.status === "done" ? "re-verify" : "verify wallet";
  const failed = v && v.status === "failed"
    ? '<span class="down">verification failed: ' + esc(v.headline) + '</span>' : '';
  const verdict = v && v.status === "done"
    ? '<span class="verdict ' + (v.verdict === "pass" ? "up" : v.verdict === "fail" ? "down" : "warn")
      + '">' + esc(v.verdict) + ' \u00b7 ' + v.score + '/100</span>' : '';
  return verdict + failed
    + '<button class="ghost" onclick="verifyWallet(&quot;' + t.address + '&quot;)">'
    + label + '</button>';
}

async function verifyWallet(address, force) {
  try {
    await post("/api/verify", { address, force: !!force });
    toast("Auditing the wallet - this takes a minute or two");
    load();
    setTimeout(load, 15000);
  } catch (e) { toast(e.message); }
}

// A tag like wash_trader changes whether a wallet is worth following at all,
// and three different kinds of tag are mixed into the same list: what the
// wallet does, how it is regarded, and which terminal it trades through. Only
// the first kind should move a decision.
function tagChip(tag) {
  const g = (S.tag_glossary || {})[tag.toLowerCase()];
  const verdict = g ? g.verdict : "neutral";
  const klass = verdict === "good" ? "up" : verdict === "bad" ? "down" : "dim";
  const text = g
    ? g.kind.toUpperCase() + ' \u00b7 ' + g.verdict + '\n\n' + g.text
      + (g.source === "inferred"
          ? '\n\n(My reading from the name and the data, not from GMGN\'s docs '
            + '\u2014 treat it as weaker.)'
          : g.source === "none" ? '' : '\n\n(GMGN\'s own definition.)')
    : "Not a tag I have a definition for yet.";
  return '<span class="chip ' + klass + '" title="' + esc(text) + '">'
    + esc(tag) + '</span>';
}

function tagList(tags_) {
  return (tags_ || '').split(',').filter(t => t.trim())
    .map(t => tagChip(t.trim())).join(' ');
}

function targetForm() {
  return '<div class="card"><div class="k">Track another wallet</div>'
    + '<div class="help" style="margin:6px 0 10px">'
      + '<b>Label</b> is just a name for me - "Target 1", "the arbitrager", '
      + 'whatever I will recognise on this screen in a month. It changes nothing. '
      + '<b>Allocation</b> is the slice of the bankroll this wallet\'s signals may '
      + 'hold at once: set $300 and its positions can never add up to more than '
      + 'that, however many times it buys. 0 means no cap of its own, bounded only '
      + 'by the global limits.'
    + '</div>'
    + '<div class="row" style="margin-top:8px">'
    + '<select id="new-chain" style="font:inherit;padding:6px 8px;border-radius:6px;'
      + 'border:1px solid var(--line);background:var(--bg);color:var(--text)">'
      + (S.chains || [{ id: "sol", name: "Solana" }]).map(c => '<option value="' + c.id + '">'
          + esc(c.name) + '</option>').join("") + '</select>'
    + '<input id="new-address" type="text" placeholder="wallet address" '
      + 'style="flex:2;min-width:240px;font:inherit;padding:6px 8px;border-radius:6px;'
      + 'border:1px solid var(--line);background:var(--bg);color:var(--text)">'
    + '<input id="new-label" type="text" placeholder="label" '
      + 'style="flex:1;min-width:110px;font:inherit;padding:6px 8px;border-radius:6px;'
      + 'border:1px solid var(--line);background:var(--bg);color:var(--text)">'
    + '<input id="new-alloc" type="number" placeholder="allocation $ (0 = none)" '
      + 'style="flex:1;min-width:110px;font:inherit;padding:6px 8px;border-radius:6px;'
      + 'border:1px solid var(--line);background:var(--bg);color:var(--text)">'
    + '<button onclick="addTarget()">add</button></div></div>';
}

async function addTarget() {
  try {
    await post("/api/targets/add", {
      address: $("new-address").value.trim(),
      label: $("new-label").value.trim(),
      allocation_usd: Number($("new-alloc").value || 0),
      chain: $("new-chain").value,
    });
    toast("Target added"); load();
  } catch (e) { toast(e.message); }
}
async function pause(address, active) {
  try { await post("/api/targets/pause", { address, active }); load(); }
  catch (e) { toast(e.message); }
}
async function removeTarget(address) {
  if (!confirm("Stop tracking " + short(address) + "? Its history stays.")) return;
  try { await post("/api/targets/remove", { address }); toast("Removed"); load(); }
  catch (e) { toast(e.message); }
}

// The page refreshes every eight seconds and renderSettings rebuilt the whole
// form from the server's values. Changing 70 to 0 and scrolling down to the
// save button took longer than that, so the field went back to 70 on the way -
// the same thing Memetic went through. Two fixes, both needed: the form is not
// rebuilt while it is being used, and a field saves itself when it changes, so
// there is nothing left to lose.
let editing = 0;              // when the last keystroke landed
const dirty = new Set();      // fields changed but not saved yet
const saving = {};            // one pending save per field

function settingsBusy() {
  const el = document.activeElement;
  return dirty.size > 0
    || (el && el.id && el.id.indexOf("set-") === 0)
    || (Date.now() - editing) < 4000;
}

function fieldOf(key) { return S.fields.find(f => f.key === key); }

function valueOf(el, f) {
  return f.kind === "bool" ? (el.checked ? 1 : 0) : el.value;
}

// `change` fires when the field loses focus with a new value (at once for a
// checkbox or a list). Typing also saves after a short pause, per field, so a
// value typed and left in focus is not lost either - and the pause means "10"
// is never saved as "1" on the way.
function saveOne(key, delay) {
  const el = $("set-" + key), f = fieldOf(key);
  if (!el || !f) return;
  dirty.add(key);
  clearTimeout(saving[key]);
  saving[key] = setTimeout(async () => {
    const body = {};
    body[key] = valueOf(el, f);
    try {
      const r = await post("/api/settings", body);
      dirty.delete(key);
      if (r.changed && r.changed.length) {
        S.settings[key] = valueOf(el, f);
        toast("Saved: " + r.changed.join(", "));
      }
    } catch (e) {
      toast(e.message);
    }
  }, delay);
}

function renderSettings() {
  if (settingsBusy()) return;   // do not pull the form out from under a hand
  const byGroup = {};
  S.fields.forEach(f => (byGroup[f.group] = byGroup[f.group] || []).push(f));
  $("settings").innerHTML = S.groups.map(group =>
    '<div class="k dim" style="margin:14px 0 8px">' + esc(group) + '</div>'
    + '<form class="settings">' + byGroup[group].map(f => {
      const value = S.settings[f.key];
      const isOff = f.off_at_zero && !Number(value);
      const input = f.kind === "bool"
        ? '<input type="checkbox" id="set-' + f.key + '"' + (value ? " checked" : "") + '>'
        : f.kind === "choice"
        ? '<select id="set-' + f.key + '">' + (f.choices || []).map(c =>
            '<option value="' + esc(c) + '"' + (String(value) === c ? ' selected' : '')
            + '>' + esc(c) + '</option>').join("") + '</select>'
        : '<input type="' + (f.kind === "text" ? "text" : "number") + '" step="any" id="set-'
          + f.key + '" value="' + esc(value) + '">';
      return '<div class="field"><label>' + esc(f.label)
        + (f.unit ? ' <span class="dim">(' + esc(f.unit) + ')</span>' : '')
        + (isOff ? ' <span class="off">• off</span>' : '')
        + info(f.help) + '</label>' + input + '</div>';
    }).join("") + '</form>'
  ).join("") + '<div class="row" style="margin-top:14px">'
    + '<button onclick="saveSettings()">save settings</button>'
    + '<span class="dim">each field saves itself when you leave it — the button '
    + 'saves them all at once. Takes effect on the next cycle, no restart.</span></div>';
  S.fields.forEach(f => {
    const el = $("set-" + f.key);
    if (!el) return;
    el.oninput = () => { editing = Date.now(); saveOne(f.key, 1500); };
    el.onchange = () => { editing = Date.now(); saveOne(f.key, 0); };
  });
}

async function saveSettings() {
  const payload = {};
  S.fields.forEach(f => {
    const el = $("set-" + f.key);
    if (!el) return;
    payload[f.key] = f.kind === "bool" ? (el.checked ? 1 : 0) : el.value;
  });
  try {
    const result = await post("/api/settings", payload);
    dirty.clear();
    editing = 0;
    toast(result.changed.length ? "Saved: " + result.changed.join(", ") : "Nothing changed");
    load();
  } catch (e) { toast(e.message); }
}

// Sorting and filtering live in the browser, over whatever `rank by` asked the
// server for. They are different jobs: `rank by` decides *which* wallets are
// worth returning at all; these decide how I read the ones in front of me.
const FIND_VIEW = { sort: "", dir: "desc", verdict: "", style: "" };

//: column key -> how to pull a comparable value out of a row
const FIND_COLUMNS = {
  wallet: w => w.address || "",
  tags: w => w.tags || "",
  realised: w => w.realized_profit || 0,
  roi: w => w.roi || 0,
  best: w => (w.profiled_at ? w.best_multiple : -1),
  style: w => w.style || "",
  seen: w => w.trades_seen || 0,
};

function sortFind(key) {
  if (FIND_VIEW.sort === key) {
    // Second click flips it; a third clears back to the server's ranking.
    if (FIND_VIEW.dir === "desc") FIND_VIEW.dir = "asc";
    else { FIND_VIEW.sort = ""; FIND_VIEW.dir = "desc"; }
  } else {
    FIND_VIEW.sort = key;
    FIND_VIEW.dir = "desc";
  }
  renderFind();
}

function setFindFilter(what, value) { FIND_VIEW[what] = value; renderFind(); }

function clearFindView() {
  FIND_VIEW.sort = ""; FIND_VIEW.dir = "desc";
  FIND_VIEW.verdict = ""; FIND_VIEW.style = "";
  renderFind();
}

function verdictOf(w) {
  const v = w.verification;
  if (!v) return "unverified";
  if (v.status === "running") return "running";
  if (v.status === "failed") return "error";
  return v.verdict || "unverified";
}

//: A style string is "repeat big shots, swing trader" - the pace is the half
//: worth filtering on, so it is matched rather than compared whole.
function paceOf(w) {
  const style = (w.style || "").toLowerCase();
  if (style.includes("scalper")) return "scalper";
  if (style.includes("day trader")) return "day trader";
  if (style.includes("swing")) return "swing trader";
  if (style) return "unknown pace";
  return "not profiled";
}

function viewOf(rows) {
  let out = rows.slice();
  if (FIND_VIEW.verdict) out = out.filter(w => verdictOf(w) === FIND_VIEW.verdict);
  if (FIND_VIEW.style) out = out.filter(w => paceOf(w) === FIND_VIEW.style);
  if (FIND_VIEW.sort) {
    const pick = FIND_COLUMNS[FIND_VIEW.sort];
    const way = FIND_VIEW.dir === "asc" ? 1 : -1;
    out.sort((a, b) => {
      const x = pick(a), y = pick(b);
      if (typeof x === "string" || typeof y === "string")
        return String(x).localeCompare(String(y)) * way;
      return (x - y) * way;
    });
  }
  return out;
}

function findHeader(label, key, tipText) {
  const active = FIND_VIEW.sort === key;
  const arrow = active ? (FIND_VIEW.dir === "desc" ? " \u25be" : " \u25b4") : "";
  return '<th class="sortable' + (active ? ' sorted' : '') + '" '
    + 'onclick="sortFind(&quot;' + key + '&quot;)">' + esc(label) + arrow
    + (tipText ? ' ' + hint(tipText) : '') + '</th>';
}

function renderFind() {
  const f = S.find || {}, c = f.counts || {}, q = f.queue || {},
        pr = f.profile || {};
  $("find-count").textContent = c.total
    ? '\u00b7 ' + c.shortlisted + ' shortlisted of ' + c.total + ' seen'
    : '';

  const tip = "Where a target comes from when I stop pasting addresses. It reads "
    + "GMGN's Smart Money and KOL trade streams and the profit rankings of "
    + "trending tokens, prices everything it finds in one batched call, and "
    + "applies the Find gates. Nothing is ever added automatically \u2014 verify "
    + "it, open it on GMGN and look at it yourself, then add it if you want it.";

  const head = '<div class="card" style="margin-bottom:12px"><div class="row">'
    + '<button onclick="sweep()"' + (f.running ? ' disabled' : '') + '>'
      + (f.running ? 'searching\u2026' : 'find wallets') + '</button>'
    + info(tip)
    + (f.running ? '<span class="dim"><span class="spin"></span>reading the '
        + 'streams and the trending rankings</span>' : '')
    + '<span class="dim">rank by</span>'
    + '<select onchange="setRank(this.value)" style="font:inherit;font-size:11px;'
      + 'padding:3px 6px;border-radius:6px;border:1px solid var(--line);'
      + 'background:var(--bg);color:var(--text)">'
      + [['realized', 'money made'], ['roi', 'return on cost'],
         ['best_multiple', 'biggest single shot'], ['moonshots', 'most big shots']]
          .map(([v, label]) => '<option value="' + v + '"'
            + (f.rank_by === v ? ' selected' : '') + '>' + label + '</option>').join("")
      + '</select>'
    + info("This decides which wallets the server returns at all, and in what "
           + "order. Money made is the safe default, but it ranks a wallet that "
           + "turned $2m into $2.1m above one that turned $1,000 into $100,000. "
           + "For wallets that catch the big ones, rank by biggest single shot: "
           + "blended ROI actively hides those, because one 100x alongside fifty "
           + "equal losses averages out to 96%, which looks like nothing. "
           + "Sorting a column below is a different thing \u2014 it reorders what "
           + "is already on screen.")
    + '<span class="grow"></span>'
    + '<span class="dim">' + (c.shortlisted || 0) + ' shortlisted \u00b7 '
      + (c.added || 0) + ' adopted \u00b7 ' + (c.rejected || 0) + ' rejected \u00b7 '
      + (c.new || 0) + ' unscreened</span>'
    + '</div>'
    + (q.total
        ? '<div class="row" style="margin-top:9px">'
          + '<span class="k dim">Mining</span>'
          + info("Reading each trending token's profit ranking costs one call, "
                 + "and the rate limit will not take thirty of them at once. So "
                 + "they are queued, and the runner works through a couple every "
                 + "cycle \u2014 slowly, in the background, without ever bursting. "
                 + "Nothing is lost if it stops: whatever is unmined stays queued.")
          + '<span class="dim">' + q.mined + ' of ' + q.total + ' tokens read'
          + (pr.total ? ' \u00b7 ' + pr.done + ' of ' + pr.total
             + ' wallets profiled' : '')
          + (q.pending ? ' \u00b7 ' + q.pending + ' queued' : ' \u00b7 done')
          + '</span>'
          + '<div class="bar" style="flex:1;margin-left:8px"><i style="width:'
            + (q.total ? (q.mined / q.total * 100).toFixed(0) : 0) + '%"></i></div>'
          + '</div>'
        : '')
    + '</div>';

  const all = f.shortlist || [];
  const rows = viewOf(all);

  // Counts come from everything returned, not from the filtered view, so a
  // button never reads "0" for a state that simply is not showing.
  const tally = {};
  all.forEach(w => { const k = verdictOf(w); tally[k] = (tally[k] || 0) + 1; });
  const paces = {};
  all.forEach(w => { const k = paceOf(w); paces[k] = (paces[k] || 0) + 1; });

  const verdictButtons = [
    ["", "all"], ["pass", "approved"], ["caution", "caution"], ["fail", "failed"],
    ["unverified", "unverified"], ["running", "auditing"], ["error", "errored"],
  ].filter(([v]) => !v || tally[v])
   .map(([v, label]) => '<button class="ghost' + (FIND_VIEW.verdict === v ? ' on' : '')
     + '" onclick="setFindFilter(&quot;verdict&quot;,&quot;' + v + '&quot;)">'
     + label + (v ? ' <span class="dim">' + (tally[v] || 0) + '</span>' : '')
     + '</button>').join("");

  const styleOptions = ["", "scalper", "day trader", "swing trader",
                        "unknown pace", "not profiled"]
    .filter(v => !v || paces[v])
    .map(v => '<option value="' + v + '"' + (FIND_VIEW.style === v ? ' selected' : '')
      + '>' + (v ? esc(v) + ' (' + paces[v] + ')' : 'any style') + '</option>').join("");

  const controls = '<div class="row filters" style="margin-bottom:9px">'
    + '<span class="k dim">Show</span>'
    + info("A filter, not a ranking. It hides rows; it does not reorder them, "
           + "and it does not change which wallets the server returned. "
           + "Approved means the audit returned a pass.")
    + verdictButtons
    + '<span class="dim" style="margin-left:6px">style</span>'
    + '<select onchange="setFindFilter(&quot;style&quot;, this.value)" '
      + 'style="font:inherit;font-size:11px;padding:3px 6px;border-radius:6px;'
      + 'border:1px solid var(--line);background:var(--bg);color:var(--text)">'
      + styleOptions + '</select>'
    + '<span class="grow"></span>'
    + ((FIND_VIEW.sort || FIND_VIEW.verdict || FIND_VIEW.style)
        ? '<span class="dim">' + rows.length + ' of ' + all.length + '</span>'
          + '<button class="ghost" onclick="clearFindView()">clear view</button>'
        : '<span class="dim">' + all.length + ' shown</span>')
    + '</div>';

  const list = all.length
    ? controls + (rows.length
      ? '<div class="scroll"><table><thead><tr>'
        + findHeader("Wallet", "wallet")
        + findHeader("Tags", "tags",
            "GMGN's labels. Three kinds get mixed together: what the wallet does "
            + "(smart_degen, wash_trader), how it is regarded (kol, whale), and "
            + "which terminal it trades through (axiom, padre). Only the first "
            + "kind should move a decision. Hover any chip for its meaning.")
        + findHeader("Realised", "realised",
            "Money actually taken off the table in the period, not paper gains.")
        + findHeader("ROI", "roi",
            "Realised profit divided by what was spent to make it, across every "
            + "trade in the period. Blends the big wins into the losses, which "
            + "is why it hides big-shot hunters.")
        + findHeader("Best shot", "best",
            "The biggest single-token result this wallet has had. 100x means it "
            + "bought at a $20k market cap and sold at $2m \u2014 a 9,900% return "
            + "on that one token. A second line appears when it has done it "
            + "more than once, which is the difference between a habit and a "
            + "coin flip.")
        + findHeader("Style", "style",
            "Read from how long it holds on closed positions, plus how big its "
            + "wins get. A scalper is in and out within the hour; a swing trader "
            + "holds for days. Neither is bad, but they are different things to "
            + "copy \u2014 and only one of them is hunting big shots.")
        + findHeader("Seen", "seen",
            "How many separate sweeps turned this wallet up. A wallet that keeps "
            + "reappearing is trading actively right now, rather than having had "
            + "one good week months ago. It is a freshness signal, not a quality "
            + "one.")
        + '<th></th>'
        + '</tr></thead><tbody>' + rows.map(w => {
          const v = w.verification;
          const running = v && v.status === "running";
          // A wallet from a chain this bot does not copy yet: banked for a
          // second look, never adopted or audited as if it were a Solana one.
          // Banked from a chain the bot does not copy: never adopted. The
          // audit through the claude CLI reads Solana only, so it is offered
          // for Solana wallets alone.
          const foreign = !(f.copied_chains || [f.chain]).includes(w.chain || f.chain);
          const solana = (w.chain || f.chain) === "sol";
          return '<tr>'
            + '<td><b>' + short(w.address) + '</b>' + sealFor(v, w.address)
              + (w.status === 'added' ? '<span class="tag">tracked</span>' : '')
              + (foreign ? '<span class="tag warn" title="Kept in the bank for a '
                  + 'second look. The finder profiles it on its own chain; the bot '
                  + 'copies ' + esc(f.chain) + ' wallets only.">' + esc(w.chain)
                  + '</span>' : '')
              + '<div class="dim">'
              + (w.name ? 'nickname \u201c' + esc(w.name) + '\u201d \u00b7 ' : '')
              + 'found via ' + esc(w.source) + '</div></td>'
            + '<td style="text-align:left;white-space:normal;max-width:210px">'
              + tagList(w.tags) + '</td>'
            + '<td class="' + sign(w.realized_profit) + '">' + usd(w.realized_profit, 0)
              + ' <span class="dim">' + esc(w.period) + '</span></td>'
            + '<td class="' + sign(w.roi) + '">' + (w.roi * 100).toFixed(0) + '%</td>'
            + '<td>' + (w.profiled_at
                ? '<b class="' + (w.best_multiple >= (f.moonshot_x || 10) ? 'up' : '')
                  + '">' + w.best_multiple.toFixed(1) + 'x</b>'
                  + (w.best_symbol ? ' <span class="dim">' + esc(w.best_symbol) + '</span>' : '')
                  + (w.moonshots > 1
                      ? '<div class="up" style="font-size:10px">' + w.moonshots
                        + ' above ' + (f.moonshot_x || 10) + 'x</div>' : '')
                : '<span class="dim">not profiled</span>') + '</td>'
            + '<td class="dim" style="white-space:normal;max-width:140px">'
              + esc(w.style || '-')
              + (w.avg_hold_hours ? '<div>holds ' + w.avg_hold_hours.toFixed(1) + 'h</div>' : '')
              + '</td>'
            + '<td class="dim">' + w.trades_seen + 'x</td>'
            + '<td class="row" style="justify-content:flex-end">'
              + (foreign ? '<span class="dim" style="font-size:11px">bank only</span>'
                 : !solana ? ''
                 : running
                  ? '<span class="dim"><span class="spin"></span>auditing\u2026</span>'
                    + '<button class="ghost" title="An audit takes a minute or two. '
                    + 'If it has been longer its process is gone - this starts a '
                    + 'fresh one." onclick="verifyWallet(&quot;' + w.address
                    + '&quot;, true)">restart</button>'
                  : '<button class="ghost" onclick="verifyWallet(&quot;' + w.address
                    + '&quot;)">' + (v && v.status === 'done' ? 're-verify' : 'verify')
                    + '</button>')
              + '<a class="ghost btn" href="' + esc(w.gmgn_url) + '" target="_blank" '
                + 'rel="noopener noreferrer">GMGN \u2197</a>'
              + (w.status === 'added' || foreign ? ''
                  : '<button onclick="adopt(&quot;' + w.address + '&quot;)">add as target</button>')
              + '<button class="ghost" onclick="dismissWallet(&quot;' + w.address
                + '&quot;)">dismiss</button>'
            + '</td></tr>';
        }).join("") + '</tbody></table></div>'
      : '<div class="empty">Nothing matches this view. '
        + '<button class="ghost" onclick="clearFindView()">clear it</button></div>')
    : '<div class="empty">No shortlist yet. Press <b>find wallets</b> - it reads '
      + 'the trade streams and the profit rankings of trending tokens, then '
      + 'screens whatever it finds.</div>';

  const cut = (f.rejected || []).length
    ? '<div class="k dim" style="margin:14px 0 8px">Rejected, and why'
      + info("What the Find gates cost me. If good wallets keep appearing here, "
             + "the gates are wrong, not the wallets - and this is the only place "
             + "that would ever tell me.") + '</div>'
      + '<div class="scroll"><table><thead><tr>'
      + ['Wallet', 'Realised', 'ROI', 'Why not'].map(h => '<th>' + h + '</th>').join("")
      + '</tr></thead><tbody>' + f.rejected.map(w => '<tr>'
        + '<td>' + short(w.address) + '</td>'
        + '<td class="dim">' + usd(w.realized_profit, 0) + '</td>'
        + '<td class="dim">' + (w.roi * 100).toFixed(0) + '%</td>'
        + '<td class="warn">' + esc(w.reject_reason) + '</td>'
        + '</tr>').join("") + '</tbody></table></div>'
    : '';

  $("find").innerHTML = head + list + cut;
}

async function setRank(value) {
  try { await post("/api/settings", { FIND_RANK_BY: value }); load(); }
  catch (e) { toast(e.message); }
}

async function sweep() {
  try {
    await post("/api/find/sweep", {});
    toast("Reading the smart-money and KOL streams\u2026");
    load();
    setTimeout(load, 12000);
  } catch (e) { toast(e.message); }
}

async function adopt(address) {
  const label = prompt("Label for this target (what I will recognise it by):",
                       "Found " + address.slice(0, 4));
  if (label === null) return;
  try {
    await post("/api/find/adopt", { address, label });
    toast("Added as a target");
    load();
  } catch (e) { toast(e.message); }
}

async function dismissWallet(address) {
  try { await post("/api/find/dismiss", { address }); load(); }
  catch (e) { toast(e.message); }
}

function renderSkips() {
  $("skips").innerHTML = S.skips.length
    ? '<div class="scroll"><table><thead><tr>'
      + ['When', 'Reason', 'Token', 'Detail'].map(h => '<th>' + h + '</th>').join("")
      + '</tr></thead><tbody>' + S.skips.map(s => '<tr>'
        + '<td class="dim">' + ago(s.at) + ' ago</td>'
        + '<td class="warn">' + esc(s.reason) + '</td>'
        + '<td>' + esc(s.symbol || short(s.token_address))
          + tokenLinks(s.token_address, ((S.targets || []).find(t => t.address === s.address) || {}).chain)
          + '</td>'
        + '<td class="dim">' + esc(s.detail) + '</td></tr>').join("")
      + '</tbody></table></div>'
    : '<div class="empty">Nothing refused yet. This table is the record of what my rules cost me.</div>';
}

function renderClosed() {
  $("closed").innerHTML = S.closed.length
    ? '<div class="scroll"><table><thead><tr>'
      + ['Token', 'Reason', 'Cost', 'Proceeds', 'Fees', 'P&L', 'Held', 'Closed']
          .map(h => '<th>' + h + '</th>').join("")
      + '</tr></thead><tbody>' + S.closed.map(p => '<tr>'
        + '<td>' + esc(p.symbol || short(p.token_address)) + tokenLinks(p.token_address, p.chain)
          + chainTag(p.chain)
          + (p.paper ? '<span class="tag">paper</span>' : '') + '</td>'
        + '<td>' + esc(p.exit_reason) + '</td>'
        + '<td>' + usd(p.initial_cost_usd || 0) + '</td>'
        + '<td>' + usd(p.proceeds_usd) + '</td>'
        + '<td class="dim">' + usd(p.fees_usd || 0) + '</td>'
        + '<td class="' + sign(p.realized_pnl) + '">' + usd(p.realized_pnl) + '</td>'
        + '<td class="dim">' + (p.closed_at && p.opened_at
            ? Math.round((p.closed_at - p.opened_at) / 60) + 'm' : '-') + '</td>'
        + '<td class="dim">' + ago(p.closed_at) + ' ago</td></tr>').join("")
      + '</tbody></table></div>'
    : '<div class="empty">Nothing closed yet.</div>';
}

async function load() {
  try {
    const response = await fetch("/api/state");
    S = await response.json();
    (S.targets || []).forEach(t => {
      if (!FLOW[t.address] && t.flow)
        FLOW[t.address] = { kind: "trades", rows: t.flow.rows, more: t.flow.more };
    });
    renderWarnings(); renderCapital(); renderSizing(); renderApi();
    renderPositions(); renderFollowing(); renderRules();
    renderTargets(); renderFind(); renderSettings();
    renderSkips(); renderClosed();
  } catch (e) { toast("Could not reach the dashboard server: " + e.message); }
}

load();
setInterval(load, 8000);
</script>
</body>
</html>
"""


# --- the server ----------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "MemeSol"

    def log_message(self, *args: Any) -> None:      # keep the console for the bot
        pass

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: dict, code: int = 200) -> None:
        self._send(code, json.dumps(payload, default=str).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/api/state":
            with _lock:
                self._json(state(self.server.conn))
        elif path == "/api/flow":
            query = parse_qs(urlparse(self.path).query)
            with _lock:
                self._json(flow(
                    self.server.conn,
                    (query.get("address") or [""])[0],
                    (query.get("kind") or ["all"])[0],
                    int((query.get("limit") or ["25"])[0]),
                    int((query.get("offset") or ["0"])[0])))
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._json({"error": "bad JSON"}, 400)
            return

        conn = self.server.conn
        try:
            with _lock:
                if path == "/api/sell":
                    s = settings.load(conn)
                    result = trade.sell(
                        conn, int(payload["position_id"]), s,
                        reason="manual", percent=int(payload.get("percent", 100)))
                    self._json({"ok": True, "position": result}, 200 if result else 404)
                elif path == "/api/settings":
                    self._json({"ok": True, "changed": settings.save(conn, payload)})
                elif path == "/api/targets/add":
                    wallets.add(conn, payload.get("address", ""),
                                label=payload.get("label", ""),
                                allocation_usd=float(payload.get("allocation_usd") or 0),
                                chain=payload.get("chain") or chains.DEFAULT)
                    self._json({"ok": True})
                elif path == "/api/find/sweep":
                    if _sweeping:
                        self._json({"ok": True, "already": True})
                    else:
                        threading.Thread(target=run_sweep, daemon=True).start()
                        self._json({"ok": True, "started": True})
                elif path == "/api/find/adopt":
                    find.adopt(conn, payload["address"],
                               label=payload.get("label", ""),
                               allocation_usd=float(payload.get("allocation_usd") or 0),
                               mirror_mode=payload.get("mirror_mode") or wallets.DEFAULT_MODE)
                    self._json({"ok": True})
                elif path == "/api/find/dismiss":
                    find.dismiss(conn, payload["address"])
                    self._json({"ok": True})
                elif path == "/api/verify":
                    address = str(payload.get("address") or "")
                    known = wallets.get(conn, address) or store.row(
                        conn, "SELECT address FROM candidates WHERE address = ?",
                        (address,))
                    if not known:
                        self._json({"error": "not a tracked wallet"}, 400)
                    else:
                        current = verify.latest(conn, address)
                        if (current and current["status"] == "running"
                                and not payload.get("force")):
                            self._json({"ok": True, "already": True})
                        else:
                            threading.Thread(target=run_verification,
                                             args=(address,), daemon=True).start()
                            self._json({"ok": True, "started": True})
                elif path == "/api/targets/mode":
                    wallets.set_mode(conn, payload["address"], payload["mode"])
                    self._json({"ok": True})
                elif path == "/api/targets/pause":
                    wallets.set_active(conn, payload["address"], bool(payload.get("active")))
                    self._json({"ok": True})
                elif path == "/api/targets/remove":
                    wallets.remove(conn, payload["address"])
                    self._json({"ok": True})
                else:
                    self._json({"error": "not found"}, 404)
        except MemeSolError as exc:
            self._json({"error": str(exc)}, 400)
        except (KeyError, ValueError, TypeError) as exc:
            self._json({"error": f"bad request: {exc}"}, 400)


#: One sweep at a time. Two harvests running together would spend the rate
#: budget twice over for the same wallets.
_sweeping = False


def run_sweep() -> None:
    """Harvest and screen on a background thread, with its own connection."""
    global _sweeping
    _sweeping = True
    conn = store.connect()
    try:
        find.sweep(conn, settings.load(conn))
    except Exception:
        pass            # the counts on screen already say what landed
    finally:
        conn.close()
        _sweeping = False


def run_verification(address: str) -> None:
    """Audit a wallet on a background thread, with its own connection.

    Its own connection and its own thread because the audit takes minutes:
    holding the dashboard's lock for that long would freeze every other page,
    and a dashboard that freezes while thinking is a dashboard I stop trusting.
    """
    conn = store.connect()
    try:
        verify.run(conn, address)
    except Exception:
        pass            # the failure is already recorded on the row
    finally:
        conn.close()


def serve(host: str | None = None, port: int | None = None) -> None:
    host = host or config.HOST
    port = port or config.PORT
    conn = store.connect()
    wallets.ensure_seed(conn)
    # Anything left "running" belongs to a process that is no longer here.
    stale = verify.reap(conn)
    if stale:
        print(f"closed {stale} audit(s) left running by a previous process")
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.conn = conn                       # one connection, guarded by _lock
    print(f"MemeSol dashboard on http://{host}:{port}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    serve()
