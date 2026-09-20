"""Mimicking a target in and out of a position.

The rule under test throughout: **the same fraction, measured against what the
target held immediately before its own transaction.**
"""

from __future__ import annotations

import pytest

from sol import mimic, mirror, positions, store, wallets
from sol.settings import FIELDS, Settings

TARGET = "83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN"
TOKEN = "9oXA1VWKNiYDYa6VKHBFFBBvZdvuhw1b2eD5Aka7YrVt"


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


@pytest.fixture()
def conn():
    connection = store.connect(":memory:")
    yield connection
    connection.close()


def set_mode(conn, mode: str):
    wallets.add(conn, TARGET, label="T", mirror_mode=mode)


def hold(conn, *, qty=1000.0, cost=50.0, price=0.05, envelope=50.0, idle=0.0):
    pid = positions.open_position(conn, token_address=TOKEN, symbol="FLAME", qty=qty,
                                  entry_price=price, entry_cost_usd=cost,
                                  source_address=TARGET)
    mimic.fund(conn, pid, envelope)
    if idle:
        mimic.credit(conn, pid, idle)
    positions.set_price(conn, pid, price)
    return pid


def event(conn, *, kind="sell", fraction=0.25, tx="tx1", cost=500.0):
    store.insert(conn, "target_activity", {
        "tx_hash": tx, "address": TARGET, "event_type": kind,
        "token_address": TOKEN, "symbol": "FLAME", "token_amount": 100.0,
        "cost_usd": cost, "price_usd": 0.5, "timestamp": store.now() - 5,
        "seen_at": store.now(), "fraction": fraction,
    })


# --- proportional selling ------------------------------------------------

def test_the_target_sells_a_quarter_so_i_sell_a_quarter(conn):
    set_mode(conn, "proportional")
    pid = hold(conn)
    event(conn, kind="sell", fraction=0.25)
    plan = mirror.plan(conn, make_settings(), check_safety=False)
    assert len(plan.sells) == 1
    assert plan.sells[0].percent == 25
    assert plan.sells[0].position_id == pid


def test_the_target_sells_a_fifth_so_i_sell_a_fifth(conn):
    set_mode(conn, "proportional")
    hold(conn)
    event(conn, kind="sell", fraction=0.20)
    assert mirror.plan(conn, make_settings(), check_safety=False).sells[0].percent == 20


def test_a_full_exit_closes_my_position(conn):
    set_mode(conn, "proportional")
    hold(conn)
    event(conn, kind="sell", fraction=1.0)
    order = mirror.plan(conn, make_settings(), check_safety=False).sells[0]
    assert order.percent == 100
    assert order.reason == "target_exited"


def test_dust_left_behind_still_counts_as_the_exit(conn):
    # Routers leave dust, so "sold everything" rarely reconstructs as exactly 1.0.
    set_mode(conn, "proportional")
    hold(conn)
    event(conn, kind="sell", fraction=0.994)
    assert mirror.plan(conn, make_settings(), check_safety=False).sells[0].percent == 100


def test_a_dust_sized_sell_is_not_copied(conn):
    set_mode(conn, "proportional")
    hold(conn)
    event(conn, kind="sell", fraction=0.002)
    assert mirror.plan(conn, make_settings(), check_safety=False).sells == []
    assert mirror.recent_skips(conn)[0]["reason"] == "sell_not_copied"


def test_an_unreconstructed_fraction_sells_nothing(conn):
    # A guessed fraction eventually sells something it should not have.
    set_mode(conn, "proportional")
    hold(conn)
    event(conn, kind="sell", fraction=None)
    assert mirror.plan(conn, make_settings(), check_safety=False).sells == []


# --- follow_exit ---------------------------------------------------------

def test_follow_exit_ignores_a_partial_sell(conn):
    set_mode(conn, "follow_exit")
    hold(conn)
    event(conn, kind="sell", fraction=0.30)
    assert mirror.plan(conn, make_settings(), check_safety=False).sells == []


def test_follow_exit_copies_the_full_exit(conn):
    set_mode(conn, "follow_exit")
    hold(conn)
    event(conn, kind="sell", fraction=1.0)
    assert mirror.plan(conn, make_settings(), check_safety=False).sells[0].percent == 100


def test_newest_buy_keeps_its_own_exits(conn):
    set_mode(conn, "newest_buy")
    hold(conn)
    event(conn, kind="sell", fraction=1.0)
    assert mirror.plan(conn, make_settings(), check_safety=False).sells == []


# --- scaling in, from the operation's own cash ---------------------------

def test_a_re_buy_spends_the_operations_idle_cash(conn):
    set_mode(conn, "proportional")
    # $50 position, $25 idle after an earlier copied sell
    pid = hold(conn, qty=1000, cost=50, price=0.05, envelope=50, idle=25)
    event(conn, kind="buy", fraction=0.20)
    plan = mirror.plan(conn, make_settings(), check_safety=False)
    assert len(plan.adds) == 1
    assert plan.adds[0].position_id == pid
    assert plan.adds[0].usd == 10.0          # 20% of a $50 position


def test_a_re_buy_is_capped_by_the_idle_cash(conn):
    set_mode(conn, "proportional")
    hold(conn, qty=1000, cost=50, price=0.05, envelope=50, idle=4)
    event(conn, kind="buy", fraction=0.50)   # wants $25, only $4 is idle
    add = mirror.plan(conn, make_settings(), check_safety=False).adds[0]
    assert add.usd == 4.0
    assert "idle" in add.detail


def test_a_re_buy_with_no_idle_cash_gets_no_new_stake(conn):
    # The whole point: a re-entry inside a running operation is not a new signal.
    set_mode(conn, "proportional")
    hold(conn, idle=0)
    event(conn, kind="buy", fraction=0.50)
    plan = mirror.plan(conn, make_settings(), check_safety=False)
    assert plan.adds == []
    assert plan.opens == []
    assert mirror.recent_skips(conn)[0]["reason"] == "add_not_copied"


def test_the_envelope_accounts_for_what_is_deployed(conn):
    pid = hold(conn, envelope=100, idle=30)
    envelope = mimic.envelope(conn, positions.get(conn, pid))
    assert envelope["total"] == 100
    assert envelope["idle"] == 30
    assert envelope["deployed"] == 70
