"""Turning what the target did into what I should do.

This module decides *whether* to copy a buy, never how to execute it. It reads
the unhandled transactions of the active targets, applies the gates in the
order that costs the least to check, and returns triggers. `trade.py` submits
them.

**Every refusal is recorded with its reason.** The `skips` table is the only
record of what my rules cost me: a month from now, "how many of the trades I
skipped for thin liquidity would have worked" is a question I can answer from
the database instead of arguing about.

**Transfers are not trades.** `transferIn` looks exactly like a buy in the
activity stream and means nothing about what the target thinks - it is an
airdrop or a wallet moving its own funds. Copying one would buy whatever
somebody decided to send my target.

Mirror modes (ADR 004): only `newest_buy` is implemented. `follow_exit` and
`proportional` are recognised and refused loudly rather than silently treated
as the default, because a mode that quietly degrades into something else is how
I end up holding a position I believed was being managed.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from . import chains, gmgn, mimic, orders, positions, prices, sizing, store, wallets
from .errors import MemeSolError, RateLimited


@dataclass(frozen=True)
class Plan:
    """Everything the mirror decided this cycle, in the order it should happen.

    Sells first: leaving late costs more than entering late, and a copied exit
    also frees the cash a copied re-entry may need in the same cycle.
    """
    sells: list = field(default_factory=list)
    adds: list = field(default_factory=list)
    opens: list = field(default_factory=list)


@dataclass(frozen=True)
class Trigger:
    address: str            # the target that did it
    tx_hash: str
    token_address: str
    symbol: str
    target_price: float     # what the target paid
    target_cost_usd: float  # what the target spent
    signal_at: int          # when the target traded
    ticket_usd: float       # what I will spend
    mode: str
    sized_by: str = ""      # how that number was arrived at
    chain: str = "sol"      # where it trades, and so where it is bought (ADR 006)


def _mark_handled(conn: sqlite3.Connection, event: dict) -> None:
    conn.execute(
        "UPDATE target_activity SET handled = 1 WHERE tx_hash = ? AND address = ? "
        "AND token_address = ? AND event_type = ?",
        (event["tx_hash"], event["address"], event["token_address"], event["event_type"]),
    )


def _refuse(conn: sqlite3.Connection, event: dict, reason: str, detail: str = "") -> None:
    store.skip(conn, reason, address=event["address"], token_address=event["token_address"],
               symbol=event.get("symbol", ""), tx_hash=event["tx_hash"], detail=detail)
    _mark_handled(conn, event)


def _cancel(conn: sqlite3.Connection, triggers: list, trigger: "Trigger",
            sell: dict) -> None:
    """Take back a buy this plan was about to copy: the target is already out.

    Recorded against the buy, which is the decision being reversed; the sell
    that reversed it is named in the detail.
    """
    triggers.remove(trigger)
    held_for = max(0, int(sell["timestamp"]) - int(trigger.signal_at))
    store.skip(conn, "target_already_left", address=trigger.address,
               token_address=trigger.token_address, symbol=trigger.symbol,
               tx_hash=trigger.tx_hash,
               detail=f"it sold everything {held_for}s after buying, before my "
                      f"copy was placed - buying now would be buying its exit")


def _who_holds(conn: sqlite3.Connection, event: dict, now: int) -> str:
    """Say who already holds this token, so the skip log is not misleading.

    The refusal used to claim the position had been opened "earlier in this
    cycle", which is only one of the two ways it happens - and the other one,
    a different target having bought the same coin days ago, is the case I
    would actually be trying to understand when reading this line back.
    """
    existing = store.row(
        conn,
        "SELECT id, source_address, opened_at FROM positions "
        "WHERE token_address = ? AND state IN ('open', 'trailing') "
        "ORDER BY opened_at LIMIT 1", (event["token_address"],))
    if not existing:
        return "a position in this token was opened earlier in this cycle"

    owner = wallets.get(conn, existing["source_address"]) or {}
    label = owner.get("label") or (existing["source_address"][:6] or "an earlier signal")
    age = max(0, now - existing["opened_at"])
    when = f"{age // 3600}h ago" if age >= 3600 else f"{age // 60}m ago" if age >= 60 else "just now"
    if existing["source_address"] == event["address"]:
        return f"I already hold this from the same target (#{existing['id']}, opened {when})"
    return (f"I already hold this from {label} (#{existing['id']}, opened {when}) - "
            f"one position per token, however many targets agree")


#: Below this share of what it just bought, what the target held before is
#: dust from an earlier exit, and the buy opens a new position.
DUST_SHARE = 0.01


def _already_held(event: dict) -> bool:
    """Did the target hold this token before this buy? Unknown reads as no.

    Unknown is only possible on a row GMGN read, whose balance is reconstructed
    later; the chain always knows.
    """
    before = event.get("balance_before")
    if before is None:
        return False
    return before > (event.get("token_amount") or 0.0) * DUST_SHARE


def unhandled(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    """Transactions the mirror has not looked at yet, oldest first.

    Oldest first so that a burst is processed in the order it happened - if the
    target bought two tokens and I can only afford one, I want the one it
    bought first, not the one that happened to sort last.
    """
    return store.rows(
        conn,
        "SELECT a.* FROM target_activity a "
        "JOIN targets t ON t.address = a.address "
        "WHERE a.handled = 0 AND (t.active = 1 OR EXISTS ("
        "  SELECT 1 FROM positions p WHERE p.source_address = a.address "
        "  AND p.token_address = a.token_address "
        "  AND p.state IN ('open', 'trailing'))) "
        "ORDER BY a.timestamp ASC LIMIT ?", (limit,))


def _number(value: Any) -> float | None:
    try:
        return float(value) if value not in (None, "", "null") else None
    except (TypeError, ValueError):
        return None


def _evm_verdict(token_address: str, s: Any, buyer: str,
                 chain_id: str) -> tuple[bool, str, str]:
    """The floor before buying on an EVM chain.

    DexScreener gives the name and the liquidity. GMGN's security read gives
    what an EVM token can do that a Solana one cannot: refuse to be sold, or
    keep a share of every trade as tax. Its token info names the creator -
    the house check, as on Solana.
    """
    symbol = ""
    try:
        known = prices.token_on(chain_id, token_address)
    except MemeSolError:
        known = None
    liquidity = _number((known or {}).get("liquidity"))
    symbol = str((known or {}).get("symbol") or "")[:40]
    if s.min_liquidity_usd and liquidity is not None and liquidity < s.min_liquidity_usd:
        return (False, f"liquidity ${liquidity:,.0f} < ${s.min_liquidity_usd:,.0f}", symbol)
    try:
        security = gmgn.token_security(token_address, chain=chain_id)
        info = gmgn.token_info(token_address, chain=chain_id)
    except RateLimited:
        raise
    except MemeSolError as exc:
        return False, f"could not read the token: {exc}", symbol
    symbol = symbol or str(info.get("symbol") or "")[:40]
    if s.min_liquidity_usd and liquidity is None:
        # A token minutes old that DexScreener has not indexed yet - exactly
        # the kind this bot hunts. GMGN's number is the only one there is.
        liquidity = _number(info.get("liquidity"))
        if liquidity is None:
            return False, "liquidity unknown", symbol
        if liquidity < s.min_liquidity_usd:
            return (False, f"liquidity ${liquidity:,.0f} < "
                           f"${s.min_liquidity_usd:,.0f}", symbol)
    creator = str(((info.get("dev") or {}).get("creator_address")) or "").lower()
    if buyer and creator == buyer.lower():
        return (False, "the target created this token - its buy is the house, and "
                       "mine would be its exit liquidity", symbol)
    if security.get("is_honeypot") in (True, 1, "1", "true") or             security.get("can_not_sell") in (True, 1, "1", "true"):
        return False, "honeypot - it cannot be sold", symbol
    if s.max_tax_pct:
        for side in ("buy", "sell"):
            tax = _number(security.get(f"{side}_tax"))
            # GMGN writes a tax as a fraction ("0.05") or a percent ("5");
            # anything at or under 1 is read as the fraction.
            if tax is not None and tax <= 1:
                tax *= 100
            if tax is not None and tax > s.max_tax_pct:
                return False, f"{side} tax {tax:.0f}% > {s.max_tax_pct:g}%", symbol
    return True, "ok", symbol


def safety_verdict(token_address: str, s: Any, buyer: str = "",
                   chain_id: str = "sol") -> tuple[bool, str, str]:
    """The thin floor before buying. Unknown is never a pass.

    Deliberately small: the target wallet is the filter (ADR 001). This exists
    because a good wallet can be sniped or tricked too.

    **Two sources, the free one first.** Jupiter answers what is public fact:
    the token's name, its liquidity - the same number the paper fill is
    modelled on - and whether its creator kept the authority to freeze
    holders' accounts, which is the plain Solana trap: the buy goes through
    and the sell never can. Only a token that clears those reaches GMGN, for
    the two verdicts GMGN alone has: its honeypot flag and its rug ratio.
    Jupiter not knowing a token is not a pass - GMGN then decides everything,
    as it did before.

    **A target buying its own token is not a signal.** Jupiter names the
    token's creator in the same answer. When that is the wallet I am copying,
    its buy is the house setting the table, and my copy would be the exit
    liquidity - so it is refused before anything else is read. Found while
    choosing targets: a wallet with $58k of realised profit in a week had
    launched eleven tokens and was trading one of them.

    Returns the token's symbol as well, because the chain gives a mint and no
    name. An EVM chain has its own floor - see `_evm_verdict`.
    """
    if chains.get(chain_id).kind == "evm":
        return _evm_verdict(token_address, s, buyer, chain_id)
    symbol = ""
    liquidity: float | None = None
    try:
        known = prices.token(token_address)
    except MemeSolError:
        known = None
    if known:
        symbol = str(known.get("symbol") or "")[:40]
        if buyer and known.get("dev") == buyer:
            return (False, "the target created this token - its buy is the "
                           "house, and mine would be its exit liquidity", symbol)
        audit = known.get("audit") or {}
        if audit.get("freezeAuthorityDisabled") is False:
            return (False, "its creator can still freeze holders' accounts - "
                           "a buy I might never be able to sell", symbol)
        liquidity = _number(known.get("liquidity"))
        if s.min_liquidity_usd and liquidity is not None \
                and liquidity < s.min_liquidity_usd:
            return (False, f"liquidity ${liquidity:,.0f} < "
                           f"${s.min_liquidity_usd:,.0f}", symbol)

    try:
        info = gmgn.token_info(token_address)
    except RateLimited:
        # Not a verdict on the token. Refusing here would record "safety" and
        # drop the signal for good, when all that happened is that I was out
        # of calls. The caller leaves it for the next cycle instead.
        raise
    except MemeSolError as exc:
        return False, f"could not read the token: {exc}", symbol

    symbol = symbol or str(info.get("symbol") or "")[:40]

    honeypot = info.get("is_honeypot")
    if honeypot in (True, 1, "1", "true"):
        return False, "honeypot", symbol

    if s.min_liquidity_usd and liquidity is None:
        # Jupiter did not know it, so GMGN's number is the only one there is.
        liquidity = _number(info.get("liquidity"))
        if liquidity is None:
            return False, "liquidity unknown", symbol
        if liquidity < s.min_liquidity_usd:
            return (False, f"liquidity ${liquidity:,.0f} < "
                           f"${s.min_liquidity_usd:,.0f}", symbol)

    if s.max_rug_ratio:
        rug = _number(info.get("rug_ratio"))
        if rug is not None and rug > s.max_rug_ratio:
            return False, f"rug ratio {rug:.2f} > {s.max_rug_ratio:g}", symbol

    return True, "ok", symbol


def scan(conn: sqlite3.Connection, s: Any, *, check_safety: bool = True) -> list[Trigger]:
    """Just the new positions to open. Kept for callers that only want those."""
    return plan(conn, s, check_safety=check_safety).opens


def plan(conn: sqlite3.Connection, s: Any, *, check_safety: bool = True) -> Plan:
    """Read the unhandled activity and decide what to do about all of it.

    Three kinds of answer: open a new position, scale one I already hold, or
    sell part of one because the target did. Which of those are possible
    depends on the target's mirror mode.

    The gates run cheapest-first: everything that can be settled from the local
    database is settled before a single call goes out for a safety check.
    """
    triggers: list[Trigger] = []
    sells: list = []
    adds: list = []
    out_of_calls = False
    now = store.now()
    # A live buy in flight holds its token already, as far as buying goes.
    held = positions.held_tokens(conn) | orders.buying(conn)
    open_count = len(positions.open_positions(conn))
    spent_24h = positions.spent_since(conn, now - 86400)
    # The buys this plan is about to copy, by target and token. None of them
    # is a position until the plan has been carried out, so a sell of one of
    # them later in this same batch must be judged against this, not the book.
    opening: dict[tuple[str, str], Trigger] = {}

    for event in unhandled(conn):
        target = wallets.get(conn, event["address"])
        if not target:
            _mark_handled(conn, event)
            continue

        mode = target["mirror_mode"]
        if mode not in wallets.SHIPPED_MODES:
            _refuse(conn, event, "mode_not_implemented",
                    f"{mode} is specified but not built yet - see ADR 004")
            continue

        # Transfers move balance without expressing an opinion.
        if event["event_type"] not in ("buy", "sell"):
            _mark_handled(conn, event)
            continue

        mine = mimic.open_position_for(conn, event["address"], event["token_address"])

        # A sell of mine is still waiting for confirmation: leave this event
        # for the next cycle rather than send a second one on top of it.
        if mine and orders.selling(conn, mine["id"]):
            continue

        # --- the target sold something I am holding -------------------------
        if event["event_type"] == "sell":
            key = (event["address"], event["token_address"])
            if not mine and mode != "newest_buy" and key in opening:
                # It sold what this very plan is about to copy. Everything is
                # decided before anything is bought, so the position does not
                # exist yet - and judged against the book, this sell was
                # dropped, leaving me in a token the target had already left.
                if (event.get("fraction") or 0) >= mimic.EXIT_FRACTION:
                    cancelled = opening.pop(key)
                    _cancel(conn, triggers, cancelled, event)
                    held.discard(event["token_address"])
                    open_count -= 1
                    spent_24h -= cancelled.ticket_usd
                    _mark_handled(conn, event)
                continue            # a partial sell waits for the position
            if not mine and mode != "newest_buy" and orders.confirming_buy(
                    conn, event["address"], event["token_address"]):
                continue            # my live buy has not confirmed yet
            if not mine or mode == "newest_buy":
                # newest_buy copies the entry and then thinks for itself.
                _mark_handled(conn, event)
                continue
            liquidity = mine.get("last_liquidity") or None
            if not liquidity and s.big_bag_exit_pct and mode in mimic.FOLLOWS_SELLS:
                try:
                    liquidity = prices.quote(event["token_address"]).liquidity
                except MemeSolError:
                    liquidity = None      # cannot judge; copied the ordinary way
            order, why = mimic.sell_order(conn, event, mine, mode, liquidity=liquidity,
                                          big_bag_pct=float(s.big_bag_exit_pct or 0))
            if order:
                sells.append(order)
                _mark_handled(conn, event)
            elif why:
                _refuse(conn, event, "sell_not_copied", why)
            else:
                _mark_handled(conn, event)
            continue

        # --- the target added to something I am holding ---------------------
        if mine:
            if mode == "newest_buy":
                _refuse(conn, event, "already_holding",
                        "newest_buy does not scale into a position it already has")
                continue
            if mode == "follow_exit":
                _refuse(conn, event, "add_not_copied",
                        "follow_exit copies the exit, not the scale-in")
                continue
            order, why = mimic.add_order(conn, event, mine, mine["last_price"])
            if order:
                adds.append(order)
                _mark_handled(conn, event)
            else:
                _refuse(conn, event, "add_not_copied", why)
            continue

        # A paused chain takes no new entries; what is open on it keeps
        # following its target out, as a paused target's positions do.
        chain_id = target.get("chain") or chains.DEFAULT
        if not chains.active(s, chain_id):
            _refuse(conn, event, "chain_paused",
                    f"{chains.get(chain_id).name} is paused - no new entries there")
            continue

        age = now - event["timestamp"]
        if s.max_signal_age_sec and age > s.max_signal_age_sec:
            _refuse(conn, event, "too_late",
                    f"{age}s old, limit {s.max_signal_age_sec}s")
            continue

        # A new position, not a top-up. The chain gives the exact balance it
        # held before; dust left over from an earlier exit does not count.
        # Found 3idd added 35% to 13.8M tokens it already held and I opened a
        # stake on it as if it were a new call.
        if not s.copy_scale_ins and _already_held(event):
            _refuse(conn, event, "scale_in",
                    f"it already held {event['balance_before']:,.6g} and added "
                    f"{(event['fraction'] or 0) * 100:.0f}% - a top-up of an "
                    f"old trade, not a new position")
            continue

        # How much the target itself put in. Size is the cheapest proxy for
        # conviction I have: the same wallet risking $20 and risking $2,000 is
        # not making the same statement, and only one of them is worth copying.
        if s.min_target_buy_usd and event["cost_usd"] < s.min_target_buy_usd:
            _refuse(conn, event, "below_conviction",
                    f"the target spent ${event['cost_usd']:,.2f}, "
                    f"floor ${s.min_target_buy_usd:,.0f}")
            continue

        # One position per token, no matter how many targets call it.
        #
        # This is the rule that stops agreement from becoming concentration.
        # Follow three wallets and sooner or later all three buy the same coin
        # within an hour of each other - they read the same feeds. Opening a
        # stake for each would put triple weight on exactly the trade where my
        # targets are least independent of one another, which is the opposite
        # of the reason for following more than one.
        if event["token_address"] in held:
            _refuse(conn, event, "already_holding", _who_holds(conn, event, now))
            continue

        if s.max_open_positions and open_count >= s.max_open_positions:
            _refuse(conn, event, "position_cap",
                    f"{open_count} open, limit {s.max_open_positions}")
            continue

        stake = sizing.stake_for(conn, s, target)
        ticket = stake.usd
        if ticket <= 0:
            _refuse(conn, event, "no_stake",
                    f"{stake.basis} came out at zero"
                    + (f" - {stake.limited_by}" if stake.limited_by else ""))
            continue

        if s.max_daily_spend_usd and spent_24h + ticket > s.max_daily_spend_usd:
            _refuse(conn, event, "daily_cap",
                    f"${spent_24h:,.0f} spent in 24h, cap ${s.max_daily_spend_usd:,.0f}")
            continue

        if check_safety:
            if out_of_calls:
                continue          # unhandled: the next cycle looks again
            try:
                passed, why, symbol = safety_verdict(event["token_address"], s,
                                                     buyer=event["address"],
                                                     chain_id=chain_id)
            except RateLimited:
                # Left unhandled, so the next cycle checks it again - still
                # inside the age gate if the refusal was brief, `too_late` if
                # it was not. Either way the reason recorded is the true one.
                out_of_calls = True
                continue
            if symbol and not event["symbol"]:
                event["symbol"] = symbol
                conn.execute(
                    "UPDATE target_activity SET symbol = ? WHERE tx_hash = ? "
                    "AND address = ? AND token_address = ?",
                    (symbol, event["tx_hash"], event["address"],
                     event["token_address"]))
            if not passed:
                _refuse(conn, event, "safety", why)
                continue

        trigger = Trigger(
            address=event["address"],
            tx_hash=event["tx_hash"],
            token_address=event["token_address"],
            symbol=event["symbol"],
            target_price=event["price_usd"],
            target_cost_usd=event["cost_usd"],
            signal_at=event["timestamp"],
            ticket_usd=ticket,
            mode=mode,
            sized_by=stake.basis + (f" ({stake.limited_by})" if stake.limited_by else ""),
            chain=chain_id,
        )
        triggers.append(trigger)
        opening[(event["address"], event["token_address"])] = trigger
        # Counted as committed the moment it becomes a trigger, so a burst in
        # one cycle cannot spend the same free capital twice.
        held.add(event["token_address"])
        open_count += 1
        spent_24h += ticket
        _mark_handled(conn, event)

    return Plan(sells=sells, adds=adds, opens=triggers)


def newest_buys(conn: sqlite3.Connection, address: str, limit: int = 10) -> list[dict]:
    """What the target most recently bought - the dashboard's headline list."""
    return store.rows(
        conn,
        "SELECT * FROM target_activity WHERE address = ? AND event_type = 'buy' "
        "ORDER BY timestamp DESC LIMIT ?", (address, limit))


def recent_skips(conn: sqlite3.Connection, limit: int = 25) -> list[dict]:
    return store.rows(conn, "SELECT * FROM skips ORDER BY at DESC LIMIT ?", (limit,))
