"""The mirror on more than one chain (ADR 006): pausing a chain, and the EVM floor."""

from __future__ import annotations

import pytest

from sol import gmgn, mimic, mirror, positions, prices, store
from sol.settings import FIELDS, Settings

RH = "0x7e3ba68c49561aae7c23c1d20fef0f1d7615a3ad"
TOKEN = "0x39dbed3a2bd333467115de45665cc57f813c4571"


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


@pytest.fixture()
def conn():
    connection = store.connect(":memory:")
    connection.execute(
        "INSERT INTO targets (address, label, active, allocation_usd, mirror_mode, added_at, "
        "chain) VALUES (?, 'RH', 1, 0, 'proportional', 1, 'robinhood')", (RH,))
    yield connection
    connection.close()


def event(conn, *, kind="buy", fraction=None, tx="tx1", before=0.0):
    store.insert(conn, "target_activity", {
        "tx_hash": tx, "address": RH, "event_type": kind, "token_address": TOKEN,
        "symbol": "PONS", "token_amount": 1000.0, "cost_usd": 900.0, "price_usd": 0.9,
        "timestamp": store.now() - 5, "seen_at": store.now(), "balance_before": before,
        "fraction": fraction, "chain": "robinhood"})


def fund_robinhood(conn, usd=300.0):
    store.insert(conn, "conversions", {"at": 1, "from_chain": "sol", "to_chain": "robinhood",
                                       "usd": usd, "fee_usd": 0.0, "paper": 1, "status": "done"})


def test_a_robinhood_buy_becomes_a_trigger_on_robinhood(conn):
    fund_robinhood(conn)
    event(conn)
    (trigger,) = mirror.plan(conn, make_settings(), check_safety=False).opens
    assert trigger.chain == "robinhood" and trigger.token_address == TOKEN


def test_a_robinhood_buy_with_no_cash_on_robinhood_is_not_made(conn):
    # An ETH buy cannot be paid with the SOL on Solana.
    event(conn)
    assert mirror.plan(conn, make_settings(), check_safety=False).opens == []
    skip = mirror.recent_skips(conn)[0]
    assert skip["reason"] == "no_stake" and "free cash on Robinhood Chain" in skip["detail"]


def test_a_paused_chain_takes_no_new_entries(conn):
    event(conn)
    plan = mirror.plan(conn, make_settings(chain_robinhood=False), check_safety=False)
    assert plan.opens == []
    assert mirror.recent_skips(conn)[0]["reason"] == "chain_paused"


def test_a_paused_chains_open_position_still_follows_its_target_out(conn):
    pid = positions.open_position(conn, token_address=TOKEN, symbol="PONS", qty=10,
                                  entry_price=0.9, entry_cost_usd=9.0, source_address=RH)
    mimic.fund(conn, pid, 9.0)
    event(conn, kind="sell", fraction=0.5, before=1000.0)
    plan = mirror.plan(conn, make_settings(chain_robinhood=False, big_bag_exit_pct=0),
                       check_safety=False)
    assert [(o.position_id, o.percent) for o in plan.sells] == [(pid, 50)]


# --- the floor before an EVM buy --------------------------------------------------

def stub(monkeypatch, *, liquidity=4_000_000.0, known=True, security=None, info=None):
    calls = []

    def token_on(chain_id, mint):
        if not known:
            raise prices.BadResponse("DexScreener does not know it")
        return {"id": mint, "symbol": "PONS", "liquidity": liquidity}

    def token_security(address, chain=""):
        calls.append(("security", chain))
        return security if security is not None else {"is_honeypot": False,
                                                      "buy_tax": "0", "sell_tax": "0"}

    def token_info(address, chain=""):
        calls.append(("info", chain))
        return info if info is not None else {"symbol": "PONS", "liquidity": "6470641",
                                              "dev": {"creator_address": "0xb9f5"}}

    monkeypatch.setattr(prices, "token_on", token_on)
    monkeypatch.setattr(gmgn, "token_security", token_security)
    monkeypatch.setattr(gmgn, "token_info", token_info)
    return calls


def verdict(s=None, buyer=RH):
    return mirror.safety_verdict(TOKEN, s or make_settings(), buyer=buyer, chain_id="robinhood")


def test_a_clean_robinhood_token_passes_and_asks_gmgn_on_its_chain(monkeypatch):
    calls = stub(monkeypatch)
    assert verdict() == (True, "ok", "PONS")
    assert calls == [("security", "robinhood"), ("info", "robinhood")]


def test_a_token_that_cannot_be_sold_is_refused(monkeypatch):
    stub(monkeypatch, security={"is_honeypot": False, "can_not_sell": 1})
    ok, why, _ = verdict()
    assert not ok and "cannot be sold" in why


def test_a_heavy_sell_tax_is_refused_whichever_way_gmgn_writes_it(monkeypatch):
    # A token keeping 10% of every sale eats a 10% gain before it starts.
    stub(monkeypatch, security={"is_honeypot": False, "buy_tax": "0", "sell_tax": "0.15"})
    ok, why, _ = verdict()
    assert not ok and why == "sell tax 15% > 10%"
    stub(monkeypatch, security={"is_honeypot": False, "buy_tax": "25", "sell_tax": "0"})
    assert verdict()[1] == "buy tax 25% > 10%"
    assert verdict(make_settings(max_tax_pct=0))[0]          # 0 = do not check


def test_a_target_buying_its_own_token_is_the_house(monkeypatch):
    stub(monkeypatch, info={"symbol": "PONS", "dev": {"creator_address": RH.upper()}})
    ok, why, _ = verdict()
    assert not ok and "created this token" in why


def test_thin_liquidity_is_refused_before_any_gmgn_call(monkeypatch):
    calls = stub(monkeypatch, liquidity=1_200.0)
    ok, why, _ = verdict()
    assert not ok and why.startswith("liquidity $1,200")
    assert calls == []


def test_a_token_too_new_for_dexscreener_is_judged_on_gmgns_liquidity(monkeypatch):
    # Minutes old and not indexed yet - the kind this bot hunts.
    stub(monkeypatch, known=False, info={"symbol": "NEW", "liquidity": "25000", "dev": {}})
    assert verdict() == (True, "ok", "NEW")
    stub(monkeypatch, known=False, info={"symbol": "NEW", "liquidity": "900", "dev": {}})
    assert verdict()[1].startswith("liquidity $900")
