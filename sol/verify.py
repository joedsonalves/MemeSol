"""Is this wallet worth following, or is it the bait?

A wallet with a beautiful P&L is not automatically a wallet worth copying. The
pattern I am actually afraid of is the one built to be copied: a promoter who
launches or gets allocated a token early, posts a screenshot of the gains, and
makes the real money on the people who follow it in. From the outside that
wallet and a genuinely skilled trader produce the same green numbers.

So this module does two things, and keeps them apart on purpose:

1. **Evidence** (`evidence()`) — facts pulled from GMGN and from what the bot
   has already recorded, plus a set of signals computed locally, deterministically,
   with no judgement in them. Same wallet, same day, same numbers.
2. **Judgement** (`ask()`) — those facts handed to Claude, through the CLI
   already authenticated on this machine, which weighs them and returns a
   verdict with its reasoning.

Keeping them apart matters because only the first half is reproducible. When a
verdict looks wrong six weeks from now, the evidence it was based on is stored
next to it and I can see whether the facts changed or the reading did.

**What a pass does not mean.** It is a heuristic read of on-chain behaviour by
a language model. It is not an audit, not a guarantee, and it cannot see an
off-chain agreement. It is one more reason to look closer, never a reason to
stop looking.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import time
from typing import Any

from . import config, gmgn, store, tracker
from .errors import MemeSolError, RateLimited

#: How long Claude gets. A verification that hangs must not hold a thread
#: forever, and a slow answer is still worth having.
TIMEOUT_SEC = 300

VERDICTS = ("pass", "caution", "fail")

#: A verification that has been "running" longer than this is not running. The
#: thread that owned it died with its process - killing the dashboard mid-audit
#: is the obvious way - and nothing else was ever going to finish that row. It
#: showed on screen as a spinner that turned forever.
STALE_SEC = TIMEOUT_SEC + 120


# --- the facts -----------------------------------------------------------

def _holdings_signals(conn: sqlite3.Connection, address: str) -> dict:
    """What the latest holdings snapshot says, reduced to numbers."""
    newest = store.row(
        conn, "SELECT MAX(snapshot_at) AS at FROM target_holdings WHERE address = ?",
        (address,))
    if not newest or not newest["at"]:
        return {}
    rows = store.rows(
        conn,
        "SELECT * FROM target_holdings WHERE address = ? AND snapshot_at = ?",
        (address, newest["at"]))
    if not rows:
        return {}

    open_rows = [r for r in rows if r["balance"] > 0]
    value = sum(r["usd_value"] for r in open_rows)
    biggest = max((r["usd_value"] for r in open_rows), default=0.0)
    profits = [r["total_profit"] for r in rows]
    best = max(profits, default=0.0)
    total_profit = sum(profits)

    return {
        "tokens_tracked": len(rows),
        "tokens_open": len(open_rows),
        "open_value_usd": round(value, 2),
        "largest_position_share": round(biggest / value, 3) if value else 0,
        "total_profit_usd": round(total_profit, 2),
        # If nearly all the profit is one token, the record is one trade.
        "best_token_share_of_profit":
            round(best / total_profit, 3) if total_profit > 0 else 0,
        "losers": sum(1 for p in profits if p < 0),
        "winners": sum(1 for p in profits if p > 0),
        "honeypot_flagged": sum(1 for r in rows if r["is_honeypot"] == 1),
        "launchpads": sorted({r["launchpad"] for r in rows if r["launchpad"]})[:8],
    }


def _activity_signals(conn: sqlite3.Connection, address: str) -> dict:
    counts = {r["event_type"]: r["n"] for r in store.rows(
        conn, "SELECT event_type, COUNT(*) AS n FROM target_activity "
              "WHERE address = ? GROUP BY event_type", (address,))}
    buys = store.rows(
        conn, "SELECT cost_usd FROM target_activity WHERE address = ? "
              "AND event_type = 'buy' ORDER BY cost_usd", (address,))
    sizes = [b["cost_usd"] for b in buys if b["cost_usd"]]
    span = store.row(
        conn, "SELECT MIN(timestamp) AS first, MAX(timestamp) AS last "
              "FROM target_activity WHERE address = ?", (address,)) or {}
    return {
        "buys_seen": counts.get("buy", 0),
        "sells_seen": counts.get("sell", 0),
        "transfers_in_seen": counts.get("transferIn", 0),
        "transfers_out_seen": counts.get("transferOut", 0),
        "median_buy_usd": round(sizes[len(sizes) // 2], 2) if sizes else 0,
        "smallest_buy_usd": round(sizes[0], 2) if sizes else 0,
        "largest_buy_usd": round(sizes[-1], 2) if sizes else 0,
        "first_seen": span.get("first"),
        "last_seen": span.get("last"),
    }


def _created_tokens(address: str, patience_sec: int = 120) -> dict:
    """Has this wallet launched tokens itself?

    The single most important question here. A wallet that trades profitably in
    coins it created is not a trader with an edge - it is the house, and
    copying it means buying what it is selling.

    This one call is worth waiting for. Everywhere else a rate limit means
    "skip it and move on", because the next cycle is seconds away. Here there
    is no next cycle: an audit runs when I ask for it, and losing *this* field
    means the verdict is decided without the check that would have decided it.
    An audit already returned a `fail` partly because this came back 429, which
    is the right call on the evidence and the wrong reason to have made it.
    """
    try:
        payload = gmgn.created_tokens(address)
    except RateLimited:
        wait = min(gmgn.cooldown_remaining() + 2, patience_sec)
        if wait <= 0:
            return {"available": False, "error": "rate limited"}
        time.sleep(wait)
        try:
            payload = gmgn.created_tokens(address)
        except MemeSolError as exc:
            return {"available": False, "error": f"still rate limited: {exc}"[:200]}
    except MemeSolError as exc:
        return {"available": False, "error": str(exc)[:200]}
    tokens = payload.get("tokens") or []
    return {
        "available": True,
        "count": len(tokens),
        "examples": [
            {"symbol": t.get("symbol"), "ath_market_cap": t.get("ath_market_cap"),
             "graduated": t.get("is_graduated") or t.get("graduated")}
            for t in tokens[:5]
        ],
    }


def evidence(conn: sqlite3.Connection, address: str, fresh: bool = True) -> dict:
    """Everything known about the wallet, as facts with no judgement attached."""
    read_error = ""
    if fresh:
        try:
            tracker.poll(conn, address, periods=("7d", "30d"))
        except Exception as exc:
            # Work with whatever is already stored rather than fail outright -
            # but *say* that the read failed. An empty evidence pack and a
            # genuinely dormant wallet look identical, and the difference
            # decides whether "no data" is a red flag or a broken call.
            read_error = f"{type(exc).__name__}: {exc}"[:300]

    stats = {}
    for period in ("7d", "30d"):
        row = store.row(
            conn, "SELECT * FROM target_stats WHERE address = ? AND period = ? "
                  "ORDER BY snapshot_at DESC LIMIT 1", (address, period))
        if row:
            stats[period] = {
                "realized_profit_usd": round(row["realized_profit"], 2),
                "unrealized_profit_usd": round(row["unrealized_profit"], 2),
                "total_cost_usd": round(row["total_cost"], 2),
                "pnl_ratio": round(row["pnl"], 3),
                "winrate": round(row["winrate"], 3),
                "buys": row["buys"],
                "sells": row["sells"],
                "tokens_traded": row["token_num"],
                "avg_hold_hours": round(row["avg_hold_sec"] / 3600, 1),
                "native_balance_sol": round(row["native_balance"], 2),
                "tags": row["tags"],
            }

    return {
        "address": address,
        "chain": config.CHAIN,
        "read_error": read_error or None,
        "stats": stats,
        "holdings": _holdings_signals(conn, address),
        "activity_sample": _activity_signals(conn, address),
        "created_tokens": _created_tokens(address),
    }


# --- the judgement -------------------------------------------------------

PROMPT = """You are auditing a Solana wallet that someone is considering
copy-trading. Their question is not "is it profitable" - the numbers already
say that. Their question is "is this profit real skill I can ride, or is this
wallet bait designed to be copied?"

