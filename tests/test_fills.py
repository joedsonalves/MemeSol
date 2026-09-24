"""The paper fill model and the fees: what a trade costs beyond the price."""

from __future__ import annotations

import pytest

from sol import gmgn, mimic, mirror, positions, prices, runner, store, trade
from sol.mimic import SellOrder
from sol.mirror import Plan, Trigger
from sol.settings import FIELDS, Settings

TOKEN = "AtcYMQbuqYuwxC3nfCm6yFMiYH9SJLJYYpBcE3jjpump"


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setattr(gmgn, "run", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("GMGN was called")))
    connection = store.connect(":memory:")
    yield connection
    connection.close()


def market(monkeypatch, price=1.0, liquidity=20000.0):
    monkeypatch.setattr(prices, "fetch", lambda mints: {
        m: prices.Quote(mint=m, price=price, liquidity=liquidity) for m in mints})


def buy(conn, s, ticket=50.0):
    trigger = Trigger(address="T", tx_hash="tx", token_address=TOKEN,
                      symbol="avatar", target_price=1.0, target_cost_usd=300,
                      signal_at=store.now(), ticket_usd=ticket, mode="proportional")
    return trade.buy(conn, trigger, s)


def test_a_small_ticket_in_a_deep_pool_barely_moves_the_price():
    s = make_settings(slippage_pct=30)
    assert trade.impact_pct(50, 20000, s) == pytest.approx(0.5)


def test_the_impact_is_capped_at_the_tolerance():
    s = make_settings(slippage_pct=30)
    assert trade.impact_pct(5000, 10000, s) == 30


def test_unknown_liquidity_charges_the_whole_tolerance():
    # Pessimistic only when blind.
    assert trade.impact_pct(50, None, make_settings(slippage_pct=30)) == 30


def test_the_paper_entry_is_no_longer_thirty_percent_above_the_market(monkeypatch, conn):
    # App opened 29% above the target's price with the market almost where it
    # had been: the gap was the model's, not the market's.
    market(monkeypatch, price=1.0, liquidity=20000)
    pid = buy(conn, make_settings(slippage_pct=30, fee_pct=1.0))
    position = positions.get(conn, pid)
    assert position["entry_price"] == pytest.approx(1.005)
    assert position["entry_cost_usd"] == 50.0
    assert position["fees_usd"] == pytest.approx(0.5)
    assert position["qty"] == pytest.approx(49.5 / 1.005)


def test_a_round_trip_at_an_unchanged_price_costs_its_friction_not_46_percent(monkeypatch, conn):
    market(monkeypatch, price=1.0, liquidity=20000)
    s = make_settings(slippage_pct=30, fee_pct=1.0)
    pid = buy(conn, s)
    trade.sell(conn, pid, s, reason="manual", price=1.0)
    closed = positions.get(conn, pid)
    assert closed["state"] == "closed"
    # two fees of ~1% and two impacts of ~0.5%: about -3%, never -46%
    assert -2.0 < closed["realized_pnl"] < -1.0
    assert closed["fees_usd"] == pytest.approx(0.5 + closed["proceeds_usd"] * 0.01)


def test_fees_are_shown_once_and_never_subtracted_twice(monkeypatch, conn):
    market(monkeypatch, price=1.0, liquidity=20000)
    s = make_settings(fee_pct=1.0)
    pid = buy(conn, s)
    trade.sell(conn, pid, s, reason="manual", price=1.0)
    closed = positions.get(conn, pid)
    money_back = closed["proceeds_usd"] - (closed["fees_usd"] - 0.5)
    assert closed["realized_pnl"] == pytest.approx(money_back - 50.0)
    capital = positions.capital(conn, 1000.0)
    assert capital["fees_total"] == pytest.approx(closed["fees_usd"])
    assert capital["realized_total"] == pytest.approx(closed["realized_pnl"])


def test_a_fee_of_zero_is_no_fee(monkeypatch, conn):
    market(monkeypatch, price=1.0, liquidity=20000)
    pid = buy(conn, make_settings(fee_pct=0))
    assert positions.get(conn, pid)["fees_usd"] == 0


