"""Every test here encodes a mistake that would have cost money.

The exit engine is pure, so each one is a dictionary and an assertion. That is
the point of keeping it pure: the rules that decide when to sell are the rules
I least want to test through a live socket.
"""

from __future__ import annotations

import pytest

from sol import exits
from sol.settings import Settings, FIELDS


def make_settings(**overrides):
    values = {f.key: f.default for f in FIELDS}
    values.update({k.upper(): v for k, v in overrides.items()})
    return Settings(values)


def make_position(**overrides):
    position = {
        "state": "open", "price_now": 1.0, "peak_price": 1.0,
        "pnl_pct": 0.0, "pnl_usd": 0.0, "peak_drawdown_pct": 0.0, "age_sec": 60,
    }
    position.update(overrides)
    return position


# --- zero means off ------------------------------------------------------
# The cheapest bug to write in this project and one of the most expensive to
# run. Each of these four would empty the book on the first tick.

def test_stoploss_of_zero_does_not_sell_a_losing_position():
    decision = exits.decide(make_position(pnl_pct=-80.0), make_settings(stoploss_pct=0))
    assert decision.action == exits.HOLD


def test_timestop_of_zero_does_not_sell_an_old_position():
    decision = exits.decide(make_position(age_sec=999999), make_settings(timestop_min=0))
    assert decision.action == exits.HOLD


def test_stopwin_of_zero_does_not_arm():
    decision = exits.decide(
        make_position(pnl_pct=5000.0, pnl_usd=5000.0),
        make_settings(stopwin_pct=0, stopwin_usd=0))
    assert decision.action == exits.HOLD


def test_trailing_of_zero_does_not_sell_on_a_dip():
    decision = exits.decide(
        make_position(state="trailing", price_now=0.5, peak_price=1.0,
                      peak_drawdown_pct=50.0, pnl_pct=10.0),
        make_settings(trailing_pct=0, stoploss_pct=0))
    assert decision.action == exits.HOLD


# --- the stop-win arms, it does not sell (ADR 002) -----------------------

def test_stopwin_arms_the_trail_instead_of_selling():
    decision = exits.decide(
        make_position(pnl_pct=120.0, price_now=2.2),
        make_settings(stopwin_pct=100, trailing_pct=30))
    assert decision.action == exits.ARM
    assert decision.reason == "stop_win"


def test_stopwin_in_dollars_arms_too():
    decision = exits.decide(
        make_position(pnl_pct=10.0, pnl_usd=55.0),
        make_settings(stopwin_pct=0, stopwin_usd=50, trailing_pct=30))
    assert decision.action == exits.ARM


def test_stopwin_sells_only_when_there_is_no_trail_to_hand_it_to():
    decision = exits.decide(
        make_position(pnl_pct=120.0),
        make_settings(stopwin_pct=100, trailing_pct=0))
    assert decision.action == exits.SELL
    assert decision.reason == "stop_win"


def test_an_armed_position_does_not_re_arm():
    decision = exits.decide(
        make_position(state="trailing", pnl_pct=500.0, price_now=1.0,
                      peak_price=1.0, peak_drawdown_pct=0.0),
        make_settings(stopwin_pct=100, trailing_pct=30))
    assert decision.action == exits.HOLD


# --- trailing ------------------------------------------------------------

def test_trailing_sells_after_a_thirty_percent_fall_from_the_peak():
    decision = exits.decide(
        make_position(state="trailing", price_now=0.7, peak_price=1.0,
                      peak_drawdown_pct=30.0, pnl_pct=40.0),
        make_settings(trailing_pct=30))
    assert decision.action == exits.SELL
    assert decision.reason == "trailing"


def test_trailing_holds_through_a_shallower_dip():
    decision = exits.decide(
        make_position(state="trailing", price_now=0.8, peak_price=1.0,
                      peak_drawdown_pct=20.0, pnl_pct=60.0),
        make_settings(trailing_pct=30))
    assert decision.action == exits.HOLD


def test_a_new_high_raises_the_peak_rather_than_selling():
    decision = exits.decide(
        make_position(state="trailing", price_now=1.5, peak_price=1.0,
                      peak_drawdown_pct=0.0, pnl_pct=200.0),
        make_settings(trailing_pct=30))
    assert decision.action == exits.PEAK


