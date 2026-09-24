"""The cycle, ordered by perishability.

    exits  ->  triggers  ->  targets

Exits run first, every time. An exit that is late costs the difference between
a peak and a fall; a trigger that is late costs one trade I can skip; a
holdings snapshot that is a minute stale costs nothing at all. When the rate
limit forces something to be dropped, it is dropped from the bottom.

The loop is deliberately dumb: it does one thing at a time, records what
happened, and never lets one target's failure stop the other. A cycle that dies
silently is a bot that stops trading without telling me, which is why every
exception ends up in the heartbeat the dashboard reads.

    python -m sol.runner --once
    python -m sol.runner --loop
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from typing import Any

from . import (budget, cash, chain, chains, config, exits, find, gmgn, mimic, mirror,
               orders, positions, prices, settings, sizing, store, trade, wallets)
from .errors import MemeSolError, RateLimited

#: When each kind of read last happened, per target, in-process. Kept out of
#: the database because it is scheduling, not history.
_last: dict[tuple[str, str], float] = {}

#: So the "I am stretching the intervals" notice is logged once, not per cycle.
_paced: dict[str, Any] = {}


#: This console encodes in cp1252 and memecoin symbols do not fit in it.
#: Reconfiguring is the real fix; `log` stays defensive regardless.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def log(message: str) -> None:
    """Write a line, and never be the reason anything stops.

    Memecoin symbols are full of emoji and CJK; this console encodes in
    cp1252. Printing one raised `UnicodeEncodeError`, the cycle's
    `except Exception` caught it, and the handler then called *this function*
    to report it - raising the same error again, outside any guard, killing
    the process. The safety net was the failure.

    So stdout is reconfigured to UTF-8 where that is possible, every write is
    guarded, and an unprintable line is degraded rather than dropped. A logger
    that can take down a trading bot is worse than no logger.
    """
    # One entry, one line: Windows' own error texts carry line breaks (a
    # ligação estabelecida falhou / porque o anfitrião...) and split an entry
    # into lines with no time on them.
    message = " ".join(str(message).splitlines())
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {message}"
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        print(line.encode("ascii", "replace").decode("ascii"), flush=True)
    except Exception:
        pass
    try:
        with config.LOG_PATH.open("a", encoding="utf-8", errors="replace") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def price_positions(conn: sqlite3.Connection, s: Any = None,
                    force: bool = False) -> int:
    """Re-price every open position in one Jupiter call, every cycle.

    This was one GMGN `token info` per position per cycle - 900 calls an hour
    for two positions against a ceiling of 250 - and then a sweep a minute
    once it was paced to fit. Jupiter prices fifty mints in one free call, so
    the exits see a price every cycle again and GMGN is kept for what only
    GMGN knows.

    A mint Jupiter has no price for keeps its last one: stale beats zero, and
    the exit engine holds on a price it does not have. A move of 3x or more is
    held one tick for a second reading (`prices.confirmed`).
    """
    open_ = positions.open_positions(conn)
    if not open_:
        return 0
    # One call per chain, each from the source that chain is priced by: the
    # feed that prices a position's exit must be the one that priced its entry.
    by_chain: dict[str, list[dict]] = {}
    for position in open_:
        by_chain.setdefault(position.get("chain") or "sol", []).append(position)
    quotes: dict[tuple[str, str], Any] = {}
    for chain_id, group in by_chain.items():
        for mint, found in prices.fetch_on(
                chain_id, (p["token_address"] for p in group)).items():
            quotes[(chain_id, mint)] = found
    priced = 0
    for position in open_:
        quote = quotes.get((position.get("chain") or "sol", position["token_address"]))
        if quote is None:
            continue
        if not prices.confirmed(position["last_price"] or 0, quote.price,
                                position["suspect_price"] or 0):
            positions.hold_suspect(conn, position["id"], quote.price)
            continue
        positions.set_price(conn, position["id"], quote.price, quote.liquidity)
        priced += 1
    return priced


def run_exits(conn: sqlite3.Connection, s: Any) -> list[str]:
    """Apply the exit engine to every open position."""
    done: list[str] = []
    for row in positions.open_positions(conn):
        if orders.selling(conn, row["id"]):
            continue           # a sell is already on its way; do not send another
        marked = positions.mark(conn, row)
        decision = exits.decide(marked, s)
        if not decision:
            continue
        if decision.action == exits.ARM:
            positions.arm_trailing(conn, row["id"], decision.price, decision.detail)
            done.append(f"#{row['id']} {row['symbol']} armed: {decision.detail}")
        elif decision.action == exits.PEAK:
            positions.raise_peak(conn, row["id"], decision.price)
        elif decision.action == exits.SELL:
            try:
                sold = trade.sell(conn, row["id"], s, reason=decision.reason,
                                  price=decision.price)
                done.append(f"#{row['id']} {row['symbol']} "
                            + ("sold" if sold else "sell sent, waiting for confirmation")
                            + f" on {decision.reason}: {decision.detail}")
            except MemeSolError as exc:
                log(f"  ! could not sell #{row['id']}: {exc}")
    return done


def run_triggers(conn: sqlite3.Connection, s: Any) -> list[str]:
    """Execute the mirror's plan: copied sells, then scale-ins, then new buys.

    Sells first because leaving late costs more than entering late - and
    because a copied exit frees the cash a copied re-entry may want in the very
    same cycle.
    """
    done: list[str] = []
    plan = mirror.plan(conn, s)

    for order in plan.sells:
        try:
            # credit=True: the proceeds stay inside the operation, ready for a
            # re-entry - net of the fee, and credited when the sale settles.
            sold = trade.sell(conn, order.position_id, s, reason=order.reason,
                              percent=order.percent, fraction=order.fraction,
                              credit=True)
        except MemeSolError as exc:
            log(f"  ! could not copy the sell on #{order.position_id}: {exc}")
            continue
        done.append(("sold" if sold else "sell sent, waiting for confirmation:")
                    + f" {order.percent}% of #{order.position_id} - {order.detail}")

    for order in plan.adds:
        if trade.add(conn, order.position_id, order.usd, s, detail=order.detail):
            done.append(f"scaled #{order.position_id} by ${order.usd:,.2f} - "
                        f"{order.detail}")

    for trigger in plan.opens:
        position_id = trade.buy(conn, trigger, s)
        if position_id:
            mimic.fund(conn, position_id, trigger.ticket_usd)
            mode = "paper" if not trade.live_allowed(s)[0] else "live"
            done.append(f"#{position_id} {trigger.symbol or trigger.token_address[:6]} "
                        f"${trigger.ticket_usd:,.0f} ({mode}) from "
                        f"{trigger.address[:6]} - {trigger.sized_by}")
    return done


def _due(address: str, kind: str, every: float, now: float, force: bool) -> bool:
    return force or (now - _last.get((address, kind), 0.0) >= every)


def watch_chain(conn: sqlite3.Connection, s: Any) -> list[str]:
    """Read what the targets did straight off the chain.

    This replaces the per-wallet GMGN activity poll, which is what made a
    second target expensive and a tenth one impossible. One free RPC call per
    wallet, and the SOL price it needs comes from Jupiter, cached for minutes.
    """
    url = chains.rpc_url(s, "sol")
    try:
        price = prices.sol_price(int(s.sol_price_ttl_sec or 300))
    except MemeSolError:
        price = 0.0          # record the trade; the USD gate will see 0 and skip

    seen: list[str] = []
    watched = wallets.watched_targets(conn)
    for chain_id in sorted({t.get("chain") or "sol" for t in watched} - {"sol"}):
        seen += _watch_evm(conn, s, chain_id,
                           [t for t in watched if (t.get("chain") or "sol") == chain_id])
    for target in watched:
        if (target.get("chain") or "sol") != "sol":
            continue
        try:
            result = chain.watch(conn, url, target["address"], sol_price=price,
                                 min_sol=float(s.min_trade_sol or 0))
        except MemeSolError as exc:
            log(f"  ! chain read failed for {target['address'][:6]}: {exc}")
            chain.note_read(conn, target["address"], str(exc), read=False)
            continue
        name = target["label"] or target["address"][:6]
        if result["new"]:
            seen.append(f"{name}: {result['new']} trade(s), newest "
                        f"{result['newest_lag_sec']}s old")
        if result.get("stuck"):
            _report_stuck(target["address"], name, result["stuck"])
        if result.get("behind"):
            # Once a minute while it drains - the count changes every pass,
            # so a same-line throttle would print it every cycle.
            key = ("behind", target["address"])
            if time.time() - _paced.get(key, 0.0) >= 60:
                _paced[key] = time.time()
                log(f"  ~ {name}: catching up, {result['behind']} "
                    f"transaction(s) still to read in order")
    return seen


def _watch_evm(conn: sqlite3.Connection, s: Any, chain_id: str,
               targets: list[dict]) -> list[str]:
    """Every target on one EVM chain in one pass - two log queries for all
    of them - through `evm.watch` (ADR 006)."""
    from . import evm
    ttl = int(s.sol_price_ttl_sec or 300)
    try:
        price = prices.native_price(chain_id, ttl)
    except MemeSolError:
        price = 0.0          # recorded; the USD gate sees 0 and does not copy it

    def quote_prices_for(mints):
        return {m: q.price for m, q in prices.fetch_on(chain_id, mints).items()}

    name = chains.get(chain_id).name
    try:
        result = evm.watch(conn, chains.rpc_url(s, chain_id), chain_id, targets,
                           eth_price=price, min_eth=chains.min_trade(s, chain_id),
                           quote_prices_for=quote_prices_for)
    except MemeSolError as exc:
        for target in targets:
            chain.note_read(conn, target["address"], str(exc), read=False)
        _evm_pass(chain_id, name, f"failed: {exc}")
        return []
    if result.get("stuck"):
        for target in targets:
            chain.note_read(conn, target["address"], result["stuck"], read=False)
    _evm_pass(chain_id, name, result.get("stuck") or "")
    if result.get("new"):
        return [f"{name}: {result['new']} trade(s)"]
    return []


#: How long an EVM chain's reading may keep failing before it is news. The
#: public Robinhood node refuses a pass now and then - a 429, a timeout - and
#: the next pass, ten seconds later, reads the same range again: a delay, not
#: a loss. Logged one by one, that was sixteen lines an hour (2026-09-24).
EVM_STALL_SEC = 60

#: Per EVM chain, since its last hourly summary: passes, failures by kind,
#: the longest stall, and since when the current one has lasted.
_evm_health: dict[str, dict[str, Any]] = {}


def _evm_pass(chain_id: str, name: str, why: str) -> None:
    """Count one pass over an EVM chain; `why` is empty when it read.

    A failure is said only once the reading has been failing for
    `EVM_STALL_SEC`, and then paced like any stuck read. Once an hour, how
    many passes failed and the longest wait - so the rate stays measured
    without a line per refusal.
    """
    now = time.time()
    h = _evm_health.setdefault(chain_id, {"since": now, "passes": 0, "kinds": {},
                                          "longest": 0.0, "stalled_at": None})
    h["passes"] += 1
    if why:
        kind = "HTTP 429" if "429" in why else "timeout" if "timed out" in why else "other"
        h["kinds"][kind] = h["kinds"].get(kind, 0) + 1
        if h["stalled_at"] is None:
            h["stalled_at"] = now
        if now - h["stalled_at"] >= EVM_STALL_SEC:
            _report_stuck(chain_id, name, f"{why} (failing for {now - h['stalled_at']:.0f}s)")
    elif h["stalled_at"] is not None:
        h["longest"] = max(h["longest"], now - h["stalled_at"])
        h["stalled_at"] = None
    if now - h["since"] >= 3600:
        failed = sum(h["kinds"].values())
        if failed:
            stalled = now - h["stalled_at"] if h["stalled_at"] is not None else 0.0
            longest = max(h["longest"], stalled)
            kinds = ", ".join(f"{k} x{n}" for k, n in sorted(h["kinds"].items()))
            log(f"  ~ {name}: {failed} of {h['passes']} reads failed in the last hour "
                f"({kinds}) - each range was read again later, the longest wait "
                f"{longest:.0f}s")
        _evm_health[chain_id] = {"since": now, "passes": 0, "kinds": {}, "longest": 0.0,
                                 "stalled_at": h["stalled_at"]}


def banner(conn: sqlite3.Connection, s: Any) -> str:
    """The line the runner starts with: the mode, and the money it works with.

    It printed the starting bankroll and the fixed-mode ticket - "$1,000,
    ticket $50" on a day the universal bankroll was $868 and the stake $43.42.
    The stakes compound on the universal bankroll (ADR 006), so that is the
    figure it says, next to where it started and the next stake.
    """
    live, why = trade.live_allowed(s)
    mode = "LIVE TRADING" if live else f"paper ({why})"
    return (f"starting - {mode}, universal bankroll "
            f"${sizing.effective_bankroll(conn, s):,.2f} (started at "
            f"${float(s.bankroll_usd):,.0f}), next stake ${sizing.base_stake(conn, s):,.2f}")


def _report_stuck(address: str, name: str, why: str) -> None:
    """Say that a wallet's reading stopped, and why - every five minutes.

    Silence here is how a target went blind for two days: its transactions
    were in a format the reader refused, and nothing said so.
    """
    now = time.time()
    key = ("stuck", address)
    # Keyed on where it stopped, not on the wording: the public node says 429
    # two ways, as an HTTP status and inside a 200, and alternating between
    # them logged the same stop four times a minute.
    where = why.split(":", 1)[0]
    last_where, last_at = _paced.get(key, ("", 0.0))
    if where == last_where and now - last_at < 300:
        return
    _paced[key] = (where, now)
    log(f"  ! chain read for {name} {why}")


def pace(s: Any, targets: int) -> dict:
    """Intervals that fit the hourly ceiling, given how many targets there are.

    The cadences were chosen for one target and they do not divide by ten.
    Activity alone, every 20s across ten wallets, is 1,800 calls an hour
    against a ceiling of 250 - so a second target used to be free and a tenth
    one was a ban.

    Rather than make that my problem to remember, the intervals stretch: the
    ceiling is shared out in proportion to what each read is worth, and
    activity gets the largest share because it is the read that decides how
    late I am to a trade. Holdings and stats are both one call per wallet, so
    both stretch with the number of targets.

    Stats used to be counted once for everyone, on the belief that
    `portfolio stats` batched. It does not: asked for seven wallets, GMGN
    answers for the first one only. See `poll_targets`.
    """
    base = {"activity": float(s.poll_sec), "holdings": float(s.holdings_poll_sec),
            "stats": float(s.stats_poll_sec)}
    ceiling = int(s.max_calls_per_hour or 0)
    if not s.auto_pace or not ceiling or targets <= 0:
        return {**base, "fitted": False, "budgeted": 0.0}

    # Leave a third of the ceiling for everything that is not target polling:
    # position pricing, the finder, an audit I might start by hand.
    allowance = ceiling * 0.66
    # Per hour, at the configured intervals: every read is one call per target.
    per_hour = targets * (3600 / base["holdings"] + 3600 / base["stats"])
    if not s.watch_chain:
        # Only when GMGN is the one watching - the chain is free and is not
        # counted against this ceiling at all.
        per_hour += targets * 3600 / base["activity"]
    if per_hour <= allowance:
        return {**base, "fitted": False, "budgeted": per_hour}

    stretch = per_hour / allowance
    return {
        "activity": base["activity"] * stretch,
        "holdings": base["holdings"] * stretch,
        "stats": base["stats"] * stretch,
        "fitted": True,
        "stretch": stretch,
        "budgeted": allowance,
    }


def poll_targets(conn: sqlite3.Connection, s: Any, force: bool = False) -> list[str]:
    """Re-read each active target, each kind of read on its own cadence.

    Activity is the read that decides how late I am to a trade, so it runs
    often. Holdings are slower, and profitability slower still - it moves over
    days and it is the most expensive call I make.
    """
    from . import tracker

    read: list[str] = []
    now = time.time()
    active = wallets.active_targets(conn)
    every = pace(s, len(active))
    if every.get("fitted") and not _paced.get("warned"):
        # Name the read that was actually stretched. With the chain watching,
        # activity does not go through GMGN at all, and saying "activity every
        # 37s" would describe a call that is no longer being made.
        slowed = (f"holdings every {every['holdings']:.0f}s" if s.watch_chain
                  else f"activity every {every['activity']:.0f}s")
        log(f"  ~ {len(active)} targets: stretching the GMGN reads "
            f"{every['stretch']:.1f}x to fit {int(s.max_calls_per_hour)} "
            f"calls/hour ({slowed})")
        _paced["warned"] = True

    for target in active:
        address = target["address"]
        # Stats is one call per wallet. It was batched - `--wallet` is
        # repeatable on that route - but GMGN answers a batch with the first
        # wallet only, bare, and the rest were dropped without an error. For
        # two days every target after the first showed the profitability it
        # had on the day I added it.
        want = {
            "do_activity": (not s.watch_chain) and _due(
                address, "activity", every["activity"], now, force),
            "do_holdings": _due(address, "holdings", every["holdings"], now, force),
            "do_stats": _due(address, "stats", every["stats"], now, force),
        }
        if not any(want.values()):
            continue
        try:
            result = tracker.poll(conn, address, chain=target.get("chain") or "", **want)
        except RateLimited:
            raise
        except MemeSolError as exc:
            log(f"  ! could not read {address[:6]}: {exc}")
            continue
        for kind, wanted in want.items():
            if wanted:
                _last[(address, kind.removeprefix("do_"))] = now
        parts = []
        if want["do_activity"]:
            parts.append(f"{result['new_activity']} new")
        if want["do_holdings"]:
            parts.append(f"{result['tokens']} tokens")
        if want["do_stats"]:
            parts.append("stats")
        read.append(f"{target['label'] or address[:6]}: {', '.join(parts)}")
    return read


def _price(conn: sqlite3.Connection, s: Any, force: bool) -> list[str]:
    try:
        price_positions(conn, s, force=force)
    except MemeSolError as exc:
        # The feed being down is not an error in my cycle, and every cycle
        # saying so would bury the log. The positions keep their last price.
        _now_and_then("price-feed", f"  ! price feed: {exc} - positions keep "
                                    "their last price")
    return []


#: How often live positions are checked against the wallet's real balance.
OUTSIDE_EVERY_SEC = 60


def _outside(conn: sqlite3.Connection, s: Any) -> list[str]:
    """Positions sold by GMGN's safety stop or by hand - live only, once a minute."""
    if not trade.live_allowed(s)[0]:
        return []
    now = time.time()
    if now - _last.get(("*", "outside"), 0.0) < OUTSIDE_EVERY_SEC:
        return []
    _last[("*", "outside")] = now
    return trade.sold_outside(conn, s)


