"""Polling cadence has to survive a tenth target."""

from __future__ import annotations

from sol import runner
from sol.settings import FIELDS, Settings


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


def calls_per_hour(pace: dict, targets: int, watching_chain: bool = True) -> float:
    """GMGN calls per hour. Activity only counts when GMGN is doing the watching -
    the chain is a different budget entirely."""
    total = targets * 3600 / pace["holdings"] + 3600 / pace["stats"]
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


def test_stats_does_not_scale_with_targets():
    # It is one batched call however many wallets are being followed.
    s = make_settings(max_calls_per_hour=250)
    assert runner.pace(s, 20)["stats"] == s.stats_poll_sec


def test_auto_pace_off_leaves_the_intervals_alone():
    s = make_settings(auto_pace=False, max_calls_per_hour=250, watch_chain=False)
    assert runner.pace(s, 50)["activity"] == s.poll_sec


def test_no_ceiling_means_no_stretching():
    s = make_settings(max_calls_per_hour=0, watch_chain=False)
    assert runner.pace(s, 50)["fitted"] is False
