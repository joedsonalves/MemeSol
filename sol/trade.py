"""Submission: the only module that spends money.

Paper and live take the *same* path down to the last step. Paper mode is not a
separate set of rules - it sizes the ticket, applies the slippage model, opens
the position and arms the same exits. It simply does not submit. A paper mode
that behaved differently would teach me nothing about what live mode will do.

Two locks guard the live path, and both must be open: `MEMESOL_ALLOW_LIVE=1` in
the environment, which is a deliberate act at the machine, and the
`LIVE_TRADING` setting, which is a click. A stray click is not enough.

**Nothing becomes a position until the order is `confirmed`.** A swap that was
submitted is not a fill: the status walks `pending -> processed -> confirmed`,
or lands on `failed` / `expired`. Recording a position from a submission would
leave the exit engine guarding something I do not own, and the sell button
pointing at nothing.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any

from . import chain, chains, config, evm, gmgn, mimic, orders, positions, prices, store
from .errors import BadResponse, MemeSolError, TradingRefused



def live_allowed(s: Any) -> tuple[bool, str]:
    """Three locks, all of which must be open, each a different kind of act.

    `LIVE_TRADING` is a click on the dashboard. `MEMESOL_ALLOW_LIVE=1` is a
    decision made at the machine. `GMGN_ALLOW_AUTOMATED_TRADES=1` is GMGN's
    own condition for a program to trade without a person answering its
    prompt - without it every swap would stop at that prompt.
    """
    if not s.live_trading:
        return False, "LIVE_TRADING is off - paper"
    if not config.ALLOW_LIVE:
        return False, "MEMESOL_ALLOW_LIVE is not 1 in the environment"
    if not config.GMGN_AUTOMATION:
        return False, ("GMGN_ALLOW_AUTOMATED_TRADES is not 1 in the environment - "
                       "gmgn-cli would stop at its confirmation prompt")
    return True, ""


#: The wallets bound to the API key, per chain, read once per process. They
#: do not change while the runner runs, and reading them before every trade
#: was one more GMGN call in the one moment where calls matter most.
_wallets: dict[str, str] = {}


def trading_wallet(chain_id: str = "") -> str:
    """The wallet bound to the API key on `chain_id`. Live trading has no
    meaning without it.

    The key binds a wallet per chain - the first new key came back with nine,
    one Solana address and one EVM address repeated across eight chains, the
    EVM ones listed first. Taking the first entry would have sent a `0x...`
    address as `--from` on a Solana swap. Only the entry for the trade's own
    chain is ever used.
    """
    chain_id = chains.get(chain_id or config.CHAIN).id
    if _wallets.get(chain_id):
        return _wallets[chain_id]
    for entry in gmgn.wallets_bound():
        if str(entry.get("chain") or "").lower() != chain_id:
            continue
        address = entry.get("wallet_address") or entry.get("address") or ""
        if address:
            _wallets[chain_id] = address
            return address
    raise TradingRefused(f"the API key has no {chain_id} wallet bound to it")


def _units(usd: float, chain_id: str) -> int:
    """Dollars as the chain's native currency in its smallest unit."""
    ch = chains.get(chain_id)
    return gmgn.to_units(usd / prices.native_price(ch.id), ch.native_decimals)


def held_on_chain(s: Any, chain_id: str, owner: str, token: str) -> float:
    """What `owner` holds of `token` right now, read off that token's chain."""
    url = chains.rpc_url(s, chain_id)
    if chains.get(chain_id).kind == "evm":
        return evm.token_balance(url, owner, token)
    return chain.token_balance(url, owner, token)


#: GMGN's minimum priority fee and tip on a swap that carries a strategy order.
MIN_NET_FEE = 0.00001

#: A position whose tokens have gone below this share of its quantity, without
#: an order of mine, was sold outside the bot.
OUTSIDE_SHARE = 0.99


