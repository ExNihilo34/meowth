"""1.7.2: money that arrives after the month's rebalance has finished is not left waiting until next month.

The loop asks the owner's rule (scheduler.finished_month_reopens) inside the trading window; these tests fix the
rule's answer and check the wiring around it. The rule itself has its own tests at the end of this file.
"""
import pytest

from meowth import runner, scheduler

try:  # works with every pytest import mode
    from .conftest import LIVE_PRICES, SlowRobinhood
    from .test_app_loop import utc
    from .test_round2_app import live_loop, month_rows
except ImportError:
    from conftest import LIVE_PRICES, SlowRobinhood
    from test_app_loop import utc
    from test_round2_app import live_loop, month_rows

START = utc(2026, 11, 2, 15, 0)   # 10:00 New York on the first trading day


def finished_month(tmp_path, monkeypatch, rule):
    """A live month that has finished with 150 USD invested (the pot allows 300). `rule` answers the question."""
    asked = []

    def answer(idle_cash_usd, new_money_usd, min_trade_usd):
        asked.append((round(idle_cash_usd, 2), new_money_usd, min_trade_usd))
        return rule

    monkeypatch.setattr(scheduler, "finished_month_reopens", answer)
    fake = SlowRobinhood(LIVE_PRICES, buying_power=150.0)
    runtime, fake, clock, loop = live_loop(tmp_path, monkeypatch, START, fake=fake)
    loop.tick()
    fake.fill()
    clock.advance(400)
    loop.tick()
    assert loop.done_month() == "2026-11" and fake.dollars_placed() == pytest.approx(150.0, abs=0.05)
    return runtime, fake, clock, loop, asked


def deposit(runtime, fake, clock, loop, usd):
    fake.buying_power += usd
    clock.advance(400)
    loop.tick()


def test_new_money_reopens_a_finished_month_when_the_rule_says_so(tmp_path, monkeypatch):
    runtime, fake, clock, loop, asked = finished_month(tmp_path, monkeypatch, rule=True)
    try:
        told = []
        loop.notify = told.append
        asked.clear()
        deposit(runtime, fake, clock, loop, 100.0)
        idle, fresh, least = asked[-1]
        assert fresh == 100.0 and idle == pytest.approx(100.0, abs=0.5) and least == runtime.engine.cfg.min_trade_usd
        assert len(month_rows(runtime, "reopened")) == 1 and "opened again by itself" in told[0]
        # Without split_orders a fund is bought once a day, so the reopened month waits for the next trading day
        # (with split_orders = true the second buy of the day gets a reference of its own and goes out at once).
        assert fake.dollars_placed() == pytest.approx(150.0, abs=0.05) and loop.done_month() is None
        clock.advance(86400, utc(2026, 11, 3, 15, 0))
        fake.now = clock.now.isoformat()
        loop.tick()
        assert fake.dollars_placed() == pytest.approx(250.0, abs=0.05)
        fake.fill()
        clock.advance(400)
        loop.tick()
        assert loop.done_month() == "2026-11" and len(month_rows(runtime, "done")) == 2
    finally:
        runtime.close()


def test_a_rule_that_always_says_yes_cannot_spin(tmp_path, monkeypatch):
    runtime, fake, clock, loop, asked = finished_month(tmp_path, monkeypatch, rule=True)
    try:
        for _ in range(6):                                                  # nothing arrives: the cash does not move
            clock.advance(400)
            loop.tick()
        reopened, done = len(month_rows(runtime, "reopened")), len(month_rows(runtime, "done"))
        assert reopened <= 1 and done == reopened + 1                       # at most one look that found nothing to do
        assert fake.dollars_placed() == pytest.approx(150.0, abs=0.05)
        before = len(asked)
        for _ in range(3):
            clock.advance(400)
            loop.tick()
        assert len(asked) == before and len(month_rows(runtime, "reopened")) == reopened
    finally:
        runtime.close()


