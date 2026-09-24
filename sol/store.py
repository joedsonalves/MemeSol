"""Storage: sqlite3, no ORM.

Three shapes live here.

**Targets and what they did.** Their holdings and stats are *snapshots* -
append-only rows with a timestamp, never updated in place, so a parsing bug can
be corrected by writing better rows instead of by losing the history. Their
transactions are keyed by `tx_hash`, so re-reading the same page of activity
costs nothing and never double-counts.

**My positions.** These *are* updated in place, because a position has a
current state and the exit engine reads it every few seconds. Everything that
happened to it is appended to `position_events` instead, so the row can change
without the story being lost.

**What I refused to do.** Every skipped trigger, with its reason. The skip log
is as interesting as the trade log: it is the only record of the trades the
rules cost me.

One deliberate piece of over-preparation: every target transaction carries the
balance before it, the balance after it, and the fraction that implies. Nothing
in v1 reads `fraction` - it is there so `proportional` mirroring is a branch
later instead of a migration. See ADR 004.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS targets (
    address        TEXT PRIMARY KEY,
    label          TEXT NOT NULL DEFAULT '',
    active         INTEGER NOT NULL DEFAULT 1,
    allocation_usd REAL NOT NULL DEFAULT 0,      -- 0 = no per-target cap
    mirror_mode    TEXT NOT NULL DEFAULT 'proportional',
    added_at       INTEGER NOT NULL,
    note           TEXT NOT NULL DEFAULT '',
    -- newest signature already read off the chain for this wallet, so a quiet
    -- wallet costs one call that returns nothing instead of a page to re-read
    last_signature TEXT NOT NULL DEFAULT '',
    -- when the chain was last read for it, and why that read stopped short
    -- (empty when it did not) - the log said it, the dashboard could not
    chain_read_at  INTEGER,
    chain_note     TEXT NOT NULL DEFAULT ''
);

-- Append-only. One row per token per read.
CREATE TABLE IF NOT EXISTS target_holdings (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    address            TEXT NOT NULL,
    token_address      TEXT NOT NULL,
    symbol             TEXT NOT NULL DEFAULT '',
    name               TEXT NOT NULL DEFAULT '',
    balance            REAL NOT NULL DEFAULT 0,   -- quantity still held
    usd_value          REAL NOT NULL DEFAULT 0,
    accu_cost          REAL NOT NULL DEFAULT 0,   -- cost basis of what is held
    history_bought_cost REAL NOT NULL DEFAULT 0,
    history_sold_income REAL NOT NULL DEFAULT 0,
    realized_profit    REAL NOT NULL DEFAULT 0,
    unrealized_profit  REAL NOT NULL DEFAULT 0,
    total_profit       REAL NOT NULL DEFAULT 0,
    total_profit_pnl   REAL NOT NULL DEFAULT 0,   -- ratio: 1.5 = +150%
    buys               INTEGER NOT NULL DEFAULT 0,
    sells              INTEGER NOT NULL DEFAULT 0,
    transfer_ins       INTEGER NOT NULL DEFAULT 0,
    transfer_outs      INTEGER NOT NULL DEFAULT 0,
    price              REAL NOT NULL DEFAULT 0,
    liquidity          REAL NOT NULL DEFAULT 0,
    is_honeypot        INTEGER,                   -- NULL = unknown, never 0
    launchpad          TEXT NOT NULL DEFAULT '',
    start_holding_at   INTEGER,
    last_active_at     INTEGER,
    snapshot_at        INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_holdings_addr_at
    ON target_holdings(address, snapshot_at DESC);

-- Append-only. One row per read, per period.
CREATE TABLE IF NOT EXISTS target_stats (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    address           TEXT NOT NULL,
    period            TEXT NOT NULL,              -- 1d / 7d / 30d
    realized_profit   REAL NOT NULL DEFAULT 0,
    unrealized_profit REAL NOT NULL DEFAULT 0,
    total_cost        REAL NOT NULL DEFAULT 0,
    pnl               REAL NOT NULL DEFAULT 0,    -- ratio
    winrate           REAL NOT NULL DEFAULT 0,    -- 0..1, from pnl_stat
    buys              INTEGER NOT NULL DEFAULT 0,  -- payload calls these buy/sell
    sells             INTEGER NOT NULL DEFAULT 0,
    token_num         INTEGER NOT NULL DEFAULT 0,
    avg_hold_sec      REAL NOT NULL DEFAULT 0,
    native_balance    REAL NOT NULL DEFAULT 0,     -- SOL left to trade with
    tags              TEXT NOT NULL DEFAULT '',
    raw               TEXT NOT NULL DEFAULT '',   -- the whole payload, kept
    snapshot_at       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_stats_addr_at
    ON target_stats(address, period, snapshot_at DESC);

-- Keyed by tx_hash: re-reading the same page is free and never double-counts.
CREATE TABLE IF NOT EXISTS target_activity (
    tx_hash        TEXT NOT NULL,
    address        TEXT NOT NULL,
    event_type     TEXT NOT NULL,                 -- buy/sell/transferIn/transferOut
    token_address  TEXT NOT NULL,
    symbol         TEXT NOT NULL DEFAULT '',
    token_amount   REAL NOT NULL DEFAULT 0,
    cost_usd       REAL NOT NULL DEFAULT 0,
    buy_cost_usd   REAL NOT NULL DEFAULT 0,       -- on a sell: basis of what left
    price_usd      REAL NOT NULL DEFAULT 0,
    gas_usd        REAL NOT NULL DEFAULT 0,
    launchpad      TEXT NOT NULL DEFAULT '',
    -- for proportional mirroring (ADR 004); unread in v1, recorded from day one
    balance_before REAL,
    balance_after  REAL,
    fraction       REAL,                          -- delta / balance_before
    timestamp      INTEGER NOT NULL,
    seen_at        INTEGER NOT NULL,
    handled        INTEGER NOT NULL DEFAULT 0,    -- has the mirror looked at it
    PRIMARY KEY (tx_hash, address, token_address, event_type)
);
CREATE INDEX IF NOT EXISTS idx_activity_addr_ts
    ON target_activity(address, timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_activity_unhandled
    ON target_activity(handled, timestamp DESC);

-- My positions. Updated in place; the story is in position_events.
CREATE TABLE IF NOT EXISTS positions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    token_address   TEXT NOT NULL,
    symbol          TEXT NOT NULL DEFAULT '',
    source_address  TEXT NOT NULL DEFAULT '',     -- which target triggered it
    source_tx_hash  TEXT NOT NULL DEFAULT '',
    target_price    REAL NOT NULL DEFAULT 0,      -- what the target paid
    signal_at       INTEGER,                      -- when the target traded
    qty             REAL NOT NULL DEFAULT 0,
    entry_price     REAL NOT NULL DEFAULT 0,
    entry_cost_usd  REAL NOT NULL DEFAULT 0,   -- basis of what is STILL held
    initial_cost_usd REAL NOT NULL DEFAULT 0,  -- what this buy spent; never changes
    opened_at       INTEGER NOT NULL,
    state           TEXT NOT NULL DEFAULT 'open', -- open / trailing / closed
    peak_price      REAL NOT NULL DEFAULT 0,      -- tracked once trailing is armed
    armed_at        INTEGER,                      -- when the stop-win fired
    last_price      REAL NOT NULL DEFAULT 0,
    last_priced_at  INTEGER,
    closed_at       INTEGER,
    exit_reason     TEXT NOT NULL DEFAULT '',
    exit_price      REAL NOT NULL DEFAULT 0,
    proceeds_usd    REAL NOT NULL DEFAULT 0,
    realized_pnl    REAL NOT NULL DEFAULT 0,
    fees_usd        REAL NOT NULL DEFAULT 0,
    paper           INTEGER NOT NULL DEFAULT 1,   -- 1 until real money bought it
    order_id        TEXT NOT NULL DEFAULT '',
    -- the counterfactual ADR 002 promised to measure
    stopwin_price   REAL NOT NULL DEFAULT 0,
    -- a mimicked position is an *operation* with its own capital envelope:
    -- what it was given, and what is sitting idle inside it after a copied
    -- sell. A re-buy spends from the idle part, never from a fresh stake.
    envelope_usd      REAL NOT NULL DEFAULT 0,
    envelope_free_usd REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_positions_state ON positions(state, opened_at DESC);

CREATE TABLE IF NOT EXISTS position_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    position_id INTEGER NOT NULL,
    at          INTEGER NOT NULL,
    kind        TEXT NOT NULL,     -- opened/armed/peak/sold/failed/manual/note
    price       REAL NOT NULL DEFAULT 0,
    detail      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_events_position ON position_events(position_id, at);

-- Everything I did not buy, and why.
CREATE TABLE IF NOT EXISTS skips (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    at            INTEGER NOT NULL,
    address       TEXT NOT NULL DEFAULT '',
    token_address TEXT NOT NULL DEFAULT '',
    symbol        TEXT NOT NULL DEFAULT '',
    tx_hash       TEXT NOT NULL DEFAULT '',
    reason        TEXT NOT NULL,
    detail        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_skips_at ON skips(at DESC);

-- Every call that left the machine. Without this, "am I close to the limit?"
-- is a guess, and the only feedback GMGN gives is a five-minute ban.
CREATE TABLE IF NOT EXISTS api_calls (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    at        INTEGER NOT NULL,
    route     TEXT NOT NULL,
    weight    INTEGER NOT NULL DEFAULT 0,
    outcome   TEXT NOT NULL DEFAULT 'ok'   -- ok / rate_limited / failed
);
CREATE INDEX IF NOT EXISTS idx_api_calls_at ON api_calls(at DESC);

-- A verdict on whether a wallet is worth copying, with the evidence it was
-- based on stored alongside it. When a verdict looks wrong later, I need to
-- know whether the facts changed or the reading did.
CREATE TABLE IF NOT EXISTS verifications (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    address              TEXT NOT NULL,
    at                   INTEGER NOT NULL,
    status               TEXT NOT NULL DEFAULT 'running',  -- running/done/failed
    verdict              TEXT NOT NULL DEFAULT '',         -- pass/caution/fail
    score                INTEGER NOT NULL DEFAULT 0,
    headline             TEXT NOT NULL DEFAULT '',
    reasons              TEXT NOT NULL DEFAULT '[]',
    red_flags            TEXT NOT NULL DEFAULT '[]',
    would_change_my_mind TEXT NOT NULL DEFAULT '',
    evidence             TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_verifications_addr
    ON verifications(address, at DESC);

-- Wallets the finder turned up, including the ones it rejected. Keeping the
-- rejects is the point: "what did my gates cost me" is a question I can only
-- answer if the answers are still here.
CREATE TABLE IF NOT EXISTS candidates (
    address         TEXT PRIMARY KEY,
    -- which chain it trades on: the finder screens and the runner copies
    -- only this bot's chain; a wallet from another one waits in the bank
    chain           TEXT NOT NULL DEFAULT 'sol',
    source          TEXT NOT NULL DEFAULT '',   -- smartmoney / kol
    tags            TEXT NOT NULL DEFAULT '',
    name            TEXT NOT NULL DEFAULT '',
    trades_seen     INTEGER NOT NULL DEFAULT 0, -- times it appeared in a sweep
    first_seen      INTEGER NOT NULL,
    last_seen       INTEGER NOT NULL,
    screened_at     INTEGER,
    realized_profit REAL NOT NULL DEFAULT 0,
    total_profit    REAL NOT NULL DEFAULT 0,
    total_cost      REAL NOT NULL DEFAULT 0,
    roi             REAL NOT NULL DEFAULT 0,
    buys            INTEGER NOT NULL DEFAULT 0,
    sells           INTEGER NOT NULL DEFAULT 0,
    period          TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'new',  -- new/shortlisted/rejected/added/dismissed
    reject_reason   TEXT NOT NULL DEFAULT '',
    -- The deep profile: what aggregate ROI cannot show. A wallet that turned
    -- $1k into $100k on one token and lost small on forty others has a
    -- mediocre blended ROI and is exactly the wallet worth finding.
    profiled_at     INTEGER,
    best_multiple   REAL NOT NULL DEFAULT 0,   -- biggest single-token result, e.g. 54.9
    best_realized   REAL NOT NULL DEFAULT 0,   -- same, counting only what was sold
    best_symbol     TEXT NOT NULL DEFAULT '',
    moonshots       INTEGER NOT NULL DEFAULT 0, -- tokens above the moonshot bar
    tokens_profiled INTEGER NOT NULL DEFAULT 0,
    avg_hold_hours  REAL NOT NULL DEFAULT 0,
    style           TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_candidates_status
    ON candidates(status, realized_profit DESC);

-- Tokens whose profit ranking has not been read yet. A sweep cannot mine
-- thirty tokens in one go without being rate-limited, so it queues them and
-- the runner works through the queue a few per cycle, forever.
CREATE TABLE IF NOT EXISTS find_queue (
    token_address TEXT PRIMARY KEY,
    symbol        TEXT NOT NULL DEFAULT '',
    added_at      INTEGER NOT NULL,
    mined_at      INTEGER,
    wallets_found INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_find_queue_pending ON find_queue(mined_at, added_at);

-- The cooldown, shared. GMGN bans an IP, not a process - and the runner, the
-- dashboard and any script I run by hand all leave from the same IP. Each one
-- keeping its own in-memory cooldown meant a process backing off correctly
-- while the other two kept calling and extended the ban for everybody. Seven
-- separate episodes in one day read as 36 bans for exactly that reason.
CREATE TABLE IF NOT EXISTS rate_limit (
    id       INTEGER PRIMARY KEY CHECK (id = 1),
    until    INTEGER NOT NULL DEFAULT 0,
    noted_at INTEGER NOT NULL DEFAULT 0,
    route    TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Live orders from submission to a final answer (sol/orders.py). Nothing
-- becomes a position until its order here is confirmed, and nothing is
-- called failed until GMGN says so.
CREATE TABLE IF NOT EXISTS orders (
    order_id      TEXT PRIMARY KEY,
    kind          TEXT NOT NULL,                 -- buy / add / sell
    token_address TEXT NOT NULL,
    position_id   INTEGER,
    usd           REAL NOT NULL DEFAULT 0,       -- buy / add: what was spent
    percent       INTEGER NOT NULL DEFAULT 0,    -- sell
    reason        TEXT NOT NULL DEFAULT '',
    context       TEXT NOT NULL DEFAULT '{}',    -- what settling it needs
    status        TEXT NOT NULL DEFAULT 'pending',  -- pending/confirmed/failed/unknown
    submitted_at  INTEGER NOT NULL,
    checked_at    INTEGER,
    settled_at    INTEGER,
    detail        TEXT NOT NULL DEFAULT ''
);

-- Cash moved between chains (ADR 006). In paper the rebalancer makes the
-- move; in live it cannot - GMGN does not bridge - and a row records what it
-- asked for. Append-only: a move is history, not a balance.
CREATE TABLE IF NOT EXISTS conversions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          INTEGER NOT NULL,
    from_chain  TEXT NOT NULL,
    to_chain    TEXT NOT NULL,
    usd         REAL NOT NULL DEFAULT 0,      -- what left the source chain
    fee_usd     REAL NOT NULL DEFAULT 0,      -- what the bridge kept
    paper       INTEGER NOT NULL DEFAULT 1,
    status      TEXT NOT NULL DEFAULT 'done', -- done / asked (live: bridge by hand)
    detail      TEXT NOT NULL DEFAULT ''
);

-- One row, overwritten: is the runner alive and when did it last complete.
CREATE TABLE IF NOT EXISTS heartbeat (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    last_cycle  INTEGER,
    last_error  TEXT NOT NULL DEFAULT '',
    error_at    INTEGER,
    cycles      INTEGER NOT NULL DEFAULT 0
);
"""


