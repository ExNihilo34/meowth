"""Round 2 (review findings G3-G9, G11, G13): the loop, the price history, owner commands and messages."""

import json
import threading
import time
import uuid
from datetime import timedelta

import pytest

import meowth
from meowth import runner
from meowth.__main__ import main
from meowth.app import HistorySource, build_runtime, ensure_home
from meowth.config import load_config
from meowth.data import PriceBook, PriceError
from meowth.ledger import Ledger
from meowth.util import utc_now

try:  # works with every pytest import mode
    from .conftest import LIVE_PRICES, SlowRobinhood
    from .test_app_loop import Clock, CountingReader, cli, live_runtime, month_history, practice_home_with_positions, utc
except ImportError:
    from conftest import LIVE_PRICES, SlowRobinhood
    from test_app_loop import Clock, CountingReader, cli, live_runtime, month_history, practice_home_with_positions, utc

REF = "0123abcd-0000-4000-8000-000000000001"


def live_loop(tmp_path, monkeypatch, now, fake=None):
    fake = fake or SlowRobinhood(LIVE_PRICES)
    if not fake.history:
        fake.history = month_history(now)
    runtime, _connection = live_runtime(tmp_path, monkeypatch, fake)
    clock = Clock(now, monkeypatch)
    monkeypatch.setattr(runtime.engine, "market_open", lambda: True)
    runtime.history.clock = clock
    return runtime, fake, clock, runner.Loop(runtime, clock=clock)


def practice_loop(tmp_path, monkeypatch, config, now):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    home = tmp_path / "home"
    ensure_home(home)
    (home / "config.toml").write_text(config, encoding="utf-8")
    runtime = build_runtime(home)
    clock = Clock(now, monkeypatch)
    return runtime, clock, runner.Loop(runtime, clock=clock)


def month_rows(runtime, status):
    return [row for row in runtime.ledger.activity(kind="rebalance") if row["data"].get("status") == status]


# ---------------------------------------------------------------- G3: the month is done by one test only


def test_month_is_not_done_when_the_review_refuses_every_order(tmp_path, monkeypatch):
    runtime, fake, clock, loop = live_loop(tmp_path, monkeypatch, utc(2026, 11, 2, 15, 0))
    try:
        fake.review = {"order_checks": [{"message": "trading is restricted"}]}
        loop.tick()
        assert fake.placed() == [] and loop.done_month() is None
        assert "not finished" in runtime.notices[0] and "review" in runtime.notices[0]
        fake.review = {"order_checks": []}
        clock.advance(86400, utc(2026, 11, 3, 15, 0))   # tried again on the next trading day
        fake.now = clock.now.isoformat()
        loop.tick()
        assert fake.dollars_placed() == 300.0 and loop.done_month() is None  # sent, not filled: still not done
        fake.fill()
        clock.advance(400)
        loop.tick()
        assert loop.done_month() == "2026-11" and len(runtime.ledger.positions()) == 3
    finally:
        runtime.close()


def test_a_month_in_which_the_owner_denied_an_order_still_finishes(tmp_path, monkeypatch):
    runtime, clock, loop = practice_loop(tmp_path, monkeypatch, "", utc(2026, 11, 2, 15, 0))
    try:
        loop.tick()
        first, *others = runtime.approvals.pending(clock.now.isoformat())
        runtime.approvals.deny(first["id"], by="owner", now=clock.now.isoformat())
        for item in others:
            runtime.approvals.approve(item["id"], by="owner", now=clock.now.isoformat())
        clock.advance(5)
        loop.tick()
        assert len(runtime.ledger.positions()) == 2 and loop.done_month() == "2026-11" and runtime.notices == []
    finally:
        runtime.close()


def test_month_is_not_done_after_a_skipped_attempt(tmp_path, monkeypatch):
    runtime, fake, clock, loop = live_loop(tmp_path, monkeypatch, utc(2026, 11, 2, 15, 0))
    try:
        fake.fail.add("get_accounts")           # the account check cannot be read: the attempt does nothing
        runtime.engine.recheck_gate()
        loop.tick()
        assert fake.placed() == [] and loop.done_month() is None and month_rows(runtime, "done") == []
        fake.fail.clear()
        runtime.engine.recheck_gate()
        clock.advance(400)
        loop.tick()
        assert fake.dollars_placed() == 300.0 and loop.done_month() is None
    finally:
        runtime.close()


