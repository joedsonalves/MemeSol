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


# --- a big bag leaves first ----------------------------------------------------

def big_sell(conn, *, held, price, fraction=0.10, tx="big1"):
    store.insert(conn, "target_activity", {
        "tx_hash": tx, "address": TARGET, "event_type": "sell",
        "token_address": TOKEN, "symbol": "avatar", "token_amount": held * fraction,
        "cost_usd": held * fraction * price, "price_usd": price,
        "timestamp": store.now() - 5, "seen_at": store.now(),
        "balance_before": held, "balance_after": held * (1 - fraction),
        "fraction": fraction,
    })


def with_liquidity(conn, pid, liquidity, price=0.05):
    positions.set_price(conn, pid, price, liquidity)


def test_the_avatar_case_a_ten_percent_sell_takes_me_all_the_way_out(conn):
    # Found 3idd held 10.3M avatar at 0.0001418 - about $1,460 - against
    # $17,400 of liquidity: 8.4%. Its sell alone moves the price ~17%.
    set_mode(conn, "proportional")
    pid = hold(conn)
    with_liquidity(conn, pid, 17_415.0)
    big_sell(conn, held=10_305_988.0, price=0.00014184, fraction=0.10)
    plan = mirror.plan(conn, make_settings(big_bag_exit_pct=5))
    assert len(plan.sells) == 1
    order = plan.sells[0]
    assert (order.percent, order.fraction, order.reason) == (100, 1.0, "target_bag_too_big")
    assert "8.4%" in order.detail


def test_a_small_bag_is_still_followed_fraction_for_fraction(conn):
    set_mode(conn, "proportional")
    pid = hold(conn)
    with_liquidity(conn, pid, 500_000.0)
    big_sell(conn, held=10_305_988.0, price=0.00014184, fraction=0.10)
    order = mirror.plan(conn, make_settings(big_bag_exit_pct=5)).sells[0]
    assert (order.percent, order.fraction) == (10, 0.10)


def test_zero_switches_the_rule_off(conn):
    set_mode(conn, "proportional")
    pid = hold(conn)
    with_liquidity(conn, pid, 17_415.0)
    big_sell(conn, held=10_305_988.0, price=0.00014184, fraction=0.10)
    order = mirror.plan(conn, make_settings(big_bag_exit_pct=0)).sells[0]
    assert order.percent == 10


def test_follow_exit_also_leaves_on_the_first_sell_of_a_big_bag(conn):
    # follow_exit would otherwise ignore a 10% trim entirely.
    set_mode(conn, "follow_exit")
    pid = hold(conn)
    with_liquidity(conn, pid, 17_415.0)
    big_sell(conn, held=10_305_988.0, price=0.00014184, fraction=0.10)
    order = mirror.plan(conn, make_settings(big_bag_exit_pct=5)).sells[0]
    assert order.percent == 100


def test_newest_buy_leaves_the_exits_to_me(conn):
    set_mode(conn, "newest_buy")
    pid = hold(conn)
    with_liquidity(conn, pid, 17_415.0)
    big_sell(conn, held=10_305_988.0, price=0.00014184, fraction=0.10)
    assert mirror.plan(conn, make_settings(big_bag_exit_pct=5)).sells == []


def test_unknown_liquidity_is_copied_the_ordinary_way(conn):
    set_mode(conn, "proportional")
    hold(conn)                      # never priced with a liquidity
    big_sell(conn, held=10_305_988.0, price=0.00014184, fraction=0.10)
    order = mirror.plan(conn, make_settings(big_bag_exit_pct=5)).sells[0]
    assert order.percent == 10


def test_the_share_is_the_bag_before_the_sell_over_the_liquidity():
    share = mimic.bag_share({"balance_before": 1000.0, "price_usd": 2.0},
                            {"last_price": 1.0}, 40_000.0)
    assert share == pytest.approx(0.05)
    assert mimic.bag_share({"balance_before": None, "price_usd": 2.0}, {}, 40_000) is None


def test_a_target_swapping_my_token_into_another_is_a_copied_sell(conn):
    # The blind spot: the target leaves by swapping into another token, and
    # proportional mode never saw it leave.
    from sol import chain
    set_mode(conn, "proportional")
    pid = hold(conn)
    leg = chain.Trade(signature="swap1", wallet=TARGET, side="sell", mint=TOKEN,
                      amount=400.0, balance_before=1000.0, balance_after=600.0,
                      fraction=0.4, sol_delta=0.0, timestamp=store.now() - 3,
                      quote="PEPEtoken1111111111111111111111111111111111",
                      quote_amount=9000.0)
    chain.record(conn, leg, sol_price=150.0, quote_prices={})
    order = mirror.plan(conn, make_settings(big_bag_exit_pct=0)).sells[0]
    assert (order.position_id, order.percent, order.fraction) == (pid, 40, 0.4)



# --- paused means no new entries, not abandoned positions --------------------------