def now() -> int:
    return int(time.time())


def connect(path: Path | None = None) -> sqlite3.Connection:
    """Open the database, creating it if needed.

    WAL because the dashboard reads while the runner writes, and the dashboard
    being slow must never be a reason the hunt stops.

    `check_same_thread=False` because the dashboard serves requests on a thread
    pool. Every caller that shares a connection across threads serialises its
    own access - `web.py` holds a lock around each request - and the runner is a
    separate process, which is WAL's problem to solve, not the GIL's.
    """
    target = Path(path) if path else config.DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=30, isolation_level=None,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    migrate(conn)
    return conn


def rows(conn: sqlite3.Connection, sql: str, args: Iterable[Any] = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, tuple(args)).fetchall()]


def row(conn: sqlite3.Connection, sql: str, args: Iterable[Any] = ()) -> dict | None:
    found = conn.execute(sql, tuple(args)).fetchone()
    return dict(found) if found else None


#: Alias, so helpers that take a local named `row` can still reach the query.
row_of = row


def insert(conn: sqlite3.Connection, table: str, data: dict) -> int:
    keys = list(data)
    sql = (
        f"INSERT INTO {table} ({', '.join(keys)}) "
        f"VALUES ({', '.join('?' for _ in keys)})"
    )
    return conn.execute(sql, [data[k] for k in keys]).lastrowid or 0