def _net(s: Any) -> dict:
    """The swap arguments that attach GMGN's safety stop, or nothing."""
    if not s.net_stoploss_pct:
        return {}
    return {
        "condition_orders": gmgn.loss_stop_condition(float(s.net_stoploss_pct)),
        # hold_amount: when it fires, it sells what is held THEN - after my own
        # partial sells and scale-ins, not the amount of the first buy.
        "sell_ratio_type": "hold_amount",
        "priority_fee": max(float(s.priority_fee or 0), MIN_NET_FEE),
        "tip_fee": max(float(s.tip_fee or 0), MIN_NET_FEE),
    }


def _slipped(price: float, slippage_pct: float, buying: bool) -> float:
    """A price moved against me by `slippage_pct`."""
    factor = 1 + (slippage_pct / 100) if buying else 1 - (slippage_pct / 100)
    return price * factor


def impact_pct(usd: float, liquidity: float | None, s: Any) -> float:
    """How far one swap of `usd` moves the price against me, in percent.

    The paper fill used to be the whole slippage tolerance - +30% on every buy
    and -30% on every sell, a 46% round trip before the market moved at all.
    That was meant as pessimism and it was fiction: my first paper position
    shows an entry 29% above the target's, and the market had barely moved in
    the 28 seconds between us. The PRD's own question - am I filled near the
    target's price? - could not be answered while the model supplied the gap.

    A constant-product pool with liquidity L holds about L/2 on each side, so
    a swap of `usd` fills on average 2*usd/L away from the spot price. A $50
    ticket into $20k of liquidity is 0.5%. That is capped at the tolerance,
    since a real swap needing more would fail, and when the liquidity is
    unknown the model is pessimistic again and charges the full tolerance.
    """
    ceiling = float(s.slippage_pct or 0)
    if not liquidity or liquidity <= 0:
        return ceiling
    impact = 100 * 2 * float(usd) / float(liquidity)
    return min(impact, ceiling) if ceiling else impact


def fee_of(usd: float, s: Any) -> float:
    """The assumed cost of one paper swap of `usd`, beyond the price."""
    return float(usd) * float(s.fee_pct or 0) / 100


def _liquidity(token: str, chain_id: str = "sol") -> float | None:
    try:
        return prices.quote_on(chain_id, token).liquidity
    except MemeSolError:
        return None


def _gas_usd(report: dict) -> float:
    try:
        return float(report.get("gas_usd") or 0)
    except (TypeError, ValueError):
        return 0.0


def _fill_from_report(report: dict, fallback_price: float, ticket_usd: float) -> tuple[float, float]:
    """Actual quantity and price from a confirmed order, in human units."""
    amount = report.get("output_amount")
    decimals = report.get("output_token_decimals")
    if amount in (None, "", 0) or decimals in (None, ""):
        if not fallback_price:
            raise BadResponse("confirmed order carried no amount and no price to infer one")
        qty = ticket_usd / fallback_price
        return qty, fallback_price
    qty = float(amount) / (10 ** int(decimals))
    price = (ticket_usd / qty) if qty else fallback_price
    return qty, price


