"""1.10.2: the Robinhood connection leaves no waiting task behind.

The live log of 2026-12-09 holds "ERROR asyncio: Task was destroyed but it is pending!" at a restart. Cause: while a
session is open, _Session._main waits on two small helper tasks ("closing?" and "restart?"). When the connection
dropped, that wait was interrupted from outside and neither helper was cancelled; one of them then waited for ever
and was thrown away, still waiting, when the connection's loop was closed. Nothing about orders is involved:
no call is retried or replayed by this change.
"""
import asyncio
import contextlib
import gc
import logging
import time

import pytest

from meowth import mcp_client

DESTROYED = "Task was destroyed but it is pending"


class _Wire:
    """Stands in for the mcp package's ClientSession. `drop()` ends it the way a lost connection does: the task
    that holds the session open is interrupted from outside, and leaving the session raises a connection error."""

    made: list = []

    def __init__(self, read, write):
        self.host = None
        self.dropped = False
        _Wire.made.append(self)

    async def __aenter__(self):
        self.host = asyncio.current_task()
        return self

    async def __aexit__(self, kind, exc, tb):
        if self.dropped:
            if hasattr(self.host, "uncancel"):
                self.host.uncancel()
            raise ConnectionError("the connection dropped")
        return False

    async def initialize(self):
        return None

    def drop(self, loop):
        def now():
            self.dropped = True
            self.host.cancel()
        loop.call_soon_threadsafe(now)


@contextlib.asynccontextmanager
async def _no_streams(self):
    yield object(), object()


def _wait_until(test, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def session(tmp_path, monkeypatch):
    import mcp

    _Wire.made = []
    monkeypatch.setattr(mcp, "ClientSession", _Wire)
    monkeypatch.setattr(mcp_client._Session, "_streams", _no_streams)
    monkeypatch.setattr(mcp_client, "RECONNECT_FIRST_SECONDS", 0.02)
    made = mcp_client._Session(tmp_path, 0, "http://127.0.0.1:9/never-used", open_browser=False)
    yield made
    made.close()


def _destroyed(caplog):
    return [r.getMessage() for r in caplog.records if DESTROYED in r.getMessage()]


def test_a_dropped_connection_leaves_no_waiting_task(session, caplog):
    caplog.set_level(logging.DEBUG)
    session.open()
    assert session._generation == 1
    _Wire.made[0].drop(session._loop)
    assert _wait_until(lambda: session._generation == 2 and session._session is not None), "it did not reconnect"
    leftover = [t for t in asyncio.all_tasks(session._loop) if not t.done()]
    assert len(leftover) == 3, leftover          # _main and the two helpers of the NEW session; none from the old one
    session.close()
    assert not session._thread.is_alive() and session._loop.is_closed()
    gc.collect()
    assert _destroyed(caplog) == []


def test_three_drops_in_a_row_still_leave_nothing_behind(session, caplog):
    caplog.set_level(logging.DEBUG)
    session.open()
    for n in range(3):
        _Wire.made[-1].drop(session._loop)
        assert _wait_until(lambda: session._generation == n + 2 and session._session is not None)
    session.close()
    loop = session._loop
    assert loop.is_closed()
    gc.collect()
    assert _destroyed(caplog) == []


def test_a_plain_open_and_close_is_clean_and_the_restart_request_still_works(session, caplog):
    caplog.set_level(logging.DEBUG)
    session.open()
    for _ in range(3):                           # three failed calls in a row ask for a fresh session, as before
        session._transport_failure()
    assert _wait_until(lambda: session._generation == 2 and session._session is not None)
    assert any("connection was lost" in r.getMessage() for r in caplog.records)
    session.close()
    gc.collect()
    assert _destroyed(caplog) == []


def test_anything_still_waiting_is_ended_before_the_loop_is_closed(session):
    """Belt and braces: whatever is still waiting on the connection's loop when it ends is cancelled first."""
    strays = []

    async def initialize(self):
        strays.append(asyncio.ensure_future(asyncio.Event().wait()))

    _Wire.initialize = initialize
    try:
        session.open()
        session.close()
    finally:
        del _Wire.initialize
    assert strays and all(task.cancelled() for task in strays)
    assert session._loop.is_closed()


def test_the_change_is_only_about_the_two_helper_tasks():
    """No call is repeated on the caller's behalf: the retry rules and the never-retried list are untouched."""
    source = open(mcp_client.__file__, encoding="utf-8").read()
    assert "attempts = 1 if name in NEVER_RETRIED else 1 + READ_RETRIES" in source
    assert mcp_client.RECONNECT_FIRST_SECONDS == 5.0 and mcp_client.RECONNECT_CAP_SECONDS == 900.0