def update(conn: sqlite3.Connection, table: str, data: dict, where: str, args: Iterable[Any]) -> None:
    sets = ", ".join(f"{k} = ?" for k in data)
    conn.execute(f"UPDATE {table} SET {sets} WHERE {where}", [*data.values(), *args])


#: Columns added after the first schema shipped. sqlite has no "ADD COLUMN IF
#: NOT EXISTS", and a migration that fails on a fresh database is worse than
#: none, so each one is attempted and its "duplicate column" refusal ignored.
MIGRATIONS = (
    ("positions", "initial_cost_usd", "REAL NOT NULL DEFAULT 0"),
    ("candidates", "profiled_at", "INTEGER"),
    ("candidates", "best_multiple", "REAL NOT NULL DEFAULT 0"),
    ("candidates", "best_realized", "REAL NOT NULL DEFAULT 0"),
    ("candidates", "best_symbol", "TEXT NOT NULL DEFAULT ''"),
    ("candidates", "moonshots", "INTEGER NOT NULL DEFAULT 0"),
    ("candidates", "tokens_profiled", "INTEGER NOT NULL DEFAULT 0"),
    ("candidates", "avg_hold_hours", "REAL NOT NULL DEFAULT 0"),
    ("candidates", "style", "TEXT NOT NULL DEFAULT ''"),
    ("target_holdings", "realized_profit_pnl", "REAL NOT NULL DEFAULT 0"),
    ("targets", "last_signature", "TEXT NOT NULL DEFAULT ''"),
    ("positions", "envelope_usd", "REAL NOT NULL DEFAULT 0"),
    ("positions", "envelope_free_usd", "REAL NOT NULL DEFAULT 0"),
    ("target_stats", "token_num", "INTEGER NOT NULL DEFAULT 0"),
    ("target_stats", "avg_hold_sec", "REAL NOT NULL DEFAULT 0"),
    ("target_stats", "native_balance", "REAL NOT NULL DEFAULT 0"),
    ("target_stats", "tags", "TEXT NOT NULL DEFAULT ''"),
    ("positions", "suspect_price", "REAL NOT NULL DEFAULT 0"),
    ("positions", "last_liquidity", "REAL NOT NULL DEFAULT 0"),
    ("target_activity", "quote", "TEXT NOT NULL DEFAULT ''"),
    ("positions", "net_order_id", "TEXT NOT NULL DEFAULT ''"),
    ("targets", "chain_read_at", "INTEGER"),
    ("targets", "chain_note", "TEXT NOT NULL DEFAULT ''"),
    ("candidates", "chain", "TEXT NOT NULL DEFAULT 'sol'"),
    # ADR 006: every target, trade, position and order carries its chain.
    ("targets", "chain", "TEXT NOT NULL DEFAULT 'sol'"),
    ("targets", "last_block", "INTEGER NOT NULL DEFAULT 0"),
    ("target_activity", "chain", "TEXT NOT NULL DEFAULT 'sol'"),
    ("positions", "chain", "TEXT NOT NULL DEFAULT 'sol'"),
    ("orders", "chain", "TEXT NOT NULL DEFAULT 'sol'"),
)