def test_orders_cancelled_at_the_broker_are_planned_again(tmp_path, monkeypatch):
    runtime, fake, clock, loop = live_loop(tmp_path, monkeypatch, utc(2026, 11, 2, 15, 0))
    try:
        loop.tick()
        assert len(fake.placed()) == 3
        for order in fake.orders:
            fake.cancel(order)                  # the owner cancels all three in the Robinhood app
        clock.advance(400)
        loop.tick()
        assert runtime.ledger.open_orders() == [] and runtime.ledger.positions() == {}
        assert loop.done_month() is None        # nothing was bought: the month is not finished
        clock.advance(86400, utc(2026, 11, 3, 15, 0))
        fake.now = clock.now.isoformat()
        loop.tick()
        assert len(fake.placed()) == 6          # planned and sent again the next day
        fake.fill()
        clock.advance(400)
        loop.tick()
        assert loop.done_month() == "2026-11" and len(runtime.ledger.positions()) == 3
    finally:
        runtime.close()


# ---------------------------------------------------------------- G5 / G11: the price history must be whole, one source a month


def test_a_gap_in_one_funds_history_means_no_rebalance_and_no_sell(tmp_path, monkeypatch):
    now = utc(2026, 11, 2, 15, 0)
    fake = SlowRobinhood(LIVE_PRICES)
    fake.history = month_history(now)
    fake.holdings["SPY"] = 0.75
    runtime, fake, clock, loop = live_loop(tmp_path, monkeypatch, now, fake)
    try:
        runtime.ledger.record_deposit(300.0, "seed")
        runtime.ledger.record_fill("SPY", "buy", 0.75, 400.0, 0.0, "seed-spy")
        del fake.history["SPY"][8]              # one month of the held fund is missing
        loop.tick()
        assert fake.placed() == [] and runtime.approvals.pending(clock.now.isoformat()) == []  # no sell, no request
        note = runtime.notices[0]
        assert "SPY" in note and "2026 is missing" in note and "no order placed" in note
        clock.advance(700)
        loop.tick()
        waiting = [row for row in runtime.ledger.activity(kind="rebalance") if row["data"].get("status") == "waiting"]
        assert len(waiting) == 1 and loop.done_month() is None  # one warning, not one per try
    finally:
        runtime.close()


def test_history_source_names_the_fund_and_the_missing_month(monkeypatch):
    now = utc(2026, 12, 1, 15, 0)
    clock = Clock(now, monkeypatch)
    history = month_history(now)
    history["TLT"] = history["TLT"][:-1]
    source = HistorySource(PriceBook(), CountingReader(history), tuple(LIVE_PRICES), live=True, clock=clock)
    with pytest.raises(PriceError, match="TLT is not complete .November 2026 is missing"):
        source.closes()
    with pytest.raises(PriceError, match="TLT"):
        source.closes()                          # asked again within the request limit: the same answer, no fallback
    note = source.info()["note"]
    assert "TLT" in note and "Nothing is traded" in note and "bundled" not in note
    with pytest.raises(PriceError, match="NOPE"):
        HistorySource(PriceBook(), None, ("SPY", "NOPE"), live=False, clock=clock).closes()  # the bundled file too


