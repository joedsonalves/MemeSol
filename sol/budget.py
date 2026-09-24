"""The local rate budget: pace myself instead of being paced by a ban.

GMGN's limiter is a leaky bucket per plan - Free `5/5`, Plus `20/20`, Pro
`50/50` as rate/capacity - and every route costs a different weight. Going over
does not simply fail the one request: it bans the IP for five minutes, and each
request sent during the cooldown extends the ban by another five seconds.

So the expensive mistake is not being slow. It is being greedy once.

I learned this the direct way - my first real cycle asked for activity,
holdings and three periods of stats in a row, about fourteen weight units into
a bucket of five, and the answer was a ban rather than data.

This module keeps the same bucket locally and refuses *before* the call goes
out. A refusal here costs a delay; a refusal from GMGN costs five minutes.
"""

from __future__ import annotations

import time

#: rate (weight per second), capacity (burst) - from GMGN's published limits.
PLANS = {
    "free": (5.0, 5.0),
    "plus": (20.0, 20.0),
    "pro": (50.0, 50.0),
}

#: What each command costs, copied from the weight tables GMGN publishes in
#: gmgn-cli's own skills - not guessed.
#:
#: They were guessed, and guessed cheap exactly where it matters most: a swap
#: was charged 3 and costs 10, `order get` - polled every few seconds while a
#: live order confirms - was charged 2 and costs 5, and `token traders` was
#: not listed at all, so it paid the default 3 for a route that costs 5. A
#: local bucket that undercharges lets through the very call GMGN refuses,
#: and GMGN's refusal is a ban. Found on 2026-09-24 the direct way: one
#: `market trending` and one `token traders` a second apart drew a 429.
#:
#: `order strategy` covers create (5), cancel (2) and list (1): charged at
#: the highest of the three. Unknown routes pay the default, which stays on
#: the expensive side of what is known.
WEIGHTS = {
    "portfolio holdings": 2,
    "portfolio info": 2,
    "portfolio activity": 3,
    "portfolio stats": 3,
    "portfolio profits": 3,
    "portfolio token-balance": 2,
    "portfolio created-tokens": 2,
    "token info": 1,
    "token security": 1,
    "token pool": 1,
    "token holders": 5,
    "token traders": 5,
    "market trending": 3,
    "market kline": 2,
    "market trenches": 2,
    "market signal": 1,
    "market hot-searches": 3,
    "market search": 1,
    "track smartmoney": 1,
    "track kol": 1,
    "track follow-wallet": 10,
    "swap": 10,
    "order quote": 10,
    "order get": 5,
    "order strategy": 5,
    "gas-price": 1,
}
DEFAULT_WEIGHT = 3


def weight_of(args: tuple[str, ...]) -> int:
    """Charge by the longest matching command prefix."""
    two = " ".join(args[:2])
    if two in WEIGHTS:
        return WEIGHTS[two]
    one = args[0] if args else ""
    return WEIGHTS.get(one, DEFAULT_WEIGHT)


class Bucket:
    """A leaky bucket that mirrors the one on the other side."""

    def __init__(self, plan: str = "free", safety: float = 0.35) -> None:
        rate, capacity = PLANS.get(plan.lower(), PLANS["free"])
        # Deliberately much slower than the published rate. The published
        # figure is 5 weight per second on the free plan; measured against the
        # real thing, a burst of four calls at roughly two per second still
        # earned a ban. Either the server bucket is tighter than documented or
        # a previous cooldown was still counting - and from this side those are
        # indistinguishable, which is the argument for being far under rather
        # than slightly under. Being slow costs seconds; being wrong costs
        # five minutes and a sweep.
        self.rate = rate * safety
        self.capacity = capacity
        self.tokens = capacity
        self.updated = time.monotonic()

    def _refill(self) -> None:
        now = time.monotonic()
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
        self.updated = now

    def wait_for(self, weight: int) -> float:
        """Seconds until this call can be afforded. 0 means now."""
        self._refill()
        # A call heavier than the bucket can never be fully afforded. Waiting
        # for a full bucket is the closest thing to right; returning 0 would
        # send it immediately with the bucket nearly empty, which is exactly
        # the greedy mistake this module exists to stop.
        weight = min(weight, self.capacity)
        if self.tokens >= weight:
            return 0.0
        return (weight - self.tokens) / self.rate

    def charge(self, weight: int) -> None:
        self._refill()
        self.tokens = max(0.0, self.tokens - weight)

    def take(self, weight: int, block: bool = True, max_wait: float = 10.0) -> bool:
        """Pay for a call, waiting if needed. False means "do not call"."""
        delay = self.wait_for(weight)
        if delay > 0:
            if not block or delay > max_wait:
                return False
            time.sleep(delay)
        self.charge(weight)
        return True

    def headroom(self) -> float:
        self._refill()
        return self.tokens


class HourlyCeiling:
    """A hard cap on calls per hour, independent of the per-second bucket.

    The leaky bucket answers "may I call right now", and a loop running every
    eight seconds can satisfy it forever while still making nine hundred calls
    an hour. That is exactly what happened: a background job bounded at "two
    calls per cycle" turned into 299 `portfolio holdings` calls in one hour,
    because nothing was counting the hours.

    A per-cycle bound is not a rate. This is.
    """

    def __init__(self, limit: int = 250) -> None:
        self.limit = limit
        self.calls: list[float] = []

    def _trim(self) -> None:
        cutoff = time.time() - 3600
        self.calls = [t for t in self.calls if t > cutoff]

    def used(self) -> int:
        self._trim()
        return len(self.calls)

    def allows(self) -> bool:
        return self.limit <= 0 or self.used() < self.limit

    def charge(self) -> None:
        self.calls.append(time.time())


#: One bucket per process. The runner and the dashboard are separate processes
#: and each keeps its own, which is why the safety margin is not optional.
_bucket = Bucket()
_ceiling = HourlyCeiling()


def configure(plan: str, hourly_limit: int | None = None) -> None:
    global _bucket, _ceiling
    _bucket = Bucket(plan)
    if hourly_limit is not None:
        _ceiling = HourlyCeiling(int(hourly_limit))


def take(args: tuple[str, ...], block: bool = True) -> bool:
    if not _ceiling.allows():
        return False
    if not _bucket.take(weight_of(args), block=block):
        return False
    _ceiling.charge()
    return True


def headroom() -> float:
    return _bucket.headroom()


def hourly() -> dict:
    return {"used": _ceiling.used(), "limit": _ceiling.limit}
