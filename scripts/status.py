"""Where things stand, in one screen.

The dashboard is the place to look at this properly. This is for the moment
before the dashboard is open, or when something is wrong and I want the answer
in a terminal I am already in.

    python -m scripts.status
"""

from __future__ import annotations

import sys
import time

from sol import exits, positions, settings, store, trade, wallets


def money(value: float) -> str:
    sign = "-" if value < 0 else ""
    return f"{sign}${abs(value):,.2f}"


def ago(timestamp: int | None) -> str:
    if not timestamp:
        return "never"
    seconds = max(0, store.now() - int(timestamp))
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{seconds // size}{unit} ago"
    return f"{seconds}s ago"


def main() -> int:
    conn = store.connect()
    s = settings.load(conn)
    live, why = trade.live_allowed(s)

    print(f"\nMemeSol - {'LIVE TRADING' if live else 'paper'}"
          f"{'' if live else f'  ({why})'}")
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n")

    capital = positions.capital(conn, float(s.bankroll_usd))
    print(f"  bankroll {money(capital['bankroll'])}   "
          f"free {money(capital['free'])}   "
          f"deployed {money(capital['deployed'])}")
    print(f"  realized {money(capital['realized_total'])}   "
          f"unrealized {money(capital['unrealized'])}   "
          f"spent 24h {money(capital['spent_24h'])}\n")

    beat = store.row(conn, "SELECT * FROM heartbeat WHERE id = 1") or {}
    print(f"  runner: {ago(beat.get('last_cycle'))}, {beat.get('cycles', 0)} cycles")
    if beat.get("last_error"):
        print(f"  last error: {beat['last_error'][:110]}")
    print()

    print("  exits:")
    for rule in exits.describe(s):
        print(f"    {rule['rule']:<14} {rule['value']}")
    print()

    open_rows = positions.open_positions(conn)
    print(f"  open positions: {len(open_rows)}")
    for row in open_rows:
        marked = positions.mark(conn, row)
        state = "trailing" if row["state"] == "trailing" else "open"
        print(f"    #{row['id']} {row['symbol'] or row['token_address'][:8]:<12} "
              f"{state:<9} {money(marked['value_usd']):>12}  "
              f"{marked['pnl_pct']:+.1f}%  {ago(row['opened_at'])}")
    print()

    for target in wallets.all_targets(conn):
        stats = store.row(
            conn, "SELECT * FROM target_stats WHERE address = ? "
                  "ORDER BY snapshot_at DESC LIMIT 1", (target["address"],)) or {}
        flag = "" if target["active"] else "  (paused)"
        print(f"  target {target['label'] or target['address'][:8]}{flag}")
        if stats:
            print(f"    {stats['period']}: realized {money(stats['realized_profit'])}, "
                  f"win rate {stats['winrate'] * 100:.0f}%, "
                  f"{stats['buys']} buys / {stats['sells']} sells, "
                  f"avg hold {stats['avg_hold_sec'] / 3600:.1f}h")
        else:
            print("    not read yet")
        last = store.row(
            conn, "SELECT timestamp, symbol, event_type FROM target_activity "
                  "WHERE address = ? ORDER BY timestamp DESC LIMIT 1",
            (target["address"],))
        if last:
            print(f"    last seen: {last['event_type']} {last['symbol']} "
                  f"{ago(last['timestamp'])}")
    print()

    skips = store.rows(conn, "SELECT reason, COUNT(*) AS n FROM skips "
                             "GROUP BY reason ORDER BY n DESC LIMIT 6")
    if skips:
        print("  refused: " + ", ".join(f"{r['reason']} x{r['n']}" for r in skips))
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
