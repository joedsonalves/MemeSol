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


def test_the_routes_that_trade_are_charged_what_gmgn_charges():
    # Guessed cheap exactly where it matters: a swap was 3 and costs 10, and
    # `order get`, polled while a live order confirms, was 2 and costs 5.
    assert budget.weight_of(("swap", "--chain")) == 10
    assert budget.weight_of(("order", "get")) == 5
    assert budget.weight_of(("order", "strategy", "create")) == 5
    assert budget.weight_of(("order", "quote")) == 10


def test_token_traders_is_not_the_default_three():
    # One `market trending` and one `token traders` a second apart drew a 429.
    assert budget.weight_of(("token", "traders")) == 5
    assert budget.weight_of(("market", "trending")) == 3


def test_a_call_heavier_than_the_free_bucket_waits_for_a_full_one():
    # A swap (10) is heavier than the free plan's whole bucket (5): the best
    # the local side can do is send it on a full bucket, never on a part one.
    bucket = budget.Bucket("free")
    bucket.charge(4)
    assert bucket.wait_for(10) > 0
    bucket.tokens, bucket.updated = bucket.capacity, bucket.updated
    assert bucket.wait_for(10) == 0