#: Which of my positions' targets have been seen out of the token, and when
#: each was last checked. Scheduling, so in memory like `_last`.
_unseen = mimic.UnseenExits()


def _unseen_exits(conn: sqlite3.Connection, s: Any) -> list[str]:
    """Follow a target out of a token when its exit never came through the reader."""
    every = float(s.unseen_exit_check_min or 0) * 60
    if not every:
        return []
    done: list[str] = []
    for order in _unseen.check(
            conn, lambda owner, mint, chain_id: trade.held_on_chain(s, chain_id, owner, mint),
            every, time.time()):
        try:
            sold = trade.sell(conn, order.position_id, s, reason=order.reason,
                              percent=100, fraction=1.0, credit=True)
        except MemeSolError as exc:
            log(f"  ! could not follow the unseen exit on #{order.position_id}: {exc}")
            continue
        positions.log(conn, order.position_id, "note", 0, order.detail)
        done.append(("sold" if sold else "sell sent, waiting for confirmation:")
                    + f" all of #{order.position_id} - {order.detail}")
    return done


def _now_and_then(key: str, line: str, every: float = 300.0) -> None:
    """Log a line, but the same line at most once per `every` seconds."""
    now = time.time()
    last_line, last_at = _paced.get(("say", key), ("", 0.0))
    if line == last_line and now - last_at < every:
        return
    _paced[("say", key)] = (line, now)
    log(line)


