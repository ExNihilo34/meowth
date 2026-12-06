"""1.9.9: 'Plan the rebalance (dry run)' shows the running Meowth's real plan, and nothing is ever sent.

Owner, 2026-12-06: "please make it show the plan in an update."
"""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from meowth import runner
from meowth.__main__ import _plan_lines
from meowth.app import HISTORY_MAX_PER_DAY, PLAN_KEEP_TRIES, HistorySource

DAY1 = "2026-01-05T15:00:00+00:00"
ORDER_TOOLS = {"place_equity_order", "cancel_equity_order", "place_advanced_order", "review_equity_order"}


def _no_orders(world):
    def refuse(*args, **kwargs):
        raise AssertionError("a plan preview tried to send an order")

    world.broker.submit = refuse
    return world


def test_a_preview_never_reaches_an_order_method(live_world):
    world = _no_orders(live_world(adopt_transfers=True))
    world.fake.holdings["TLT"] = 2.0
    world.engine.check_books(DAY1)  # TLT is taken into the books first, as the running Meowth does
    before = len(world.fake.calls)
    plan = world.engine.preview_plan(DAY1)
    assert plan["ok"] and plan["orders"]
    assert not ORDER_TOOLS & {name for name, _ in world.fake.calls[before:]}
    assert not world.ledger.open_orders() and world.ledger.activity(kind="order") == []


def test_the_preview_is_the_plan_a_real_rebalance_carries_out(live_world):
    world = live_world(adopt_transfers=True)
    world.fake.holdings["TLT"] = 2.0
    world.engine.check_books(DAY1)
    plan = world.engine.preview_plan(DAY1)
    shown = {(o["symbol"], o["side"]) for o in plan["orders"]}
    results = world.engine.rebalance(DAY1)
    done = {(item["symbol"], item["side"]) for item in results}
    assert shown == done and ("TLT", "sell") in shown


def test_every_order_says_why(live_world):
    world = live_world(adopt_transfers=True)
    world.fake.holdings["TLT"] = 2.0
    world.engine.check_books(DAY1)
    plan = world.engine.preview_plan(DAY1)
    by_symbol = {o["symbol"]: o for o in plan["orders"]}
    assert "top picks" in by_symbol["TLT"]["why"]
    assert all(o["why"] for o in plan["orders"])
    assert all("this month's pick" in o["why"] for o in plan["orders"] if o["side"] == "buy")
    floored = world.engine.preview_plan(DAY1, left_out=("TLT",))
    assert "price floor" in {o["symbol"]: o for o in floored["orders"]}["TLT"]["why"]


def test_a_family_duplicate_is_named(live_world):
    world = live_world(adopt_transfers=True, winners=("GLD", "QQQ", "SPY", "IWM"), families=(("SPY", "IWM"),))
    world.fake.holdings["IWM"] = 2.0
    world.engine.check_books(DAY1)
    plan = world.engine.preview_plan(DAY1)
    iwm = {o["symbol"]: o for o in plan["orders"]}["IWM"]
    assert iwm["side"] == "sell" and "same bet as SPY" in iwm["why"]


def test_a_preview_leaves_the_engine_as_it_found_it(live_world):
    world = live_world()
    engine = world.engine
    before = (engine.cfg, engine._partner_month, engine.money_limit_source)
    engine.preview_plan(DAY1)
    assert (engine.cfg, engine._partner_month, engine.money_limit_source) == before


def test_halt_is_shown_and_still_nothing_is_sent(live_world):
    world = _no_orders(live_world())
    world.engine.set_halt("test", "the owner")
    plan = world.engine.preview_plan(DAY1)
    assert plan["ok"] and any("halted" in note for note in plan["notes"])


def test_the_running_meowth_answers_a_plan_request(live_world):
    world = _no_orders(live_world())
    history = SimpleNamespace(may_read_for_plan=lambda now: True, left_out=())
    runtime = SimpleNamespace(engine=world.engine, history=history, paused=False, mode="live")
    answer = runner.carry_out(runtime, "plan", now=datetime(2026, 1, 5, 15, tzinfo=timezone.utc))
    assert answer["ok"] and answer["plan"]["orders"] and answer["results"] == []


def test_a_plan_request_is_refused_when_it_would_use_the_rebalances_requests(live_world):
    world = _no_orders(live_world())
    history = SimpleNamespace(may_read_for_plan=lambda now: False, left_out=())
    runtime = SimpleNamespace(engine=world.engine, history=history, paused=False, mode="live")
    answer = runner.carry_out(runtime, "plan", now=datetime(2026, 1, 5, 15, tzinfo=timezone.utc))
    assert not answer["ok"] and "real rebalance" in answer["message"]


class Reader:
    def monthly_closes(self, symbols, start_time):
        raise AssertionError("not asked in these checks")


NOW = datetime(2026, 12, 7, 16, 0, tzinfo=timezone.utc)  # a Monday, inside the trading window


def test_the_plan_keeps_requests_for_the_real_rebalance():
    hist = HistorySource(None, Reader(), ("SPY",), live=True, clock=lambda: NOW)
    assert hist.may_read_for_plan(NOW)  # nothing used yet today
    key = f"{NOW.date().isoformat()}/" + ("window" if __import__("meowth.scheduler").scheduler.in_rebalance_window(NOW) else "outside")
    hist._tries = (key, HISTORY_MAX_PER_DAY - PLAN_KEEP_TRIES)
    assert not hist.may_read_for_plan(NOW)  # only the kept requests are left
    hist._table = ("2026-11", {"SPY": [1.0] * 13})
    assert hist.may_read_for_plan(NOW)  # loaded already: a preview asks Robinhood for nothing


def test_no_connection_means_no_requests_to_keep():
    assert HistorySource(None, None, ("SPY",), live=False, clock=lambda: NOW).may_read_for_plan(NOW)


def test_the_plan_is_printed_with_dollars_and_reasons():
    plan = {"ok": True, "pot_usd": 1000.0, "targets": {"SPY": 0.5}, "notes": ["Buys would be held back right now: x"],
            "orders": [
                {"symbol": "NIO", "side": "sell", "notional_usd": 119.5, "quantity": 50.0, "current_usd": 119.5,
                 "target_usd": 0.0, "why": "a company under the $5 price floor", "needs_approval": False},
                {"symbol": "SPY", "side": "buy", "notional_usd": 500.0, "quantity": None, "current_usd": 0.0,
                 "target_usd": 500.0, "why": "this month's pick: target 50.0% of the pot", "needs_approval": False},
            ]}
    text = "\n".join(_plan_lines(plan))
    assert "Would SELL (1)" in text and "Would BUY (1)" in text and "NIO" in text and "price floor" in text
    assert text.index("Would SELL") < text.index("Would BUY") and "Note: Buys would be held back" in text


@pytest.mark.parametrize("command", ["plan"])
def test_the_loop_accepts_a_plan_request_name(command):
    import inspect

    assert f'"{command}"' in inspect.getsource(runner.Loop.requests)
