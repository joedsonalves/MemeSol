"""Removing a target has to be the end of it everywhere, not just in one table."""

from __future__ import annotations

import pytest

from sol import find, store, wallets

TARGET = "2YXxL3eBD2eLnZMzvvLqUtPm3VpXrM26UCjSRxybR6RD"


@pytest.fixture()
def conn():
    connection = store.connect(":memory:")
    yield connection
    connection.close()


def add_candidate(conn, address=TARGET):
    store.insert(conn, "candidates", {
        "address": address, "source": "trending", "trades_seen": 1,
        "first_seen": store.now(), "last_seen": store.now(),
        "status": "shortlisted", "realized_profit": 14916.0, "roi": 1.2,
        "period": "7d",
    })


def test_a_removed_target_is_no_longer_called_tracked(conn):
    # Four finder wallets were removed and the Find tab kept labelling every
    # one of them "tracked", with the button to add it back hidden.
    add_candidate(conn)
    find.adopt(conn, TARGET)
    assert wallets.get(conn, TARGET)

    wallets.remove(conn, TARGET)

    assert wallets.get(conn, TARGET) is None
    status = store.row(conn, "SELECT status FROM candidates WHERE address = ?",
                       (TARGET,))["status"]
    assert status == "dismissed"
    assert TARGET not in {c["address"] for c in find.shortlist(conn)}


def test_removing_a_hand_added_target_touches_no_candidate(conn):
    wallets.add(conn, TARGET, label="by hand")
    wallets.remove(conn, TARGET)
    assert wallets.get(conn, TARGET) is None
    assert store.row(conn, "SELECT * FROM candidates WHERE address = ?", (TARGET,)) is None


def test_a_candidate_i_never_added_keeps_its_status(conn):
    add_candidate(conn)
    wallets.remove(conn, TARGET)
    status = store.row(conn, "SELECT status FROM candidates WHERE address = ?",
                       (TARGET,))["status"]
    assert status == "shortlisted"


def test_a_new_target_follows_proportionally_unless_told_otherwise(conn):
    # Every target came in on newest_buy and had to be switched by hand.
    wallets.add(conn, TARGET, label="by hand")
    assert wallets.get(conn, TARGET)["mirror_mode"] == "proportional"


def test_a_target_adopted_from_the_finder_follows_proportionally(conn):
    add_candidate(conn)
    find.adopt(conn, TARGET)
    assert wallets.get(conn, TARGET)["mirror_mode"] == "proportional"


def test_the_mode_can_still_be_chosen(conn):
    wallets.add(conn, TARGET, mirror_mode="newest_buy")
    assert wallets.get(conn, TARGET)["mirror_mode"] == "newest_buy"
