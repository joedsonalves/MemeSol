"""Prices come from Jupiter now; each rule here was learned by a feed lying."""

from __future__ import annotations

import pytest

from sol import gmgn, positions, prices, runner, store, trade
from sol.errors import MemeSolError
from sol.mirror import Trigger
from sol.settings import FIELDS, Settings

TOKEN = "AtcYMQbuqYuwxC3nfCm6yFMiYH9SJLJYYpBcE3jjpump"

_REAL_GET = prices._get      # before the offline fixture replaces it


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


@pytest.fixture(autouse=True)
def no_gmgn(monkeypatch):
    """Pricing must not reach GMGN at all. Any call here is a failure."""
    def refuse(*args, **kwargs):
        raise AssertionError(f"GMGN was called: {args}")
    monkeypatch.setattr(gmgn, "run", refuse)


@pytest.fixture()
def conn():
    connection = store.connect(":memory:")
    yield connection
    connection.close()


def feed(monkeypatch, answers):
    """Stub Jupiter. `answers` is a list of {mint: price}, one per call."""
    calls = []

    def get(url, timeout=20):
        calls.append(url)
        table = answers[min(len(calls), len(answers)) - 1]
        return {m: {"usdPrice": p, "liquidity": 20000, "blockId": len(calls)}
                for m, p in table.items()}

    monkeypatch.setattr(prices, "_get", get)
    return calls


def test_a_mint_with_no_price_is_absent_not_zero(monkeypatch):
    # A zero reads as -100% and fires every stop-loss at once.
    feed(monkeypatch, [{"A": 0, "B": "1.5"}])
    found = prices.fetch(["A", "B"])
    assert "A" not in found
    assert found["B"].price == 1.5


def test_fifty_mints_per_call(monkeypatch):
    calls = feed(monkeypatch, [{}])
    prices.fetch(f"M{i}" for i in range(120))
    assert len(calls) == 3


def test_one_unknown_mint_raises_rather_than_returning_zero(monkeypatch):
    feed(monkeypatch, [{}])
    with pytest.raises(MemeSolError):
        prices.price_of("nothing")


@pytest.mark.parametrize("last,price,suspect,expected", [
    (1.0, 1.5, 0, True),        # ordinary movement
    (1.0, 15.8, 0, False),      # first sighting of a 15.8x: hold
    (1.0, 15.8, 16.0, True),    # the second reading agrees: act
    (1.0, 1.0, 15.8, True),     # it came back down: the spike was fiction
    (1.0, 0.2, 0, False),       # a collapse waits for a second reading too
    (0.0, 5.0, 0, True),        # nothing to compare against
])
def test_a_violent_tick_waits_for_a_second_reading(last, price, suspect, expected):
    assert prices.confirmed(last, price, suspect) is expected


def open_one(conn, price=1.0, token=TOKEN):
    return positions.open_position(conn, token_address=token, symbol="avatar",
                                   qty=50, entry_price=price, entry_cost_usd=50)


def test_every_open_position_is_priced_in_one_call(monkeypatch, conn):
    open_one(conn, token="A")
    open_one(conn, token="B")
    calls = feed(monkeypatch, [{"A": 1.1, "B": 0.9}])
    assert runner.price_positions(conn, make_settings()) == 2
    assert len(calls) == 1


def test_a_fake_spike_never_becomes_the_price(monkeypatch, conn):
    # A nine-second 15.8x once read as 566,639x in the sibling project.
    pid = open_one(conn)
    feed(monkeypatch, [{TOKEN: 15.8}, {TOKEN: 1.02}])
    runner.price_positions(conn, make_settings())
    assert positions.get(conn, pid)["last_price"] == 1.0
    runner.price_positions(conn, make_settings())
    after = positions.get(conn, pid)
    assert after["last_price"] == 1.02
    assert after["suspect_price"] == 0


def test_a_real_move_is_acted_on_one_tick_later(monkeypatch, conn):
    pid = open_one(conn)
    feed(monkeypatch, [{TOKEN: 4.0}, {TOKEN: 4.2}])
    runner.price_positions(conn, make_settings())
    runner.price_positions(conn, make_settings())
    assert positions.get(conn, pid)["last_price"] == 4.2


def test_a_paper_entry_is_priced_by_the_feed_that_prices_its_exits(monkeypatch, conn):
    feed(monkeypatch, [{TOKEN: 2.0}])
    trigger = Trigger(address="T", tx_hash="tx", token_address=TOKEN,
                      symbol="avatar", target_price=1.9, target_cost_usd=300,
                      signal_at=store.now(), ticket_usd=50, mode="proportional")
    pid = trade.buy(conn, trigger, make_settings())
    # Jupiter's price, moved only by the ticket's own impact on a $20k pool.
    assert positions.get(conn, pid)["entry_price"] == pytest.approx(2.0 * 1.005)


def test_a_token_the_feed_cannot_price_is_not_entered(monkeypatch, conn):
    feed(monkeypatch, [{}])
    trigger = Trigger(address="T", tx_hash="tx", token_address=TOKEN,
                      symbol="avatar", target_price=1.9, target_cost_usd=300,
                      signal_at=store.now(), ticket_usd=50, mode="proportional")
    assert trade.buy(conn, trigger, make_settings()) is None
    assert store.row(conn, "SELECT reason FROM skips")["reason"] == "no_price"