def migrate(conn: sqlite3.Connection) -> None:
    for table, column, decl in MIGRATIONS:
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
        except sqlite3.OperationalError:
            continue        # already there
    # Backfill the spend of positions opened before the column existed. Their
    # entry cost has only shrunk, so it is a floor, not a guess.
    conn.execute(
        "UPDATE positions SET initial_cost_usd = entry_cost_usd + proceeds_usd "
        "WHERE initial_cost_usd = 0"
    )
    # A position opened before operations existed was given exactly its stake.
    conn.execute(
        "UPDATE positions SET envelope_usd = initial_cost_usd WHERE envelope_usd = 0"
    )


def beat(conn: sqlite3.Connection, error: str = "") -> None:
    """Record that a cycle completed, or that it did not."""
    conn.execute(
        "INSERT INTO heartbeat (id, last_cycle, cycles) VALUES (1, ?, 1) "
        "ON CONFLICT(id) DO UPDATE SET last_cycle = excluded.last_cycle, "
        "cycles = heartbeat.cycles + 1",
        (now(),),
    )
    # A cleared error matters as much as a recorded one: a stale message on the
    # dashboard is read as "it is still broken" long after it recovered.
    conn.execute(
        "UPDATE heartbeat SET last_error = ?, error_at = ? WHERE id = 1",
        (error[:1000], now() if error else None),
    )


