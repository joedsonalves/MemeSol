"""Every test runs offline.

A test that reaches the network is slow, depends on the market, and passes or
fails for reasons that have nothing to do with the code. The safety check
started asking Jupiter first, and one old test quietly began calling the real
endpoint - it only showed as the suite taking twice as long. So the network
primitives refuse here unless a test stubs them itself.
"""

from __future__ import annotations

import pytest

from sol import chain, prices
from sol.errors import MemeSolError


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def refuse(*args, **kwargs):
        raise MemeSolError("offline: this test did not stub the network")
    monkeypatch.setattr(prices, "_get", refuse)
    monkeypatch.setattr(chain, "_post", refuse)
