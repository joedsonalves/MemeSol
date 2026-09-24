"""Chains are data (ADR 006): what pays, what an address looks like, which node."""

from __future__ import annotations

import pytest

from sol import chains, settings, store
from sol.errors import MemeSolError
from sol.settings import FIELDS, Settings

EVM = "0x7e3ba68c49561aae7c23c1d20fef0f1d7615a3ad"
SOL = "3idduYUkGUHjsm8EW2aESnHtvfqcTkHLCD1hi7r24i4V"


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


def test_an_empty_chain_is_solana_and_an_unknown_one_is_refused():
    assert chains.get("").id == "sol"
    assert chains.get("ROBINHOOD").id == "robinhood"
    with pytest.raises(MemeSolError, match="is not a chain"):
        chains.get("monad")


def test_each_chain_knows_its_own_addresses():
    assert chains.valid_address("robinhood", EVM)
    assert not chains.valid_address("robinhood", SOL)
    assert chains.valid_address("sol", SOL)
    assert not chains.valid_address("sol", EVM)


def test_an_evm_address_has_one_spelling_and_a_solana_one_keeps_its_case():
    # Nodes and APIs return EVM addresses in either case; one wallet, one row.
    assert chains.normalise("robinhood", EVM.upper().replace("0X", "0x")) == EVM
    assert chains.normalise("sol", SOL) == SOL


def test_what_pays_for_a_trade_on_robinhood():
    assert chains.is_currency("robinhood", "0x0BD7D308f8E1639FAb988df18A8011f41EAcAD73")   # WETH
    assert chains.is_currency("robinhood", "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168")   # USDG
    assert not chains.is_currency("robinhood", "0xc0D6457C16Cc70d6790Dd43521C899C87ce02f35")  # META
    assert chains.ROBINHOOD.native == "ETH" and chains.ROBINHOOD.native_decimals == 18


def test_a_chain_can_be_paused_and_given_its_own_node():
    s = make_settings(chain_robinhood=False, robinhood_rpc_url="")
    assert chains.active(s, "sol") and not chains.active(s, "robinhood")
    assert chains.rpc_url(s, "robinhood") == "https://rpc.mainnet.chain.robinhood.com"
    assert chains.rpc_url(make_settings(rpc_url="https://my.node"), "sol") == "https://my.node"


def test_every_chain_names_settings_that_exist():
    for chain in chains.CHAINS.values():
        for key in (chain.rpc_setting, chain.active_setting, chain.min_trade_setting):
            assert key in settings.BY_KEY, (chain.id, key)


def test_every_row_carries_a_chain_and_old_rows_are_solana():
    conn = store.connect(":memory:")
    for table in ("targets", "target_activity", "positions", "orders", "candidates"):
        columns = {r[1]: r for r in conn.execute(f"PRAGMA table_info({table})")}
        assert "chain" in columns, table
        assert columns["chain"][4] == "'sol'", table
    assert store.rows(conn, "SELECT * FROM conversions") == []
