"""1.6.0: trading outside regular hours (extended_hours = true): whole-share limit orders, everything else waits."""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from meowth import scheduler
from meowth.broker import parse_off_hours_tradable, parse_quote_books
from meowth.config import Config, load_config
from meowth.runner import Loop

NIGHT = "2026-11-03T03:00:00+00:00"      # Monday 22:00 New York: overnight
NEXT_DAY = "2026-11-04T15:00:00+00:00"   # Wednesday 10:00 New York: regular hours


def ny(text):
    """A New York wall-clock time (November: UTC-5) as an aware UTC datetime."""
    return datetime.fromisoformat(text + "-05:00").astimezone(timezone.utc)


# ---------------------------------------------------------------- sessions


@pytest.mark.parametrize("when, expected", [
    ("2026-11-02T06:59:00", "overnight"),   # Monday before 7:00, begun Sunday 20:00
    ("2026-11-02T07:00:00", "pre"),
    ("2026-11-02T09:29:00", "pre"),
    ("2026-11-02T09:30:00", "regular"),
    ("2026-11-02T15:59:00", "regular"),
    ("2026-11-02T16:00:00", "after"),
    ("2026-11-02T19:59:00", "after"),
    ("2026-11-02T20:00:00", "overnight"),
    ("2026-11-03T02:00:00", "overnight"),
    ("2026-11-06T20:00:00", "closed"),      # Friday evening: nothing until Sunday 20:00
    ("2026-11-07T12:00:00", "closed"),      # Saturday
    ("2026-11-08T19:59:00", "closed"),      # Sunday before 20:00
    ("2026-11-08T20:00:00", "overnight"),   # Sunday 20:00 into Monday
    ("2026-11-25T21:00:00", "closed"),      # the evening before Thanksgiving: no trading day follows
    ("2026-11-26T12:00:00", "closed"),      # Thanksgiving
    ("2026-11-26T21:00:00", "closed"),      # holiday evening: deliberately not traded
    ("2026-11-27T08:00:00", "pre"),         # the early-close Friday
    ("2026-11-27T12:59:00", "regular"),
    ("2026-11-27T14:00:00", "closed"),      # no after-hours on an early-close day
])
def test_sessions(when, expected):
    assert scheduler.session(ny(when)) == expected


def test_off_hours_session_values():
    assert scheduler.off_hours_session(ny("2026-11-02T08:00:00")) == "extended_hours"
    assert scheduler.off_hours_session(ny("2026-11-02T17:00:00")) == "extended_hours"
    assert scheduler.off_hours_session(ny("2026-11-02T23:00:00")) == "all_day_hours"
    assert scheduler.off_hours_session(ny("2026-11-02T12:00:00")) is None
    assert scheduler.off_hours_session(ny("2026-11-07T12:00:00")) is None
    # the regular-hours answers are what they always were
    assert scheduler.market_is_open(ny("2026-11-02T12:00:00")) and not scheduler.market_is_open(ny("2026-11-02T08:00:00"))


# ---------------------------------------------------------------- config