def _find(conn: sqlite3.Connection, s: Any) -> list[str]:
    found = find.tick(conn, s)
    if not (found.get("screened") or found.get("mined")):
        return []
    return [f"screened {found['screened']}, {found['shortlisted']} shortlisted, "
            f"mined {found['mined']} token(s) for {found['found']} wallets"]


def _report_limit(reason: str) -> None:
    """Say that GMGN is refusing, once a minute rather than once a cycle.

    It used to print "rate limited, waiting 0s" every eight seconds - 4,399
    lines in one log - and the 0 was true: the refusal was the local hourly
    ceiling, which has no cooldown to wait out. The line now says which it is.
    """
    now = time.time()
    if reason == _paced.get("limit_reason") and now - _paced.get("limit_at", 0) < 60:
        return
    _paced["limit_reason"], _paced["limit_at"] = reason, now
    wait = gmgn.cooldown_remaining()
    log(f"  ~ GMGN refused ({reason[:120]})"
        + (f" - cooling down {wait}s" if wait else "")
        + "; the chain watch and the exit engine carry on")


def cycle(conn: sqlite3.Connection, force_poll: bool = False) -> None:
    """One pass, every stage guarded on its own.

    It was one `try` around everything, so the first refusal ended the cycle.
    Pricing runs first and is the heaviest GMGN user, so once the hourly
    ceiling filled, every cycle died on its first call - and the chain watch,
    which is free, and the exit engine, which needs no call at all, never ran.
    For most of an hour at a time the bot saw nothing its targets did. That is
    how six targets went two days without a single trade recorded.

    Now a stage that GMGN refuses is skipped and the next one runs. The order
    is unchanged: most perishable first.
    """
    s = settings.load(conn)
    errors: list[str] = []
    limited = ""

    stages = [
        ("price", lambda: _price(conn, s, force_poll)),
        # Before the exits: a sell that has confirmed must close its position
        # before the engine decides to sell it again.
        ("order", lambda: trade.reconcile(conn)),
        ("net  ", lambda: _outside(conn, s)),
        ("chain", lambda: watch_chain(conn, s) if s.watch_chain else []),
        ("exit ", lambda: run_exits(conn, s)),
        # Before the copies: a Robinhood buy is paid with Robinhood's cash,
        # so the floor is topped up first (ADR 006).
        ("cash ", lambda: cash.rebalance(conn, s)),
        ("copy ", lambda: run_triggers(conn, s)),
        # After the copy stage, so a sell the reader did see is copied as
        # itself first, and only an exit that never came through is followed.
        ("gone ", lambda: _unseen_exits(conn, s)),
        ("read ", lambda: poll_targets(conn, s, force=force_poll)),
        # Last, and on a small allowance: finding a new wallet to copy is
        # never more urgent than copying a trade from the one I have.
        ("find ", lambda: _find(conn, s)),
    ]
    for tag, stage in stages:
        try:
            for line in stage():
                log(f"  {tag} {line}")
        except RateLimited as exc:
            limited = limited or str(exc)
        except MemeSolError as exc:
            errors.append(str(exc))
            log(f"  ! {exc}")

    if limited:
        _report_limit(limited)
    store.beat(conn, "; ".join(errors) or limited)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MemeSol - the cycle")
    parser.add_argument("--once", action="store_true", help="one cycle and exit")
    parser.add_argument("--loop", action="store_true", help="keep cycling")
    args = parser.parse_args(argv)

    conn = store.connect()
    if wallets.ensure_seed(conn):
        log("seeded the first target")
    _boot = settings.load(conn)
    budget.configure(_boot.gmgn_plan, _boot.max_calls_per_hour)

    if not gmgn.is_configured():
        log("gmgn-cli has no API key yet - run `gmgn-cli config`, create the key "
            "at gmgn.ai, then `gmgn-cli config --apply <KEY>`")
        return 2

    log(banner(conn, settings.load(conn)))

    if args.once or not args.loop:
        cycle(conn, force_poll=True)
        return 0

    while True:
        try:
            cycle(conn)
        except KeyboardInterrupt:
            log("stopped")
            return 0
        except Exception as exc:
            # Reporting a failure must not be able to cause one. This handler
            # is the last thing standing between an odd exception and a dead
            # bot, and it killed the process once by raising while describing
            # what went wrong.
            try:
                log(f"! unexpected: {exc!r}")
            except Exception:
                pass
            try:
                store.beat(conn, repr(exc))
            except Exception:
                pass
        wait = gmgn.cooldown_remaining() or settings.load(conn).price_poll_sec
        time.sleep(max(1, wait))


if __name__ == "__main__":
    sys.exit(main())
