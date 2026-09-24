"""The finder's bank keeps wallets from any chain; only this bot's are copied.

Asked for on 2026-09-24: keep the promising Robinhood wallets for a second
look. The bank had no idea of chains, and the background profiler would have
asked GMGN about a 0x address with `--chain sol`, failed, and written the
wallet down as profiled with nothing.
"""

from __future__ import annotations

import pytest

from sol import find, store
from sol.errors import MemeSolError
from sol.settings import FIELDS, Settings

EVM = "0x7e3ba68c49561aae7c23c1d20fef0f1d7615a3ad"
SOL = "3idduYUkGUHjsm8EW2aESnHtvfqcTkHLCD1hi7r24i4V"


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


@pytest.fixture()
def conn():
    connection = store.connect(":memory:")
    yield connection
    connection.close()


def measured(address=EVM, realized=4_529_736.0):
    return {"address": address, "realized_profit": realized, "total_profit": realized,
            "total_cost": 980_000.0, "roi": 4.62, "buys": 181, "sells": 359}


def candidate(conn, address):
    return store.row(conn, "SELECT * FROM candidates WHERE address = ?", (address,))


def test_a_wallet_from_another_chain_is_banked_shortlisted_and_unprofiled(conn):
    added = find.bank(conn, [measured()], chain="robinhood", period="30d",
                      source="robinhood:token:PONS")
    row = candidate(conn, EVM)
    assert added == 1
    assert (row["chain"], row["status"], row["profiled_at"]) == ("robinhood", "shortlisted", None)
    assert row["realized_profit"] == pytest.approx(4_529_736.0)


def test_seeing_it_again_refreshes_the_numbers_and_keeps_my_decision(conn):
    find.bank(conn, [measured()], chain="robinhood", period="7d", source="x")
    find.dismiss(conn, EVM)
    added = find.bank(conn, [measured(realized=1.0)], chain="robinhood", period="7d",
                      source="x")
    row = candidate(conn, EVM)
    assert added == 0
    assert (row["status"], row["realized_profit"], row["trades_seen"]) == ("dismissed", 1.0, 2)


def test_a_sighting_from_the_streams_is_this_bots_chain(conn):
    find._remember(conn, SOL, "smartmoney")
    assert candidate(conn, SOL)["chain"] == "sol"


def test_the_screen_prices_only_this_bots_chain(conn, monkeypatch):
    # The batch is priced with --chain sol; one 0x address in it fails the call.
    asked = []
    monkeypatch.setattr(find.gmgn, "wallet_profits",
                        lambda addresses, period="7d": asked.extend(addresses) or [])
    find._remember(conn, SOL, "smartmoney")
    store.insert(conn, "candidates", {"address": EVM, "chain": "robinhood",
                                      "first_seen": 1, "last_seen": 1, "status": "new"})
    find.screen(conn, make_settings())
    assert asked == [SOL]


def test_the_second_look_reads_a_wallet_on_its_own_chain(conn, monkeypatch):
    asked = {}

    def holdings(address, limit=50, include_closed=True, chain=""):
        asked.update(address=address, chain=chain)
        return {"list": [], "next": ""}

    monkeypatch.setattr(find.gmgn, "holdings", holdings)
    find.bank(conn, [measured()], chain="robinhood", period="30d", source="x")
    find.profile_one(conn, make_settings())
    assert asked == {"address": EVM, "chain": "robinhood"}
    assert candidate(conn, EVM)["profiled_at"]


def test_a_robinhood_wallet_becomes_a_target_on_robinhood(conn):
    # MemeSol copies Robinhood now (ADR 006): the target keeps its chain.
    from sol import wallets
    find.bank(conn, [measured()], chain="robinhood", period="30d", source="x")
    find.adopt(conn, EVM)
    target = wallets.get(conn, EVM)
    assert target["chain"] == "robinhood"
    assert candidate(conn, EVM)["status"] == "added"


def test_a_wallet_from_a_chain_the_bot_does_not_copy_cannot_become_a_target(conn):
    find.bank(conn, [measured()], chain="base", period="30d", source="x")
    with pytest.raises(MemeSolError, match="base"):
        find.adopt(conn, EVM)
    assert candidate(conn, EVM)["status"] == "shortlisted"


def test_each_wallet_links_to_gmgn_on_its_own_chain(conn):
    find.bank(conn, [measured()], chain="robinhood", period="30d", source="x")
    find.bank(conn, [measured(address=SOL, realized=10.0)], chain="sol", period="7d",
              source="x")
    links = {r["address"]: r["gmgn_url"] for r in find.shortlist(conn)}
    assert links[EVM] == f"https://gmgn.ai/robinhood/address/{EVM}"
    assert links[SOL] == f"https://gmgn.ai/sol/address/{SOL}"
