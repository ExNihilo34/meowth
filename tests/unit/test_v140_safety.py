"""1.4.0: the halt switch, the first-real-order check, the broker-cash bound, the watchdog, and the
review answer's real shape. Broker behaviour comes from SlowRobinhood (conftest); nothing leaves the PC."""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from meowth import __main__ as cli
from meowth import heartbeat, runner, window
from meowth.broker import review_verdict
from meowth.util import read_text_with_retry
from meowth.commands import CommandHandler
from meowth.config import Config
from meowth.dashboard import DashboardApp
from meowth.engine import HALT_TEXT

DAY1 = "2026-11-02T15:00:00+00:00"   # a Monday inside the trading window
DAY2 = "2026-11-03T15:00:00+00:00"
SYMBOLS = ("AAA", "BBB", "CCC", "DDD")
TOKEN, PORT = "t" * 43, 8787


def statuses(results):
    return sorted(item["status"] for item in results)


# --------------------------------------------------------------------------- 1. halt


def test_halt_stops_every_practice_order_and_lifting_it_lets_them_go(make_engine, real_orders, approvals, ledger):
    engine = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA", approval_threshold_usd=1e9))
    assert engine.set_halt("test", "the owner (test)") is True and engine.halted()
    assert engine.set_halt("again", "someone") is False and "test" in engine.halt_reason()   # the first reason is kept
    assert engine.rebalance(DAY1) == [] and engine.last_skip == HALT_TEXT
    assert ledger.positions() == {} and approvals.pending(now=DAY1) == []
    assert engine.lift_halt("the owner (test)") is True and engine.lift_halt("again") is False
    assert statuses(engine.rebalance(DAY1)) == ["filled"] * 3


def test_halt_also_stops_sells_and_the_owners_own_liquidation(make_engine, real_orders, ledger):
    engine = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA", approval_threshold_usd=1e9))
    engine.rebalance(DAY1)
    held = dict(ledger.positions())
    assert len(held) == 3
    (engine.home / "STOP").write_text("stop", encoding="utf-8")   # Stop alone still lets the owner sell ...
    engine.set_halt("test", "the owner (test)")                   # ... the halt does not
    results = engine.liquidate()
    assert len(results) == 3 and {item["status"] for item in results} == {"refused"}
    assert {item["blocked_by"] for item in results} == {"halt"} and "not cancelled" in results[0]["reason"]
    assert ledger.positions() == held
    engine.lift_halt("the owner (test)")
    assert {item["status"] for item in engine.liquidate()} == {"filled"} and ledger.positions() == {}


def test_a_halt_set_while_an_order_is_being_checked_still_stops_it(make_engine, real_orders, monkeypatch, ledger):
    engine = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA", approval_threshold_usd=1e9))
    real_facts = engine._facts

    def facts_then_halt(*args, **kwargs):          # the halt lands after the first look, before the broker is asked
        engine.set_halt("pressed mid-check", "the owner (test)")
        return real_facts(*args, **kwargs)

    monkeypatch.setattr(engine, "_facts", facts_then_halt)
    order = {"symbol": "AAA", "side": "buy", "notional_usd": 50.0}
    outcome = engine._send(engine.broker, order, "ref-1", DAY1, 50.0, kind="rebalance")
    assert outcome["status"] == "refused" and outcome["blocked_by"] == "halt"
    assert ledger.order_state("ref-1") is None and ledger.positions() == {}   # not even a book entry was written


def test_live_halt_places_nothing_at_the_broker(live_world):
    world = live_world(threshold=1e9)
    world.engine.set_halt("test", "the owner (test)")
    assert world.engine.rebalance(DAY1) == []
    assert world.engine.liquidate() == [] and world.fake.placed() == []
    assert "review_equity_order" not in world.fake.names()