def test_the_trail_measures_from_the_peak_not_from_entry():
    # Up 300%, then back to +180%: a fall of 30% measured from entry, but only
    # 30% of the *peak* is what may sell. Trailing from entry would have sold
    # this position while it was still a three-bagger.
    decision = exits.decide(
        make_position(state="trailing", price_now=2.8, peak_price=4.0,
                      peak_drawdown_pct=30.0, pnl_pct=180.0),
        make_settings(trailing_pct=30))
    assert decision.action == exits.SELL
    assert "peak" in decision.detail


# --- precedence ----------------------------------------------------------

def test_stoploss_beats_timestop():
    decision = exits.decide(
        make_position(pnl_pct=-50.0, age_sec=999999),
        make_settings(stoploss_pct=35, timestop_min=1))
    assert decision.reason == "stop_loss"


def test_stoploss_beats_trailing():
    decision = exits.decide(
        make_position(state="trailing", pnl_pct=-40.0, price_now=0.6,
                      peak_price=1.0, peak_drawdown_pct=40.0),
        make_settings(stoploss_pct=35, trailing_pct=30))
    assert decision.reason == "stop_loss"


def test_trailing_beats_timestop():
    decision = exits.decide(
        make_position(state="trailing", price_now=0.7, peak_price=1.0,
                      peak_drawdown_pct=35.0, pnl_pct=40.0, age_sec=999999),
        make_settings(trailing_pct=30, timestop_min=1, stoploss_pct=0))
    assert decision.reason == "trailing"


def test_timestop_sells_an_old_position_that_broke_no_other_rule():
    decision = exits.decide(
        make_position(age_sec=3600, pnl_pct=2.0),
        make_settings(timestop_min=30))
    assert decision.action == exits.SELL
    assert decision.reason == "time_stop"


# --- a missing price is not a fall --------------------------------------

def test_a_missing_price_holds_instead_of_selling_everything():
    # One bad response must not empty the book. A price of zero would read as
    # -100% and fire every stop-loss at the same moment.
    decision = exits.decide(
        make_position(price_now=0.0, pnl_pct=-100.0),
        make_settings(stoploss_pct=35))
    assert decision.action == exits.HOLD
    assert decision.reason == "no_price"


# --- what the dashboard is told -----------------------------------------

def test_a_disabled_rule_is_described_as_off_not_as_zero():
    described = exits.describe(make_settings(timestop_min=0, stoploss_pct=35))
    by_rule = {row["rule"]: row for row in described}
    assert by_rule["Time-stop"]["value"] == "off"
    assert by_rule["Time-stop"]["on"] is False
    assert by_rule["Stop-loss"]["value"] == "-35%"


@pytest.mark.parametrize("state", ["open", "trailing"])
def test_decision_is_falsy_only_when_nothing_should_happen(state):
    quiet = exits.decide(
        make_position(state=state, pnl_pct=1.0, peak_drawdown_pct=1.0),
        make_settings(stopwin_pct=100, trailing_pct=30, stoploss_pct=35))
    assert not quiet


# --- settings that are on but cannot do anything -------------------------

def test_a_trail_without_a_stopwin_is_warned_about():
    # The trap I set for myself: the stop-win is what arms the trail, so a
    # trail set on its own never arms and never sells - while the screen keeps
    # saying "30% from peak" as though something were protecting the position.
    warned = exits.warnings(make_settings(trailing_pct=30, stopwin_pct=0, stopwin_usd=0))
    assert any("can never arm" in w for w in warned)


def test_a_trail_with_a_stopwin_is_not_warned_about():
    assert not any("can never arm" in w for w in
                   exits.warnings(make_settings(trailing_pct=30, stopwin_pct=100)))


ALL_OFF = dict(stopwin_pct=0, stopwin_usd=0, trailing_pct=0,
               stoploss_pct=0, timestop_min=0)


def test_all_exits_off_warns_when_a_target_still_expects_me_to_exit():
    warned = exits.warnings(
        make_settings(**ALL_OFF),
        [{"address": "abc123", "label": "Target 1", "active": 1,
          "mirror_mode": "newest_buy"}])
    assert any("newest_buy" in w for w in warned)
    assert any("Target 1" in w for w in warned)