def note_cooldown(until: float, route: str = "") -> None:
    """Tell every other process that this IP is in the penalty box."""
    try:
        conn = connect()
        try:
            conn.execute(
                "INSERT INTO rate_limit (id, until, noted_at, route) "
                "VALUES (1, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "until = MAX(rate_limit.until, excluded.until), "
                "noted_at = excluded.noted_at, route = excluded.route",
                (int(until), now(), route[:60]))
        finally:
            conn.close()
    except Exception:
        pass


def clear_cooldown() -> None:
    """Drop the shared cooldown outright.

    Deliberately a separate function rather than `note_cooldown(0)`, because
    noting takes the MAX - a ban must never be shortened by a later, smaller
    claim, since believing a ban is over early is the one mistake that
    guarantees the next one. Clearing is a different intention and says so.
    """
    try:
        conn = connect()
        try:
            conn.execute("UPDATE rate_limit SET until = 0 WHERE id = 1")
        finally:
            conn.close()
    except Exception:
        pass


def shared_cooldown() -> int:
    """Seconds left on the cooldown any process last observed. 0 when clear."""
    try:
        conn = connect()
        try:
            found = row(conn, "SELECT until FROM rate_limit WHERE id = 1")
        finally:
            conn.close()
    except Exception:
        return 0
    return max(0, int((found or {}).get("until", 0) - now()))


