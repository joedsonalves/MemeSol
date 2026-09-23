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
    python -m scripts.audit_copy --rpc https://solana-rpc.publicnode.com --single

It also lists every transaction a target signed that moved its tokens and was
read as no trade. The verdicts above come from the runner's own parser, so a
swap that parser cannot read is invisible to them; that list is where it
shows up.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from collections import Counter
from typing import Any

from sol import chain, settings, store, wallets
from sol.errors import MemeSolError

#: The page size getSignaturesForAddress allows.
PAGE = 1000

#: A second keyless node. Reading the audit from here leaves the runner's node
#: alone: on 2026-09-23 an audit at full speed on the public node pushed the
#: runner's own reads into 429s, while this one served 684 transactions one at
#: a time with no error. It refuses batches, hence `--single`.
SECOND_NODE = "https://solana-rpc.publicnode.com"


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
             opened: bool, sold_after: bool, followed_since: int = 0) -> str:
    """What the bot did with one trade. Pure, so the rules are testable.

    A trade from before the target was added is not a miss: its history is
    not mine to copy, and the reader starts from its newest transactions. The
    audit's window reached back past the moment I added DZ8T and called two
    of its trades "missed" that no version of the bot was meant to see.
    """
    if recorded is None:
        if followed_since and trade.timestamp < followed_since:
            return "before I followed it"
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


def signed_by(tx: dict, wallet: str) -> bool:
    """Did the wallet sign this transaction? A trade is something it signs."""
    message = (tx.get("transaction") or {}).get("message") or {}
    for key in message.get("accountKeys") or []:
        if isinstance(key, dict) and key.get("pubkey") == wallet:
            return bool(key.get("signer"))
    return False


def unparsed(tx: dict, wallet: str, min_sol: float) -> str | None:
    """Why a transaction the wallet signed moved its tokens and was no trade.

    None when the wallet did not sign it, when none of its tokens moved, or
    when the reader did read a trade out of it. Otherwise a short account of
    what moved, for a person to judge.

    This is the check the audit could not make: it classified with the same
    parser the runner uses, so a swap that parser does not understand was
    invisible to both. Two targets went blind for two days that way.
    """
    meta = tx.get("meta") or {}
    if meta.get("err") or not signed_by(tx, wallet):
        return None
    if chain.parse_swap(tx, wallet, min_sol=min_sol):
        return None

    def held(rows: list) -> dict[str, float]:
        out: dict[str, float] = {}
        for row in rows or []:
            if row.get("owner") == wallet and row.get("mint"):
                amount = float((row.get("uiTokenAmount") or {}).get("uiAmount") or 0)
                out[row["mint"]] = out.get(row["mint"], 0.0) + amount
        return out

    before, after = held(meta.get("preTokenBalances")), held(meta.get("postTokenBalances"))
    moved = {m: after.get(m, 0.0) - before.get(m, 0.0) for m in set(before) | set(after)
             if m not in chain.CURRENCIES
             and abs(after.get(m, 0.0) - before.get(m, 0.0)) > chain.DUST}
    if not moved:
        return None
    keys = [k.get("pubkey") if isinstance(k, dict) else k
            for k in ((tx.get("transaction") or {}).get("message") or {}).get("accountKeys") or []]
    index = keys.index(wallet)
    native = ((meta.get("postBalances") or [0])[index]
              - (meta.get("preBalances") or [0])[index]) / chain.LAMPORTS
    sol = native + after.get(chain.WSOL, 0.0) - before.get(chain.WSOL, 0.0)
    legs = ", ".join(f"{m[:6]} {d:+,.6g}" for m, d in sorted(moved.items()))
    if len(moved) == 1 and abs(sol) < min_sol:
        why = f"under the {min_sol:g} SOL floor"
    else:
        why = f"{len(moved)} tokens moved"
    return f"{legs}, SOL {sol:+.4f} - {why}"


