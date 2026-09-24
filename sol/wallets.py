"""The targets: which wallets I follow, how much they may spend, how closely.

The design assumes one or two active targets - that is the whole thesis, a
small number of wallets with a real record - but the count is data, not a
constant. Adding a fifth is a row, never a code change.

Each target carries three things the bot needs:

- `active` - paused targets keep their history and stop triggering buys. A
  target that goes cold is paused, not deleted, because its record is the
  evidence for whether my criteria for picking targets were any good.
- `allocation_usd` - how much of the bankroll this target's signals may hold at
  once. `0` means "no cap of its own", bounded only by the global limits.
- `mirror_mode` - how closely I follow it (ADR 004).
"""

from __future__ import annotations

import re
import sqlite3

from . import store
from .errors import MemeSolError

MODES = ("newest_buy", "follow_exit", "proportional")

#: What each mode actually does, in the order a decision gets made: how I get
#: in, how I get out, and what it is for. These strings are the tooltip on the
#: dashboard, so they are written for someone deciding, not documenting.
MODE_HELP = {
    "newest_buy":
        "IN: one stake when the target buys a token it did not hold. "
        "OUT: entirely mine - the stop-win, trailing stop, stop-loss and "
        "time-stop. The target is only a source of entries; what happens after "
        "is my strategy. Needs at least one exit rule switched on, or the sell "
        "button is the only way out.",
    "follow_exit":
        "IN: the same one stake on a new buy. "
        "OUT: mine, plus one thing from the target - when it leaves a token "
        "completely, I leave completely. It does not copy the trimming along "
        "the way, only the final exit. A middle ground: my exits still run, "
        "but I can never be left holding something the target has abandoned.",
    "proportional":
        "IN: one stake on a new buy, and every later scale-in copied at the "
        "same fraction - funded by the operation's own idle cash, never a new "
        "stake. "
        "OUT: the same fraction it sells. It sells 25% of what it held, I sell "
        "25% of what I hold. My own exit rules still run underneath, so a "
        "stop-loss can still save me if the target rides one to zero. This is "
        "full mimicry.",
}
SHIPPED_MODES = ("newest_buy", "follow_exit", "proportional")

#: What a new target follows until I say otherwise. It was newest_buy, and
#: every target I added came in copying only the entry, so I changed each one
#: by hand afterwards - five of them in one evening. Proportional is how I
#: actually follow a wallet; the mode stays one click away on the dashboard.
DEFAULT_MODE = "proportional"

#: The first target, from a wallet I picked by hand off its own record.
SEED = (
    "83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN",
    "Target 1",
    "First target. Picked by hand; its own P&L is on the dashboard every day, "
    "and if that stops looking good it gets paused, not argued with.",
)

#: Base58, 32-44 characters. Solana addresses have no 0, O, I or l.
_ADDRESS = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


def valid_address(address: str, chain: str = "sol") -> bool:
    from . import chains
    return chains.valid_address(chain, address)


def add(conn: sqlite3.Connection, address: str, label: str = "",
        allocation_usd: float = 0.0, mirror_mode: str = DEFAULT_MODE,
        note: str = "", chain: str = "sol") -> None:
    """Follow a wallet on its chain (ADR 006). An EVM address is kept
    lowercase: nodes return it in either case, and one wallet is one row."""
    from . import chains
    chain = chains.get(chain).id
    if not valid_address(address, chain):
        raise MemeSolError(f"{address.strip()!r} is not a {chains.get(chain).name} address")
    address = chains.normalise(chain, address)
    if mirror_mode not in MODES:
        raise MemeSolError(f"unknown mirror mode {mirror_mode!r}")
    if mirror_mode not in SHIPPED_MODES:
        raise MemeSolError(
            f"mirror mode {mirror_mode!r} is specified but not implemented yet - "
            "see ADR 004. Only newest_buy trades today."
        )
    conn.execute(
        "INSERT INTO targets (address, label, active, allocation_usd, mirror_mode, "
        "added_at, note, chain) VALUES (?, ?, 1, ?, ?, ?, ?, ?) "
        "ON CONFLICT(address) DO UPDATE SET label = excluded.label, "
        "allocation_usd = excluded.allocation_usd, mirror_mode = excluded.mirror_mode, "
        "note = excluded.note",
        (address, label or address[:6], float(allocation_usd), mirror_mode,
         store.now(), note, chain),
    )


def set_mode(conn: sqlite3.Connection, address: str, mode: str) -> None:
    """Change how closely a target is followed, without touching its history."""
    if mode not in SHIPPED_MODES:
        raise MemeSolError(f"{mode!r} is not a mirror mode I can run")
    conn.execute("UPDATE targets SET mirror_mode = ? WHERE address = ?",
                 (mode, address.strip()))


def set_active(conn: sqlite3.Connection, address: str, active: bool) -> None:
    """Pause or resume. History is never removed by this.

    **Paused means no new entries - not abandoned positions.** A position I
    copied from a target keeps following that target's sells while it is
    open, paused or not. Pausing used to stop the chain watch on it entirely,
    so the only way to stop copying a target's new buys was to also stop
    seeing it leave the ones I already held. Remove a target once nothing of
    it is left open.
    """
    conn.execute("UPDATE targets SET active = ? WHERE address = ?",
                 (1 if active else 0, address.strip()))


def remove(conn: sqlite3.Connection, address: str) -> None:
    """Forget a target. Its snapshots and activity stay - they are evidence.

    If the finder brought it in, its candidate row said `added` and kept saying
    it: the Find tab went on labelling a wallet I had just removed as
    "tracked", and hid the button to add it back. It is `dismissed` now -
    seen, judged, let go - which is also what stops the finder offering it
    again on the next sweep.
    """
    address = address.strip()
    conn.execute("DELETE FROM targets WHERE address = ?", (address,))
    conn.execute("UPDATE candidates SET status = 'dismissed' "
                 "WHERE address = ? AND status = 'added'", (address,))


def all_targets(conn: sqlite3.Connection) -> list[dict]:
    return store.rows(conn, "SELECT * FROM targets ORDER BY added_at")


def active_targets(conn: sqlite3.Connection) -> list[dict]:
    return store.rows(conn, "SELECT * FROM targets WHERE active = 1 ORDER BY added_at")


def watched_targets(conn: sqlite3.Connection) -> list[dict]:
    """The targets whose transactions must be read: every active one, plus any
    paused one that is still the source of a position I hold."""
    return store.rows(
        conn,
        "SELECT * FROM targets t WHERE t.active = 1 OR EXISTS ("
        "  SELECT 1 FROM positions p WHERE p.source_address = t.address "
        "  AND p.state IN ('open', 'trailing')) "
        "ORDER BY t.added_at")


def get(conn: sqlite3.Connection, address: str) -> dict | None:
    return store.row(conn, "SELECT * FROM targets WHERE address = ?", (address.strip(),))


def ensure_seed(conn: sqlite3.Connection) -> bool:
    """Put the first target in an empty database. Returns True if it did.

    Only when there are no targets at all - so removing it stays removed.
    """
    if store.row(conn, "SELECT address FROM targets LIMIT 1"):
        return False
    address, label, note = SEED
    add(conn, address, label=label, note=note)
    return True
