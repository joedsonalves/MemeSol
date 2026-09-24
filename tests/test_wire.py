"""Robinhood wired in (ADR 006): targets with a chain, read by their chain's reader."""

from __future__ import annotations

import pytest

from sol import chain, evm, gmgn, runner, store, tracker, wallets
from sol.errors import MemeSolError
from sol.settings import FIELDS, Settings

SOL = "3idduYUkGUHjsm8EW2aESnHtvfqcTkHLCD1hi7r24i4V"
RH = "0x7E3BA68C49561AAE7C23C1D20FEF0F1D7615A3AD"


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


@pytest.fixture()
def conn():
    connection = store.connect(":memory:")
    yield connection
    connection.close()


def test_a_robinhood_target_is_kept_lowercase_on_its_chain(conn):
    wallets.add(conn, RH, label="RH", chain="robinhood")
    target = wallets.get(conn, RH.lower())
    assert (target["chain"], target["address"]) == ("robinhood", RH.lower())


def test_an_address_must_belong_to_the_chain_it_is_added_on(conn):
    with pytest.raises(MemeSolError, match="Robinhood Chain address"):
        wallets.add(conn, SOL, chain="robinhood")
    with pytest.raises(MemeSolError, match="Solana address"):
        wallets.add(conn, RH)


def test_each_target_is_read_by_its_own_chains_reader(conn, monkeypatch):
    wallets.add(conn, SOL, label="S")
    wallets.add(conn, RH, label="R", chain="robinhood")
    sol_read, evm_read = [], []
    monkeypatch.setattr(runner.prices, "sol_price", lambda ttl=300: 150.0)
    monkeypatch.setattr(runner.prices, "native_price", lambda c, ttl=300: 2600.0)
    monkeypatch.setattr(chain, "watch", lambda conn, url, address, **k: sol_read.append(address)
                        or {"new": 0, "stuck": "", "behind": 0})
    monkeypatch.setattr(evm, "watch", lambda conn, url, chain_id, targets, **k: evm_read.append(
        (url, chain_id, [t["address"] for t in targets])) or {"new": 2, "stuck": "", "behind": 0})
    lines = runner.watch_chain(conn, make_settings())
    assert sol_read == [SOL]
    assert evm_read == [("https://rpc.mainnet.chain.robinhood.com", "robinhood", [RH.lower()])]
    assert lines == ["Robinhood Chain: 2 trade(s)"]


def test_a_stuck_robinhood_read_is_on_every_robinhood_target(conn, monkeypatch):
    wallets.add(conn, RH, label="R", chain="robinhood")
    monkeypatch.setattr(runner.prices, "native_price", lambda c, ttl=300: 2600.0)
    monkeypatch.setattr(evm, "watch", lambda *a, **k: {
        "new": 0, "stuck": "stopped at block 9: RPC eth_getLogs: HTTP 429", "behind": 5})
    runner.watch_chain(conn, make_settings())
    assert "429" in wallets.get(conn, RH.lower())["chain_note"]


@pytest.fixture()
def passes(conn, monkeypatch):
    """Robinhood passes at chosen times, each answering as told: a stuck
    read, a failed one, or a clean one; returns the log lines written."""
    runner._paced.clear()
    runner._evm_health.clear()
    wallets.add(conn, RH, label="R", chain="robinhood")
    monkeypatch.setattr(runner.prices, "native_price", lambda c, ttl=300: 2600.0)
    clock = [0.0]
    monkeypatch.setattr(runner.time, "time", lambda: clock[0])

    def run(*steps):
        for at, answer in steps:
            clock[0] = at

            def watch(*a, answer=answer, **k):
                if isinstance(answer, Exception):
                    raise answer
                return {"new": 0, "stuck": answer, "behind": 0}
            monkeypatch.setattr(evm, "watch", watch)
            runner.watch_chain(conn, make_settings())
        path = runner.config.LOG_PATH
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return run


STUCK = "stopped at block 71520628: RPC eth_getLogs: HTTP 429"


def test_one_refused_robinhood_pass_is_not_news(passes):
    # The next pass reads the same range again: a ten-second delay, which
    # printed sixteen lines an hour on 2026-09-24.
    lines = passes((0, STUCK), (10, ""), (20, STUCK), (30, ""))
    assert not any("stopped at block" in line for line in lines)


def test_a_robinhood_read_failing_for_a_minute_is_reported(passes):
    lines = passes((0, MemeSolError("RPC eth_blockNumber: HTTP 429")), (30, STUCK),
                   (61, STUCK))
    stops = [line for line in lines if "Robinhood Chain" in line and "!" in line]
    assert len(stops) == 1 and "failing for 61s" in stops[0]


def test_the_hour_says_how_many_robinhood_reads_failed(passes):
    lines = passes((0, ""), (10, STUCK), (20, "stopped at block 9: RPC eth_getLogs: "
                                           "URLError: <urlopen error timed out>"),
                   (35, ""), (3600, ""))
    summary = [line for line in lines if "reads failed in the last hour" in line]
    assert len(summary) == 1
    assert "2 of 5 reads" in summary[0] and "HTTP 429 x1, timeout x1" in summary[0]
    assert "the longest wait 25s" in summary[0]


def test_a_quiet_hour_says_nothing(passes):
    assert passes((0, ""), (10, ""), (3600, "")) == []


def test_gmgn_reads_a_robinhood_target_on_robinhood(conn, monkeypatch):
    asked = []
    monkeypatch.setattr(gmgn, "holdings", lambda address, limit=50, chain="": asked.append(
        ("holdings", chain)) or {"list": [], "next": ""})
    monkeypatch.setattr(gmgn, "stats", lambda address, period="7d", chain="": asked.append(
        ("stats", chain)) or {})
    tracker.poll(conn, RH.lower(), do_activity=False, chain="robinhood")
    assert asked == [("holdings", "robinhood"), ("stats", "robinhood")]
