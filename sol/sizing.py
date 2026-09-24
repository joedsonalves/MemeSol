"""How much one copied buy is allowed to spend.

There are two ways to size a ticket and they behave very differently over time:

- **fixed** - the same dollar amount every trade. Predictable, and it does not
  compound: a bankroll that doubles still buys the same ticket.
- **percent** - a share of the bankroll. This is the one that compounds, and it
  is also the one that needs a ceiling, because a percentage of a bankroll that
  grew ten times is a position size I never agreed to.

Compounding needs a bankroll that actually moves, so the *effective* bankroll is
the starting figure plus everything realized since. Losses shrink it too, which
is the honest half of the same idea: a percentage sizing that only grows is not
compounding, it is a ratchet.

Every stake is then clipped by, in order: the ceiling, the target's own
allocation, and the cash actually free. The smallest of those wins, and the
caller is told which one bit - a ticket that came out small for a reason I
cannot see is a ticket I will misread later.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from . import positions

FIXED = "fixed"
PERCENT = "percent"


@dataclass(frozen=True)
class Stake:
    usd: float
    basis: str          # how it was computed, before the clips
    limited_by: str     # "" when nothing clipped it

    def __bool__(self) -> bool:
        return self.usd > 0


def realized_to_date(conn: sqlite3.Connection) -> float:
    return positions.capital(conn, 0.0)["realized_total"]


def effective_bankroll(conn: sqlite3.Connection, s: Any) -> float:
    """The bankroll the percentage is measured against - the universal one.

    With compounding on, profit raises it and losses lower it, on every chain
    together: the realised P&L of Solana and Robinhood positions alike, less
    what the bridges kept moving cash between them (ADR 006). With
    compounding off it is the flat starting figure, which keeps every ticket
    the same size regardless of how the account is doing.
    """
    from . import cash
    base = float(s.bankroll_usd)
    if not s.compound:
        return base
    return max(0.0, base + realized_to_date(conn) - cash.conversion_fees(conn))


def base_stake(conn: sqlite3.Connection, s: Any) -> float:
    """The stake before anything clips it but the ceiling."""
    if str(s.stake_mode).strip().lower() == PERCENT:
        wanted = effective_bankroll(conn, s) * float(s.stake_pct) / 100
    else:
        wanted = float(s.ticket_usd)
    ceiling = float(s.stake_max_usd or 0)
    return min(wanted, ceiling) if ceiling else wanted


def stake_for(conn: sqlite3.Connection, s: Any, target: dict | None = None) -> Stake:
    """What this copied buy may spend, and what held it back."""
    bankroll = effective_bankroll(conn, s)

    if str(s.stake_mode).strip().lower() == PERCENT:
        wanted = bankroll * float(s.stake_pct) / 100
        basis = f"{s.stake_pct:g}% of ${bankroll:,.0f}"
    else:
        wanted = float(s.ticket_usd)
        basis = f"fixed ${wanted:,.0f}"

    limited_by = ""

    ceiling = float(s.stake_max_usd or 0)
    if ceiling and wanted > ceiling:
        wanted, limited_by = ceiling, f"ceiling ${ceiling:,.0f}"

    if target and target.get("allocation_usd"):
        allocation = float(target["allocation_usd"])
        committed = positions.committed_to(conn, target["address"])
        room = allocation - committed
        if wanted > room:
            wanted = max(0.0, room)
            limited_by = (f"target allocation - ${committed:,.0f} of "
                          f"${allocation:,.0f} already committed")

    free = positions.capital(conn, bankroll)["free"]
    if wanted > free:
        wanted = max(0.0, free)
        limited_by = f"free capital ${free:,.2f}"

    # Money pays only on the chain it is on: an ETH buy is clipped by the
    # cash on Robinhood, whatever sits on Solana (ADR 006).
    from . import cash, chains
    chain_id = (target or {}).get("chain") or chains.DEFAULT
    on_chain = cash.by_chain(conn, s).get(chain_id, {}).get("cash", 0.0)
    if wanted > on_chain:
        wanted = max(0.0, on_chain)
        limited_by = f"free cash on {chains.get(chain_id).name} ${on_chain:,.2f}"

    return Stake(usd=round(wanted, 2), basis=basis, limited_by=limited_by)


def describe(conn: sqlite3.Connection, s: Any) -> dict:
    """A plain-language summary of the sizing, for the dashboard."""
    bankroll = effective_bankroll(conn, s)
    stake = stake_for(conn, s)
    percent = str(s.stake_mode).strip().lower() == PERCENT
    return {
        "mode": PERCENT if percent else FIXED,
        "effective_bankroll": bankroll,
        "started_at": float(s.bankroll_usd),
        "compounding": bool(s.compound) and percent,
        "next_stake": stake.usd,
        "basis": stake.basis,
        "limited_by": stake.limited_by,
        "ceiling": float(s.stake_max_usd or 0),
    }