def read_all(url: str, sigs: list[str], pause: float, single: bool) -> tuple[dict, int]:
    """Every transaction, `TX_BATCH` to a request - or one per request, for a
    node like PublicNode that refuses batches. Returns (read, unread count)."""
    read: dict[str, dict | None] = {}
    unread = 0
    if single:
        for sig in sigs:
            try:
                read[sig] = chain.transaction(url, sig)
            except MemeSolError:
                time.sleep(15)
                try:
                    read[sig] = chain.transaction(url, sig)
                except MemeSolError:
                    unread += 1
            time.sleep(pause)
        return read, unread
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
    return read, unread


def audit(conn, url: str, wallet: str, hours: float, min_sol: float,
          pause: float = 2.0, max_sigs: int = 400, single: bool = False) -> dict:
    cutoff = int(time.time() - hours * 3600)
    rows = [r for r in signatures_since(url, wallet, cutoff, max_sigs=max_sigs)
            if not r.get("err")]
    sigs = [r["signature"] for r in rows]
    read, unread = read_all(url, sigs, pause, single)

    trades = []
    strange: list[tuple[int, str, str]] = []
    others = 0
    for sig in sigs:
        tx = read.get(sig)
        if not tx:
            continue
        trades.extend(chain.parse_swap(tx, wallet, min_sol=min_sol))
        if not signed_by(tx, wallet):
            others += 1                 # fee-share, airdrops: never its trades
            continue
        why = unparsed(tx, wallet, min_sol)
        if why:
            strange.append((int(tx.get("blockTime") or 0), sig, why))
    trades.sort(key=lambda t: t.timestamp)
    followed_since = int((store.row(conn, "SELECT added_at FROM targets WHERE address = ?",
                                    (wallet,)) or {}).get("added_at") or 0)

    outcomes: list[tuple[chain.Trade, str, int | None]] = []
    for trade in trades:
        recorded = store.row(
            conn, "SELECT * FROM target_activity WHERE tx_hash = ? AND address = ? "
                  "AND token_address = ? AND event_type = ?",
            (trade.signature, wallet, trade.mint, trade.side))
        # By token too: a token-for-token swap is two trades under one hash.
        skip = store.row(
            conn, "SELECT reason FROM skips WHERE tx_hash = ? AND address = ? "
                  "AND token_address = ? ORDER BY at DESC LIMIT 1",
            (trade.signature, wallet, trade.mint))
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
                           opened, sold_after, followed_since=followed_since)
        lag = (recorded["seen_at"] - trade.timestamp) if recorded else None
        outcomes.append((trade, verdict, lag))

    return {"wallet": wallet, "signatures": len(sigs), "unread": unread,
            "trades": trades, "outcomes": outcomes, "others": others,
            "unparsed": sorted(strange)}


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
    print(f"   {result.get('others', 0)} signed by someone else (fee-share, airdrops - "
          f"never its trades)")
    strange = result.get("unparsed") or []
    if strange:
        # Not necessarily wrong - dust under the floor lands here too. Every
        # line is one a person should be able to explain.
        print(f"   {len(strange)} it signed that moved its tokens and read as no trade:")
        for at, sig, why in strange[-12:]:
            when = time.strftime("%m-%d %H:%M", time.localtime(at))
            print(f"     {when}  {why}  tx {sig[:12]}")
        if len(strange) > 12:
            print(f"     ... and {len(strange) - 12} more")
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
    parser.add_argument("--rpc", default="",
                        help="read from this node instead of the runner's - e.g. "
                             f"{SECOND_NODE} - so the audit does not throttle it")
    parser.add_argument("--single", action="store_true",
                        help="one transaction per request, for a node that "
                             "refuses batches (PublicNode does)")
    args = parser.parse_args(argv)

    conn = store.connect()
    s = settings.load(conn)
    url = args.rpc or s.rpc_url or chain.DEFAULT_RPC
    targets = ([wallets.get(conn, args.target)] if args.target
               else wallets.active_targets(conn))
    for target in targets:
        if not target:
            print(f"not a target: {args.target}")
            return 2
        try:
            result = audit(conn, url, target["address"], args.hours,
                           float(s.min_trade_sol or 0), max_sigs=args.max_sigs,
                           pause=0.4 if args.single else 2.0, single=args.single)
        except Exception as exc:      # a report, not a runner: say it and go on
            print(f"\n== {target['label']}: could not audit - {exc}")
            continue
        report(target["label"] or target["address"][:6], result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
