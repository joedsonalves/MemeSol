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

from . import config, gmgn, mimic, positions, prices, store
from .errors import BadResponse, MemeSolError, TradingRefused

#: How long to wait for an order to reach a final state before giving up on it.
#: Giving up means "I do not know yet", never "it failed" - the position is not
#: recorded, and the order id is kept so it can be reconciled later.
CONFIRM_TIMEOUT_SEC = 90
CONFIRM_POLL_SEC = 3

FINAL_OK = ("confirmed", "successful", "success")
FINAL_BAD = ("failed", "expired", "cancelled", "canceled")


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


#: The wallet bound to the API key, read once per process. It does not change
#: while the runner runs, and reading it before every trade was one more GMGN
#: call in the one moment where calls matter most.
_wallet: str = ""


def trading_wallet() -> str:
    """The wallet bound to the API key. Live trading has no meaning without it."""
    global _wallet
    if _wallet:
        return _wallet
    bound = gmgn.wallets_bound()
    for entry in bound:
        address = entry.get("wallet_address") or entry.get("address") or ""
        if address:
            _wallet = address
            return address
    raise TradingRefused("the API key has no wallet bound to it")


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


def _liquidity(token: str) -> float | None:
    try:
        return prices.quote(token).liquidity
    except MemeSolError:
        return None


def _gas_usd(report: dict) -> float:
    try:
        return float(report.get("gas_usd") or 0)
    except (TypeError, ValueError):
        return 0.0


def _await_final(order_id: str) -> dict:
    """Poll an order until it is final, or raise.

    A timeout raises rather than assuming failure: assuming failure on a swap
    that later confirms would leave me holding an unmanaged position.
    """
    deadline = time.time() + CONFIRM_TIMEOUT_SEC
    last: dict = {}
    while time.time() < deadline:
        last = gmgn.order_get(order_id)
        status = str(last.get("status") or "").lower()
        if status in FINAL_OK:
            return last
        if status in FINAL_BAD:
            raise TradingRefused(f"order {order_id} came back {status}")
        time.sleep(CONFIRM_POLL_SEC)
    raise BadResponse(
        f"order {order_id} did not reach a final state in {CONFIRM_TIMEOUT_SEC}s - "
        "not recording a position for it; reconcile it by hand"
    )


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
        quote = prices.quote(trigger.token_address)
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
            paper=True, fees_usd=fee)

    try:
        sol_price = prices.sol_price()
        wallet = trading_wallet()
        submitted = gmgn.swap_buy(
            wallet, trigger.token_address,
            lamports=gmgn.to_lamports(ticket / sol_price),
            slippage=int(s.slippage_pct), anti_mev=bool(s.anti_mev),
            priority_fee=float(s.priority_fee or 0))
        order_id = str(submitted.get("order_id") or "")
        if not order_id:
            raise BadResponse("swap returned no order_id")
        final = _await_final(order_id)
    except MemeSolError as exc:
        store.skip(conn, "buy_failed", address=trigger.address,
                   token_address=trigger.token_address, symbol=trigger.symbol,
                   tx_hash=trigger.tx_hash, detail=str(exc))
        return None

    report = final.get("report") or {}
    qty, fill = _fill_from_report(report, price, ticket)
    gas = _gas_usd(report)       # paid on top of the ticket, so it is cost too
    return positions.open_position(
        conn, token_address=trigger.token_address, symbol=trigger.symbol,
        qty=qty, entry_price=fill, entry_cost_usd=ticket + gas,
        source_address=trigger.address, source_tx_hash=trigger.tx_hash,
        target_price=trigger.target_price, signal_at=trigger.signal_at,
        paper=False, order_id=order_id, fees_usd=gas)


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

    try:
        quote = prices.quote(position["token_address"])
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
        sol_price = prices.sol_price()
        wallet = trading_wallet()
        submitted = gmgn.swap_buy(
            wallet, position["token_address"],
            lamports=gmgn.to_lamports(usd / sol_price),
            slippage=int(s.slippage_pct), anti_mev=bool(s.anti_mev),
            priority_fee=float(s.priority_fee or 0))
        order_id = str(submitted.get("order_id") or "")
        if not order_id:
            raise BadResponse("scale-in returned no order_id")
        final = _await_final(order_id)
    except MemeSolError as exc:
        mimic.credit(conn, position_id, usd)     # the money never left
        positions.log(conn, position_id, "failed", price, f"scale-in: {exc}")
        return False

    report = final.get("report") or {}
    qty, fill = _fill_from_report(report, price, usd)
    gas = _gas_usd(report)
    positions.add_to(conn, position_id, qty=qty, cost_usd=usd + gas, price=fill,
                     detail=detail, fees_usd=gas)
    return True


def sell(conn: sqlite3.Connection, position_id: int, s: Any, *, reason: str,
         percent: int = 100, price: float | None = None,
         fraction: float | None = None) -> dict | None:
    """Sell a position, whole or in part. The manual button lands here too.

    `percent` is a share of what is currently held, which is what the dashboard
    buttons mean and what GMGN's `--percent` does. It is only ever used on a
    token, never on SOL.

    `fraction` is the exact share a copied sell asks for. The percentage rounds
    it - a target selling 2.4% became a 2% sell, a sixth too little, and every
    partial sell after it compounded the drift. Paper sells the exact share;
    live still has to round, because the swap takes whole percentages.
    """
    position = positions.get(conn, position_id)
    if not position or position["state"] == "closed":
        return None
    percent = max(1, min(100, int(percent)))

    current = price
    if not current:
        try:
            current = prices.price_of(position["token_address"])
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
        fill = _slipped(current, impact_pct(worth, _liquidity(position["token_address"]), s),
                        buying=False)
        gross = fill * qty_sold
        return positions.close(conn, position_id, price=fill,
                               proceeds_usd=gross, reason=reason,
                               qty_sold=qty_sold, fees_usd=fee_of(gross, s))

    try:
        wallet = trading_wallet()
        submitted = gmgn.swap_sell(
            wallet, position["token_address"], percent=percent,
            slippage=int(s.slippage_pct), anti_mev=bool(s.anti_mev),
            priority_fee=float(s.priority_fee or 0))
        order_id = str(submitted.get("order_id") or "")
        if not order_id:
            raise BadResponse("sell returned no order_id")
        final = _await_final(order_id)
    except MemeSolError as exc:
        positions.log(conn, position_id, "failed", current, f"{reason}: {exc}")
        raise

    report = final.get("report") or {}
    proceeds = 0.0
    amount, decimals = report.get("output_amount"), report.get("output_token_decimals")
    if amount not in (None, "", 0) and decimals not in (None, ""):
        sol_out = float(amount) / (10 ** int(decimals))
        try:
            proceeds = sol_out * prices.sol_price()
        except MemeSolError:
            proceeds = current * qty_sold
    else:
        proceeds = current * qty_sold

    return positions.close(conn, position_id, price=current, proceeds_usd=proceeds,
                           reason=reason, qty_sold=qty_sold,
                           fees_usd=_gas_usd(report))
