"""A live order is pending until GMGN gives a final answer - never failed for being slow.

Every test runs the live path against stubs: no call leaves this machine.
"""

from __future__ import annotations

import pytest

from sol import config, gmgn, mimic, mirror, orders, positions, prices, runner, store, trade, wallets, web
from sol.errors import RateLimited, TradingRefused
from sol.mirror import Trigger
from sol.settings import FIELDS, Settings

TARGET = "3idduYUkGUHjsm8EW2aESnHtvfqcTkHLCD1hi7r24i4V"
TOKEN = "AtcYMQbuqYuwxC3nfCm6yFMiYH9SJLJYYpBcE3jjpump"

CONFIRMED_BUY = {"status": "confirmed", "report": {
    "output_amount": "1000000000", "output_token_decimals": 6, "gas_usd": "0.05"}}
CONFIRMED_SELL = {"status": "confirmed", "report": {
    "output_amount": "200000000", "output_token_decimals": 9, "gas_usd": "0.05"}}


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({"LIVE_TRADING": True})
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setattr(config, "ALLOW_LIVE", True)
    monkeypatch.setattr(config, "GMGN_AUTOMATION", True)
    monkeypatch.setattr(trade, "_wallet", "MyWallet")
    monkeypatch.setattr(orders, "POLL_SEC", 0)
    monkeypatch.setattr(orders, "WAIT_SEC", 0)
    monkeypatch.setattr(orders.time, "sleep", lambda s: None)
    monkeypatch.setattr(prices, "fetch", lambda mints: {
        m: prices.Quote(mint=m, price=0.05, liquidity=50_000) for m in mints})
    monkeypatch.setattr(prices, "sol_price", lambda ttl=300: 150.0)
    monkeypatch.setattr(gmgn, "swap_buy", lambda *a, **k: {"order_id": "buy-1"})
    monkeypatch.setattr(gmgn, "swap_sell", lambda *a, **k: {"order_id": "sell-1"})
    connection = store.connect(":memory:")
    wallets.add(connection, TARGET, label="3idd")
    yield connection
    connection.close()


def answers(monkeypatch, *replies):
    """order get answers in turn; an exception instance is raised instead."""
    queue = list(replies)

    def order_get(order_id):
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(gmgn, "order_get", order_get)


def trigger():
    return Trigger(address=TARGET, tx_hash="tx", token_address=TOKEN, symbol="avatar",
                   target_price=0.04, target_cost_usd=300, signal_at=store.now(),
                   ticket_usd=50.0, mode="proportional")


def test_a_buy_that_has_not_confirmed_yet_is_pending_not_failed(conn, monkeypatch):
    # The old path gave up after 90s and called it failed; the swap could land
    # later, leaving real tokens with no position guarding them.
    answers(monkeypatch, {"status": "pending"})
    assert trade.buy(conn, trigger(), make_settings()) is None
    assert store.rows(conn, "SELECT * FROM skips") == []
    assert orders.get(conn, "buy-1")["status"] == orders.PENDING
    assert positions.open_positions(conn) == []

    answers(monkeypatch, CONFIRMED_BUY)
    conn.execute("UPDATE orders SET checked_at = NULL")
    trade.reconcile(conn)
    [position] = positions.open_positions(conn)
    assert position["qty"] == pytest.approx(1000.0)
    assert position["paper"] == 0 and position["order_id"] == "buy-1"
    assert position["envelope_usd"] == 50.0
    assert orders.get(conn, "buy-1")["status"] == orders.CONFIRMED


def test_a_rate_limited_status_check_is_not_a_failure(conn, monkeypatch):
    answers(monkeypatch, RateLimited("local rate budget is empty"))
    assert trade.buy(conn, trigger(), make_settings()) is None
    assert orders.get(conn, "buy-1")["status"] == orders.PENDING
    assert store.rows(conn, "SELECT * FROM skips") == []


def test_a_buy_that_confirms_at_once_opens_at_once(conn, monkeypatch):
    answers(monkeypatch, CONFIRMED_BUY)
    position_id = trade.buy(conn, trigger(), make_settings())
    assert positions.get(conn, position_id)["fees_usd"] == pytest.approx(0.05)


