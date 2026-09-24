"""One universal bankroll, cash per chain, and the Robinhood floor (ADR 006)."""

from __future__ import annotations

import pytest

from sol import cash, config, positions, sizing, store
from sol.settings import FIELDS, Settings

RH = "0x7e3ba68c49561aae7c23c1d20fef0f1d7615a3ad"


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({"STAKE_MODE": "percent", "STAKE_PCT": 5.0, "BRIDGE_FEE_PCT": 0.5})
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


@pytest.fixture()
def conn():
    connection = store.connect(":memory:")
    yield connection
    connection.close()


def robinhood_target(conn, active=1):
    conn.execute("INSERT INTO targets (address, label, active, allocation_usd, mirror_mode, "
                 "added_at, chain) VALUES (?, 'RH', ?, 0, 'proportional', 1, 'robinhood')",
                 (RH, active))


def book(conn, s=None):
    return cash.by_chain(conn, s or make_settings())


def test_the_whole_bankroll_starts_on_solana(conn):
    assert book(conn)["sol"]["cash"] == 1000.0
    assert book(conn)["robinhood"]["cash"] == 0.0


def test_money_bought_and_realised_on_a_chain_stays_on_it(conn):
    pid = positions.open_position(conn, token_address="0xabc", symbol="X", qty=10,
                                  entry_price=5.0, entry_cost_usd=50.0, chain="robinhood")
    store.insert(conn, "conversions", {"at": 1, "from_chain": "sol", "to_chain": "robinhood",
                                       "usd": 300.0, "fee_usd": 1.5, "status": "done"})
    assert book(conn)["robinhood"]["cash"] == pytest.approx(300.0 - 1.5 - 50.0)
    positions.close(conn, pid, price=8.0, proceeds_usd=80.0, reason="target_exited")
    assert book(conn)["robinhood"]["cash"] == pytest.approx(300.0 - 1.5 + 30.0)
    assert book(conn)["sol"]["cash"] == pytest.approx(700.0)


def test_the_compounding_is_on_the_universal_bankroll(conn):
    # A win on Robinhood raises the stake on Solana too; the bridge fee is a cost.
    pid = positions.open_position(conn, token_address="0xabc", symbol="X", qty=10,
                                  entry_price=5.0, entry_cost_usd=50.0, chain="robinhood")
    positions.close(conn, pid, price=15.0, proceeds_usd=150.0, reason="target_exited")
    store.insert(conn, "conversions", {"at": 1, "from_chain": "sol", "to_chain": "robinhood",
                                       "usd": 200.0, "fee_usd": 1.0, "status": "done"})
    assert sizing.effective_bankroll(conn, make_settings()) == pytest.approx(1000 + 100 - 1.0)


def test_the_runner_starts_by_naming_the_universal_bankroll(conn):
    # It printed "bankroll $1,000, ticket $50" on a day the universal bankroll
    # was $868 and the stake $43.42.
    from sol import runner
    pid = positions.open_position(conn, token_address="0xabc", symbol="X", qty=10,
                                  entry_price=5.0, entry_cost_usd=50.0, chain="robinhood")
    positions.close(conn, pid, price=15.0, proceeds_usd=150.0, reason="target_exited")
    store.insert(conn, "conversions", {"at": 1, "from_chain": "sol", "to_chain": "robinhood",
                                       "usd": 200.0, "fee_usd": 1.0, "status": "done"})
    line = runner.banner(conn, make_settings())
    assert "universal bankroll $1,099.00 (started at $1,000)" in line
    assert "next stake $54.95" in line and "ticket" not in line
    assert sizing.stake_for(conn, make_settings()).usd == pytest.approx(1099 * 0.05, abs=0.01)


def test_a_robinhood_buy_is_clipped_by_the_cash_on_robinhood(conn):
    store.insert(conn, "conversions", {"at": 1, "from_chain": "sol", "to_chain": "robinhood",
                                       "usd": 20.0, "fee_usd": 0.0, "status": "done"})
    stake = sizing.stake_for(conn, make_settings(), {"chain": "robinhood"})
    assert stake.usd == 20.0 and "Robinhood Chain" in stake.limited_by


def test_no_floor_is_kept_for_a_chain_with_nobody_to_copy(conn):
    # A floor kept for nobody is a third of the bankroll idle.
    assert cash.plan(conn, make_settings()) is None
    robinhood_target(conn, active=0)
    assert cash.plan(conn, make_settings()) is None


def test_a_paused_chain_or_a_floor_of_zero_is_not_topped_up(conn):
    robinhood_target(conn)
    assert cash.plan(conn, make_settings(chain_robinhood=False)) is None
    assert cash.plan(conn, make_settings(robinhood_cash_pct=0)) is None


def test_the_floor_is_topped_up_from_the_chain_holding_the_most(conn):
    robinhood_target(conn)
    p = cash.plan(conn, make_settings())
    assert (p["from"], p["to"]) == ("sol", "robinhood")
    assert p["floor"] == pytest.approx(300.0)
    # Grossed up for the fee, so what arrives is the floor.
    assert p["usd"] - p["fee_usd"] == pytest.approx(300.0, abs=0.02)


def test_a_paper_rebalance_moves_the_cash_and_leaves_it_at_the_floor(conn):
    robinhood_target(conn)
    s = make_settings()
    lines = cash.rebalance(conn, s)
    assert lines and "Robinhood Chain" in lines[0]
    # What arrives is the floor measured before the move; the bridge fee then
    # lowers the universal bankroll a little, so it sits just above the new one.
    have = book(conn, s)["robinhood"]["cash"]
    assert have == pytest.approx(300.0, abs=0.02)
    assert have >= 0.30 * sizing.effective_bankroll(conn, s)
    assert cash.rebalance(conn, s) == []            # at the floor: nothing more to move


def test_a_shortfall_under_one_stake_waits(conn):
    # Topping up by crumbs is a bridge fee each time for nothing a buy can use.
    robinhood_target(conn)
    store.insert(conn, "conversions", {"at": 1, "from_chain": "sol", "to_chain": "robinhood",
                                       "usd": 280.0, "fee_usd": 0.0, "status": "done"})
    assert cash.plan(conn, make_settings()) is None


def test_live_says_what_to_bridge_instead_of_moving_money(conn, monkeypatch):
    # GMGN cannot bridge and this code never holds a key.
    robinhood_target(conn)
    monkeypatch.setattr(config, "ALLOW_LIVE", True)
    monkeypatch.setattr(config, "GMGN_AUTOMATION", True)
    from sol import prices
    monkeypatch.setattr(prices, "native_price", lambda chain_id, ttl_sec=300: 2500.0)
    s = make_settings(live_trading=True)
    assert cash.rebalance(conn, s) == []
    assert store.rows(conn, "SELECT * FROM conversions") == []
    warning = cash.live_warning(conn, s)
    assert "0.1200 ETH" in warning and "by hand" in warning
