"""2.14.0: findings of the third independent review."""
import json
import threading
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest

from meowth import adopted, runner
from meowth.util import parse_ts

DAY1 = "2026-01-05T15:00:00+00:00"


def later(**kw):
    return (parse_ts(DAY1) + timedelta(**kw)).isoformat()


def moved_in(live_world):
    world = live_world(adopt_transfers=True)
    world.fake.prices["ZZZZ"], world.fake.holdings["ZZZZ"] = 25.0, 3.0
    return world


@pytest.mark.parametrize("damage", [None, b"", b"{", b"[]", b"\0" * 40, b'{"adopted": {}, "pending": {}}'])
def test_a_damaged_or_missing_file_never_sells_shares_that_were_moved_in(live_world, damage):
    world = moved_in(live_world)
    world.engine.check_books(DAY1)
    file = adopted.path(world.home)
    file.unlink() if damage is None else file.write_bytes(damage)
    plan = world.engine.plan_rebalance()
    assert plan and not [o for o in plan if o["symbol"] == "ZZZZ"]
    assert world.engine.check_books(later(minutes=1)) == []
    assert adopted.symbols(world.home) == ("ZZZZ",)  # written again from the books
    assert json.loads(file.read_text(encoding="utf-8"))["adopted"]["ZZZZ"]["quantity"] == 3.0


def test_shares_that_are_gone_are_not_brought_back(live_world):
    world = moved_in(live_world)
    world.engine.check_books(DAY1)
    world.ledger.record_fill("ZZZZ", "sell", 3.0, 25.0, 0.0, "gone", ts=DAY1)
    assert adopted.in_books(world.ledger) == {}


def test_a_file_that_cannot_be_written_for_a_moment_is_no_alarm_but_does_not_stay_quiet(live_world, monkeypatch):
    world = moved_in(live_world)

    def refuse(*_a, **_k):
        raise PermissionError(13, "in use")

    with monkeypatch.context() as held:
        held.setattr(adopted, "atomic_write_json", refuse)
        assert world.engine.check_books(DAY1) == [] and not world.engine.needs_attention()
        assert world.engine.check_books(later(minutes=30)) == []
        said = world.engine.check_books(later(hours=2))
        assert len(said) == 1 and adopted.FILE_NAME in said[0] and world.engine.needs_attention()
    assert world.engine.check_books(later(hours=3)) == [] and not world.engine.needs_attention()
    assert world.ledger.positions()["ZZZZ"]["quantity"] == 3.0


def test_a_failed_booking_keeps_the_days_of_grace(live_world, monkeypatch):
    world = moved_in(live_world)
    del world.fake.prices["ZZZZ"]
    assert world.engine.check_books(DAY1) == []
    world.fake.prices["ZZZZ"] = 25.0

    def refuse(*_a, **_k):
        raise ValueError("no")

    with monkeypatch.context() as held:
        held.setattr(world.ledger, "record_deposit", refuse)
        assert world.engine.check_books(later(hours=1)) == []
    assert adopted.load(world.home)["pending"]["ZZZZ"] == DAY1
    assert world.engine.check_books(later(hours=2)) == [] and adopted.load(world.home)["pending"] == {}


def test_a_request_seen_too_late_is_told_so(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "carry_out", lambda *a, **k: pytest.fail("too late to be done"))
    paths = SimpleNamespace(requests=tmp_path / "requests")
    paths.requests.mkdir()
    loop = runner.Loop.__new__(runner.Loop)
    loop.runtime = SimpleNamespace(paths=paths, ledger=SimpleNamespace(log=lambda *a, **k: None))
    loop._attempt_at = None
    real = runner.utc_now
    heard = []
    asker = threading.Thread(target=lambda: heard.append(runner.hand_over(paths, "liquidate", "SPY", 0.6)))
    asker.start()
    end = time.monotonic() + 0.5
    while not list(paths.requests.glob("*.json")) and time.monotonic() < end:
        time.sleep(0.01)
    monkeypatch.setattr(runner, "utc_now", lambda: real() + timedelta(seconds=2))  # the loop looks after the time limit
    loop.requests(real())
    asker.join()
    assert heard[0]["ok"] is False and "unfinished" not in heard[0] and "nothing was done" in heard[0]["message"]


def refuse(*_a, **_k):
    raise PermissionError(13, "in use")


def test_a_refused_write_while_waiting_for_a_price_stops_nothing(live_world, monkeypatch):
    world = moved_in(live_world)
    del world.fake.prices["ZZZZ"]
    with monkeypatch.context() as held:
        held.setattr(adopted, "atomic_write_json", refuse)
        world.engine.check_books(DAY1)  # raised PermissionError before 2.15.1, and with it the rebalance
        adopted.clear_pending(world.home, "ZZZZ")
    assert world.engine.check_books(later(hours=1)) == [] and not world.engine.needs_attention()


def test_the_hour_starts_again_after_an_open_order_and_for_shares_moved_in_anew(live_world, monkeypatch):
    world = moved_in(live_world)
    with monkeypatch.context() as held:
        held.setattr(adopted, "atomic_write_json", refuse)
        assert world.engine.check_books(DAY1) == []
        order = {"ref_id": "r", "status": "submitted", "first_ts": DAY1, "ts": DAY1, "data": {"symbol": "SPY", "side": "buy", "order_id": "o"}}
        held.setattr(world.ledger, "open_orders", lambda: [order])
        held.setattr(world.engine, "_is_stale", lambda *_a: False)
        assert world.engine.check_books(later(hours=2)) == []
        held.setattr(world.ledger, "open_orders", lambda: [])
        assert world.engine.check_books(later(hours=2, minutes=1)) == []
        del world.fake.holdings["ZZZZ"]  # moved out again
        assert world.engine.check_books(later(hours=3)) == []
        world.fake.holdings["ZZZZ"] = 3.0
        assert world.engine.check_books(later(days=20)) == []
    assert world.engine.check_books(later(days=20, minutes=1)) == [] and world.ledger.positions()["ZZZZ"]["quantity"] == 3.0


def test_the_note_is_written_again_also_when_the_running_program_already_knows_the_symbol(live_world):
    import dataclasses

    world = moved_in(live_world)
    world.engine.check_books(DAY1)
    world.engine.cfg = dataclasses.replace(world.engine.cfg, allowlist=(*world.engine.cfg.allowlist, "ZZZZ"))  # as after a restart
    adopted.path(world.home).unlink()
    world.engine.check_books(later(minutes=1))
    assert adopted.symbols(world.home) == ("ZZZZ",)
