"""One refusal from GMGN must not stop the parts of the cycle that do not need it."""

from __future__ import annotations

import pytest

from sol import runner, store
from sol.errors import MemeSolError, RateLimited


@pytest.fixture()
def conn(monkeypatch, tmp_path):
    monkeypatch.setattr(runner.config, "LOG_PATH", tmp_path / "runner.log")
    runner._paced.clear()
    connection = store.connect(":memory:")
    yield connection
    connection.close()


@pytest.fixture()
def ran(monkeypatch):
    calls: list[str] = []

    def stage(name, result=None, raises=None):
        def fn(*args, **kwargs):
            calls.append(name)
            if raises:
                raise raises
            return result if result is not None else []
        return fn

    monkeypatch.setattr(runner, "watch_chain", stage("chain"))
    monkeypatch.setattr(runner, "run_exits", stage("exits"))
    monkeypatch.setattr(runner, "run_triggers", stage("triggers"))
    monkeypatch.setattr(runner, "poll_targets", stage("poll"))
    monkeypatch.setattr(runner, "_find", stage("find"))
    monkeypatch.setattr(runner.gmgn, "cooldown_remaining", lambda: 0)
    return calls, stage


def test_a_full_hourly_ceiling_does_not_stop_the_rest_of_the_cycle(conn, monkeypatch, ran):
    # The first GMGN stage hit the local ceiling and the single try around the
    # whole cycle ended it there, every cycle, for the rest of the hour.
    calls, stage = ran
    monkeypatch.setattr(runner, "price_positions", stage("price"))
    monkeypatch.setattr(runner, "run_triggers",
                        stage("triggers", raises=RateLimited("local rate budget is empty")))
    runner.cycle(conn)
    assert calls == ["price", "chain", "exits", "triggers", "poll", "find"]


def test_a_price_feed_outage_does_not_stop_the_cycle(conn, monkeypatch, ran):
    calls, stage = ran
    monkeypatch.setattr(runner, "price_positions",
                        stage("price", raises=MemeSolError("Jupiter: HTTP 503")))
    runner.cycle(conn)
    assert calls == ["price", "chain", "exits", "triggers", "poll", "find"]


def test_the_heartbeat_still_carries_the_refusal(conn, monkeypatch, ran):
    calls, stage = ran
    monkeypatch.setattr(runner, "price_positions", stage("price"))
    monkeypatch.setattr(runner, "poll_targets",
                        stage("poll", raises=RateLimited("local rate budget is empty")))
    runner.cycle(conn)
    beat = store.row(conn, "SELECT * FROM heartbeat")
    assert "local rate budget" in beat["last_error"]


def test_a_failed_stage_does_not_hide_the_ones_after_it(conn, monkeypatch, ran):
    calls, stage = ran
    monkeypatch.setattr(runner, "price_positions", stage("price"))
    monkeypatch.setattr(runner, "run_triggers",
                        stage("triggers", raises=MemeSolError("boom")))
    runner.cycle(conn)
    assert calls[-2:] == ["poll", "find"]


def test_the_refusal_is_logged_once_a_minute_not_once_a_cycle(conn, monkeypatch, ran, tmp_path):
    # 4,399 lines of "rate limited, waiting 0s" in one log.
    calls, stage = ran
    monkeypatch.setattr(runner, "price_positions", stage("price"))
    monkeypatch.setattr(runner, "poll_targets",
                        stage("poll", raises=RateLimited("local rate budget is empty")))
    for _ in range(5):
        runner.cycle(conn)
    lines = (tmp_path / "runner.log").read_text(encoding="utf-8").splitlines()
    assert sum("GMGN refused" in line for line in lines) == 1
    assert not any("waiting 0s" in line for line in lines)


def test_a_stuck_read_is_reported_once_whatever_the_429_looks_like(conn, tmp_path):
    # The node says 429 as an HTTP status and inside a 200; alternating between
    # the two logged the same stop four times a minute.
    for why in ("stopped before 5gWkA7Ya: RPC getTransaction: {'code': 429}",
                "stopped before 5gWkA7Ya: RPC getTransaction: HTTP 429") * 3:
        runner._report_stuck("addr", "Found 3idd", why)
    lines = (tmp_path / "runner.log").read_text(encoding="utf-8").splitlines()
    assert sum("5gWkA7Ya" in line for line in lines) == 1



def test_an_error_text_with_line_breaks_is_logged_as_one_line(tmp_path, monkeypatch):
    # Windows' socket errors come with line breaks in them, in Portuguese.
    monkeypatch.setattr(runner.config, "LOG_PATH", tmp_path / "runner.log")
    runner.log("! chain read failed: <urlopen error [WinError 10060] a ligação "
               "falhou\r\nporque o anfitrião ligado não respondeu>")
    lines = (tmp_path / "runner.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and "porque o anfitrião" in lines[0]
