"""Pacing: the per-second bucket, and the hourly ceiling it cannot enforce."""

from __future__ import annotations

from sol import budget


def test_the_bucket_refuses_a_burst_it_cannot_afford():
    b = budget.Bucket("free")
    assert b.take(3, block=False)
    assert not b.take(9, block=False)


def test_an_oversized_call_waits_for_a_full_bucket():
    b = budget.Bucket("free")
    b.take(3, block=False)
    assert b.wait_for(99) > 0


def test_the_hourly_ceiling_stops_a_fast_loop():
    # The bug this encodes: a loop running every 8 seconds satisfies the
    # per-second bucket forever and still makes ~900 calls an hour. A
    # per-cycle bound is not a rate.
    ceiling = budget.HourlyCeiling(limit=5)
    for _ in range(5):
        assert ceiling.allows()
        ceiling.charge()
    assert not ceiling.allows()
    assert ceiling.used() == 5


def test_a_ceiling_of_zero_is_no_ceiling():
    ceiling = budget.HourlyCeiling(limit=0)
    for _ in range(50):
        ceiling.charge()
    assert ceiling.allows()


def test_the_ceiling_only_counts_the_last_hour():
    import time as _time
    ceiling = budget.HourlyCeiling(limit=2)
    ceiling.calls = [_time.time() - 4000, _time.time() - 3700]   # both stale
    assert ceiling.used() == 0
    assert ceiling.allows()


def test_weights_charge_the_heaviest_route_when_unknown():
    # Guessing cheap is what gets you banned.
    assert budget.weight_of(("something", "new")) == budget.DEFAULT_WEIGHT
    assert budget.weight_of(("portfolio", "holdings")) == 2