def test_config_default_is_off_and_must_be_true_or_false(tmp_path):
    assert Config().extended_hours is False
    path = tmp_path / "config.toml"
    path.write_text("extended_hours = true\n", encoding="utf-8")
    assert load_config(path).extended_hours is True
    path.write_text('extended_hours = "yes"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="extended_hours"):
        load_config(path)


# ---------------------------------------------------------------- reading quotes and tradability


def test_parse_quote_books_takes_the_newer_last_trade_and_drops_incomplete_quotes():
    answer = {"data": {"results": [
        {"quote": {"symbol": "AAA", "bid_price": "10.00", "ask_price": "10.02", "last_trade_price": "9.90",
                   "venue_last_trade_time": "2026-11-02T21:00:00Z", "last_non_reg_trade_price": "10.01",
                   "venue_last_non_reg_trade_time": "2026-11-03T02:00:00Z", "has_traded": True, "state": "active"}},
        {"quote": {"symbol": "BBB", "bid_price": "0", "ask_price": "5.00", "last_trade_price": "5.00"}},
        {"quote": {"symbol": "CCC", "bid_price": "5.00", "ask_price": "5.01", "last_trade_price": "5.00", "state": "halted"}},
        {"quote": {"symbol": "DDD", "bid_price": "7.00", "ask_price": "7.01", "last_trade_price": "7.00"}},
    ]}}
    assert parse_quote_books(answer) == {
        "AAA": {"bid": 10.0, "ask": 10.02, "last": 10.01}, "DDD": {"bid": 7.0, "ask": 7.01, "last": 7.0},
    }


def test_parse_off_hours_tradable():
    answer = {"data": {"results": [
        {"symbol": "SPY", "tradeable": True, "state": "active", "all_day_tradability": "tradable"},
        {"symbol": "VNQ", "tradeable": True, "state": "active", "all_day_tradability": "untradable"},
        {"symbol": "OLD", "tradeable": False, "state": "active", "all_day_tradability": "tradable"},
        {"symbol": "XXX", "tradeable": True, "state": "inactive", "all_day_tradability": "tradable"},
    ]}}
    assert parse_off_hours_tradable(answer) == {"SPY"}


# ---------------------------------------------------------------- the broker's limit order


def night_fake(world, tradable=("GLD", "QQQ"), spread=0.0004, shift=0.0):
    """Give the stand-in broker bids, asks and an outside-hours tradability answer."""
    fake = world.fake

    def quotes(args):
        return {"results": [{"quote": {
            "symbol": s, "last_trade_price": f"{fake.prices[s]:.6f}", "has_traded": True, "state": "active",
            "bid_price": f"{fake.prices[s] * (1 + shift) * (1 - spread / 2):.6f}",
            "ask_price": f"{fake.prices[s] * (1 + shift) * (1 + spread / 2):.6f}",
        }} for s in args["symbols"] if s in fake.prices]}

    def tradability(args):
        return {"results": [{"symbol": s, "tradeable": True, "state": "active",
                             "all_day_tradability": "tradable" if s in tradable else "untradable"}
                            for s in args["symbols"]]}

    fake._get_equity_quotes = quotes
    fake._get_equity_tradability = tradability


def at_night(world, session="all_day_hours"):
    world.engine.market_open = lambda: False
    world.engine.off_hours_session = lambda: session


def by_day(world):
    world.engine.market_open = lambda: True
    world.engine.off_hours_session = lambda: None


def statuses(results):
    return {(item["symbol"], item["side"]): item["status"] for item in results}


def test_submit_sends_a_whole_share_day_limit_order(live_world):
    world = live_world()
    result = world.broker.submit("GLD", "buy", quantity=2.0, ref_id="r1", market_hours="all_day_hours", limit_price=100.016)
    assert result["status"] == "submitted"
    (placed,) = world.fake.placed()
    assert placed["type"] == "limit" and placed["market_hours"] == "all_day_hours" and placed["time_in_force"] == "gfd"
    assert placed["quantity"] == "2" and placed["limit_price"] == "100.02" and "dollar_amount" not in placed
    assert world.engine.status()["reserved_usd"] == pytest.approx(200.04)


@pytest.mark.parametrize("kwargs", [
    {"quantity": 1.5, "market_hours": "all_day_hours", "limit_price": 10.0},     # not whole shares
    {"notional_usd": 50.0, "market_hours": "all_day_hours", "limit_price": 10.0},  # dollars
    {"quantity": 1.0, "market_hours": "regular_hours", "limit_price": 10.0},
    {"quantity": 1.0, "market_hours": "all_day_hours"},
    {"quantity": 1.0, "limit_price": 10.0},
    {"quantity": 1.0, "market_hours": "extended_hours", "limit_price": -1.0},
])
def test_submit_refuses_anything_else_outside_regular_hours(live_world, kwargs):
    world = live_world()
    with pytest.raises(ValueError):
        world.broker.submit("GLD", "buy", ref_id="r1", **kwargs)
    assert world.fake.placed() == []


def test_a_regular_order_is_unchanged(live_world):
    world = live_world()
    world.broker.submit("GLD", "buy", notional_usd=50.0, ref_id="r1")
    (placed,) = world.fake.placed()
    assert placed == {"account_number": "ACC1", "symbol": "GLD", "side": "buy", "type": "market",
                      "market_hours": "regular_hours", "dollar_amount": "50.00", "ref_id": placed["ref_id"]}


# ---------------------------------------------------------------- the engine at night


def night_world(live_world, **overrides):
    settings = dict(deposit=600.0, pot_cap_usd=600.0, max_order_usd=250.0, extended_hours=True)
    settings.update(overrides)
    world = live_world(**settings)
    night_fake(world)
    at_night(world)
    world.fake.now = NIGHT
    return world


def test_night_sends_whole_shares_of_what_trades_and_the_rest_waits(live_world):
    world = night_world(live_world)          # 200 USD each of GLD (100), QQQ (200), SPY (400)
    results = world.engine.rebalance(NIGHT)
    assert statuses(results) == {("GLD", "buy"): "submitted", ("QQQ", "buy"): "refused", ("SPY", "buy"): "refused"}
    waits = {item["symbol"]: item for item in results if item["status"] == "refused"}
    assert all(item["blocked_by"] == "market_closed" for item in waits.values())
    assert "less than one whole share" in waits["QQQ"]["reason"]          # 200 USD at an ask of 200.04
    assert "does not trade SPY outside regular hours" in waits["SPY"]["reason"]
    (placed,) = world.fake.placed()
    assert placed["symbol"] == "GLD" and placed["type"] == "limit" and placed["quantity"] == "1"
    assert placed["limit_price"] == "100.02" and placed["market_hours"] == "all_day_hours"
    assert world.engine.status()["reserved_usd"] == pytest.approx(100.02)
    # again the same night: the open order is not doubled
    again = statuses(world.engine.rebalance(NIGHT))
    assert again[("GLD", "buy")] == "open" and len(world.fake.placed()) == 1


def test_the_rest_follows_in_regular_hours_as_normal_orders(live_world):
    world = night_world(live_world)
    world.engine.rebalance(NIGHT)
    world.fake.fill()
    by_day(world)
    world.fake.now = NEXT_DAY
    results = statuses(world.engine.rebalance(NEXT_DAY))
    assert results == {("GLD", "buy"): "submitted", ("QQQ", "buy"): "submitted", ("SPY", "buy"): "submitted"}
    day_orders = world.fake.placed()[1:]
    assert all(o["type"] == "market" and o["market_hours"] == "regular_hours" and "dollar_amount" in o for o in day_orders)
    assert world.fake.dollars_placed() == pytest.approx(500.0, abs=0.5)   # 600 less the 100 bought at night


def test_pre_market_uses_the_extended_session(live_world):
    world = night_world(live_world)
    at_night(world, "extended_hours")
    world.engine.rebalance(NIGHT)
    assert world.fake.placed()[0]["market_hours"] == "extended_hours"


def test_switched_off_nothing_goes_out_at_night(live_world):
    world = night_world(live_world, extended_hours=False)
    results = world.engine.rebalance(NIGHT)
    assert {item["status"] for item in results} == {"refused"} and world.fake.placed() == []
    assert "get_equity_tradability" not in world.fake.names()


def test_a_wide_or_far_quote_waits(live_world):
    world = night_world(live_world)
    night_fake(world, spread=0.02)                       # buyers and sellers 2% apart
    results = world.engine.rebalance(NIGHT)
    assert world.fake.placed() == [] and "too wide" in results[0]["reason"]
    world2 = night_world(live_world)
    night_fake(world2, shift=0.08)                       # 8% away from the last price
    results = world2.engine.rebalance(NIGHT)
    assert world2.fake.placed() == [] and "far from its last price" in results[0]["reason"]


def test_a_failed_question_to_the_broker_makes_everything_wait(live_world):
    world = night_world(live_world)
    world.fake.fail.add("get_equity_tradability")
    results = world.engine.rebalance(NIGHT)
    assert world.fake.placed() == [] and {item["blocked_by"] for item in results} == {"market_closed"}


def test_no_new_approval_is_asked_at_night_but_a_given_yes_is_used(live_world):
    world = night_world(live_world, threshold=0.0)       # every order asks
    results = world.engine.rebalance(NIGHT)
    assert world.fake.placed() == [] and world.approvals.pending(NIGHT) == []
    gld = next(item for item in results if item["symbol"] == "GLD")
    assert gld["blocked_by"] == "market_closed" and "approval" in gld["reason"]
    # by day Meowth asks; the owner says yes to 200 USD of GLD; the next night one whole share goes out on that yes
    by_day(world)
    day = "2026-11-03T15:00:00+00:00"
    world.fake.now = day
    world.engine.rebalance(day)
    asked = {item["order"]["symbol"]: item for item in world.approvals.pending(day)}
    assert set(asked) == {"GLD", "QQQ", "SPY"}
    world.approvals.approve(asked["GLD"]["id"], by="owner", now=day)
    at_night(world)
    night2 = "2026-11-04T03:00:00+00:00"
    world.fake.now = night2
    results = statuses(world.engine.rebalance(night2))
    assert results[("GLD", "buy")] == "submitted"
    (placed,) = world.fake.placed()
    assert placed["type"] == "limit" and placed["quantity"] == "1"
    assert {item["order"]["symbol"] for item in world.approvals.pending(night2)} == {"QQQ", "SPY"}   # untouched


def test_a_sell_at_night_sells_whole_shares_at_the_bid(live_world):
    world = night_world(live_world, deposit=1000.0, pot_cap_usd=1000.0, max_order_usd=400.0)
    by_day(world)
    world.fake.now = "2026-11-02T15:00:00+00:00"
    world.engine.rebalance(world.fake.now)               # 333.33 USD each of GLD, QQQ, SPY
    world.fake.fill()
    world.engine.reconcile_open()
    assert world.ledger.positions()["GLD"]["quantity"] == pytest.approx(3.3333, abs=1e-3)
    world.winners[:] = ["IWM", "QQQ", "SPY"]             # GLD leaves
    at_night(world)
    world.fake.now = NIGHT
    results = statuses(world.engine.rebalance(NIGHT))
    assert results[("GLD", "sell")] == "submitted"
    sell = world.fake.placed()[-1]
    assert sell["side"] == "sell" and sell["type"] == "limit" and sell["quantity"] == "3" and sell["limit_price"] == "99.98"


def test_owner_liquidation_still_waits_for_regular_hours(live_world):
    world = night_world(live_world)
    by_day(world)
    world.fake.now = "2026-11-02T15:00:00+00:00"
    world.engine.rebalance(world.fake.now)
    world.fake.fill()
    world.engine.reconcile_open()
    before = len(world.fake.placed())
    at_night(world)
    results = world.engine.liquidate()
    assert {item["status"] for item in results} == {"refused"} and len(world.fake.placed()) == before


# ---------------------------------------------------------------- the loop


def loop_stub(mode="live", extended=True, done=None, dry=False):
    engine = SimpleNamespace(cfg=Config(extended_hours=extended))
    return SimpleNamespace(runtime=SimpleNamespace(mode=mode, engine=engine), _dry=lambda: dry, done_month=lambda: done)


def test_the_loop_works_on_an_unfinished_month_outside_regular_hours():
    due = Loop._off_hours_due
    night, noon, saturday = ny("2026-11-02T22:00:00"), ny("2026-11-02T12:00:00"), ny("2026-11-07T12:00:00")
    assert due(loop_stub(), night) is True
    assert due(loop_stub(), noon) is False              # regular hours: the normal window rule decides
    assert due(loop_stub(), saturday) is False
    assert due(loop_stub(extended=False), night) is False
    assert due(loop_stub(mode="practice"), night) is False
    assert due(loop_stub(dry=True), night) is False
    assert due(loop_stub(done="2026-11"), night) is False
    assert due(loop_stub(done="2026-10"), night) is True