def test_status_and_dashboard_carry_the_halt(make_engine, real_orders, ledger, approvals):
    engine = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA"))
    app = DashboardApp(engine, ledger, approvals, TOKEN, PORT)
    headers = {"Host": f"127.0.0.1:{PORT}", "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}

    def post(path):
        status, _h, body = app.handle("POST", path, headers, b"{}")
        return status, json.loads(body)

    assert engine.status()["halted"] is False and engine.status()["halt_reason"] == ""
    assert post("/api/halt") == (200, {"ok": True, "halted": True})
    status = engine.status()
    assert status["halted"] is True and "dashboard" in status["halt_reason"]
    assert window.pill_state({"ok": True, "state": status}) == "halted"
    assert "HALTED" in window.Window._attention(status) and "not cancelled" in window.Window._attention(status)
    assert app.handle("GET", "/api/halt", headers, b"")[0] == 404          # a GET never changes anything
    assert app.handle("POST", "/api/halt", {**headers, "Authorization": "Bearer wrong"}, b"{}")[0] == 401
    assert engine.halted()
    assert post("/api/unhalt") == (200, {"ok": True, "halted": False}) and not engine.halted()
    kinds = [row["kind"] for row in ledger.activity(kind="halt")]
    assert kinds == ["halt", "halt"]


class Switches:
    def __init__(self):
        self.calls, self.halted = [], False

    def status(self):
        return {}

    def stop(self):
        self.calls.append("stop")

    def resume(self):
        self.calls.append("resume")

    def halt(self):
        self.calls.append("halt")
        self.halted = True
        return True

    def unhalt(self):
        self.calls.append("unhalt")
        was, self.halted = self.halted, False
        return was


@pytest.mark.parametrize("text, word", [
    ("!halt", "halt"), ("  !HALT now", "halt"), ("<@123> !halt", "halt"), ("meowth, !halt", "halt"),
    ("@Meowth: !unhalt", "unhalt"), ("!unhalt", "unhalt"),
    ("do not !halt", None), ("please !unhalt", None), ("!halting", None), ("halt", None), ("!unhalted", None),
    ("he said '!unhalt' yesterday", None), ("", None),
])
def test_halt_words_only_count_at_the_start(text, word):
    assert CommandHandler.halt_word(text) == word


def test_typed_halt_and_unhalt_call_the_switch_once_and_say_so():
    box = Switches()
    handler = CommandHandler(box.status, box.stop, box.resume, halt=box.halt, unhalt=box.unhalt)
    said = handler.handle("!halt")
    assert box.calls == ["halt"] and "HALTED" in said and "not cancelled" in said and "!unhalt" in said
    assert "Halt lifted" in handler.handle("<@1> !unhalt") and box.calls == ["halt", "unhalt"]
    assert "no halt to lift" in handler.handle("!unhalt")
    handler.handle("what does !unhalt do?")                       # not leading: help text, no switch
    assert box.calls == ["halt", "unhalt", "unhalt"]
    assert CommandHandler.find_command("!halt") is None            # the fleet's fixed command list is untouched
    old = CommandHandler(box.status, box.stop, box.resume)         # built the 1.3 way: says where the switch is
    assert "window" in old.handle("!halt") and box.calls == ["halt", "unhalt", "unhalt"]


def test_a_failing_halt_switch_is_reported_not_raised():
    def boom():
        raise OSError("disk")

    handler = CommandHandler(dict, lambda: None, lambda: None, halt=boom, unhalt=boom)
    assert "could not be reached" in handler.handle("!halt")


# --------------------------------------------------------------------------- 2. the first real order


def supervised(live_world, **kwargs):
    world = live_world(**kwargs)
    world.engine.supervised_live = True
    world.engine.market_open = lambda: True
    return world


def approve_all(world, now):
    for item in world.approvals.pending(now=now):
        world.approvals.approve(item["id"], by="owner", now=now)


def test_before_the_proof_every_real_order_asks_and_only_one_goes_out(live_world):
    world = supervised(live_world, threshold=1e9)      # hands-free is fully on in the settings ...
    first = world.engine.rebalance(DAY1)
    assert statuses(first) == ["pending_approval"] * 3 and world.fake.placed() == []   # ... and is ignored
    assert world.engine.status()["live_proof"] is False
    approve_all(world, DAY1)
    second = world.engine.rebalance(DAY1)
    assert statuses(second) == ["submitted", "waiting_for_check", "waiting_for_check"]
    assert len(world.fake.placed()) == 1
    assert len(world.engine.rebalance(DAY1)) == 3 and len(world.fake.placed()) == 1    # still one while it is open
    assert world.approvals.pending(now=DAY1) == []     # the two waiting approvals were kept, not used up or re-asked


def test_after_the_first_fill_checks_out_the_proof_is_written_and_the_rest_go(live_world):
    world = supervised(live_world, threshold=1e9)
    world.engine.rebalance(DAY1)
    approve_all(world, DAY1)
    world.engine.rebalance(DAY1)
    world.fake.fill()
    results = world.engine.rebalance(DAY1)
    proof = json.loads(world.engine.live_proof_file.read_text(encoding="utf-8"))
    assert proof["order_id"] == "order-1" and proof["broker_orders_that_day"] == 1 and proof["book_orders_that_day"] == 1
    assert world.engine.status()["live_proof"] is True and not world.engine.halted()
    assert len(world.fake.placed()) == 3 and "waiting_for_check" not in statuses(results)
    assert [row["kind"] for row in world.ledger.activity(kind="proof")] == ["proof"]
    assert world.engine.check_live_proof() is True      # asked again: already proven, the broker is not read
    # with the proof in place the hands-free setting applies: next month nothing waits for approval
    world.fake.fill()
    world.winners[:] = ["GLD", "IWM", "SPY"]
    world.fake.now = "2026-12-01T15:00:00+00:00"
    later = world.engine.rebalance("2026-12-01T15:00:00+00:00")
    assert "pending_approval" not in statuses(later) and world.approvals.pending(now="2026-12-01T15:00:00+00:00") == []


def test_a_duplicate_at_the_broker_halts_meowth(live_world):
    world = supervised(live_world, threshold=1e9)
    world.engine.rebalance(DAY1)
    approve_all(world, DAY1)
    world.engine.rebalance(DAY1)
    sent = world.fake.orders[0]
    world.fake.orders.append(dict(sent, id="order-twin", ref_id="approval-twin"))   # the broker placed it twice
    world.fake.fill()
    assert world.engine.rebalance(DAY1) == []
    assert world.engine.halted() and not world.engine.live_proven()
    assert "shows 2" in world.engine.halt_reason() and "Robinhood app" in world.engine.halt_reason()
    assert len(world.fake.placed()) == 1
    assert world.engine.check_live_proof() is False or world.engine.halted()


def test_an_order_id_the_broker_does_not_list_halts_meowth(live_world):
    world = supervised(live_world, threshold=1e9)
    world.engine.rebalance(DAY1)
    approve_all(world, DAY1)
    world.engine.rebalance(DAY1)
    world.fake.fill()
    world.engine.broker.reconcile_open()                 # the books now hold the fill and its order id
    world.fake.orders[0]["id"] = "some-other-id"         # ... which the broker's list no longer shows
    assert world.engine.check_live_proof() is False and world.engine.halted()
    assert "does not show the order id" in world.engine.halt_reason()


def test_an_unreadable_order_list_proves_nothing_and_halts_nothing(live_world):
    world = supervised(live_world, threshold=1e9)
    world.engine.rebalance(DAY1)
    approve_all(world, DAY1)
    world.engine.rebalance(DAY1)
    world.fake.fill()
    world.engine.broker.reconcile_open()
    world.fake.fail.add("get_equity_orders")
    assert world.engine.check_live_proof() is None
    assert not world.engine.halted() and not world.engine.live_proven()
    world.fake.fail.clear()
    assert world.engine.check_live_proof() is True


def test_the_gate_is_off_for_an_engine_the_application_did_not_mark(live_world):
    world = live_world(threshold=1e9)                    # supervised_live stays False: the 1.3 behaviour
    world.engine.market_open = lambda: True
    assert statuses(world.engine.rebalance(DAY1)) == ["submitted"] * 3
    assert world.engine.check_live_proof() is None and world.engine.status()["supervised_live"] is False


def test_practice_mode_is_untouched_by_the_gate(make_engine, real_orders, approvals):
    engine = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA", approval_threshold_usd=1e9))
    engine.supervised_live = True                        # as the application sets it, in practice too
    assert statuses(engine.rebalance(DAY1)) == ["filled"] * 3 and approvals.pending(now=DAY1) == []
    assert engine.check_live_proof() is None and not engine.live_proof_file.exists()


def test_the_window_says_when_hands_free_waits_for_the_first_check():
    block = {"ask_above_usd": 250.0, "month_cap_usd": 600.0, "used_usd": 0.0}
    waiting = {"mode": "live", "supervised_live": True, "live_proof": False, "hands_free": block}
    assert window.hands_free_text(waiting)[0].startswith("Hands-free starts after the first real order has been checked")
    assert "go out on their own" in window.hands_free_text({**waiting, "live_proof": True})[0]
    assert "go out on their own" in window.hands_free_text({**waiting, "mode": "practice"})[0]


# --------------------------------------------------------------------------- 4. never more cash than the broker shows


def proven(live_world, **kwargs):
    world = supervised(live_world, **kwargs)
    world.engine.live_proof_file.parent.mkdir(parents=True, exist_ok=True)
    world.engine.live_proof_file.write_text('{"version": "test"}', encoding="utf-8")
    return world


def test_a_buy_is_sized_from_the_brokers_lower_cash_and_says_so_once(live_world):
    world = proven(live_world, threshold=1e9, winners=("SPY",), core_weight=0.0)
    world.fake.buying_power = 60.0                       # the books say 300
    results = world.engine.rebalance(DAY1)
    buys = [a for a in world.fake.placed() if a["side"] == "buy"]
    assert buys and float(buys[0]["dollar_amount"]) <= 60.0 and world.fake.dollars_placed() <= 60.0
    notes = [row for row in world.ledger.activity(kind="attention") if "lower figure" in row["message"]]
    assert len(notes) == 1 and "$60.00" in notes[0]["message"] and "$300.00" in notes[0]["message"]
    assert any(item["status"] == "submitted" for item in results)


def test_more_cash_at_the_broker_is_never_spent(live_world):
    world = proven(live_world, threshold=1e9)
    world.fake.buying_power = 5000.0                     # the books say 300, the pot cap is 300
    world.engine.rebalance(DAY1)
    assert world.fake.dollars_placed() <= 300.0 + 0.01
    assert not [row for row in world.ledger.activity(kind="attention") if "lower figure" in row["message"]]


def test_no_spendable_cash_at_the_broker_refuses_the_buy(live_world):
    world = proven(live_world, threshold=1e9)
    world.fake.buying_power = 0.4
    results = world.engine.rebalance(DAY1)
    assert world.fake.placed() == [] and {item["status"] for item in results} == {"refused"}


def test_an_unreadable_buying_power_leaves_the_books_figure(live_world):
    world = proven(live_world, threshold=1e9)
    world.fake.fail.add("get_portfolio")
    world.engine.rebalance(DAY1)
    assert len(world.fake.placed()) == 3


# --------------------------------------------------------------------------- 3. watchdog


class FakeLoop:
    def __init__(self, done):
        self.last_tick_done = done


def test_tick_freshness_rule():
    assert runner.tick_is_fresh(None) is True                                  # still starting up
    assert runner.tick_is_fresh(FakeLoop(100.0), now=100.0 + runner.TICK_STALL_SECONDS - 1) is True
    assert runner.tick_is_fresh(FakeLoop(100.0), now=100.0 + runner.TICK_STALL_SECONDS) is False
    assert runner.TICK_STALL_SECONDS == 600.0 and runner.WATCHDOG_STALE_SECONDS == 900.0


def test_the_heartbeat_is_held_back_while_the_loop_hangs_and_resumes_after(tmp_path):
    state = {"alive": True, "stale_calls": 0}
    stop = threading.Event()

    def on_stale():
        state["stale_calls"] += 1

    heartbeat.start(tmp_path, "9.9.9", interval=0.05, stop_event=stop, alive=lambda: state["alive"], on_stale=on_stale)
    path = tmp_path / "health.json"
    try:
        deadline = time.time() + 5
        while not path.exists() and time.time() < deadline:
            time.sleep(0.02)
        assert path.exists()
        state["alive"] = False
        time.sleep(0.3)
        frozen = read_text_with_retry(path)
        time.sleep(0.4)
        assert read_text_with_retry(path) == frozen and state["stale_calls"] == 1   # held back, told once
        state["alive"] = True
        deadline = time.time() + 5
        while read_text_with_retry(path) == frozen and time.time() < deadline:
            time.sleep(0.02)
        assert read_text_with_retry(path) != frozen
    finally:
        stop.set()


def test_a_liveness_check_that_raises_does_not_silence_the_heartbeat(tmp_path):
    stop = threading.Event()

    def broken():
        raise RuntimeError("check is broken")

    heartbeat.start(tmp_path, "9.9.9", interval=0.05, stop_event=stop, alive=broken)
    try:
        deadline = time.time() + 5
        while not (tmp_path / "health.json").exists() and time.time() < deadline:
            time.sleep(0.02)
        assert (tmp_path / "health.json").exists()
    finally:
        stop.set()


def test_a_finished_tick_moves_the_freshness_mark(monkeypatch):
    loop = runner.Loop.__new__(runner.Loop)
    loop.clock = lambda: datetime(2026, 11, 2, 15, 0, tzinfo=timezone.utc)
    loop.last_tick_done = 0.0
    for name in ("stop_upkeep", "fleet_metrics", "connection_upkeep", "live_upkeep", "liquidation_upkeep", "requests",
                 "month_end_notice", "monthly", "daily"):
        monkeypatch.setattr(runner.Loop, name, lambda self, *args: None)
    loop.runtime = type("R", (), {"engine": type("E", (), {"check_live_proof": staticmethod(lambda: None)})()})()
    loop.tick()
    assert loop.last_tick_done > 0.0


@pytest.fixture
def watch(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    (home / "logs").mkdir()
    (home / "start_meowth.bat").write_text("@echo off\r\n", encoding="ascii")
    started = []
    box = type("Box", (), {})()
    box.home, box.started, box.running = home, started, False
    monkeypatch.setattr(cli, "_start_detached", lambda script, where: started.append((script.name, where)))
    monkeypatch.setattr(cli, "_meowth_running", lambda paths: box.running)
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)

    def run():
        return cli.main(["watchdog", "--home", str(home)])

    def beat(age_seconds):
        ts = (datetime.now(timezone.utc) - timedelta(seconds=age_seconds)).isoformat()
        (home / "health.json").write_text(json.dumps({"ts": ts, "timestamp": ts, "version": "x", "pid": 1}), encoding="utf-8")

    def log_lines():
        path = home / "logs" / "watchdog.log"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    box.run, box.beat, box.log_lines = run, beat, log_lines
    return box


def test_watchdog_leaves_a_healthy_meowth_alone_and_writes_nothing(watch):
    watch.running = True
    watch.beat(20)
    assert watch.run() == 0 and watch.started == [] and watch.log_lines() == []


def test_watchdog_starts_a_meowth_that_died(watch):
    watch.beat(4000)
    assert watch.run() == 0 and watch.started == [("start_meowth.bat", watch.home)]
    assert len(watch.log_lines()) == 1 and "started it" in watch.log_lines()[0]


def test_watchdog_respects_a_stop_on_purpose(watch):
    (watch.home / "data" / runner.STOPPED_ON_PURPOSE_FILE).write_text("x", encoding="utf-8")
    assert watch.run() == 0 and watch.run() == 0 and watch.started == []
    assert len(watch.log_lines()) == 1 and "on purpose" in watch.log_lines()[0]      # said once, not every run
    (watch.home / "data" / runner.STOPPED_ON_PURPOSE_FILE).unlink()
    (watch.home / runner.SHUTDOWN_FILE).write_text("stop", encoding="utf-8")         # a stop that is still in progress
    assert watch.run() == 0 and watch.started == []


def test_watchdog_never_starts_a_second_copy_of_a_stuck_meowth(watch):
    watch.running = True
    watch.beat(runner.WATCHDOG_STALE_SECONDS + 60)
    assert watch.run() == 1 and watch.started == []
    assert "looks stuck" in watch.log_lines()[0] and "NOT restarted" in watch.log_lines()[0]


def test_watchdog_starts_a_halted_meowth_and_says_it_stays_halted(watch):
    (watch.home / "HALT").write_text("Halted by the owner", encoding="utf-8")
    assert watch.run() == 0 and len(watch.started) == 1 and "HALTED" in watch.log_lines()[0]
    assert (watch.home / "HALT").exists()                # the watchdog never lifts a halt


def test_watchdog_starts_nothing_in_a_dry_run_or_without_the_start_file(watch, monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    assert watch.run() == 0 and watch.started == [] and "DRY RUN" in watch.log_lines()[-1]
    monkeypatch.delenv("DRY_RUN")
    (watch.home / "start_meowth.bat").unlink()
    assert watch.run() == 1 and watch.started == []


def test_the_watchdog_file_for_the_task_scheduler():
    from pathlib import Path

    raw = (Path(__file__).resolve().parents[2] / "home_template" / "watchdog_meowth.bat").read_bytes()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")
    assert b"-m meowth watchdog --home" in raw and b"pause" not in raw.lower().replace(b"rem ", b"")
    raw.decode("ascii")


# --------------------------------------------------------------------------- the review answer's real shape


def real_review(order_checks):
    return {"data": {"symbol": "SPY", "side": "buy", "type": "market", "dollar_amount": "100.00",
                     "order_checks": order_checks, "quote_data": {"symbol": "SPY"},
                     "market_data_disclosure": "text", "customer_approval_required": False}, "guide": "text"}


def test_a_real_alert_object_refuses_the_order_and_names_the_alert():
    alert = {"alertType": "equityNotEnoughBpAlert", "equityNotEnoughBpAlertDetails": {"title": "Not enough buying power"}}
    assert review_verdict(real_review(alert)) == (False, "Robinhood's review raised an alert: equityNotEnoughBpAlert", False)
    assert review_verdict(real_review({"equityNotEnoughBpAlertDetails": {"x": 1}}))[1].endswith("unnamed alert")
    assert review_verdict(real_review({"alertType": "x" * 200}))[1] == "Robinhood's review raised an alert: " + "x" * 80
    assert review_verdict(real_review({"nested": {"deeper": {}}}))[0] is False
    assert review_verdict({"order_checks": {"alertType": "top level"}})[0] is False


@pytest.mark.parametrize("empty", [{}, None, []])
def test_an_empty_order_checks_is_clean_whatever_its_type(empty):
    assert review_verdict(real_review(empty)) == (True, "", False)
    wants_app = real_review(empty)
    wants_app["data"]["customer_approval_required"] = True
    assert review_verdict(wants_app) == (True, "", True)
    noisy = real_review(empty)
    noisy["data"]["warnings"] = ["price moved"]
    assert review_verdict(noisy)[0] is False            # something said beside it still fails closed


@pytest.mark.parametrize("review", [
    {"data": {"symbol": "SPY", "quote_data": {}}, "guide": "text"},     # no order_checks key at all: never guessed
    {"data": {"order_checks": "none"}}, {"data": {"order_checks": 0}}, {"data": {"order_checks": True}},
    {"data": {"order_checks": [{"code": "pdt"}]}},
])
def test_everything_else_is_still_refused(review):
    assert review_verdict(review)[0] is False


# --------------------------------------------------------------------------- !halt through the chat front door


def test_only_the_owners_leading_halt_reaches_the_switch_in_both_channels(tmp_path):
    from meowth.fleet import FleetBrain, IncomingMessage
    from meowth.llm import UsageMeter

    owner_id, my_bot, meowth_ch, agents_ch = 1001, 4, 500, 600
    box = Switches()
    model_calls = []

    def model(system, messages):
        model_calls.append(messages)
        raise AssertionError("a halt command must never reach the model")

    brain = FleetBrain(
        owner_id=owner_id, meowth_channel_id=meowth_ch, agents_channel_id=agents_ch, roundtable=None,
        my_bot_id=my_bot, claudia_bot_id=77, model=model, meter=UsageMeter(tmp_path / "usage.json", 5.0, 2.0, 10.0, 60),
        status=dict, commands=CommandHandler(dict, box.stop, box.resume, halt=box.halt, unhalt=box.unhalt),
        state_dir=tmp_path / "chat", version="9.9.9",
    )
    out = brain.on_message(IncomingMessage(meowth_ch, owner_id, "Jacob", "!halt"))
    assert box.calls == ["halt"] and len(out) == 1 and "HALTED" in out[0].text
    out = brain.on_message(IncomingMessage(agents_ch, owner_id, "Jacob", "<@4> !unhalt"))     # #break_room too
    assert box.calls == ["halt", "unhalt"] and "Halt lifted" in out[0].text
    assert brain.on_message(IncomingMessage(meowth_ch, 2002, "Stranger", "!halt")) == []       # not the owner
    assert brain.on_message(IncomingMessage(agents_ch, 5, "Zapp", "!unhalt", True)) == []      # a bot can never lift it
    assert brain.on_message(IncomingMessage(agents_ch, 2002, "Stranger", "!unhalt")) == []
    assert box.calls == ["halt", "unhalt"] and model_calls == []
