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
