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
    if not s.live_trading:
        return False, "LIVE_TRADING is off - paper"
    if not config.ALLOW_LIVE:
        return False, "MEMESOL_ALLOW_LIVE is not 1 in the environment"
    return True, ""


def trading_wallet() -> str:
    """The wallet bound to the API key. Live trading has no meaning without it."""
    bound = gmgn.wallets_bound()
    for entry in bound:
        address = entry.get("wallet_address") or entry.get("address") or ""
        if address:
            return address
    raise TradingRefused("the API key has no wallet bound to it")


def _slipped(price: float, slippage_pct: float, buying: bool) -> float:
    """The paper fill model: assume the worst end of the tolerance.

    Optimistic paper trading is worse than none - it produces a record that
    says the strategy works and a live account that says otherwise. Modelling
    the full slippage is pessimistic on purpose; the real number comes out of
    the fill-delay measurements once live.
    """
    factor = 1 + (slippage_pct / 100) if buying else 1 - (slippage_pct / 100)
    return price * factor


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
        price = prices.price_of(trigger.token_address)
    except MemeSolError as exc:
        store.skip(conn, "no_price", address=trigger.address,
                   token_address=trigger.token_address, symbol=trigger.symbol,
                   tx_hash=trigger.tx_hash, detail=str(exc))
        return None

    can_go_live, why = live_allowed(s)
    if not can_go_live:
        fill = _slipped(price, s.slippage_pct, buying=True)
        return positions.open_position(
            conn, token_address=trigger.token_address, symbol=trigger.symbol,
            qty=ticket / fill, entry_price=fill, entry_cost_usd=ticket,
            source_address=trigger.address, source_tx_hash=trigger.tx_hash,
            target_price=trigger.target_price, signal_at=trigger.signal_at,
            paper=True)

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
    return positions.open_position(
        conn, token_address=trigger.token_address, symbol=trigger.symbol,
        qty=qty, entry_price=fill, entry_cost_usd=ticket,
        source_address=trigger.address, source_tx_hash=trigger.tx_hash,
        target_price=trigger.target_price, signal_at=trigger.signal_at,
        paper=False, order_id=order_id)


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
        price = prices.price_of(position["token_address"])
    except MemeSolError as exc:
        positions.log(conn, position_id, "failed", 0, f"scale-in: {exc}")
        return False

    mimic.debit(conn, position_id, usd)

    can_go_live, _ = live_allowed(s)
    if not can_go_live or position["paper"]:
        fill = _slipped(price, s.slippage_pct, buying=True)
        positions.add_to(conn, position_id, qty=usd / fill, cost_usd=usd,
                         price=fill, detail=detail)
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

    qty, fill = _fill_from_report(final.get("report") or {}, price, usd)
    positions.add_to(conn, position_id, qty=qty, cost_usd=usd, price=fill,
                     detail=detail)
    return True


def sell(conn: sqlite3.Connection, position_id: int, s: Any, *, reason: str,
         percent: int = 100, price: float | None = None) -> dict | None:
    """Sell a position, whole or in part. The manual button lands here too.

    `percent` is a share of what is currently held, which is what the dashboard
    buttons mean and what GMGN's `--percent` does. It is only ever used on a
    token, never on SOL.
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

    qty_sold = position["qty"] * percent / 100

    if position["paper"] or not live_allowed(s)[0]:
        fill = _slipped(current, s.slippage_pct, buying=False)
        return positions.close(conn, position_id, price=fill,
                               proceeds_usd=fill * qty_sold, reason=reason,
                               qty_sold=qty_sold)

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
                           reason=reason, qty_sold=qty_sold)