def buy(conn: sqlite3.Connection, trigger: Any, s: Any) -> int | None:
    """Copy one buy. Returns the position id, or None if nothing was bought."""
    ticket = float(trigger.ticket_usd)
    try:
        # The feed that will price the exits prices the entry. A token it
        # cannot price is not entered: none of its exits could be measured.
        quote = prices.quote_on(trigger.chain, trigger.token_address)
        price = quote.price
    except MemeSolError as exc:
        store.skip(conn, "no_price", address=trigger.address,
                   token_address=trigger.token_address, symbol=trigger.symbol,
                   tx_hash=trigger.tx_hash, detail=str(exc))
        return None

    can_go_live, why = live_allowed(s)
    if not can_go_live:
        # The ticket is what leaves the account; the fee comes out of it, so
        # it is inside the cost basis and every P&L after this already pays it.
        fill = _slipped(price, impact_pct(ticket, quote.liquidity, s), buying=True)
        fee = fee_of(ticket, s)
        return positions.open_position(
            conn, token_address=trigger.token_address, symbol=trigger.symbol,
            qty=(ticket - fee) / fill, entry_price=fill, entry_cost_usd=ticket,
            source_address=trigger.address, source_tx_hash=trigger.tx_hash,
            target_price=trigger.target_price, signal_at=trigger.signal_at,
            paper=True, fees_usd=fee, chain=trigger.chain)

    try:
        wallet = trading_wallet(trigger.chain)
        net = _net(s)
        submitted = gmgn.swap_buy(
            wallet, trigger.token_address,
            lamports=_units(ticket, trigger.chain),
            slippage=int(s.slippage_pct), anti_mev=bool(s.anti_mev),
            chain=trigger.chain,
            **({"priority_fee": float(s.priority_fee or 0)} | net))
        order_id = str(submitted.get("order_id") or "")
        if not order_id:
            raise BadResponse("swap returned no order_id")
    except MemeSolError as exc:
        # Nothing reached the chain: this one really did fail.
        store.skip(conn, "buy_failed", address=trigger.address,
                   token_address=trigger.token_address, symbol=trigger.symbol,
                   tx_hash=trigger.tx_hash, detail=str(exc))
        return None

    orders.submitted(conn, order_id, "buy", trigger.token_address, usd=ticket,
                     chain=trigger.chain,
                     context={"address": trigger.address, "tx_hash": trigger.tx_hash,
                              "symbol": trigger.symbol, "price": price,
                              "target_price": trigger.target_price,
                              "signal_at": trigger.signal_at,
                              "net_order_id": str(submitted.get("strategy_order_id") or ""),
                              "net_wanted": bool(net)})
    final = orders.wait(order_id, chain=trigger.chain)
    if final is None:
        return None          # still in flight; reconcile() opens it when it lands
    return settle(conn, orders.get(conn, order_id), final)


def add(conn: sqlite3.Connection, position_id: int, usd: float, s: Any,
        detail: str = "") -> bool:
    """Buy more of something I already hold, funded by the operation itself.

    The cash is debited from the operation's idle balance before the buy, so a
    failed submission does not leave the envelope thinking it still has money
    it has already committed - and returned if the buy does not happen.
    """
    position = positions.get(conn, position_id)
    if not position or position["state"] == "closed" or usd <= 0:
        return False

    chain_id = position.get("chain") or chains.DEFAULT
    try:
        quote = prices.quote_on(chain_id, position["token_address"])
        price = quote.price
    except MemeSolError as exc:
        positions.log(conn, position_id, "failed", 0, f"scale-in: {exc}")
        return False

    mimic.debit(conn, position_id, usd)

    can_go_live, _ = live_allowed(s)
    if not can_go_live or position["paper"]:
        fill = _slipped(price, impact_pct(usd, quote.liquidity, s), buying=True)
        fee = fee_of(usd, s)
        positions.add_to(conn, position_id, qty=(usd - fee) / fill, cost_usd=usd,
                         price=fill, detail=detail, fees_usd=fee)
        return True

    try:
        wallet = trading_wallet(chain_id)
        submitted = gmgn.swap_buy(
            wallet, position["token_address"],
            lamports=_units(usd, chain_id),
            slippage=int(s.slippage_pct), anti_mev=bool(s.anti_mev),
            priority_fee=float(s.priority_fee or 0), chain=chain_id)
        order_id = str(submitted.get("order_id") or "")
        if not order_id:
            raise BadResponse("scale-in returned no order_id")
    except MemeSolError as exc:
        mimic.credit(conn, position_id, usd)     # the money never left
        positions.log(conn, position_id, "failed", price, f"scale-in: {exc}")
        return False

    orders.submitted(conn, order_id, "add", position["token_address"], usd=usd,
                     position_id=position_id, context={"price": price, "detail": detail},
                     chain=chain_id)
    final = orders.wait(order_id, chain=chain_id)
    if final is None:
        positions.log(conn, position_id, "pending", price,
                      f"scale-in: order {order_id} sent, waiting for confirmation")
        return True
    return settle(conn, orders.get(conn, order_id), final) is not None


