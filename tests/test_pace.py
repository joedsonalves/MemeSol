"""Polling cadence has to survive a tenth target."""

from __future__ import annotations

import pytest

from sol import gmgn, runner
from sol.errors import BadResponse
from sol.settings import FIELDS, Settings


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


def calls_per_hour(pace: dict, targets: int, watching_chain: bool = True) -> float:
    """GMGN calls per hour. Activity only counts when GMGN is doing the watching -
    the chain is a different budget entirely."""
    total = targets * (3600 / pace["holdings"] + 3600 / pace["stats"])
    if not watching_chain:
        total += targets * 3600 / pace["activity"]
    return total


def test_one_target_costs_almost_nothing_once_the_chain_watches():
    # Activity was the expensive read - 180 GMGN calls an hour per wallet.
    # Reading it off the chain instead leaves holdings and one batched stats
    # call, and one target stops needing any stretching at all.
    s = make_settings(max_calls_per_hour=250)
    pace = runner.pace(s, 1)
    assert pace["fitted"] is False
    assert calls_per_hour(pace, 1) < 40


def test_even_one_target_needs_stretching_when_gmgn_does_the_watching():
    # The world before the chain watcher, kept because it is why it exists:
    # activity every 20 seconds is 180 calls an hour for a *single* wallet.
    s = make_settings(max_calls_per_hour=250, watch_chain=False)
    pace = runner.pace(s, 1)
    assert pace["fitted"] is True
    assert calls_per_hour(pace, 1, watching_chain=False) <= 250


def test_a_generous_ceiling_leaves_one_target_alone():
    s = make_settings(max_calls_per_hour=2000)
    pace = runner.pace(s, 1)
    assert pace["fitted"] is False
    assert pace["activity"] == s.poll_sec


def test_ten_targets_stretch_to_fit_the_ceiling():
    # The bug this encodes: at the configured cadence, ten targets is 1,800
    # activity calls an hour against a ceiling of 250. A second target used to
    # be free and a tenth one was a ban.
    s = make_settings(max_calls_per_hour=250, watch_chain=False)
    pace = runner.pace(s, 10)
    assert pace["fitted"] is True
    assert calls_per_hour(pace, 10, watching_chain=False) <= 250


def test_ten_targets_stay_affordable_with_the_chain_watching():
    s = make_settings(max_calls_per_hour=250)
    assert calls_per_hour(runner.pace(s, 10), 10) <= 250


def test_the_ceiling_is_not_spent_entirely_on_polling():
    # Pricing positions, the finder and a manual audit all need room too.
    s = make_settings(max_calls_per_hour=250, watch_chain=False)
    assert calls_per_hour(runner.pace(s, 10), 10,
                          watching_chain=False) <= 250 * 0.7


def test_stats_is_paid_for_per_target():
    # It was counted as one batched call for everyone. GMGN answers a batch
    # with the first wallet only, so it is one call per target like holdings,
    # and it has to stretch like holdings.
    s = make_settings(max_calls_per_hour=250)
    assert runner.pace(s, 20)["stats"] > s.stats_poll_sec
    assert calls_per_hour(runner.pace(s, 20), 20) <= 250


def test_auto_pace_off_leaves_the_intervals_alone():
    s = make_settings(auto_pace=False, max_calls_per_hour=250, watch_chain=False)
    assert runner.pace(s, 50)["activity"] == s.poll_sec


def test_no_ceiling_means_no_stretching():
    s = make_settings(max_calls_per_hour=0, watch_chain=False)
    assert runner.pace(s, 50)["fitted"] is False


def test_stats_filed_under_the_wrong_wallet_is_refused(monkeypatch):
    # Asked for seven wallets at once, GMGN answered for the first one. The
    # answer is now checked against the question.
    first = "83kvTTxTJN5UDUTE2qutkVNqRmx2qkabNhPx8smLdsbN"
    monkeypatch.setattr(gmgn, "run", lambda *a, **k: {"wallet_address": first})
    assert gmgn.stats(first)["wallet_address"] == first
    with pytest.raises(BadResponse):
        gmgn.stats("3idduYUkGUHjsm8EW2aESnHtvfqcTkHLCD1hi7r24i4V")


def test_pricing_fits_in_what_polling_leaves():
    # Two positions priced every 8s cycle is 900 calls an hour, on a ceiling
    # of 250. It filled in a quarter of an hour and starved everything else.
    s = make_settings(max_calls_per_hour=250)
    every = runner.price_every(s, open_count=2, targets=3)
    pricing = 2 * 3600 / every
    assert calls_per_hour(runner.pace(s, 3), 3) + pricing <= 250 * 0.9 + 1e-6


def test_pricing_never_goes_faster_than_its_setting():
    s = make_settings(max_calls_per_hour=100000, price_poll_sec=8)
    assert runner.price_every(s, open_count=1, targets=1) == 8


def test_pricing_is_never_starved_to_nothing():
    s = make_settings(max_calls_per_hour=250, watch_chain=False)
    every = runner.price_every(s, open_count=1, targets=10)
    assert every <= 3600 / (250 * 0.10)


def test_a_sweep_that_is_not_due_makes_no_call(monkeypatch):
    from sol import positions, store

    conn = store.connect(":memory:")
    positions.open_position(conn, token_address="Tok", symbol="T", qty=1,
                            entry_price=1, entry_cost_usd=1)
    calls = []
    monkeypatch.setattr(gmgn, "price_of", lambda a: calls.append(a) or 2.0)
    runner._last.clear()
    s = make_settings(max_calls_per_hour=250)
    runner.price_positions(conn, s)
    runner.price_positions(conn, s)          # the next cycle, 8s later
    assert calls == ["Tok"]
    runner.price_positions(conn, s, force=True)
    assert len(calls) == 2