The failure mode they are afraid of, in their words: a wallet that looks
wonderful and exists to lure small followers onto a hook.

Weigh the evidence below. Pay particular attention to:

- **Created tokens.** A wallet trading profitably in coins it launched itself is
  the house, not a trader. Copying it means buying what it is selling. This is
  close to disqualifying on its own.
- **Concentration of the record.** If nearly all profit comes from one token,
  the "record" is one trade and may not repeat.
- **Win rate that is too clean.** A 100% win rate across a handful of tokens is
  more often a short sample, a wallet that never realises losers, or a wallet
  whose losers were moved elsewhere, than genuine skill.
- **Position sizes.** Tiny buys alongside a huge headline profit suggests the
  visible activity is not where the money was made.
- **Honeypot-flagged holdings.** Some are tokenised stocks and other
  transfer-restricted RWAs, which trip naive detectors and are not evidence of
  anything. Weigh them accordingly rather than counting them blindly.
- **Hold time.** Seconds-long holds are a bot or a sniper; multi-day holds are a
  position trader. Neither is bad, but they are different things to copy.
- **Transfers.** Large transfer-in counts are usually fee-share or airdrop
  drips, not trading. They should not be read as activity.
- **`read_error`.** If that field is set, the data fetch itself failed and the
  evidence is incomplete through no fault of the wallet. Say so, and return
  "caution" - absence of data is not evidence of anything.