def test_the_price_source_is_fixed_for_the_month_once_an_order_was_requested(tmp_path, monkeypatch):
    now = utc(2026, 11, 2, 15, 0)
    clock = Clock(now, monkeypatch)
    ledger = Ledger(tmp_path / "ledger.db")
    try:
        reader = CountingReader(month_history(now))
        reader.fail = True                       # Robinhood's history cannot be read at 10:00
        source = HistorySource(PriceBook(), reader, tuple(LIVE_PRICES), live=True, clock=clock, ledger=ledger)
        bundled = source.closes()
        assert source.pinned("2026-11") is None
        source.pin()                             # the first order of the month was requested on these prices
        assert source.pinned("2026-11") == "bundled" and len(ledger.activity(kind="prices")) == 1
        reader.fail = False
        clock.advance(700)                       # ten minutes later the broker history could be read
        assert source.closes() == bundled and "fixed for the month" in source.info()["note"]
        source.pin()
        assert len(ledger.activity(kind="prices")) == 1  # recorded once
        restarted = HistorySource(PriceBook(), reader, tuple(LIVE_PRICES), live=True, clock=clock, ledger=ledger)
        assert restarted.pinned("2026-11") == "bundled" and restarted.closes() == bundled  # also after a restart
        clock.advance(700, utc(2026, 12, 1, 15, 0))
        reader.history = month_history(clock.now)
        assert source.closes() != bundled and source.info()["source"] == "broker"  # a new month chooses again
    finally:
        ledger.close()


# ---------------------------------------------------------------- G6: an owner liquidation ends the month


def test_liquidation_ends_the_month_and_a_manual_rebalance_reopens_it(tmp_path, monkeypatch):
    config = "approval_threshold_usd = 1000000.0\nmax_orders_per_day = 2\n"
    runtime, clock, loop = practice_loop(tmp_path, monkeypatch, config, utc(2026, 11, 2, 15, 0))
    try:
        loop.tick()
        assert len(runtime.ledger.positions()) == 2 and loop.done_month() is None  # the third buy waits for tomorrow
        sold = runner.carry_out(runtime, "liquidate", now=clock.now)
        assert sold["ok"] and runtime.ledger.positions() == {}
        (ended,) = month_rows(runtime, "ended")
        assert "python -m meowth rebalance" in ended["message"] and "buys nothing more" in ended["message"]
        for moment in (utc(2026, 11, 3, 15, 0), utc(2026, 11, 4, 15, 0)):
            clock.advance(86400, moment)
            loop.tick()
        assert runtime.ledger.positions() == {} and loop.done_month() == "2026-11"  # nothing is bought back
        assert "python -m meowth rebalance" in runtime.notices[0]
        assert len(month_rows(runtime, "ended")) == 1
        again = runner.carry_out(runtime, "rebalance", now=clock.now)   # the owner starts the month again
        assert again["ok"] and len(runtime.ledger.positions()) == 2 and len(month_rows(runtime, "reopened")) == 1
        assert loop.done_month() is None
        clock.advance(86400, utc(2026, 11, 5, 15, 0))
        loop.tick()                                                      # the loop carries the reopened month to the end
        assert len(runtime.ledger.positions()) == 3 and loop.done_month() == "2026-11"
        assert not any("liquidated" in note for note in runtime.notices)
    finally:
        runtime.close()


def test_a_yes_to_an_order_of_an_ended_month_is_voided_with_a_message(tmp_path, monkeypatch):
    runtime, clock, loop = practice_loop(tmp_path, monkeypatch, "", utc(2026, 11, 2, 15, 0))
    try:
        loop.tick()
        pending = runtime.approvals.pending(clock.now.isoformat())
        assert len(pending) == 3
        runner.end_month(runtime, clock.now)     # what a liquidation does
        runtime.approvals.approve(pending[0]["id"], by="owner", now=clock.now.isoformat())
        clock.advance(60)
        loop.tick()
        assert runtime.ledger.positions() == {} and runtime.engine.approved_waiting() == []
        voided = [row for row in runtime.ledger.activity(kind="approval") if row["data"].get("void")]
        assert len(voided) == 1 and "ended when you liquidated" in voided[0]["message"]
    finally:
        runtime.close()