def test_the_liquidity_is_kept_with_the_price(monkeypatch, conn):
    # The big-bag rule needs it, and it arrives in the same answer for free.
    pid = open_one(conn)
    feed(monkeypatch, [{TOKEN: 1.1}])
    runner.price_positions(conn, make_settings())
    assert positions.get(conn, pid)["last_liquidity"] == 20000


def test_the_dashboard_measures_the_targets_bag_against_the_liquidity(conn):
    from sol import web
    pid = positions.open_position(conn, token_address=TOKEN, symbol="avatar", qty=1,
                                  entry_price=1, entry_cost_usd=1, source_address="T3idd")
    positions.set_price(conn, pid, 0.00014184, 17_415.0)
    store.insert(conn, "target_activity", {
        "tx_hash": "b1", "address": "T3idd", "event_type": "buy", "token_address": TOKEN,
        "token_amount": 10_305_988.0, "timestamp": 1, "seen_at": 1,
        "balance_before": 0.0, "balance_after": 10_305_988.0})
    row = positions.mark(conn, positions.get(conn, pid))
    assert web.target_bag_pct(conn, row) == pytest.approx(8.39, abs=0.01)


def test_a_price_feed_connection_dropped_mid_answer_is_a_failed_read(monkeypatch):
    # The same raw RemoteDisconnected that ended a cycle through the chain
    # reader could come from Jupiter; the pricing stage only guards MemeSolError.
    import http.client
    import urllib.request

    def urlopen(request, timeout=0):
        raise http.client.RemoteDisconnected("Remote end closed connection without response")

    monkeypatch.setattr(prices, "_get", _REAL_GET)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    with pytest.raises(MemeSolError, match="RemoteDisconnected"):
        prices.fetch([TOKEN])


# --- other chains are priced by DexScreener (ADR 006) ---------------------------------

RH_TOKEN = "0x39dbed3a000000000000000000000000000000aa"
RH_WETH = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"


def dex(*pairs):
    return {"pairs": [{"chainId": chain, "baseToken": {"address": base, "symbol": sym},
                       "priceUsd": str(price), "liquidity": {"usd": liq}, "dexId": "uniswap"}
                      for chain, base, sym, price, liq in pairs]}


def test_the_deepest_pair_on_the_chain_is_the_price(monkeypatch):
    # A token trades in several pools; the deepest is where a swap would fill.
    monkeypatch.setattr(prices, "_get", lambda url, timeout=20: dex(
        ("robinhood", RH_TOKEN, "PONS", 0.60, 50_000),
        ("robinhood", RH_TOKEN, "PONS", 0.62, 4_480_000),
        ("base", RH_TOKEN, "PONS", 9.99, 9_000_000)))       # another chain: ignored
    quote = prices.fetch_on("robinhood", [RH_TOKEN.upper().replace("0X", "0x")])[RH_TOKEN]
    assert (quote.price, quote.liquidity) == (0.62, 4_480_000)


def test_solana_is_still_priced_by_jupiter(monkeypatch):
    asked = []
    monkeypatch.setattr(prices, "fetch", lambda mints: asked.extend(mints) or {})
    prices.fetch_on("sol", [TOKEN])
    assert asked == [TOKEN]


def test_the_price_of_eth_is_wethereum_on_its_own_chain(monkeypatch):
    prices._natives.clear()
    monkeypatch.setattr(prices, "_get", lambda url, timeout=20: dex(
        ("robinhood", RH_WETH, "WETH", 2656.9, 3_000_000)))
    assert prices.native_price("robinhood") == 2656.9

    def down(url, timeout=20):
        raise MemeSolError("DexScreener: HTTP 503")
    monkeypatch.setattr(prices, "_get", down)
    assert prices.native_price("robinhood", ttl_sec=0) == 2656.9     # stale beats none


def test_an_unknown_token_on_another_chain_is_not_a_clean_one(monkeypatch):
    monkeypatch.setattr(prices, "_get", lambda url, timeout=20: {"pairs": []})
    with pytest.raises(MemeSolError):
        prices.token_on("robinhood", RH_TOKEN)


def test_a_cycle_prices_each_position_from_its_own_chains_feed(monkeypatch):
    conn = store.connect(":memory:")
    sol_id = positions.open_position(conn, token_address=TOKEN, symbol="SOLT", qty=10,
                                     entry_price=1.0, entry_cost_usd=10.0)
    rh_id = positions.open_position(conn, token_address=RH_TOKEN, symbol="PONS", qty=10,
                                    entry_price=0.5, entry_cost_usd=5.0)
    conn.execute("UPDATE positions SET chain = 'robinhood' WHERE id = ?", (rh_id,))
    monkeypatch.setattr(prices, "fetch", lambda mints: {
        m: prices.Quote(mint=m, price=1.1, liquidity=20_000.0) for m in mints})
    monkeypatch.setattr(prices, "_get", lambda url, timeout=20: dex(
        ("robinhood", RH_TOKEN, "PONS", 0.55, 4_000_000)))
    assert runner.price_positions(conn) == 2
    assert positions.get(conn, sol_id)["last_price"] == 1.1
    assert positions.get(conn, rh_id)["last_price"] == 0.55
