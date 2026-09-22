"""The audit's verdicts: a missed trade must never be counted as a decision."""

from __future__ import annotations

from scripts.audit_copy import classify
from sol.chain import Trade


def trade(side="buy"):
    return Trade(signature="sig", wallet="w", side=side, mint="m", amount=1.0,
                 balance_before=0.0, balance_after=1.0, fraction=None,
                 sol_delta=-1.0, timestamp=1)


def test_a_trade_the_bot_never_recorded_is_missed():
    # Two targets' trades went unrecorded for two days with nothing in the log.
    assert classify(trade(), None, None, False, False) == "missed"


def test_an_opened_position_is_a_copy():
    assert classify(trade(), {"handled": 1}, None, True, False) == "copied"


def test_a_refusal_carries_its_reason():
    assert classify(trade(), {"handled": 1}, "too_late", False, False) == "refused: too_late"


def test_a_sell_of_something_i_never_held_is_ignored_on_purpose():
    assert classify(trade("sell"), {"handled": 1}, None, False, False) == "ignored (not held)"


def test_a_sell_i_followed_is_a_copy():
    assert classify(trade("sell"), {"handled": 1}, None, False, True) == "copied"


def test_an_undecided_trade_is_waiting():
    assert classify(trade(), {"handled": 0}, None, False, False) == "waiting"