def test_a_rule_that_says_no_leaves_the_month_finished(tmp_path, monkeypatch):
    runtime, fake, clock, loop, asked = finished_month(tmp_path, monkeypatch, rule=False)
    try:
        deposit(runtime, fake, clock, loop, 100.0)
        assert asked and asked[-1][1] == 100.0
        assert month_rows(runtime, "reopened") == [] and fake.dollars_placed() == pytest.approx(150.0, abs=0.05)
    finally:
        runtime.close()


def test_never_outside_the_window_and_never_while_stopped(tmp_path, monkeypatch):
    runtime, fake, clock, loop, asked = finished_month(tmp_path, monkeypatch, rule=True)
    try:
        monkeypatch.setattr(runtime.engine, "stopped", lambda: True)
        asked.clear()
        deposit(runtime, fake, clock, loop, 100.0)
        assert asked == [] and month_rows(runtime, "reopened") == []         # Stop is on: the rule is not even asked
        monkeypatch.setattr(runtime.engine, "stopped", lambda: False)
        clock.advance(400, utc(2026, 11, 3, 2, 0))                           # the evening: outside the window
        loop.tick()
        assert asked == [] and month_rows(runtime, "reopened") == []
        clock.advance(400, utc(2026, 11, 3, 15, 0))                          # the next morning's window
        fake.now = clock.now.isoformat()
        loop.tick()
        assert len(month_rows(runtime, "reopened")) == 1
    finally:
        runtime.close()


def test_a_month_ended_by_a_liquidation_is_never_reopened_by_itself(tmp_path, monkeypatch):
    runtime, fake, clock, loop, asked = finished_month(tmp_path, monkeypatch, rule=True)
    try:
        runner.end_month(runtime, clock.now)
        asked.clear()
        deposit(runtime, fake, clock, loop, 100.0)
        assert asked == [] and month_rows(runtime, "reopened") == []
        assert fake.dollars_placed() == pytest.approx(150.0, abs=0.05)
    finally:
        runtime.close()


def test_the_owners_rule_any_idle_cash_from_a_floor_of_25_dollars():
    rule = scheduler.finished_month_reopens
    assert scheduler.REOPEN_FLOOR_USD == 25.0
    assert rule(421.94, 421.94, 5.0) is True                                # the case of 2026-11-24
    assert rule(25.0, 0.0, 5.0) is True and rule(24.99, 24.99, 5.0) is False
    assert rule(300.0, 0.0, 5.0) is True and rule(300.0, -50.0, 5.0) is True   # idle cash counts, wherever it came from
    assert rule(0.06, 0.0, 5.0) is False and rule(0.0, 500.0, 5.0) is False
    assert rule(40.0, 40.0, 50.0) is False and rule(50.0, 0.0, 50.0) is True    # never below the owner's min_trade_usd


def test_the_real_rule_reopens_for_idle_cash_and_not_for_small_change(tmp_path, monkeypatch):
    fake = SlowRobinhood(LIVE_PRICES, buying_power=150.0)
    runtime, fake, clock, loop = live_loop(tmp_path, monkeypatch, START, fake=fake)
    try:
        loop.tick()
        fake.fill()
        clock.advance(400)
        loop.tick()
        assert loop.done_month() == "2026-11"
        deposit(runtime, fake, clock, loop, 20.0)                           # under the floor
        assert month_rows(runtime, "reopened") == []
        deposit(runtime, fake, clock, loop, 80.0)                           # 100 idle now
        assert len(month_rows(runtime, "reopened")) == 1
    finally:
        runtime.close()


def test_money_since_done_counts_deposits_minus_withdrawals_after_the_finish(tmp_path, monkeypatch):
    runtime, fake, clock, loop, asked = finished_month(tmp_path, monkeypatch, rule=False)
    try:
        assert loop._money_since_done("2026-11") == 0.0                      # the first 150 arrived before the finish
        deposit(runtime, fake, clock, loop, 100.0)
        assert loop._money_since_done("2026-11") == 100.0
        deposit(runtime, fake, clock, loop, -40.0)
        assert loop._money_since_done("2026-11") == 60.0
        assert loop._money_since_done("2026-12") == 0.0                      # a month that never finished
    finally:
        runtime.close()