def sell(conn: sqlite3.Connection, position_id: int, s: Any, *, reason: str,
         percent: int = 100, price: float | None = None,
         fraction: float | None = None, credit: bool = False) -> dict | None:
    """Sell a position, whole or in part. The manual button lands here too.

    `percent` is a share of what is currently held, which is what the dashboard
    buttons mean and what GMGN's `--percent` does. It is only ever used on a
    token, never on SOL.

    `fraction` is the exact share a copied sell asks for. The percentage rounds
    it - a target selling 2.4% became a 2% sell, a sixth too little, and every
    partial sell after it compounded the drift. Paper sells the exact share;
    live still has to round, because the swap takes whole percentages.

    `credit` returns the cash that came back to the operation's idle balance -
    a copied sell inside a running operation. It is done here, when the sale is
    actually settled, so a live sell confirmed a few cycles later still credits
    exactly once.

    Returns the position after the sale, or None when a live order is still
    waiting for confirmation.
    """
    position = positions.get(conn, position_id)
    if not position or position["state"] == "closed":
        return None
    percent = max(1, min(100, int(percent)))
    if orders.selling(conn, position_id):
        raise TradingRefused("a sell of this position is still waiting for "
                             "confirmation")

    chain_id = position.get("chain") or chains.DEFAULT
    current = price
    if not current:
        try:
            current = prices.quote_on(chain_id, position["token_address"]).price
        except MemeSolError:
            current = position["last_price"] or position["entry_price"]
    if not current:
        raise TradingRefused("no price to sell at")

    paper = position["paper"] or not live_allowed(s)[0]
    share = percent / 100
    if paper and fraction is not None:
        share = max(0.0, min(1.0, float(fraction)))
    qty_sold = position["qty"] * share

    if paper:
        worth = current * qty_sold
        fill = _slipped(current, impact_pct(worth, _liquidity(position["token_address"],
                                                              chain_id), s),
                        buying=False)
        gross = fill * qty_sold
        fee = fee_of(gross, s)
        result = positions.close(conn, position_id, price=fill,
                                 proceeds_usd=gross, reason=reason,
                                 qty_sold=qty_sold, fees_usd=fee)
        if credit:
            mimic.credit(conn, position_id, gross - fee)
        return result

    try:
        wallet = trading_wallet(chain_id)
        submitted = gmgn.swap_sell(
            wallet, position["token_address"], percent=percent,
            slippage=int(s.slippage_pct), anti_mev=bool(s.anti_mev),
            priority_fee=float(s.priority_fee or 0), chain=chain_id)
        order_id = str(submitted.get("order_id") or "")
        if not order_id:
            raise BadResponse("sell returned no order_id")
    except MemeSolError as exc:
        positions.log(conn, position_id, "failed", current, f"{reason}: {exc}")
        raise

    orders.submitted(conn, order_id, "sell", position["token_address"],
                     percent=percent, position_id=position_id, reason=reason,
                     context={"qty_sold": qty_sold, "price": current, "credit": credit},
                     chain=chain_id)
    final = orders.wait(order_id, chain=chain_id)
    if final is None:
        positions.log(conn, position_id, "pending", current,
                      f"{reason}: sell order {order_id} sent, waiting for confirmation")
        return None
    if orders.status_of(final) == "bad":
        settle(conn, orders.get(conn, order_id), final)
        raise TradingRefused(f"sell order {order_id} came back "
                             f"{final.get('status')}")
    return settle(conn, orders.get(conn, order_id), final)


