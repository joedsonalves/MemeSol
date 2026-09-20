"""Sizing: the ticket, the percentage that compounds, and the ceiling on it."""

from __future__ import annotations

import pytest

from sol import positions, sizing, store, wallets
from sol.settings import FIELDS, Settings

TARGET = "83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN"


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


@pytest.fixture()
def conn():
    connection = store.connect(":memory:")
    wallets.add(connection, TARGET, label="Target 1")
    yield connection
    connection.close()


def realize(conn, profit: float, cost: float = 100.0):
    pid = positions.open_position(conn, token_address=f"T{profit}", symbol="X", qty=1,
                                  entry_price=cost, entry_cost_usd=cost)
    positions.close(conn, pid, price=1, proceeds_usd=cost + profit, reason="test")


def test_fixed_mode_ignores_the_bankroll(conn):
    s = make_settings(stake_mode="fixed", ticket_usd=50, bankroll_usd=1000)
    assert sizing.stake_for(conn, s).usd == 50
    realize(conn, 900)
    assert sizing.stake_for(conn, s).usd == 50


def test_percent_mode_compounds_on_profit(conn):
    s = make_settings(stake_mode="percent", stake_pct=10, bankroll_usd=1000,
                      stake_max_usd=0, compound=True)
    assert sizing.stake_for(conn, s).usd == 100
    realize(conn, 1000)                       # bankroll is now $2,000
    assert sizing.stake_for(conn, s).usd == 200


def test_percent_mode_shrinks_after_a_loss(conn):
    # Compounding that only ever grows is a ratchet, not compounding.
    s = make_settings(stake_mode="percent", stake_pct=10, bankroll_usd=1000,
                      compound=True)
    realize(conn, -500)
    assert sizing.stake_for(conn, s).usd == 50


def test_compounding_off_holds_the_stake_flat(conn):
    s = make_settings(stake_mode="percent", stake_pct=10, bankroll_usd=1000,
                      compound=False)
    realize(conn, 4000)
    assert sizing.stake_for(conn, s).usd == 100


def test_the_ceiling_caps_a_bankroll_that_grew(conn):
    s = make_settings(stake_mode="percent", stake_pct=10, bankroll_usd=1000,
                      stake_max_usd=150, compound=True)
    realize(conn, 9000)                       # 10% would be $1,000
    stake = sizing.stake_for(conn, s)
    assert stake.usd == 150
    assert "ceiling" in stake.limited_by


def test_a_ceiling_of_zero_is_no_ceiling(conn):
    s = make_settings(stake_mode="percent", stake_pct=10, bankroll_usd=1000,
                      stake_max_usd=0, compound=True)
    realize(conn, 9000)
    assert sizing.stake_for(conn, s).usd == 1000


def test_free_capital_clips_the_stake_and_says_so(conn):
    s = make_settings(stake_mode="fixed", ticket_usd=500, bankroll_usd=1000)
    positions.open_position(conn, token_address="held", symbol="X", qty=1,
                            entry_price=1, entry_cost_usd=800)
    stake = sizing.stake_for(conn, s)
    assert stake.usd == 200
    assert "free capital" in stake.limited_by


def test_a_targets_allocation_clips_its_own_stakes(conn):
    s = make_settings(stake_mode="fixed", ticket_usd=100, bankroll_usd=1000)
    target = wallets.get(conn, TARGET)
    target = {**target, "allocation_usd": 250}
    positions.open_position(conn, token_address="a", symbol="A", qty=1,
                            entry_price=1, entry_cost_usd=200,
                            source_address=TARGET)
    stake = sizing.stake_for(conn, s, target)
    assert stake.usd == 50
    assert "allocation" in stake.limited_by