def test_a_paused_target_is_still_watched_while_i_hold_its_position(conn):
    set_mode(conn, "proportional")
    hold(conn)
    wallets.set_active(conn, TARGET, False)
    assert TARGET in {t["address"] for t in wallets.watched_targets(conn)}


def test_a_paused_target_with_nothing_open_is_not_watched(conn):
    set_mode(conn, "proportional")
    wallets.set_active(conn, TARGET, False)
    assert wallets.watched_targets(conn) == []


def test_a_paused_targets_sell_of_my_position_is_still_copied(conn):
    # Found Hpo7 was due to be replaced while a position copied from it was
    # open; pausing it used to leave that position following nobody.
    set_mode(conn, "proportional")
    pid = hold(conn)
    wallets.set_active(conn, TARGET, False)
    event(conn, kind="sell", fraction=0.25)
    order = mirror.plan(conn, make_settings(big_bag_exit_pct=0)).sells[0]
    assert (order.position_id, order.percent) == (pid, 25)


def test_a_paused_target_opens_nothing_new(conn):
    set_mode(conn, "proportional")
    wallets.set_active(conn, TARGET, False)
    store.insert(conn, "target_activity", {
        "tx_hash": "newbuy", "address": TARGET, "event_type": "buy",
        "token_address": "SomeNewToken11111111111111111111111111111", "symbol": "NEW",
        "token_amount": 100.0, "cost_usd": 900.0, "price_usd": 9.0,
        "timestamp": store.now() - 5, "seen_at": store.now(), "balance_before": 0.0})
    assert mirror.plan(conn, make_settings(), check_safety=False).opens == []


# --- a sell that arrives before my copy of its buy exists --------------------------

NEW = "FreshMint1111111111111111111111111111111111"


def row(conn, *, kind, tx, age, fraction=None, cost=900.0):
    store.insert(conn, "target_activity", {
        "tx_hash": tx, "address": TARGET, "event_type": kind,
        "token_address": NEW, "symbol": "NEW", "token_amount": 100.0,
        "cost_usd": cost, "price_usd": 9.0, "timestamp": store.now() - age,
        "seen_at": store.now(), "balance_before": 0.0 if kind == "buy" else 100.0,
        "fraction": fraction})


def handled(conn, tx):
    return store.row(conn, "SELECT handled FROM target_activity WHERE tx_hash = ?",
                     (tx,))["handled"]


def test_a_buy_and_its_full_exit_in_one_batch_is_not_copied_at_all(conn):
    # The plan decides everything before any position opens, so the sell was
    # judged against a position that did not exist yet, marked handled and
    # dropped - and I would hold a token the target had already left, with
    # nothing left to take me out of it.
    set_mode(conn, "proportional")
    row(conn, kind="buy", tx="in", age=20)
    row(conn, kind="sell", tx="out", age=5, fraction=1.0)
    plan = mirror.plan(conn, make_settings(), check_safety=False)
    assert plan.opens == [] and plan.sells == []
    assert mirror.recent_skips(conn)[0]["reason"] == "target_already_left"
    assert handled(conn, "in") == 1 and handled(conn, "out") == 1


def test_a_partial_sell_right_after_the_buy_waits_for_my_position(conn):
    set_mode(conn, "proportional")
    row(conn, kind="buy", tx="in", age=20)
    row(conn, kind="sell", tx="trim", age=5, fraction=0.4)
    plan = mirror.plan(conn, make_settings(), check_safety=False)
    assert [t.token_address for t in plan.opens] == [NEW]
    assert handled(conn, "trim") == 0              # not dropped: next cycle

    pid = positions.open_position(conn, token_address=NEW, symbol="NEW", qty=10,
                                  entry_price=9.0, entry_cost_usd=50.0,
                                  source_address=TARGET)
    order = mirror.plan(conn, make_settings(big_bag_exit_pct=0),
                        check_safety=False).sells[0]
    assert (order.position_id, order.percent) == (pid, 40)


def test_a_sell_while_my_live_buy_is_still_confirming_waits_for_it(conn):
    # Live, the position only exists once GMGN confirms the buy - cycles
    # later. A sell in between was dropped the same way.
    from sol import orders
    set_mode(conn, "proportional")
    orders.submitted(conn, "ord1", "buy", NEW, usd=50.0,
                     context={"address": TARGET, "tx_hash": "in"})
    row(conn, kind="sell", tx="half", age=5, fraction=0.5)
    assert mirror.plan(conn, make_settings(), check_safety=False).sells == []
    assert handled(conn, "half") == 0

    pid = positions.open_position(conn, token_address=NEW, symbol="NEW", qty=10,
                                  entry_price=9.0, entry_cost_usd=50.0,
                                  source_address=TARGET, paper=False)
    orders.finish(conn, "ord1", orders.CONFIRMED, position_id=pid)
    order = mirror.plan(conn, make_settings(big_bag_exit_pct=0),
                        check_safety=False).sells[0]
    assert (order.position_id, order.percent) == (pid, 50)