def test_a_liquidation_from_the_dashboard_ends_the_month_at_the_next_tick(tmp_path, monkeypatch):
    from meowth.dashboard import DashboardApp

    config = "approval_threshold_usd = 1000000.0\nmax_orders_per_day = 2\n"
    runtime, clock, loop = practice_loop(tmp_path, monkeypatch, config, utc(2026, 11, 2, 15, 0))
    try:
        loop.tick()
        assert len(runtime.ledger.positions()) == 2 and loop.done_month() is None
        token = "t" * 43
        app = DashboardApp(runtime.engine, runtime.ledger, runtime.approvals, token, 8787)
        headers = {"Host": "127.0.0.1:8787", "Authorization": f"Bearer {token}", "Content-Type": "application/json",
                   "Origin": "http://127.0.0.1:8787"}

        def post(path, payload):
            status, _headers, body = app.handle("POST", path, headers, json.dumps(payload).encode("utf-8"))
            return status, json.loads(body)

        code = post("/api/liquidate", {"symbol": "TLT"})[1]["confirm_code"]     # not held: nothing is sold
        post("/api/liquidate/confirm", {"confirm_code": code})
        clock.advance(5)
        loop.tick()
        assert month_rows(runtime, "ended") == []
        held = sorted(runtime.ledger.positions())[0]
        code = post("/api/liquidate", {"symbol": held})[1]["confirm_code"]      # one fund is enough
        assert post("/api/liquidate/confirm", {"confirm_code": code})[0] == 200
        clock.advance(5)
        loop.tick()                                                            # the loop reads it from the ledger
        assert len(month_rows(runtime, "ended")) == 1 and "python -m meowth rebalance" in runtime.notices[0]
        clock.advance(86400, utc(2026, 11, 3, 15, 0))
        loop.tick()
        assert len(runtime.ledger.positions()) == 1 and len(month_rows(runtime, "ended")) == 1  # nothing bought back
        restarted = runner.Loop(runtime, clock=clock)                          # a restart does not end or reopen anything
        restarted.tick()
        assert len(runtime.ledger.positions()) == 1 and len(month_rows(runtime, "ended")) == 1
    finally:
        runtime.close()


# ---------------------------------------------------------------- G8: approvals outside the monthly run, Stop, wording


def test_an_approved_request_from_a_manual_rebalance_is_carried_out_by_the_loop(tmp_path, monkeypatch):
    runtime, clock, loop = practice_loop(tmp_path, monkeypatch, "", utc(2026, 11, 2, 15, 0))
    try:
        loop.tick()
        for item in runtime.approvals.pending(clock.now.isoformat()):
            runtime.approvals.approve(item["id"], by="owner", now=clock.now.isoformat())
        clock.advance(5)
        loop.tick()
        assert loop.done_month() == "2026-11" and len(runtime.ledger.positions()) == 3
        name, held = sorted(runtime.ledger.positions().items())[0]
        runtime.ledger.record_fill(name, "sell", held["quantity"], held["avg_cost"], 0.0, "sold-elsewhere")  # holdings change
        clock.advance(86400, utc(2026, 11, 3, 15, 30))
        asked = runner.carry_out(runtime, "rebalance", now=clock.now)   # a manual rebalance asks for approval
        assert [item["status"] for item in asked["results"]] == ["pending_approval"] and loop.done_month() is None
        (request,) = runtime.approvals.pending(clock.now.isoformat())
        runtime.approvals.approve(request["id"], by="owner", now=clock.now.isoformat())
        clock.advance(5)
        loop.tick()                               # not left "approved and unused"
        assert len(runtime.ledger.positions()) == 3 and runtime.engine.approved_waiting() == []
        assert loop.done_month() == "2026-11"
    finally:
        runtime.close()


def test_the_loop_voids_buy_approvals_while_stop_is_on(tmp_path, monkeypatch):
    runtime, clock, loop = practice_loop(tmp_path, monkeypatch, "", utc(2026, 11, 2, 15, 0))
    try:
        loop.tick()
        for item in runtime.approvals.pending(clock.now.isoformat()):
            runtime.approvals.approve(item["id"], by="owner", now=clock.now.isoformat())
        runtime.engine.stop_file.write_text("stop", encoding="utf-8")
        clock.advance(1, utc(2026, 11, 3, 3, 0))  # outside the trading window: no rebalance attempt
        loop.tick()
        assert runtime.engine.approved_waiting() == [] and runtime.ledger.positions() == {}
        runtime.engine.stop_file.unlink()
        clock.advance(43200, utc(2026, 11, 3, 15, 0))
        loop.tick()
        assert runtime.ledger.positions() == {} and len(runtime.approvals.pending(clock.now.isoformat())) == 3
    finally:
        runtime.close()


