"""Every test runs offline.

A test that reaches the network is slow, depends on the market, and passes or
fails for reasons that have nothing to do with the code. The safety check
started asking Jupiter first, and one old test quietly began calling the real
endpoint - it only showed as the suite taking twice as long. So the network
primitives refuse here unless a test stubs them itself.
"""

from __future__ import annotations

import pytest

from sol import chain, config, prices
from sol.errors import MemeSolError

@pytest.fixture(autouse=True)
def private_state(monkeypatch, tmp_path):
    """No test touches the running bot's database or log.

    The shared GMGN cooldown lives in the database, and store.note_cooldown
    and clear_cooldown open it by themselves - so test_cooldown set and then
    cleared the live bot's cooldown on every run. A cooldown noted by a test
    blocked the runner's GMGN calls; one cleared by a test released a real
    ban early, which the next call extends. And runner.log() wrote tests'
    lines into data/runner.log: a Robinhood read "stopped at block 9" that
    no node ever answered. Every test gets its own files instead.
    """
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "memesol.db")
    monkeypatch.setattr(config, "LOG_PATH", tmp_path / "runner.log")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def refuse(*args, **kwargs):
        raise MemeSolError("offline: this test did not stub the network")
    monkeypatch.setattr(prices, "_get", refuse)
    monkeypatch.setattr(chain, "_post", refuse)
