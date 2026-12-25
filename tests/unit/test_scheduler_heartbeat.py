import json
import os
import threading
import time
from datetime import date, datetime, timezone

import pytest

from meowth import heartbeat, scheduler
from meowth.util import read_text_with_retry


def utc(*parts):
    return datetime(*parts, tzinfo=timezone.utc)


def test_first_trading_day_skips_weekends_and_holidays():
    assert scheduler.first_trading_day(2026, 11) == date(2026, 11, 2)   # Nov 1 is a Sunday
    assert scheduler.first_trading_day(2027, 1) == date(2027, 1, 4)     # New Year's Day, then a weekend
    assert scheduler.first_trading_day(2026, 9) == date(2026, 9, 1)
    assert not scheduler.is_trading_day(date(2026, 12, 25)) and not scheduler.is_trading_day(date(2026, 4, 3))
    assert scheduler.is_trading_day(date(2027, 12, 31)) and scheduler.last_trading_day(2026, 10) == date(2026, 10, 30)


def test_rebalance_due_only_in_the_window_on_the_first_trading_day():
    # 2 Nov 2026 is the first trading day; New York is UTC-5 then.
    assert scheduler.rebalance_due(utc(2026, 11, 2, 15, 0), None) is True      # 10:00
    assert scheduler.rebalance_due(utc(2026, 11, 2, 20, 30), "2026-10") is True  # 15:30
    assert scheduler.rebalance_due(utc(2026, 11, 2, 14, 59), None) is False     # 09:59
    assert scheduler.rebalance_due(utc(2026, 11, 2, 20, 31), None) is False     # 15:31
    assert scheduler.rebalance_due(utc(2026, 11, 3, 16, 0), None) is False      # second trading day
    assert scheduler.rebalance_due(utc(2026, 11, 1, 16, 0), None) is False      # Sunday the 1st
    assert scheduler.rebalance_due(utc(2026, 11, 2, 16, 0), "2026-11") is False  # once per month


def test_daylight_saving_time_is_respected():
    assert scheduler.rebalance_due(utc(2026, 7, 1, 14, 0), None) is True    # 10:00 EDT
    assert scheduler.rebalance_due(utc(2026, 7, 1, 13, 59), None) is False
    assert scheduler.market_is_open(utc(2026, 7, 1, 13, 30)) and not scheduler.market_is_open(utc(2026, 7, 1, 20, 0))
    assert scheduler.rebalance_due(datetime(2026, 7, 1, 14, 0), None) is True  # naive values are UTC


def test_heartbeat_write_once(tmp_path):
    path = tmp_path / "sub" / "health.json"
    heartbeat.write_once(path, "9.9.9")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert set(payload) == {"ts", "timestamp", "version", "pid"}
    assert payload["ts"] == payload["timestamp"] and payload["version"] == "9.9.9" and payload["pid"] == os.getpid()
    assert datetime.fromisoformat(payload["ts"]).tzinfo is not None
    heartbeat.write_once(path, "9.9.10")
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == "9.9.10"
    assert [item.name for item in path.parent.iterdir()] == ["health.json"]  # no temporary file left behind


def test_heartbeat_thread_writes_and_stops(tmp_path):
    seen = []
    stop = threading.Event()
    thread = heartbeat.start(tmp_path, "1.2.3", interval=0.05, on_start=seen.append, stop_event=stop)
    deadline = time.monotonic() + 2.0
    while not (tmp_path / "health.json").exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert json.loads(read_text_with_retry(tmp_path / "health.json"))["version"] == "1.2.3"
    stop.set()
    thread.join(timeout=2.0)
    assert not thread.is_alive() and thread.daemon and seen == ["v1.2.3 up"]
    for bad in (0, -1, float("nan"), float("inf"), "soon", True):
        with pytest.raises(ValueError):
            heartbeat.start(tmp_path, "1", interval=bad)
