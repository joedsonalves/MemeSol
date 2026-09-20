"""The price field is an object, not a number."""

from __future__ import annotations

import pytest

from sol import gmgn
from sol.errors import BadResponse


def patched(monkeypatch, payload):
    monkeypatch.setattr(gmgn, "token_info", lambda address: payload)


def test_a_nested_price_object_is_read(monkeypatch):
    # What GMGN actually returns: price is an object carrying the price
    # alongside every volume window. float() on it raised TypeError, which is
    # not a MemeSolError, so nothing caught it.
    patched(monkeypatch, {"price": {"price": "0.010424426", "volume_24h": "3405977"}})
    assert gmgn.price_of("x") == pytest.approx(0.010424426)


def test_price_usd_inside_the_object_wins(monkeypatch):
    patched(monkeypatch, {"price": {"price": "1.0", "price_usd": "2.5"}})
    assert gmgn.price_of("x") == 2.5


def test_a_plain_number_still_works(monkeypatch):
    patched(monkeypatch, {"price": "3.5"})
    assert gmgn.price_of("x") == 3.5


def test_no_usable_price_raises_rather_than_returning_zero(monkeypatch):
    # A zero price reads as -100% and would fire every stop-loss at once.
    patched(monkeypatch, {"price": {"volume_24h": "1"}})
    with pytest.raises(BadResponse):
        gmgn.price_of("x")


def test_a_zero_price_is_not_a_price(monkeypatch):
    patched(monkeypatch, {"price": {"price": "0"}, "price_usd": 0})
    with pytest.raises(BadResponse):
        gmgn.price_of("x")