def settle(conn: sqlite3.Connection, row: dict, final: dict) -> Any:
    """Apply an order's final answer to the book. Called once per order.

    buy -> the new position's id; add -> the position id; sell -> the position
    after the sale. None when the order failed or is not final.
    """
    verdict = orders.status_of(final)
    if verdict == "wait" or row["status"] not in (orders.PENDING, orders.UNKNOWN):
        return None
    ctx = orders.context(row)
    order_id, kind = row["order_id"], row["kind"]
    chain_id = row.get("chain") or chains.DEFAULT

    if verdict == "bad":
        why = f"order {order_id} came back {final.get('status')}"
        orders.finish(conn, order_id, orders.FAILED, why)
        if kind == "buy":
            store.skip(conn, "buy_failed", address=ctx.get("address", ""),
                       token_address=row["token_address"], symbol=ctx.get("symbol", ""),
                       tx_hash=ctx.get("tx_hash", ""), detail=why)
        elif kind == "add":
            mimic.credit(conn, row["position_id"], row["usd"])   # the money never left
            positions.log(conn, row["position_id"], "failed", 0, f"scale-in: {why}")
        else:
            positions.log(conn, row["position_id"], "failed", 0,
                          f"{row['reason']}: {why}")
        return None

    report = final.get("report") or {}
    gas = _gas_usd(report)
    if kind == "buy":
        qty, fill = _fill_from_report(report, float(ctx.get("price") or 0), row["usd"])
        position_id = positions.open_position(
            conn, token_address=row["token_address"], symbol=ctx.get("symbol", ""),
            qty=qty, entry_price=fill, entry_cost_usd=row["usd"] + gas,
            source_address=ctx.get("address", ""), source_tx_hash=ctx.get("tx_hash", ""),
            target_price=float(ctx.get("target_price") or 0),
            signal_at=ctx.get("signal_at"), paper=False, order_id=order_id,
            fees_usd=gas, chain=chain_id)
        mimic.fund(conn, position_id, row["usd"])
        net_id = str(ctx.get("net_order_id") or final.get("strategy_order_id") or "")
        if net_id:
            store.update(conn, "positions", {"net_order_id": net_id}, "id = ?",
                         (position_id,))
            positions.log(conn, position_id, "net", 0,
                          f"GMGN holds a safety stop for this position ({net_id})")
        elif ctx.get("net_wanted"):
            # GMGN creates it best-effort: the swap can succeed without it.
            positions.log(conn, position_id, "net", 0,
                          "GMGN did not create the safety stop - this position "
                          "has no protection while the PC is off")
        orders.finish(conn, order_id, orders.CONFIRMED, position_id=position_id)
        return position_id

    if kind == "add":
        qty, fill = _fill_from_report(report, float(ctx.get("price") or 0), row["usd"])
        positions.add_to(conn, row["position_id"], qty=qty, cost_usd=row["usd"] + gas,
                         price=fill, detail=ctx.get("detail", ""), fees_usd=gas)
        orders.finish(conn, order_id, orders.CONFIRMED)
        return row["position_id"]

    # sell
    qty_sold = float(ctx.get("qty_sold") or 0)
    current = float(ctx.get("price") or 0)
    amount, decimals = report.get("output_amount"), report.get("output_token_decimals")
    proceeds = current * qty_sold
    if amount not in (None, "", 0) and decimals not in (None, ""):
        try:
            proceeds = float(amount) / (10 ** int(decimals)) * prices.native_price(chain_id)
        except MemeSolError:
            pass
    result = positions.close(conn, row["position_id"], price=current,
                             proceeds_usd=proceeds, reason=row["reason"],
                             qty_sold=qty_sold, fees_usd=gas)
    if ctx.get("credit"):
        mimic.credit(conn, row["position_id"], proceeds - gas)
    orders.finish(conn, order_id, orders.CONFIRMED)
    if result and result["state"] == "closed":
        cancel_net(conn, result)
    return result