def record_call(route: str, weight: int, outcome: str = "ok") -> None:
    """Note one GMGN call. Opens its own connection and never raises.

    Its own connection because this is called from inside the client, which has
    no idea which connection the caller is holding; never raises because
    metering must not be able to kill a cycle it was only supposed to measure.
    """
    try:
        conn = connect()
        try:
            insert(conn, "api_calls", {"at": now(), "route": route[:60],
                                       "weight": int(weight), "outcome": outcome})
        finally:
            conn.close()
    except Exception:
        pass


def call_usage(conn: sqlite3.Connection) -> dict:
    """What I have spent against the rate limit, over the windows that matter."""
    at = now()

    def window(seconds: int) -> dict:
        row = store_row = row_of(
            conn,
            "SELECT COUNT(*) AS calls, COALESCE(SUM(weight), 0) AS weight, "
            "COALESCE(SUM(outcome = 'rate_limited'), 0) AS limited "
            "FROM api_calls WHERE at >= ?", (at - seconds,))
        return dict(store_row or {"calls": 0, "weight": 0, "limited": 0})

    busiest = row_of(
        conn,
        "SELECT route, COUNT(*) AS n FROM api_calls WHERE at >= ? "
        "GROUP BY route ORDER BY n DESC LIMIT 1", (at - 86400,))
    return {
        "minute": window(60),
        "hour": window(3600),
        "day": window(86400),
        "total": row_of(conn, "SELECT COUNT(*) AS calls, "
                              "COALESCE(SUM(outcome = 'rate_limited'), 0) AS limited "
                              "FROM api_calls") or {},
        "busiest_route": busiest or {},
    }


def skip(conn: sqlite3.Connection, reason: str, **fields: Any) -> None:
    """Record a trade I did not take. Never raises - a failed skip log must not
    become the reason the cycle dies."""
    try:
        insert(conn, "skips", {"at": now(), "reason": reason, **fields})
    except sqlite3.Error:
        pass
