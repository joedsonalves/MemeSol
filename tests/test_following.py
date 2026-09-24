"""The Following panel: is the bot reading its targets, and are they trading?

Four entries in two days, and the page could not say which of the two it was.
"""

from __future__ import annotations

import pytest

from sol import positions, store, wallets, web

BUSY = "83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN"
QUIET = "3idduYUkGUHjsm8EW2aESnHtvfqcTkHLCD1hi7r24i4V"


@pytest.fixture()
def conn():
    connection = store.connect(":memory:")
    wallets.add(connection, BUSY, label="Busy")
    wallets.add(connection, QUIET, label="Quiet")
    yield connection
    connection.close()


def trade(conn, address, kind, tx, age):
    store.insert(conn, "target_activity", {
        "tx_hash": tx, "address": address, "event_type": kind,
        "token_address": "Mint" + tx, "token_amount": 1.0, "cost_usd": 500.0,
        "timestamp": store.now() - age, "seen_at": store.now(), "handled": 1})


def row(conn, address):
    return next(f for f in web.following(conn, wallets.all_targets(conn))
                if f["address"] == address)


def test_a_target_that_has_not_traded_for_a_day_is_quiet(conn):
    # Target 1 had not traded for 33 hours; on the page it looked exactly like
    # a target the bot had stopped reading.
    trade(conn, BUSY, "buy", "b1", age=600)
    trade(conn, BUSY, "sell", "s1", age=300)
    trade(conn, QUIET, "buy", "q1", age=2 * 86400)
    busy, quiet = row(conn, BUSY), row(conn, QUIET)
    assert (busy["quiet"], busy["buys"], busy["sells"]) == (False, 1, 1)
    assert (quiet["quiet"], quiet["buys"], quiet["sells"]) == (True, 0, 0)


def test_a_target_never_seen_trading_is_quiet_too(conn):
    assert row(conn, QUIET)["quiet"] is True
    assert row(conn, QUIET)["last_trade"] is None


def test_entries_copied_exits_and_refusals_are_counted_per_target(conn):
    pid = positions.open_position(conn, token_address="MintA", symbol="A", qty=10,
                                  entry_price=5.0, entry_cost_usd=50.0,
                                  source_address=BUSY)
    positions.close(conn, pid, price=6.0, proceeds_usd=60.0, reason="target_exited")
    store.skip(conn, "scale_in", address=BUSY, tx_hash="x1")
    store.skip(conn, "scale_in", address=BUSY, tx_hash="x2")
    store.skip(conn, "below_conviction", address=BUSY, tx_hash="x3")
    busy = row(conn, BUSY)
    assert (busy["entries_day"], busy["entries_all"], busy["exits_day"]) == (1, 1, 1)
    assert busy["refused"][0] == {"reason": "scale_in", "n": 2}
    assert row(conn, QUIET)["entries_all"] == 0


def test_my_own_exit_is_not_counted_as_a_followed_one(conn):
    pid = positions.open_position(conn, token_address="MintA", symbol="A", qty=10,
                                  entry_price=5.0, entry_cost_usd=50.0,
                                  source_address=BUSY)
    positions.close(conn, pid, price=4.0, proceeds_usd=40.0, reason="manual")
    assert row(conn, BUSY)["exits_day"] == 0


def test_a_paused_target_is_read_only_while_i_hold_something_of_it(conn):
    wallets.set_active(conn, QUIET, False)
    assert row(conn, QUIET)["watched"] is False
    positions.open_position(conn, token_address="MintQ", symbol="Q", qty=1,
                            entry_price=1.0, entry_cost_usd=50.0, source_address=QUIET)
    assert row(conn, QUIET)["watched"] is True


def test_how_the_last_read_went_reaches_the_page(conn):
    from sol import chain
    chain.note_read(conn, BUSY, "stopped before s2: RPC getTransaction: HTTP 429")
    busy = row(conn, BUSY)
    assert busy["read_at"] and "429" in busy["note"]


def test_the_page_state_carries_the_panel(conn):
    assert {f["label"] for f in web.state(conn)["following"]} == {"Busy", "Quiet"}


# --- what I did with each of its trades -----------------------------------------

def activity(conn, *, kind, tx, token="MintA", handled=1, seen=None):
    store.insert(conn, "target_activity", {
        "tx_hash": tx, "address": BUSY, "event_type": kind, "token_address": token,
        "token_amount": 1.0, "cost_usd": 500.0, "timestamp": store.now() - 30,
        "seen_at": seen if seen is not None else store.now() - 25,
        "handled": handled})


