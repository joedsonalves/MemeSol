"""The cooldown is shared, because the ban is.

GMGN bans an IP. The runner, the dashboard and anything run by hand all leave
from the same one, so a cooldown held only in memory lets two processes keep
calling while a third correctly waits - and every call during a ban extends it.
One day's log showed 36 bans that were really seven episodes.
"""

from __future__ import annotations

from sol import gmgn, store


def test_a_cooldown_noted_by_one_process_is_seen_by_another():
    store.clear_cooldown()
    store.note_cooldown(store.now() + 60, "portfolio activity")
    # `gmgn` has nothing in its own memory; it must still see the ban.
    assert gmgn.cooldown_remaining() >= 55


def test_a_ban_can_be_extended_but_never_shortened():
    # Claiming a ban is over early is the one mistake that guarantees another.
    store.clear_cooldown()
    store.note_cooldown(store.now() + 120)
    store.note_cooldown(store.now() + 10)
    assert store.shared_cooldown() > 100


def test_an_expired_cooldown_reports_zero():
    store.clear_cooldown()
    store.note_cooldown(store.now() - 30)
    assert store.shared_cooldown() == 0


def test_clearing_is_a_separate_intention_from_noting():
    # note_cooldown takes the MAX so a ban can never be shortened by accident.
    # Clearing it is a deliberate act with its own name.
    store.clear_cooldown()
    store.note_cooldown(store.now() + 300)
    assert store.shared_cooldown() > 290
    store.clear_cooldown()
    assert store.shared_cooldown() == 0


def test_it_never_returns_a_negative():
    store.clear_cooldown()
    assert store.shared_cooldown() >= 0



def test_no_test_can_reach_the_running_bots_database_or_log():
    # The cooldown tests above used to set and clear the live bot's cooldown.
    from sol import config
    assert config.DB_PATH.parent != config.DATA
    assert config.LOG_PATH.parent != config.DATA
    store.note_cooldown(store.now() + 300)
    assert store.shared_cooldown() > 290                    # in the test's own file
