"""Trading on the target's own chain (ADR 006): its feed, its wallet, its money.

Every test runs the live path against stubs: no call leaves this machine.
"""

from __future__ import annotations

import pytest

from sol import config, evm, gmgn, orders, positions, prices, store, trade
from sol.mirror import Trigger
from sol.settings import FIELDS, Settings

RH_TARGET = "0x7e3ba68c49561aae7c23c1d20fef0f1d7615a3ad"
RH_TOKEN = "0x39dbed3a2bd333467115de45665cc57f813c4571"
EVM_WALLET = "0x18cc8885f0edd8dd335df95c094ca7ae97bac9eb"
ETH = "0x0000000000000000000000000000000000000000"


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


@pytest.fixture()
def conn(monkeypatch):
    monkeypatch.setattr(trade, "_wallets", {})
    monkeypatch.setattr(orders, "POLL_SEC", 0)
    monkeypatch.setattr(orders, "WAIT_SEC", 0)
    monkeypatch.setattr(orders.time, "sleep", lambda s: None)
    monkeypatch.setattr(prices, "fetch_on", lambda chain_id, mints: {
        m.lower() if chain_id != "sol" else m: prices.Quote(mint=m, price=0.62, liquidity=9_000_000)
        for m in mints})
    monkeypatch.setattr(prices, "native_price", lambda chain_id, ttl_sec=300:
                        {"sol": 150.0, "robinhood": 2600.0}[chain_id])
    monkeypatch.setattr(gmgn, "wallets_bound", lambda: [
        {"chain": "base", "address": EVM_WALLET},
        {"chain": "robinhood", "address": EVM_WALLET},
        {"chain": "sol", "address": "HcEd6nSolanaWallet111111111111111111EVQS"}])
    connection = store.connect(":memory:")
    yield connection
    connection.close()


def live(monkeypatch):
    monkeypatch.setattr(config, "ALLOW_LIVE", True)
    monkeypatch.setattr(config, "GMGN_AUTOMATION", True)
    return make_settings(live_trading=True, net_stoploss_pct=0)


def cli(monkeypatch, *answers):
    """Capture the gmgn-cli arguments; answer each call in turn."""
    asked, queue = [], list(answers)
    monkeypatch.setattr(gmgn, "run", lambda *args, timeout=60: asked.append(args) or (
        queue.pop(0) if len(queue) > 1 else queue[0]))
    return asked


def rh_trigger():
    return Trigger(address=RH_TARGET, tx_hash="0xtx", token_address=RH_TOKEN, symbol="PONS",
                   target_price=0.6, target_cost_usd=900, signal_at=store.now(),
                   ticket_usd=50.0, mode="proportional", chain="robinhood")


def test_a_paper_buy_on_robinhood_is_a_robinhood_position(conn):
    pid = trade.buy(conn, rh_trigger(), make_settings())
    position = positions.get(conn, pid)
    assert position["chain"] == "robinhood" and position["paper"] == 1
    assert position["entry_price"] == pytest.approx(0.62, rel=0.01)


def test_the_wallet_is_the_one_the_key_binds_on_that_chain(conn):
    # Nine wallets on one key, EVM first: only the trade's own chain counts.
    assert trade.trading_wallet("robinhood") == EVM_WALLET
    assert trade.trading_wallet("sol").startswith("HcEd6n")


def test_a_live_robinhood_buy_spends_eth_in_wei_from_the_evm_wallet(conn, monkeypatch):
    s = live(monkeypatch)
    asked = cli(monkeypatch, {"order_id": "o1"}, {"status": "pending"})
    trade.buy(conn, rh_trigger(), s)
    swap = asked[0]
    assert swap[:3] == ("swap", "--chain", "robinhood")
    assert swap[swap.index("--from") + 1] == EVM_WALLET
    assert swap[swap.index("--input-token") + 1] == ETH
    assert int(swap[swap.index("--amount") + 1]) == round(50.0 / 2600.0 * 10 ** 18)
    # Anti-MEV, priority fee and tip are not Robinhood's: sent there, an error.
    assert "--anti-mev" not in swap and "--priority-fee" not in swap and "--tip-fee" not in swap
    assert asked[1][:4] == ("order", "get", "--chain", "robinhood")
    assert orders.get(conn, "o1")["chain"] == "robinhood"


def test_a_live_robinhood_sell_goes_back_to_eth_and_settles_at_eths_price(conn, monkeypatch):
    s = live(monkeypatch)
    pid = positions.open_position(conn, token_address=RH_TOKEN, symbol="PONS", qty=100.0,
                                  entry_price=0.5, entry_cost_usd=50.0, paper=False,
                                  chain="robinhood")
    asked = cli(monkeypatch, {"order_id": "s1"}, {"status": "confirmed", "report": {
        "output_amount": str(3 * 10 ** 16), "output_token_decimals": 18, "gas_usd": "0"}})
    result = trade.sell(conn, pid, s, reason="manual", percent=100)
    swap = asked[0]
    assert swap[swap.index("--output-token") + 1] == ETH
    assert result["state"] == "closed"
    assert result["proceeds_usd"] == pytest.approx(0.03 * 2600.0)


def test_a_robinhood_position_is_checked_against_the_wallet_on_robinhood(conn, monkeypatch):
    # GMGN's stop sells outside the bot; the balance that says so is on the
    # position's own chain, not Solana's.
    s = live(monkeypatch)
    positions.open_position(conn, token_address=RH_TOKEN, symbol="PONS", qty=100.0,
                            entry_price=0.5, entry_cost_usd=50.0, paper=False,
                            chain="robinhood")
    asked = []
    monkeypatch.setattr(evm, "token_balance",
                        lambda url, owner, token: asked.append((url, owner)) or 0.0)
    assert trade.sold_outside(conn, s)
    assert asked == [("https://rpc.mainnet.chain.robinhood.com", EVM_WALLET)]
