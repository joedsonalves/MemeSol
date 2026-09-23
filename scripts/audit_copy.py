"""Did the bot see, and decide on, every trade each target made?

The dashboard shows what the bot recorded. It cannot show what it missed,
and for two days it missed every trade of two targets out of three without a
single line in the log - their transactions were in a format the reader
refused. The only way to catch that class of failure is to read the chain
again, independently, and compare.

For each target this walks its signatures back over the window, reads every
transaction, keeps the ones that are trades by the same rule the runner uses,
and then says, trade by trade, what the bot did with it:

- **missed** - on the chain, never recorded. The failure this exists for.
- **copied** - it opened a position, or it was a sell of a position I hold.
- **refused** - recorded and refused, with the reason from the skips table.
- **ignored** - recorded and correctly not acted on: a sell of something I
  never held.
- **waiting** - recorded, not decided yet.

It also measures how late the bot saw each trade - the PRD's "how late am I"
- from the moment the chain says it happened to the moment it was recorded.

Read-only. It costs public RPC calls, not GMGN ones - and the runner reads
the same public node from the same IP, so this reads slowly on purpose. The
first run at full speed pushed the runner's own chain watch into 429s.

    python -m scripts.audit_copy                 # every active target, 24h
    python -m scripts.audit_copy --hours 48
    python -m scripts.audit_copy --target BJu6RL6n...
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from collections import Counter
from typing import Any

from sol import chain, settings, store, wallets

#: The page size getSignaturesForAddress allows.
PAGE = 1000


def signatures_since(url: str, wallet: str, cutoff: int,
                     max_sigs: int = 3000) -> list[dict]:
    """Every signature newer than `cutoff`, newest first, paging backwards."""
    out: list[dict] = []
    before = ""
    while len(out) < max_sigs:
        options: dict[str, Any] = {"limit": PAGE}
        if before:
            options["before"] = before
        page = chain._rpc(url, "getSignaturesForAddress", [wallet, options]) or []
        if not page:
            break
        for row in page:
            if (row.get("blockTime") or 0) < cutoff or len(out) >= max_sigs:
                return out
            out.append(row)
        before = page[-1].get("signature") or ""
        if len(page) < PAGE or not before:
            break
        time.sleep(0.5)
    return out


def classify(trade: chain.Trade, recorded: dict | None, skip: str | None,
             opened: bool, sold_after: bool) -> str:
    """What the bot did with one trade. Pure, so the rules are testable."""
    if recorded is None:
        return "missed"
    if opened:
        return "copied"
    if skip:
        return f"refused: {skip}"
    if not recorded.get("handled"):
        return "waiting"
    if trade.side == "sell":
        return "copied" if sold_after else "ignored (not held)"
    return "handled, no position"


def audit(conn, url: str, wallet: str, hours: float, min_sol: float,
          pause: float = 2.0, max_sigs: int = 400) -> dict:
    cutoff = int(time.time() - hours * 3600)
    rows = [r for r in signatures_since(url, wallet, cutoff, max_sigs=max_sigs)
            if not r.get("err")]
    sigs = [r["signature"] for r in rows]

    read: dict[str, dict | None] = {}
    unread = 0
    for start in range(0, len(sigs), chain.TX_BATCH):
        chunk = sigs[start:start + chain.TX_BATCH]
        got, why = chain.transactions(url, chunk)
        read.update(got)
        if why:
            # Throttled: back well off, then try the rest of this chunk once.
            time.sleep(15)
            rest = [s for s in chunk if s not in got]
            got, why = chain.transactions(url, rest)
            read.update(got)
            unread += len([s for s in rest if s not in got])
        time.sleep(pause)

    trades = []
    for sig in sigs:
        tx = read.get(sig)
        if not tx:
            continue
        trades.extend(chain.parse_swap(tx, wallet, min_sol=min_sol))
    trades.sort(key=lambda t: t.timestamp)

    outcomes: list[tuple[chain.Trade, str, int | None]] = []
    for trade in trades:
        recorded = store.row(
            conn, "SELECT * FROM target_activity WHERE tx_hash = ? AND address = ? "
                  "AND token_address = ? AND event_type = ?",
            (trade.signature, wallet, trade.mint, trade.side))
        skip = store.row(
            conn, "SELECT reason FROM skips WHERE tx_hash = ? AND address = ? "
                  "ORDER BY at DESC LIMIT 1", (trade.signature, wallet))
        opened = bool(store.row(
            conn, "SELECT id FROM positions WHERE source_tx_hash = ?",
            (trade.signature,)))
        sold_after = False
        if trade.side == "sell" and recorded:
            sold_after = bool(store.row(
                conn,
                "SELECT e.id FROM position_events e JOIN positions p "
                "ON p.id = e.position_id WHERE p.source_address = ? "
                "AND p.token_address = ? AND e.kind = 'sold' AND e.at >= ?",
                (wallet, trade.mint, recorded["seen_at"])))
        verdict = classify(trade, recorded, skip["reason"] if skip else None,
                           opened, sold_after)
        lag = (recorded["seen_at"] - trade.timestamp) if recorded else None
        outcomes.append((trade, verdict, lag))

    return {"wallet": wallet, "signatures": len(sigs), "unread": unread,
            "trades": trades, "outcomes": outcomes}


def ago(seconds: float) -> str:
    seconds = int(seconds)
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def report(label: str, result: dict) -> None:
    outcomes = result["outcomes"]
    tally = Counter(v if not v.startswith("refused") else v for _, v, _ in outcomes)
    print(f"\n== {label}  {result['wallet']}")
    print(f"   {result['signatures']} signatures read, {len(outcomes)} trades, "
          f"{result['unread']} transactions the node would not return")
    if not outcomes:
        return
    for verdict, n in tally.most_common():
        print(f"   {n:4d}  {verdict}")
    lags = [lag for _, _, lag in outcomes if lag is not None and lag >= 0]
    if lags:
        print(f"   seen after: median {ago(statistics.median(lags))}, "
              f"fastest {ago(min(lags))}, slowest {ago(max(lags))}")
    missed = [(t, v) for t, v, _ in outcomes if v == "missed"]
    if missed:
        print("   missed:")
        for trade, _ in missed[-12:]:
            when = time.strftime("%m-%d %H:%M", time.localtime(trade.timestamp))
            print(f"     {when}  {trade.side:4}  {trade.mint[:8]}  "
                  f"{trade.sol_spent:8.3f} SOL"
                  + (f"  {trade.fraction * 100:5.1f}%" if trade.fraction is not None
                     else "   new  ")
                  + f"  tx {trade.signature[:12]}")
        if len(missed) > 12:
            print(f"     ... and {len(missed) - 12} more")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="audit what the bot copied")
    parser.add_argument("--hours", type=float, default=24.0)
    parser.add_argument("--target", default="", help="one address; default every active target")
    parser.add_argument("--max-sigs", type=int, default=400,
                        help="newest signatures read per target at most")
    args = parser.parse_args(argv)

    conn = store.connect()
    s = settings.load(conn)
    url = s.rpc_url or chain.DEFAULT_RPC
    targets = ([wallets.get(conn, args.target)] if args.target
               else wallets.active_targets(conn))
    for target in targets:
        if not target:
            print(f"not a target: {args.target}")
            return 2
        try:
            result = audit(conn, url, target["address"], args.hours,
                           float(s.min_trade_sol or 0), max_sigs=args.max_sigs)
        except Exception as exc:      # a report, not a runner: say it and go on
            print(f"\n== {target['label']}: could not audit - {exc}")
            continue
        report(target["label"] or target["address"][:6], result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
