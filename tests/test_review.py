"""The scoreboard must never flatter a bot that has not traded."""

from __future__ import annotations

import pytest

from sol import positions, review, store


@pytest.fixture()
def conn():
    connection = store.connect(":memory:")
    yield connection
    connection.close()


def test_nothing_measured_is_none_not_zero(conn):
    # A zero here reads as "no delay" and "no gap" - the two most flattering
    # possible lies about a bot that has never filled anything.
    card = review.scorecard(conn)
    assert card["fill_delay"]["median_sec"] is None
    assert card["entry_gap"]["median_pct"] is None
    assert card["trailing"]["actual_usd"] is None
    assert card["friction"]["share_of_gross_pct"] is None


def test_it_says_what_is_blocking_the_measurement(conn):
    blocked = review.scorecard(conn)["blocked"]
    assert any("fill delay" in b for b in blocked)


def test_fill_delay_is_the_gap_between_signal_and_fill(conn):
    now = store.now()
    for lag in (5, 12, 40):
        positions.open_position(
            conn, token_address=f"t{lag}", symbol="X", qty=1, entry_price=1,
            entry_cost_usd=10, signal_at=now - lag)
    delay = review.fill_delay(conn)
    assert delay["samples"] == 3
    assert delay["median_sec"] == 12
    assert delay["worst_sec"] == 40


def test_entry_gap_is_positive_when_i_paid_more(conn):
    positions.open_position(conn, token_address="t", symbol="X", qty=1,
                            entry_price=1.10, entry_cost_usd=10, target_price=1.00)
    gap = review.entry_gap(conn)
    assert gap["samples"] == 1
    assert round(gap["median_pct"], 1) == 10.0


def test_friction_is_a_share_of_gross_not_of_net(conn):
    pid = positions.open_position(conn, token_address="t", symbol="X", qty=10,
                                  entry_price=1, entry_cost_usd=10)
    positions.close(conn, pid, price=3, proceeds_usd=30, reason="manual",
                    fees_usd=2)
    f = review.friction(conn)
    assert f["net_usd"] == 18.0          # 30 - 10 - 2
    assert f["share_of_gross_pct"] == 10.0   # 2 of a gross 20


def test_refusals_are_counted_by_reason(conn):
    for reason in ("too_late", "too_late", "below_conviction"):
        store.skip(conn, reason)
    counts = {r["reason"]: r["n"] for r in review.refusal_cost(conn)}
    assert counts["too_late"] == 2
    assert counts["below_conviction"] == 1