- **`created_tokens.available: false`** means that specific check could not be
  run. Treat it as unknown rather than as clean, and let it cap the verdict at
  "caution" on its own - it is the check most likely to change the answer.

Be sceptical but fair, and say what would change your mind. If the evidence is
thin, say so and return "caution" rather than guessing - the person will read a
"pass" as permission to risk money.

EVIDENCE (JSON):
{evidence}

Reply with ONLY a JSON object, no prose and no code fence:

{{"verdict": "pass" | "caution" | "fail",
  "score": <0-100 integer, how confident you are this wallet is worth copying>,
  "headline": "<one sentence, under 120 characters>",
  "reasons": ["<a specific finding, citing a number from the evidence>", ...],
  "red_flags": ["<anything that argues against copying>", ...],
  "would_change_my_mind": "<what evidence would flip this verdict>"}}"""


def ask(evidence_pack: dict, timeout: int = TIMEOUT_SEC) -> dict:
    """Hand the facts to Claude and get a verdict back.

    Uses the `claude` CLI already signed in on this machine, so there is no API
    key in this project and no second account to manage.
    """
    binary = shutil.which("claude") or shutil.which("claude.cmd")
    if not binary:
        raise MemeSolError(
            "the `claude` CLI is not on PATH - verification needs it, since it "
            "is what carries the signed-in session")

    prompt = PROMPT.format(evidence=json.dumps(evidence_pack, indent=1, default=str))
    try:
        done = subprocess.run(
            [binary, "-p", prompt, "--output-format", "json"],
            capture_output=True, text=True, timeout=timeout, shell=False,
            encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        raise MemeSolError(f"the verification timed out after {timeout}s") from exc

    if done.returncode != 0:
        raise MemeSolError(f"claude exited {done.returncode}: "
                           f"{(done.stderr or done.stdout)[:300]}")

    try:
        envelope = json.loads(done.stdout)
        text = envelope.get("result") if isinstance(envelope, dict) else done.stdout
    except json.JSONDecodeError:
        text = done.stdout

    return _parse_verdict(text or "")


def _parse_verdict(text: str) -> dict:
    """Pull the JSON object out of the reply, tolerating a stray code fence."""
    body = text.strip()
    if body.startswith("```"):
        body = body.split("```")[1]
        body = body[4:] if body.lower().startswith("json") else body
    start, end = body.find("{"), body.rfind("}")
    if start == -1:
        raise MemeSolError(f"no verdict JSON in the reply: {text[:200]}")
    if end < start:
        # The object opened and never closed: the reply was cut off. Saying so
        # is better than a generic parse error, because the fix is to run it
        # again rather than to go looking for a bug.
        raise MemeSolError(
            "the reply was cut off before the verdict closed - run the "
            f"verification again. Got {len(body)} characters ending: "
            f"...{body[-120:]}")
    try:
        parsed = json.loads(body[start:end + 1])
    except json.JSONDecodeError as exc:
        raise MemeSolError(f"unparseable verdict: {text[:200]}") from exc

    verdict = str(parsed.get("verdict", "")).strip().lower()
    if verdict not in VERDICTS:
        raise MemeSolError(f"unknown verdict {verdict!r}")
    try:
        score = max(0, min(100, int(parsed.get("score", 0))))
    except (TypeError, ValueError):
        score = 0
    return {
        "verdict": verdict,
        "score": score,
        "headline": str(parsed.get("headline", ""))[:300],
        "reasons": [str(r)[:400] for r in (parsed.get("reasons") or [])][:10],
        "red_flags": [str(r)[:400] for r in (parsed.get("red_flags") or [])][:10],
        "would_change_my_mind": str(parsed.get("would_change_my_mind", ""))[:500],
    }


# --- storing it ----------------------------------------------------------

def reap(conn: sqlite3.Connection) -> int:
    """Close out audits whose process is gone. Safe to call at any time."""
    cutoff = store.now() - STALE_SEC
    cursor = conn.execute(
        "UPDATE verifications SET status = 'failed', "
        "headline = 'the audit did not finish - its process stopped before it "
        "could report. Run it again.' "
        "WHERE status = 'running' AND at < ?", (cutoff,))
    return cursor.rowcount or 0


def latest(conn: sqlite3.Connection, address: str) -> dict | None:
    row = store.row(
        conn, "SELECT * FROM verifications WHERE address = ? "
              "ORDER BY at DESC LIMIT 1", (address,))
    if not row:
        return None
    # A row that claims to be running but has aged out is reaped on read, so a
    # stale spinner cannot outlive the request that noticed it.
    if row["status"] == "running" and store.now() - row["at"] > STALE_SEC:
        reap(conn)
        row = store.row(
            conn, "SELECT * FROM verifications WHERE address = ? "
                  "ORDER BY at DESC LIMIT 1", (address,))
    for key in ("reasons", "red_flags", "evidence"):
        try:
            row[key] = json.loads(row[key]) if row[key] else None
        except json.JSONDecodeError:
            row[key] = None
    return row


def start(conn: sqlite3.Connection, address: str) -> int:
    # Any earlier attempt for this wallet is over, whatever it still says.
    # Re-verify is also the manual way out of a stuck row.
    conn.execute(
        "UPDATE verifications SET status = 'failed', "
        "headline = 'superseded by a newer audit' "
        "WHERE address = ? AND status = 'running'", (address,))
    return store.insert(conn, "verifications", {
        "address": address, "at": store.now(), "status": "running",
        "verdict": "", "score": 0, "headline": "", "reasons": "[]",
        "red_flags": "[]", "would_change_my_mind": "", "evidence": "{}",
    })


def finish(conn: sqlite3.Connection, row_id: int, verdict: dict,
           evidence_pack: dict) -> None:
    store.update(conn, "verifications", {
        "status": "done", "at": store.now(),
        "verdict": verdict["verdict"], "score": verdict["score"],
        "headline": verdict["headline"],
        "reasons": json.dumps(verdict["reasons"]),
        "red_flags": json.dumps(verdict["red_flags"]),
        "would_change_my_mind": verdict["would_change_my_mind"],
        "evidence": json.dumps(evidence_pack, default=str)[:60000],
    }, "id = ?", (row_id,))


def fail(conn: sqlite3.Connection, row_id: int, error: str) -> None:
    store.update(conn, "verifications", {
        "status": "failed", "at": store.now(), "headline": error[:300],
    }, "id = ?", (row_id,))


def run(conn: sqlite3.Connection, address: str) -> dict:
    """The whole thing, start to finish. Blocking - callers use a thread."""
    row_id = start(conn, address)
    try:
        pack = evidence(conn, address)
        verdict = ask(pack)
    except MemeSolError as exc:
        fail(conn, row_id, str(exc))
        raise
    except Exception as exc:                       # never leave it "running"
        fail(conn, row_id, repr(exc))
        raise
    finish(conn, row_id, verdict, pack)
    return verdict