def cancel_net(conn: sqlite3.Connection, position: dict) -> None:
    """Cancel GMGN's safety stop once the position is gone.

    Best effort, and said out loud when it fails: an orphaned stop has nothing
    left to sell, but it should not sit in the account looking like
    protection for something.
    """
    net_id = position.get("net_order_id") or ""
    if not net_id:
        return
    try:
        chain_id = position.get("chain") or chains.DEFAULT
        gmgn.strategy_cancel(trading_wallet(chain_id), net_id, chain=chain_id)
        positions.log(conn, position["id"], "net", 0, f"cancelled GMGN safety stop {net_id}")
        store.update(conn, "positions", {"net_order_id": ""}, "id = ?", (position["id"],))
    except MemeSolError as exc:
        positions.log(conn, position["id"], "net", 0,
                      f"could not cancel GMGN safety stop {net_id}: {exc} - "
                      "cancel it on gmgn.ai")


def sold_outside(conn: sqlite3.Connection, s: Any) -> list[str]:
    """Close what left the wallet without an order from me.

    GMGN's safety stop sells on GMGN's servers, and a sale by hand on gmgn.ai
    does too. Neither passes through this book, so the book would go on
    guarding tokens that are gone - and the next copied sell would ask GMGN to
    sell what is not there, which GMGN answers with an error it rate-limits
    when repeated. The wallet's real balance, read off the chain, settles it:
    whatever is missing is closed at the last price, and the log says the
    proceeds are an estimate.
    """
    done: list[str] = []
    live = [p for p in positions.open_positions(conn) if not p["paper"]]
    if not live:
        return done
    for position in live:
        if orders.selling(conn, position["id"]):
            continue                       # my own sale is on its way
        # The wallet and the node of the position's own chain (ADR 006).
        chain_id = position.get("chain") or chains.DEFAULT
        held = held_on_chain(s, chain_id, trading_wallet(chain_id),
                             position["token_address"])
        if held >= position["qty"] * OUTSIDE_SHARE:
            continue
        gone = position["qty"] - held
        price = position["last_price"] or position["entry_price"]
        result = positions.close(
            conn, position["id"], price=price, proceeds_usd=price * gone,
            reason="sold_outside", qty_sold=gone)
        positions.log(conn, position["id"], "sold_outside", price,
                      f"{gone:,.6g} tokens left the wallet without an order from this "
                      "bot - GMGN's safety stop, or a sale by hand on gmgn.ai. "
                      "Proceeds estimated at the last price.")
        if result and result["state"] == "closed":
            store.update(conn, "positions", {"net_order_id": ""}, "id = ?",
                         (position["id"],))
        done.append(f"#{position['id']} {position['symbol']}: {gone:,.6g} sold outside the bot")
    return done


def reconcile(conn: sqlite3.Connection) -> list[str]:
    """Ask again about every order still in flight, and settle what has landed.

    Runs every cycle, before the exits: a sell that confirmed must close its
    position before the exit engine decides to sell it again.
    """
    done: list[str] = []
    for row in orders.open_orders(conn):
        if not orders.due(row):
            continue
        answer, error = orders.ask(row["order_id"], chain=row.get("chain") or "")
        if answer is not None and orders.status_of(answer) != "wait":
            result = settle(conn, row, answer)
            done.append(f"{row['kind']} order {row['order_id'][:10]} "
                        f"{'settled' if result is not None else 'failed'}")
            continue
        if orders.age(row) >= orders.GIVE_UP_SEC:
            orders.finish(conn, row["order_id"], orders.UNKNOWN,
                          f"no final answer in {orders.GIVE_UP_SEC // 60} min - "
                          "check the wallet on gmgn.ai" + (f" ({error})" if error else ""))
            done.append(f"{row['kind']} order {row['order_id'][:10]} UNRESOLVED - "
                        "check the wallet by hand")
            continue
        orders.touch(conn, row["order_id"], error or "still waiting")
        if error and "rate" in error.lower():
            break            # asking again during a cooldown only extends it
    return done
