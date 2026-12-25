"""2.10.0: findings of the second independent review."""
import json
import threading
import time
from types import SimpleNamespace

import pytest

from meowth import adopted, runner
from meowth.mcp_client import _FileTokenStorage

DAY1 = "2026-01-05T15:00:00+00:00"


def busy(*_a, **_k):
    raise PermissionError(13, "in use")


@pytest.mark.parametrize("when", ["never", "while it is taken in", "while the plan is made"])
def test_a_busy_file_never_sells_shares_that_were_moved_in(live_world, monkeypatch, when):
    world = live_world(adopt_transfers=True)
    world.fake.prices["ZZZZ"], world.fake.holdings["ZZZZ"] = 25.0, 3.0
    with monkeypatch.context() as held:
        if when == "while it is taken in":
            held.setattr(adopted, "read_text_with_retry", busy)
        world.engine.check_books(DAY1)
        if when == "while it is taken in":  # not booked without its note
            assert "ZZZZ" not in world.ledger.positions()
    assert world.engine.check_books(DAY1) == [] and not world.engine.needs_attention()
    assert adopted.symbols(world.home) == ("ZZZZ",) and world.ledger.positions()["ZZZZ"]["quantity"] == 3.0
    with monkeypatch.context() as held:
        if when == "while the plan is made":
            held.setattr(adopted, "read_text_with_retry", busy)
        assert not [o for o in world.engine.rebalance(DAY1) if o["symbol"] == "ZZZZ"]
    results = world.engine.rebalance(DAY1)
    assert not [o for o in results if o["symbol"] == "ZZZZ"]
    if when == "while the plan is made":
        assert results  # the month was not closed by the busy file: the plan is made on the next try


def test_shares_that_cannot_be_booked_leave_no_note(live_world, monkeypatch):
    world = live_world(adopt_transfers=True)
    world.fake.prices["ZZZZ"], world.fake.holdings["ZZZZ"] = 25.0, 3.0

    def refuse(*_a, **_k):
        raise ValueError("no")

    monkeypatch.setattr(world.ledger, "record_deposit", refuse)
    world.engine.check_books(DAY1)
    assert adopted.symbols(world.home) == ()  # a symbol Meowth does not hold must not come onto the list


def test_a_new_process_keeps_the_registration_even_when_its_first_save_meets_a_busy_file(tmp_path, monkeypatch):
    from meowth import mcp_client

    path = tmp_path / "mcp_auth.json"
    path.write_text(json.dumps({"tokens": {"x": "old"}, "client_info": {"y": 1}}), encoding="utf-8")
    store = _FileTokenStorage(path)
    monkeypatch.setattr(mcp_client, "read_text_with_retry", busy)
    store._write("tokens", {"x": "new"})
    assert json.loads(path.read_text(encoding="utf-8")) == {"tokens": {"x": "new"}, "client_info": {"y": 1}}


def test_a_command_that_was_taken_but_is_not_finished_is_not_called_withdrawn(tmp_path, monkeypatch):
    done = []

    def slow(_runtime, command, symbol, _now, **_details):
        time.sleep(1.2)
        done.append((command, symbol))
        return {"ok": True, "results": [], "message": "sold"}

    monkeypatch.setattr(runner, "carry_out", slow)
    paths = SimpleNamespace(requests=tmp_path / "requests")
    paths.requests.mkdir()
    loop = runner.Loop.__new__(runner.Loop)
    loop.runtime = SimpleNamespace(paths=paths, ledger=SimpleNamespace(log=lambda *a, **k: None))
    loop._attempt_at = None
    heard = []
    asker = threading.Thread(target=lambda: heard.append(runner.hand_over(paths, "liquidate", "SPY", 0.8)))
    asker.start()
    end = time.monotonic() + 0.7
    while not list(paths.requests.glob("*.json")) and time.monotonic() < end:
        time.sleep(0.01)
    loop.requests(runner.utc_now())
    asker.join()
    assert done == [("liquidate", "SPY")] and heard[0]["ok"] is False and heard[0]["unfinished"]
    assert "Do not ask again" in heard[0]["message"]
