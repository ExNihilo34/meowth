"""1.9.6: Robinhood's price history is asked fresh when the trading window opens.

On 2026-12-01 Robinhood had not posted November's monthly bars at midnight New York time. The overnight
tries used up the day's 12 history requests, and the stale "November 2026 is missing" answer was kept
through the whole trading window, so the December rebalance placed nothing. From 1.9.6 the 12 a day are
counted apart for inside and outside the window, and the first look after the window opens asks at once.
"""

from __future__ import annotations

import logging
from datetime import timedelta

import pytest

from meowth.app import HISTORY_MAX_PER_DAY, HistorySource
from meowth.data import PriceBook, PriceError

try:  # works with every pytest import mode
    from .conftest import LIVE_PRICES
    from .test_app_loop import Clock, CountingReader, month_history, utc
except ImportError:
    from conftest import LIVE_PRICES
    from test_app_loop import Clock, CountingReader, month_history, utc

MIDNIGHT_NY = utc(2026, 12, 1, 5, 0)     # 00:00 New York, Tue 1 Dec 2026 (overnight session)
WINDOW_OPENS = utc(2026, 12, 1, 15, 0)   # 10:00 New York, same UTC day


def without_november(now):
    history = month_history(now)
    history["SPY"] = history["SPY"][:-1]  # Robinhood has not posted November yet
    return history


def use_up_the_night(clock, source, reader):
    """Ask every 10 minutes overnight until the outside-window tries are used up."""
    for _ in range(HISTORY_MAX_PER_DAY + 5):
        with pytest.raises(PriceError, match="November 2026 is missing"):
            source.closes()
        clock.advance(601, clock.now + timedelta(seconds=601))
    assert reader.calls == HISTORY_MAX_PER_DAY
    assert "Warning" in source.info()["note"]


def test_overnight_tries_never_use_up_the_window(monkeypatch):
    clock = Clock(MIDNIGHT_NY, monkeypatch)
    reader = CountingReader(without_november(MIDNIGHT_NY))
    source = HistorySource(PriceBook(), reader, tuple(LIVE_PRICES), live=True, clock=clock)
    use_up_the_night(clock, source, reader)
    reader.history = month_history(WINDOW_OPENS)  # posted during the night
    clock.advance(5, WINDOW_OPENS)
    closes = source.closes()                   # the window opened: asked again at once
    assert reader.calls == HISTORY_MAX_PER_DAY + 1
    assert set(closes) == set(LIVE_PRICES)
    info = source.info()
    assert info["source"] == "broker" and info["last_month"] == "2026-11" and "Warning" not in info["note"]


def test_the_first_look_in_the_window_skips_the_ten_minute_wait_once(monkeypatch):
    clock = Clock(utc(2026, 12, 1, 14, 58), monkeypatch)  # 09:58 New York: outside the window
    reader = CountingReader(without_november(clock.now))
    source = HistorySource(PriceBook(), reader, tuple(LIVE_PRICES), live=True, clock=clock)
    with pytest.raises(PriceError):
        source.closes()
    assert reader.calls == 1
    clock.advance(120, WINDOW_OPENS)            # two minutes later the window opens
    with pytest.raises(PriceError, match="November 2026 is missing"):
        source.closes()
    assert reader.calls == 2                    # asked at once, not ten minutes later
    for _ in range(100):                        # still missing: the 10-minute gap holds again inside the window
        clock.advance(5)
        with pytest.raises(PriceError):
            source.closes()
    assert reader.calls == 2
    assert "Warning" in source.info()["note"]   # the fresh answer still has the gap: the warning stays


def test_inside_the_window_the_cap_and_the_gap_still_hold(monkeypatch):
    clock = Clock(MIDNIGHT_NY, monkeypatch)
    reader = CountingReader(without_november(MIDNIGHT_NY))
    source = HistorySource(PriceBook(), reader, tuple(LIVE_PRICES), live=True, clock=clock)
    use_up_the_night(clock, source, reader)
    clock.advance(5, WINDOW_OPENS)
    for _ in range(300):                        # the rest of the window, asked every 10 minutes and in between
        with pytest.raises(PriceError):
            source.closes()
        clock.advance(200)
    assert reader.calls == 2 * HISTORY_MAX_PER_DAY  # 12 outside + 12 inside, never more


def test_a_window_read_that_fails_does_not_keep_the_stale_gap_warning(monkeypatch):
    clock = Clock(MIDNIGHT_NY, monkeypatch)
    reader = CountingReader(without_november(MIDNIGHT_NY))
    source = HistorySource(PriceBook(), reader, tuple(LIVE_PRICES), live=True, clock=clock)
    use_up_the_night(clock, source, reader)
    reader.fail = True                          # Robinhood cannot be read when the window opens
    clock.advance(5, WINDOW_OPENS)
    with pytest.raises(PriceError):
        source.closes()                         # live mode never trades the bundled sample prices
    assert reader.calls == HISTORY_MAX_PER_DAY + 1
    assert "November 2026 is missing" not in source.info()["note"]  # the night's answer is not shown as today's


def test_not_posted_yet_is_logged_once_a_month(monkeypatch, caplog):
    clock = Clock(MIDNIGHT_NY, monkeypatch)
    reader = CountingReader(without_november(MIDNIGHT_NY))
    source = HistorySource(PriceBook(), reader, tuple(LIVE_PRICES), live=True, clock=clock)
    with caplog.at_level(logging.WARNING, logger="meowth.app"):
        use_up_the_night(clock, source, reader)
    lines = [r.getMessage() for r in caplog.records if "has not posted" in r.getMessage()]
    assert lines == ["Robinhood has not posted November 2026's prices yet; Meowth will ask again, "
                     "and asks fresh when the trading window opens"]


def test_an_older_gap_is_not_called_not_posted_yet(monkeypatch, caplog):
    clock = Clock(WINDOW_OPENS, monkeypatch)
    history = month_history(WINDOW_OPENS)
    del history["SPY"][8]                       # a real hole in the middle, not the newest month
    source = HistorySource(PriceBook(), CountingReader(history), tuple(LIVE_PRICES), live=True, clock=clock)
    with caplog.at_level(logging.WARNING, logger="meowth.app"):
        with pytest.raises(PriceError, match="SPY is not complete"):
            source.closes()
    assert not [r for r in caplog.records if "has not posted" in r.getMessage()]