def did(conn, tx, token="MintA"):
    rows = web.flow(conn, BUSY, "all", 50)["rows"]
    row = next(r for r in rows if r["tx_hash"] == tx and r["token_address"] == token)
    return row["verdict"], row["verdict_detail"]


def test_a_copied_buy_names_the_position_it_opened(conn):
    activity(conn, kind="buy", tx="b1")
    pid = positions.open_position(conn, token_address="MintA", symbol="A", qty=1,
                                  entry_price=1.0, entry_cost_usd=50.0,
                                  source_address=BUSY, source_tx_hash="b1")
    assert did(conn, "b1") == ("copied", f"#{pid}")


def test_a_refused_trade_carries_the_reason_and_the_detail(conn):
    activity(conn, kind="buy", tx="b1")
    store.skip(conn, "below_conviction", address=BUSY, token_address="MintA",
               tx_hash="b1", detail="the target spent $34.62, floor $150")
    assert did(conn, "b1") == ("below_conviction", "the target spent $34.62, floor $150")


def test_a_sell_of_what_i_held_was_followed_and_one_of_nothing_was_not_held(conn):
    positions.open_position(conn, token_address="MintA", symbol="A", qty=1,
                            entry_price=1.0, entry_cost_usd=50.0, source_address=BUSY)
    activity(conn, kind="sell", tx="s1", token="MintA", seen=store.now() + 5)
    activity(conn, kind="sell", tx="s2", token="MintB")
    assert did(conn, "s1", "MintA")[0] == "followed"
    assert did(conn, "s2", "MintB") == ("not held", "")


def test_a_sell_seen_in_the_same_batch_as_my_buy_counts_as_followed(conn):
    # #105: it waits one cycle for the position, so it is seen just before it.
    activity(conn, kind="sell", tx="s1", seen=store.now() - 10)
    positions.open_position(conn, token_address="MintA", symbol="A", qty=1,
                            entry_price=1.0, entry_cost_usd=50.0, source_address=BUSY)
    assert did(conn, "s1")[0] == "followed"


def test_a_trade_not_looked_at_yet_is_waiting_unless_its_target_is_paused(conn):
    activity(conn, kind="buy", tx="b1", handled=0)
    assert did(conn, "b1")[0] == "waiting"
    wallets.set_active(conn, BUSY, False)
    assert did(conn, "b1")[0] == "paused"


def test_a_refusal_of_one_leg_of_a_swap_is_not_the_other_legs(conn):
    # A token-for-token swap is two rows under one hash.
    activity(conn, kind="sell", tx="swap", token="MintA")
    activity(conn, kind="buy", tx="swap", token="MintB")
    store.skip(conn, "too_late", address=BUSY, token_address="MintB", tx_hash="swap")
    assert did(conn, "swap", "MintB")[0] == "too_late"
    assert did(conn, "swap", "MintA")[0] == "not held"


def test_a_transfer_has_no_verdict(conn):
    activity(conn, kind="transferIn", tx="t1")
    assert did(conn, "t1") == ("", "")


# --- the page per chain (ADR 006) -----------------------------------------------------

def test_the_page_shows_the_universal_bankroll_and_the_cash_on_each_chain(conn):
    state = web.state(conn)
    assert state["capital"]["started_at"] == 1000.0
    assert {c["id"] for c in state["chains"]} == {"sol", "robinhood"}
    assert state["capital"]["chains"]["sol"]["cash"] == 1000.0
    assert state["capital"]["chains"]["robinhood"]["cash"] == 0.0


def test_a_robinhood_target_paid_in_eth_is_paid_in_its_own_currency(conn):
    rh = "0x7e3ba68c49561aae7c23c1d20fef0f1d7615a3ad"
    wallets.add(conn, rh, label="RH", chain="robinhood")
    store.insert(conn, "target_activity", {
        "tx_hash": "0x1", "address": rh, "event_type": "buy", "token_address": "0xabc",
        "cost_usd": 500.0, "timestamp": store.now(), "seen_at": store.now(),
        "launchpad": "chain", "quote": "ETH", "chain": "robinhood"})
    mix = web.currency_mix(conn, rh)
    assert mix["sol_pct"] == 100.0 and not mix["warn"]
    assert next(f for f in web.following(conn, wallets.all_targets(conn))
                if f["address"] == rh)["chain"] == "robinhood"