def test_all_exits_off_is_silent_on_a_mimetic_target():
    # The target decides the exits, so my rules being off is the point.
    # Warning here is noise, and noise is how a warning system stops working.
    for mode in ("proportional", "follow_exit"):
        assert exits.warnings(
            make_settings(**ALL_OFF),
            [{"address": "abc123", "label": "T", "active": 1,
              "mirror_mode": mode}]) == []


def test_a_paused_newest_buy_target_does_not_warn():
    assert exits.warnings(
        make_settings(**ALL_OFF),
        [{"address": "abc123", "label": "T", "active": 0,
          "mirror_mode": "newest_buy"}]) == []


def test_a_mix_warns_only_about_the_stranded_one():
    warned = exits.warnings(make_settings(**ALL_OFF), [
        {"address": "a", "label": "Mimic", "active": 1, "mirror_mode": "proportional"},
        {"address": "b", "label": "Stranded", "active": 1, "mirror_mode": "newest_buy"},
    ])
    assert len(warned) == 1
    assert "Stranded" in warned[0] and "Mimic" not in warned[0]


def test_ordinary_settings_produce_no_warnings():
    assert exits.warnings(make_settings(stopwin_pct=100, trailing_pct=30,
                                        stoploss_pct=35, timestop_min=0)) == []


# --- what the dashboard says is watching a position ---------------------

def test_a_stopwin_that_is_off_is_never_named():
    # The dashboard said "waiting for the stop-win" under positions whose
    # stop-win was 0, copied from a target in proportional mode.
    s = make_settings(stopwin_pct=0, stopwin_usd=0, stoploss_pct=0)
    text = exits.watching(make_position(source_address="3idd"), s,
                          mode="proportional", source="Found 3idd")
    assert "stop-win" not in text
    assert text == "copying Found 3idd's sells"


def test_the_rules_that_are_on_are_named():
    s = make_settings(stopwin_pct=100, stoploss_pct=35)
    text = exits.watching(make_position(), s, mode="newest_buy")
    assert text == "stop-win at +100% · stop-loss at -35%"


def test_nothing_on_says_only_the_button_sells():
    s = make_settings(stopwin_pct=0, stopwin_usd=0, stoploss_pct=0)
    assert "only the sell button" in exits.watching(make_position(), s,
                                                   mode="newest_buy")


def test_a_removed_target_is_said_to_be_no_longer_copied():
    s = make_settings(stopwin_pct=0, stopwin_usd=0, stoploss_pct=0)
    text = exits.watching(make_position(source_address="2YXxL3"), s,
                          mode="", source="2YXxL3")
    assert "no longer followed" in text


def test_a_trailing_position_does_not_wait_for_the_stopwin_it_already_hit():
    s = make_settings(stopwin_pct=100, stoploss_pct=0)
    text = exits.watching(make_position(state="trailing"), s, mode="follow_exit",
                          source="T1")
    assert text == "leaves when T1 leaves"


def test_the_dashboard_says_when_the_big_bag_rule_is_armed():
    s = make_settings(stopwin_pct=0, stopwin_usd=0, stoploss_pct=0, big_bag_exit_pct=5)
    text = exits.watching(make_position(source_address="3idd"), s,
                          mode="proportional", source="Found 3idd", bag_pct=8.4)
    assert "all out on its first sell" in text and "8%" in text
    quiet = exits.watching(make_position(source_address="3idd"), s,
                           mode="proportional", source="Found 3idd", bag_pct=2.0)
    assert "first sell" not in quiet


def test_the_rules_table_lists_every_rule_that_can_sell():
    # The GMGN safety stop and the big-bag rule were settings but missing from
    # the table, so the stop could not be found where anyone would look.
    rows = {r["rule"]: r for r in exits.describe(make_settings(net_stoploss_pct=70,
                                                               big_bag_exit_pct=5))}
    assert rows["GMGN safety stop"]["value"] == "-70%"
    assert rows["All out when its bag is big"]["on"] is True
    off = {r["rule"]: r for r in exits.describe(make_settings(net_stoploss_pct=0))}
    assert off["GMGN safety stop"]["value"] == "off"
