"""The GMGN walk is a reconstruction; the chain's numbers are facts."""

from __future__ import annotations

import pytest

from sol import store, tracker, wallets

TARGET = "3idduYUkGUHjsm8EW2aESnHtvfqcTkHLCD1hi7r24i4V"
TOKEN = "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn"


@pytest.fixture()
def conn():
    connection = store.connect(":memory:")
    wallets.add(connection, TARGET, label="3idd")
    yield connection
    connection.close()


def holding(conn, balance, token=TOKEN):
    store.insert(conn, "target_holdings", {
        "address": TARGET, "token_address": token, "balance": balance,
        "snapshot_at": store.now(),
    })


def activity(conn, tx, event_type, amount, at, source="", before=None,
             after=None, fraction=None, token=TOKEN):
    store.insert(conn, "target_activity", {
        "tx_hash": tx, "address": TARGET, "event_type": event_type,
        "token_address": token, "token_amount": amount, "timestamp": at,
        "seen_at": at, "launchpad": source, "balance_before": before,
        "balance_after": after, "fraction": fraction,
    })


def row(conn, tx):
    return store.row(conn, "SELECT * FROM target_activity WHERE tx_hash = ?", (tx,))


def test_a_chain_row_keeps_the_fraction_the_chain_gave_it(conn):
    # Measured: an exact 34.7% scale-in was rewritten to 7.2%, because the
    # fee-share drip had moved tokens the chain feed never shows.
    activity(conn, "chain1", "buy", 2605.4, 1000, source="chain",
             before=7519.146979, after=10124.55, fraction=0.34650872)
    holding(conn, 38937.8)          # the drip has been landing since

    tracker.backfill_balances(conn, TARGET)

    kept = row(conn, "chain1")
    assert kept["fraction"] == pytest.approx(0.34650872)
    assert kept["balance_before"] == pytest.approx(7519.146979)


def test_gmgn_rows_older_than_a_chain_row_are_not_walked_across_it(conn):
    activity(conn, "old", "sell", 100, 500)
    activity(conn, "chain1", "buy", 50, 1000, source="chain",
             before=10, after=60, fraction=5.0)
    holding(conn, 60)
    tracker.backfill_balances(conn, TARGET)
    assert row(conn, "old")["fraction"] is None


def test_a_token_read_only_by_gmgn_is_still_reconstructed(conn):
    activity(conn, "g1", "buy", 100, 500)
    activity(conn, "g2", "sell", 25, 1000)
    holding(conn, 75)
    tracker.backfill_balances(conn, TARGET)
    assert row(conn, "g2")["fraction"] == pytest.approx(0.25)