def test_a_sell_of_a_buy_that_never_resolved_is_not_held_back_forever(conn):
    # An order nobody could resolve needs a person; holding every later event
    # behind it would fill the mirror's queue and starve the other targets.
    from sol import orders
    set_mode(conn, "proportional")
    orders.submitted(conn, "ord1", "buy", NEW, usd=50.0,
                     context={"address": TARGET, "tx_hash": "in"})
    orders.finish(conn, "ord1", orders.UNKNOWN, "no final answer")
    row(conn, kind="sell", tx="half", age=5, fraction=0.5)
    mirror.plan(conn, make_settings(), check_safety=False)
    assert handled(conn, "half") == 1


# --- an exit I never saw ------------------------------------------------------------

def last_seen_holding(conn, amount=1000.0, tx="seen"):
    store.insert(conn, "target_activity", {
        "tx_hash": tx, "address": TARGET, "event_type": "buy", "token_address": TOKEN,
        "symbol": "FLAME", "token_amount": amount, "cost_usd": 500.0,
        "timestamp": store.now() - 3600, "seen_at": store.now() - 3600,
        "balance_before": 0.0, "balance_after": amount, "handled": 1})


def reads(*answers):
    """A chain that answers these balances, in order; an exception is raised."""
    asked = []

    def balance_of(owner, mint, chain_id="sol"):
        answer = answers[min(len(asked), len(answers) - 1)]
        asked.append((owner, mint))
        if isinstance(answer, Exception):
            raise answer
        return answer

    balance_of.asked = asked
    return balance_of


def test_a_target_gone_from_the_token_takes_me_out_on_the_second_reading(conn):
    # Every exit I copy is a transaction the reader parsed. One it could not
    # left my position following nobody - and every exit rule is at 0.
    set_mode(conn, "proportional")
    pid = hold(conn)
    last_seen_holding(conn)
    watch, chain_says = mimic.UnseenExits(), reads(0.0)
    assert watch.check(conn, chain_says, 300, now=1000.0) == []
    orders = watch.check(conn, chain_says, 300, now=1000.0 + mimic.UNSEEN_CONFIRM_SEC)
    assert [(o.position_id, o.percent, o.reason) for o in orders] == \
        [(pid, 100, "target_left_unseen")]


def test_one_empty_answer_is_not_a_sale(conn):
    set_mode(conn, "proportional")
    hold(conn)
    last_seen_holding(conn)
    watch, chain_says = mimic.UnseenExits(), reads(0.0, 1000.0, 0.0)
    assert watch.check(conn, chain_says, 300, now=1000.0) == []
    assert watch.check(conn, chain_says, 300, now=1061.0) == []      # back again
    assert watch.check(conn, chain_says, 300, now=1400.0) == []      # a new suspicion
    assert len(chain_says.asked) == 3


def test_a_target_still_holding_most_of_it_is_left_alone(conn):
    set_mode(conn, "proportional")
    hold(conn)
    last_seen_holding(conn)
    watch = mimic.UnseenExits()
    for now in (1000.0, 1061.0, 1400.0):
        assert watch.check(conn, reads(20.0), 300, now=now) == []


def test_newest_buy_positions_are_never_followed_out(conn):
    set_mode(conn, "newest_buy")
    hold(conn)
    last_seen_holding(conn)
    watch, chain_says = mimic.UnseenExits(), reads(0.0)
    for now in (1000.0, 1061.0):
        assert watch.check(conn, chain_says, 300, now=now) == []
    assert chain_says.asked == []


def test_a_sell_the_reader_did_see_is_left_to_the_mirror(conn):
    set_mode(conn, "proportional")
    hold(conn)
    last_seen_holding(conn)
    event(conn, kind="sell", fraction=1.0, tx="seen-sell")          # unhandled
    watch, chain_says = mimic.UnseenExits(), reads(0.0)
    for now in (1000.0, 1061.0):
        assert watch.check(conn, chain_says, 300, now=now) == []
    assert chain_says.asked == []


def test_no_answer_from_the_node_is_not_an_empty_wallet(conn):
    from sol.errors import MemeSolError
    set_mode(conn, "proportional")
    hold(conn)
    last_seen_holding(conn)
    watch = mimic.UnseenExits()
    for now in (1000.0, 1061.0, 1400.0):
        assert watch.check(conn, reads(MemeSolError("RPC: HTTP 429")), 300,
                           now=now) == []


def test_each_position_is_read_once_per_interval(conn):
    set_mode(conn, "proportional")
    hold(conn)
    last_seen_holding(conn)
    watch, chain_says = mimic.UnseenExits(), reads(1000.0)
    for now in (1000.0, 1010.0, 1200.0, 1301.0):
        watch.check(conn, chain_says, 300, now=now)
    assert len(chain_says.asked) == 2


def test_zero_switches_the_check_off(conn, monkeypatch):
    from sol import chain, runner
    set_mode(conn, "proportional")
    hold(conn)
    monkeypatch.setattr(chain, "token_balance",
                        lambda *a: pytest.fail("read the chain with the check off"))
    assert runner._unseen_exits(conn, make_settings(unseen_exit_check_min=0)) == []