def test_state_and_command_line_say_until_when_a_yes_is_good(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    home = tmp_path / "home"
    assert main(["rebalance", "--home", str(home)]) == 0   # every order needs a yes by default
    out = capsys.readouterr().out
    assert "wait for your approval" in out and "good until" in out and "next trading window" in out
    runtime = build_runtime(home)
    try:
        window = runtime.engine.status()["approval_window"]
        assert set(window) == {"open_now", "next_open", "good_until"} and window["next_open"] < window["good_until"]
    finally:
        runtime.close()
    script = (runner.Path(meowth.__file__).parent / "static" / "app.js").read_text(encoding="utf-8")
    assert "Your yes is good until" in script and "A yes given now is good until" in script
    assert "settle_command" in script and "waiting_for" in script


# ---------------------------------------------------------------- G4: the orders and settle commands


def home_with_a_stuck_order(tmp_path, monkeypatch=None):
    if monkeypatch is not None:  # really record: without the dry-run flags the sandbox sets
        monkeypatch.delenv("DRY_RUN", raising=False)
        monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    home = tmp_path / "home"
    paths = ensure_home(home)
    book = Ledger(paths.ledger("practice"))
    book.update_order(REF, "not_found", ts="2026-11-02T15:00:00+00:00", symbol="SPY", side="buy", notional_usd=100.0, resends=2)
    book.close()
    return home


def test_orders_command_lists_open_entries_with_the_settle_command(tmp_path, capsys):
    home = home_with_a_stuck_order(tmp_path)
    assert main(["orders", "--home", str(home)]) == 0
    out = capsys.readouterr().out
    for needed in ("ref 0123abcd", "SPY", "buy", "$100.00", "state: not_found", "first sent:", "order id: none yet",
                   "Check the Robinhood app first, then run ONE of", "--ref 0123abcd --cancelled ",
                   "--ref 0123abcd --filled --quantity Q --price P", "add --yes only after reading the preview"):
        assert needed in out, needed
    assert "--cancelled --yes" not in out
    empty = tmp_path / "empty"
    assert main(["orders", "--home", str(empty)]) == 0 and "No open orders" in capsys.readouterr().out


def test_settle_command_prints_first_and_records_only_with_yes(tmp_path, capsys, monkeypatch):
    home = home_with_a_stuck_order(tmp_path)
    monkeypatch.setenv("DRY_RUN", "1")
    assert main(["settle", "--home", str(home), "--ref", "0123abcd", "--cancelled", "--yes"]) == 0
    assert "Dry run is on, so nothing was recorded" in capsys.readouterr().out
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    assert main(["settle", "--home", str(home), "--ref", "0123abcd"]) == 2            # cancelled or filled?
    assert main(["settle", "--home", str(home), "--ref", "0123abcd", "--cancelled", "--filled"]) == 2
    capsys.readouterr()
    assert main(["settle", "--home", str(home), "--ref", "0123abcd", "--cancelled"]) == 0
    assert "Would record" in capsys.readouterr().out
    assert main(["settle", "--home", str(home), "--ref", "0123abcd", "--filled", "--quantity", "0.25", "--yes"]) == 1
    assert "--price" in capsys.readouterr().out
    assert main(["settle", "--home", str(home), "--ref", "ffffffff", "--cancelled", "--yes"]) == 1
    assert "no open order" in capsys.readouterr().out
    book = Ledger(home / "data" / "ledger.db")
    assert len(book.open_orders()) == 1 and book.activity(kind="settle") == []
    book.close()
    args = ["settle", "--home", str(home), "--ref", "0123abcd", "--filled", "--quantity", "0.25", "--price", "400", "--yes"]
    assert main(args) == 0 and "Recorded for order 0123abcd" in capsys.readouterr().out
    book = Ledger(home / "data" / "ledger.db")
    assert book.open_orders() == [] and book.positions()["SPY"]["quantity"] == 0.25
    assert "settled by owner" in book.activity(kind="settle")[0]["message"]
    book.close()


def test_settle_goes_through_the_running_process(tmp_path, monkeypatch):
    home = home_with_a_stuck_order(tmp_path, monkeypatch)
    runtime = build_runtime(home)
    try:
        loop = runner.Loop(runtime, clock=utc_now)
        answers = []
        ask = lambda: answers.append(runner.hand_over(runtime.paths, "settle", None, wait_seconds=10, ref="0123abcd",
                                                      filled=False, confirm=True))
        asker = threading.Thread(target=ask)
        asker.start()
        deadline = time.monotonic() + 5
        while not list(runtime.paths.requests.glob("*.json")) and time.monotonic() < deadline:
            time.sleep(0.01)
        loop.requests(loop.clock())
        asker.join(timeout=10)
        assert answers[0]["ok"] is True and "Recorded" in answers[0]["message"]
        assert runtime.ledger.open_orders() == [] and list(runtime.paths.requests.iterdir()) == []
    finally:
        runtime.close()


# ---------------------------------------------------------------- G9: hand-over request files


def leave_request(paths, name, asked, **fields):
    paths.requests.mkdir(parents=True, exist_ok=True)
    body = {"command": "liquidate", "symbol": None, "asked": asked.isoformat(), "details": {}, **fields}
    (paths.requests / name).write_text(json.dumps(body), encoding="utf-8")


def test_old_future_and_misnamed_requests_are_removed_and_never_carried_out(tmp_path, monkeypatch):
    home = practice_home_with_positions(tmp_path, monkeypatch)
    runtime = build_runtime(home)
    try:
        paths, loop = runtime.paths, runner.Loop(runtime, clock=utc_now)
        leave_request(paths, f"{uuid.uuid4().hex}.json", utc_now() - timedelta(days=80))
        leave_request(paths, f"{uuid.uuid4().hex}.json", utc_now() - timedelta(seconds=150))
        leave_request(paths, f"{uuid.uuid4().hex}.json", utc_now() + timedelta(minutes=5))
        leave_request(paths, f"{uuid.uuid4().hex}.json", utc_now() - timedelta(seconds=30), wait=10)  # the asker gave up
        leave_request(paths, "planted.json", utc_now(), id="../../planted")
        leave_request(paths, f"{uuid.uuid4().hex}.json", utc_now(), command="format-disk")
        loop.requests(loop.clock())
        assert len(runtime.ledger.positions()) == 3            # nothing was sold
        assert list(paths.requests.iterdir()) == []            # every file removed, no answer written
        assert not list(home.rglob("planted*"))
        assert len(runtime.ledger.activity(kind="request")) == 5  # the misnamed file is not even mentioned
        fresh = f"{uuid.uuid4().hex}.json"
        leave_request(paths, fresh, utc_now(), symbol="SPY", id="../../planted")
        loop.requests(loop.clock())
        assert "SPY" not in runtime.ledger.positions()
        assert [path.name for path in paths.requests.iterdir()] == [fresh.replace(".json", ".result.json")]
        assert not list(home.rglob("planted*"))
    finally:
        runtime.close()


# ---------------------------------------------------------------- G7: restart helper


def test_running_command_tells_a_dead_process_from_a_live_one(tmp_path, capsys):
    home = tmp_path / "home"
    paths = ensure_home(home)
    paths.pid.write_text("99999", encoding="utf-8")            # left behind by a crash or a closed window
    assert main(["running", "--home", str(home)]) == 1 and not paths.pid.exists()
    assert "No Meowth is running" in capsys.readouterr().out
    lock = runner.HomeLock(paths.lock)
    assert lock.acquire()
    try:
        paths.pid.write_text("99999", encoding="utf-8")
        meowth.heartbeat.write_once(paths.health, meowth.__version__)
        assert main(["running", "--home", str(home)]) == 0 and paths.pid.exists()
        assert "is running" in capsys.readouterr().out
        paths.health.write_text(json.dumps({"ts": (utc_now() - timedelta(minutes=4)).isoformat()}), encoding="utf-8")
        assert main(["running", "--home", str(home)]) == 0     # the lock is held: never a second copy
        assert "stuck" in capsys.readouterr().out
    finally:
        lock.release()


# ---------------------------------------------------------------- G13: messages


def test_config_errors_name_the_file_and_the_right_setting(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("pot_cap_usd = -5.0\ncore_weight = 0.0\n", encoding="utf-8")
    with pytest.raises(ValueError) as caught:
        load_config(path)
    text = str(caught.value)
    assert text.startswith("config.toml: ") and "pot_cap_usd" in text and "core_weight:" not in text
    path.write_text('nonsense_key = 1\n', encoding="utf-8")
    with pytest.raises(ValueError, match="config.toml"):
        load_config(path)
    path.write_text('core_weight = "half"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="config.toml: core_weight"):
        load_config(path)


def test_expected_errors_print_one_sentence_and_no_traceback(tmp_path):
    home = tmp_path / "home"
    ensure_home(home)
    (home / "config.toml").write_text("pot_cap_usd = -5.0\n", encoding="utf-8")
    for command in ("status", "run", "orders"):
        result = cli(command, "--home", str(home))
        shown = result.stdout + result.stderr
        assert result.returncode == 1 and "config.toml" in result.stdout and "pot_cap_usd" in result.stdout, shown
        assert "Traceback" not in shown and 'File "' not in shown, shown
    assert "Traceback" in (home / "logs" / "meowth.log").read_text(encoding="utf-8")  # the log keeps the details


def test_status_on_a_live_home_does_not_say_paused(tmp_path):
    home = tmp_path / "home"
    paths = ensure_home(home)
    (home / "config.toml").write_text('mode = "live"\n', encoding="utf-8")
    (home / "LIVE_OK").write_text("ok", encoding="utf-8")
    paths.doctor_marker.write_text(json.dumps({"version": meowth.__version__, "passed": True}), encoding="utf-8")
    Ledger(paths.ledger("live")).close()
    result = cli("status", "--home", str(home), env_extra={"MEOWTH_ROBINHOOD_ACCOUNT": "ACC1"})
    assert result.returncode == 0, result.stdout + result.stderr
    assert "live (this command shows the saved books and does not contact Robinhood)" in result.stdout
    assert "PAUSED" not in result.stdout and "mode=live" in result.stdout
    (home / "LIVE_OK").unlink()                                  # a real reason is still shown as paused
    assert "PAUSED" in cli("status", "--home", str(home), env_extra={"MEOWTH_ROBINHOOD_ACCOUNT": "ACC1"}).stdout


# ---------------------------------------------------------------- K1: settle --force and --undo from the command line


def test_settle_undo_and_force_from_the_command_line(tmp_path, capsys, monkeypatch):
    home = home_with_a_stuck_order(tmp_path, monkeypatch)                   # a 100 USD buy of SPY
    base = ["settle", "--home", str(home), "--ref", "0123abcd"]
    assert main(base + ["--filled", "--quantity", "0.25", "--price", "4", "--yes"]) == 1   # 400 typed as 4
    out = capsys.readouterr().out
    assert "Nothing was recorded" in out and "does NOT fit" in out and "--force" in out
    assert main(base + ["--filled", "--quantity", "0.25", "--price", "4", "--force", "--yes"]) == 0
    assert "--undo" in capsys.readouterr().out
    assert main(base + ["--undo", "--cancelled"]) == 2
    assert main(base + ["--undo"]) == 0 and "Would undo" in capsys.readouterr().out
    book = Ledger(home / "data" / "ledger.db")
    assert book.positions()["SPY"]["quantity"] == 0.25 and book.open_orders() == []
    book.close()
    assert main(base + ["--undo", "--yes"]) == 0 and "open again" in capsys.readouterr().out
    book = Ledger(home / "data" / "ledger.db")
    assert book.positions() == {} and book.cash_usd() == 300.0 and len(book.open_orders()) == 1
    assert "Settlement undone by owner" in book.activity(kind="settle")[0]["message"]
    book.close()
    runtime = build_runtime(home)
    try:                                                                    # the running process takes the same words
        answer = runner.carry_out(runtime, "settle", ref="0123abcd", filled=True, quantity=0.25, price=400.0, confirm=True)
        assert answer["ok"] and runtime.ledger.positions()["SPY"]["quantity"] == 0.25
        assert runner.carry_out(runtime, "settle", ref="0123abcd", undo=True, confirm=True)["ok"]
        assert runtime.ledger.positions() == {}
    finally:
        runtime.close()


# ---------------------------------------------------------------- K3: a liquidation that lands inside a monthly attempt


def test_a_liquidation_landing_inside_the_monthly_attempt_is_not_followed_by_a_buy(tmp_path, monkeypatch):
    config = "approval_threshold_usd = 1000000.0\nmax_orders_per_day = 2\n"
    runtime, clock, loop = practice_loop(tmp_path, monkeypatch, config, utc(2026, 11, 2, 15, 0))
    try:
        loop.tick()
        assert len(runtime.ledger.positions()) == 2 and loop.done_month() is None
        engine, plan = runtime.engine, runtime.engine.plan_rebalance

        def plan_while_the_owner_liquidates():
            if not engine.liquidated_here:      # the dashboard thread sells everything after this tick's first checks
                engine.liquidated_here = True
                assert all(item["status"] == "filled" for item in engine.liquidate())
            return plan()

        engine.liquidated_here = False
        monkeypatch.setattr(engine, "plan_rebalance", plan_while_the_owner_liquidates)
        clock.advance(86400, utc(2026, 11, 3, 15, 0))                       # a new day: the daily limit is free again
        loop.tick()
        assert engine.liquidated_here and runtime.ledger.positions() == {}  # the attempt did not buy anything back
        assert runtime.ledger.orders_today("2026-11-03") == 0 or runtime.ledger.cash_usd() == pytest.approx(300.0, abs=1.0)
        assert len(month_rows(runtime, "ended")) == 1
        buys = [row for row in runtime.ledger.activity(kind="fill") if row["data"]["side"] == "buy"]
        assert len(buys) == 2                                               # only the two of the first day
    finally:
        runtime.close()


# ---------------------------------------------------------------- K4: fewer position reads while the month is stuck


def test_a_month_held_open_by_a_setting_reads_positions_once_per_half_hour(tmp_path, monkeypatch):
    now = utc(2026, 11, 2, 14, 30)                                          # 09:30 New York
    fake = SlowRobinhood(LIVE_PRICES)
    fake.history = month_history(now)
    first, _connection = live_runtime(tmp_path, monkeypatch, fake)
    first.close()
    home = tmp_path / "home"
    with (home / "config.toml").open("a", encoding="utf-8") as handle:
        handle.write("max_order_usd = 50.0\n")                              # every 100 USD buy is refused: an unreachable setting
    runtime = build_runtime(home, connect=True)
    try:
        clock = Clock(utc(2026, 11, 2, 15, 0), monkeypatch)
        monkeypatch.setattr(runtime.engine, "market_open", lambda: True)
        runtime.history.clock = clock
        loop = runner.Loop(runtime, clock=clock)
        reads = lambda: fake.names().count("get_equity_positions")
        loop.tick()
        assert loop.done_month() is None and "refused by a limit" in runtime.notices[0] and fake.placed() == []
        clock.advance(60)
        loop.tick()                                                         # nothing changed: from here on the slow pace
        start = reads()
        for _ in range(4):                                                  # 26 minutes of ticks
            clock.advance(390)
            loop.tick()
        assert reads() == start
        clock.advance(390)                                                  # past the half hour: one try, one read
        loop.tick()
        assert reads() == start + 1
        for _ in range(4):
            clock.advance(390)
            loop.tick()
        assert reads() == start + 1 and runtime.ledger.net_deposits_usd() == 300.0   # the cash sync still happened
    finally:
        runtime.close()