def test_a_copied_sell_returns_its_cash_net_of_the_fee(monkeypatch, conn):
    market(monkeypatch, price=1.0, liquidity=1e12)
    s = make_settings(fee_pct=1.0)
    pid = buy(conn, s)
    mimic.fund(conn, pid, 50.0)
    monkeypatch.setattr(mirror, "plan", lambda c, s_: Plan(
        sells=[SellOrder(pid, 50, "target_sold", "half")]))
    runner.run_triggers(conn, s)
    after = positions.get(conn, pid)
    net = after["proceeds_usd"] - (after["fees_usd"] - 0.5)
    assert after["envelope_free_usd"] == pytest.approx(net)


def test_a_copied_paper_sell_takes_the_exact_fraction(monkeypatch, conn):
    # The target sold 2.4%; the rounded percentage sold 2%, a sixth too little,
    # and each later partial sell compounded the drift.
    market(monkeypatch, price=1.0, liquidity=1e12)
    s = make_settings(fee_pct=0)
    pid = buy(conn, s)
    held = positions.get(conn, pid)["qty"]
    trade.sell(conn, pid, s, reason="target_sold", percent=2, fraction=0.024)
    assert positions.get(conn, pid)["qty"] == pytest.approx(held * 0.976)


def test_the_order_carries_both_the_rounded_and_the_exact_share():
    event = {"fraction": 0.024, "tx_hash": "tx", "symbol": "X"}
    order, _ = mimic.sell_order(None, event, {"id": 1}, "proportional")
    assert (order.percent, order.fraction) == (2, 0.024)



# --- the live locks ---------------------------------------------------------------

def test_live_needs_all_three_locks(monkeypatch):
    from sol import config
    s = make_settings(live_trading=True)
    monkeypatch.setattr(config, "ALLOW_LIVE", True)
    monkeypatch.setattr(config, "GMGN_AUTOMATION", False)
    live, why = trade.live_allowed(s)
    assert not live and "GMGN_ALLOW_AUTOMATED_TRADES" in why
    monkeypatch.setattr(config, "GMGN_AUTOMATION", True)
    assert trade.live_allowed(s) == (True, "")
    assert not trade.live_allowed(make_settings(live_trading=False))[0]


def test_a_live_swap_does_not_wait_for_a_person(monkeypatch):
    # Without --yes, gmgn-cli stops at an interactive prompt no program answers.
    sent = []
    monkeypatch.setattr(gmgn, "run", lambda *args, **kw: sent.append(args) or {})
    gmgn.swap_buy("W", "T", lamports=1, slippage=10)
    gmgn.swap_sell("W", "T", percent=50, slippage=10)
    assert all("--yes" in args for args in sent)


def test_the_bound_wallet_is_read_once(monkeypatch):
    calls = []
    monkeypatch.setattr(trade, "_wallets", {})
    monkeypatch.setattr(gmgn, "wallets_bound",
                        lambda: calls.append(1) or [{"wallet_address": "MyWallet",
                                                      "chain": "sol"}])
    assert trade.trading_wallet() == "MyWallet"
    assert trade.trading_wallet() == "MyWallet"
    assert len(calls) == 1



def test_the_solana_wallet_is_chosen_not_the_first_one(monkeypatch):
    # The new key came back with an EVM address on eight chains, listed first.
    monkeypatch.setattr(trade, "_wallets", {})
    monkeypatch.setattr(gmgn, "wallets_bound", lambda: [
        {"wallet_address": "0x18cc00000000000000000000000000000000c9eb", "chain": "arbitrum"},
        {"wallet_address": "0x18cc00000000000000000000000000000000c9eb", "chain": "base"},
        {"wallet_address": "HcEd6nSolanaWallet111111111111111111EVQS", "chain": "sol"}])
    assert trade.trading_wallet() == "HcEd6nSolanaWallet111111111111111111EVQS"


def test_no_solana_wallet_means_no_live_trading(monkeypatch):
    from sol.errors import TradingRefused
    monkeypatch.setattr(trade, "_wallets", {})
    monkeypatch.setattr(gmgn, "wallets_bound", lambda: [
        {"wallet_address": "0x18cc00000000000000000000000000000000c9eb", "chain": "bsc"}])
    with pytest.raises(TradingRefused):
        trade.trading_wallet()