def test_a_failed_order_is_a_failed_buy(conn, monkeypatch):
    answers(monkeypatch, {"status": "failed"})
    assert trade.buy(conn, trigger(), make_settings()) is None
    assert store.row(conn, "SELECT reason FROM skips")["reason"] == "buy_failed"
    assert orders.get(conn, "buy-1")["status"] == orders.FAILED


def test_a_token_with_a_buy_in_flight_is_not_bought_again(conn, monkeypatch):
    answers(monkeypatch, {"status": "pending"})
    trade.buy(conn, trigger(), make_settings())
    store.insert(conn, "target_activity", {
        "tx_hash": "again", "address": TARGET, "event_type": "buy", "token_address": TOKEN,
        "symbol": "avatar", "token_amount": 10.0, "cost_usd": 900.0, "price_usd": 90.0,
        "timestamp": store.now() - 5, "seen_at": store.now(), "balance_before": 0.0})
    assert mirror.plan(conn, make_settings(), check_safety=False).opens == []
    assert mirror.recent_skips(conn)[0]["reason"] == "already_holding"


def live_position(conn):
    position_id = positions.open_position(
        conn, token_address=TOKEN, symbol="avatar", qty=1000.0, entry_price=0.05,
        entry_cost_usd=50.0, source_address=TARGET, paper=False)
    mimic.fund(conn, position_id, 50.0)
    return position_id


def test_a_sell_in_flight_is_not_sent_twice(conn, monkeypatch):
    position_id = live_position(conn)
    answers(monkeypatch, {"status": "pending"})
    assert trade.sell(conn, position_id, make_settings(), reason="target_sold",
                      percent=50) is None
    with pytest.raises(TradingRefused):
        trade.sell(conn, position_id, make_settings(), reason="manual", percent=100)


def test_the_exit_engine_leaves_a_position_that_is_already_selling(conn, monkeypatch):
    position_id = live_position(conn)
    answers(monkeypatch, {"status": "pending"})
    trade.sell(conn, position_id, make_settings(), reason="manual", percent=100)
    positions.set_price(conn, position_id, 0.001)          # -98%: the stop-loss would fire
    assert runner.run_exits(conn, make_settings(stoploss_pct=35)) == []


def test_a_sell_that_confirms_later_closes_and_credits_once(conn, monkeypatch):
    position_id = live_position(conn)
    answers(monkeypatch, {"status": "pending"})
    trade.sell(conn, position_id, make_settings(), reason="target_sold", percent=50,
               credit=True)
    assert positions.get(conn, position_id)["qty"] == 1000.0     # nothing sold yet

    answers(monkeypatch, CONFIRMED_SELL)                          # 0.2 SOL back
    conn.execute("UPDATE orders SET checked_at = NULL")
    trade.reconcile(conn)
    trade.reconcile(conn)                                         # settles once only
    after = positions.get(conn, position_id)
    assert after["qty"] == pytest.approx(500.0)
    assert after["proceeds_usd"] == pytest.approx(30.0)           # 0.2 x $150
    assert after["envelope_free_usd"] == pytest.approx(30.0 - 0.05)


def test_an_order_nobody_can_resolve_goes_on_the_dashboard(conn, monkeypatch):
    answers(monkeypatch, {"status": "pending"})
    trade.buy(conn, trigger(), make_settings())
    conn.execute("UPDATE orders SET submitted_at = submitted_at - ?, checked_at = NULL",
                 (orders.GIVE_UP_SEC + 1,))
    trade.reconcile(conn)
    assert orders.get(conn, "buy-1")["status"] == orders.UNKNOWN
    assert any("buy-1" in w for w in web.state(conn)["warnings"])


def test_a_buy_in_flight_counts_against_the_daily_cap(conn, monkeypatch):
    answers(monkeypatch, {"status": "pending"})
    trade.buy(conn, trigger(), make_settings())
    assert positions.spent_since(conn, store.now() - 86400) == pytest.approx(50.0)
    assert positions.capital(conn, 1000.0)["free"] == pytest.approx(950.0)
