"""The live path with a broker whose orders do NOT fill in the same call (review findings F1-F8, F14)."""

import json

import pytest

from meowth.config import Config
from meowth.dashboard import DashboardApp

DAY1 = "2026-11-02T15:00:00+00:00"       # Monday 10:00 New York
DAY1_LATE = "2026-11-02T20:00:00+00:00"
DAY2 = "2026-11-03T15:00:00+00:00"
DAY3 = "2026-11-04T15:00:00+00:00"


def statuses(results):
    return {(item["symbol"], item["side"]): item["status"] for item in results}


# ---------------------------------------------------------------- D1: one open-order book


def test_open_orders_reserve_money_and_block_duplicates_on_later_days(live_world):
    world = live_world()
    first = world.engine.rebalance(DAY1)
    assert set(statuses(first).values()) == {"submitted"} and world.fake.dollars_placed() == 300.0
    for later in (DAY1_LATE, DAY2, DAY3):
        world.fake.now = later
        again = world.engine.rebalance(later)
        assert set(statuses(again).values()) == {"open"}
    assert world.fake.dollars_placed() == 300.0 <= world.cfg.pot_cap_usd  # never a second set of buys
    status = world.engine.status()
    assert len(status["open_orders"]) == 3 and status["reserved_usd"] == 300.0
    assert {order["state"] for order in status["open_orders"]} == {"submitted"}
    assert world.ledger.positions() == {}  # nothing is booked until the broker says filled


def test_reserved_buys_count_against_cash_and_the_pot_cap(live_world):
    world = live_world(deposit=600.0, pot_cap_usd=300.0)
    world.engine.rebalance(DAY1)
    world.winners[:] = ["IWM", "TLT", "SPY"]  # two new targets while three buys are still open
    again = statuses(world.engine.rebalance(DAY1_LATE))
    assert again[("SPY", "buy")] == "open"
    assert again[("IWM", "buy")] == again[("TLT", "buy")] == "refused"
    assert world.fake.dollars_placed() == 300.0
    assert "pot cap" in world.ledger.activity(kind="refused")[0]["message"]


def test_same_duplicate_guard_with_owner_approvals(live_world):
    world = live_world(threshold=0.0)
    world.engine.rebalance(DAY1)
    for item in world.approvals.pending(DAY1):
        world.approvals.approve(item["id"], by="owner", now=DAY1)
    assert set(statuses(world.engine.rebalance(DAY1)).values()) == {"submitted"}
    world.fake.now = DAY2
    assert set(statuses(world.engine.rebalance(DAY2)).values()) == {"open"}
    assert world.approvals.pending(DAY2) == [] and len(world.fake.placed()) == 3


def test_buys_wait_for_sells_and_follow_without_a_refusal(live_world):
    world = live_world()
    world.engine.rebalance(DAY1)
    world.fake.fill()
    world.engine.rebalance(DAY1_LATE)  # reconciles the three fills
    assert set(world.ledger.positions()) == {"GLD", "QQQ", "SPY"} and world.ledger.open_orders() == []
    world.winners[:] = ["IWM", "QQQ", "SPY"]  # GLD is replaced by IWM
    world.fake.now = DAY2
    step = statuses(world.engine.rebalance(DAY2))
    assert step == {("GLD", "sell"): "submitted", ("IWM", "buy"): "waiting_for_sells"}
    assert world.ledger.activity(kind="refused") == []  # a normal rotation alarms nobody
    assert statuses(world.engine.rebalance(DAY2))[("IWM", "buy")] == "waiting_for_sells"
    world.fake.fill()
    done = statuses(world.engine.rebalance(DAY2))
    assert done == {("IWM", "buy"): "submitted"}
    world.fake.fill()
    assert world.engine.rebalance(DAY2) == []
    assert set(world.ledger.positions()) == {"IWM", "QQQ", "SPY"}
    assert world.engine.check_books(DAY2) == [] and not world.engine.needs_attention()


def test_liquidate_does_not_sell_shares_already_covered_by_an_open_sell(live_world):
    world = live_world()
    world.engine.rebalance(DAY1)
    world.fake.fill()
    world.engine.reconcile_open()
    first = world.engine.liquidate()
    second = world.engine.liquidate()
    assert {item["status"] for item in first} == {"submitted"} and {item["status"] for item in second} == {"open"}
    sells = [args for args in world.fake.placed() if args["side"] == "sell"]
    assert sorted(args["symbol"] for args in sells) == ["GLD", "QQQ", "SPY"]  # one sell each, not two
    world.fake.fill()
    world.engine.reconcile_open()
    assert world.ledger.positions() == {} and world.engine.liquidate() == []


# ---------------------------------------------------------------- D2: reconcile by order id, no guessing


def test_orders_survive_utc_midnight_and_fill_once(live_world):
    world = live_world()
    world.engine.rebalance(DAY1)
    for moment in ("2026-11-02T23:59:00+00:00", "2026-11-03T00:00:30+00:00", "2026-11-03T00:01:30+00:00"):
        world.fake.now = moment
        assert {item["status"] for item in world.engine.reconcile_open()} == {"submitted"}
    assert all("order_id" in args for name, args in world.fake.calls if name == "get_equity_orders")
    world.fake.fill()
    assert {item["status"] for item in world.engine.reconcile_open()} == {"filled"}
    world.engine.reconcile_open()
    assert {s: p["quantity"] for s, p in world.ledger.positions().items()} == {"GLD": 1.0, "QQQ": 0.5, "SPY": 0.25}
    assert world.ledger.cash_usd() == 0.0 and world.engine.status()["equity_usd"] == 300.0
    assert world.engine.sync_live_cash() == 0.0  # nothing invented: the books already agree


def test_a_failed_lookup_never_turns_an_order_into_not_found(live_world):
    world = live_world()
    world.engine.rebalance(DAY1)
    world.fake.fail.add("get_equity_orders")
    world.fake.now = DAY2
    assert set(statuses(world.engine.rebalance(DAY2)).values()) == {"open"}
    assert {order["state"] for order in world.engine.open_orders()} == {"submitted"}
    assert len(world.fake.placed()) == 3


def test_uncertain_order_keeps_its_ref_on_later_days_and_is_never_guessed(live_world):
    world = live_world(winners=("SPY",), top_n=1, max_order_usd=300.0)
    world.fake.place_error = ConnectionError("dropped")
    first = world.engine.rebalance(DAY1)
    assert statuses(first) == {("SPY", "buy"): "uncertain"}
    ref = world.fake.placed()[0]["ref_id"]
    # Another agent order for the same fund and side appears later. It is not ours and must not be credited.
    world.fake.now = DAY1_LATE
    world.fake.orders.append({"id": "someone-else", "ref_id": "other", "symbol": "SPY", "side": "buy", "state": "filled",
                              "created_at": DAY1_LATE, "cumulative_quantity": "0.75", "average_price": "400",
                              "agent_initiated": True, "placed_agent": "agentic"})
    world.fake.fail.add("get_equity_orders")
    assert statuses(world.engine.rebalance(DAY1_LATE)) == {("SPY", "buy"): "open"}  # look-up failed: no resend
    assert len(world.fake.placed()) == 1
    world.fake.fail.clear()
    world.fake.now = DAY2
    resent = world.engine.rebalance(DAY2)  # the look-up succeeds, finds no such ref: same ref is sent again
    assert statuses(resent) == {("SPY", "buy"): "submitted"}
    assert [args["ref_id"] for args in world.fake.placed()] == [ref, ref]
    assert world.ledger.positions() == {} and len(world.ledger.orders_book()) == 1  # one order, one book entry


def test_lost_order_that_did_arrive_is_not_duplicated_by_the_retry(live_world):
    world = live_world(winners=("SPY",), top_n=1, max_order_usd=300.0)
    world.fake.place_error = TimeoutError("no answer")
    world.fake.lost_order_arrives = True
    world.engine.rebalance(DAY1)
    assert len(world.fake.orders) == 1
    world.engine.rebalance(DAY1_LATE)  # reconcile: not visible by ref; idempotent re-send returns the same order
    assert len(world.fake.orders) == 1 and len({args["ref_id"] for args in world.fake.placed()}) == 1
    world.fake.fill()
    world.engine.reconcile_open()
    assert world.ledger.positions()["SPY"]["quantity"] == 0.75 and world.engine.check_books(DAY1_LATE) == []


def test_position_mismatch_stops_buys_and_tells_the_owner(live_world):
    world = live_world()
    told = []
    world.engine.notify = told.append
    world.fake.holdings["TLT"] = 2.0  # the broker holds something the ledger knows nothing about
    results = world.engine.rebalance(DAY1)
    assert {item["status"] for item in results} == {"refused"} and {item["blocked_by"] for item in results} == {"attention"}
    assert world.fake.placed() == [] and world.engine.needs_attention()
    text = world.engine.attention_file.read_text(encoding="utf-8")
    assert "TLT" in text and "NO NEW BUYS" in text
    assert told and "TLT" in told[0] and world.engine.status()["needs_attention"] is True
    assert world.engine.sync_live_cash() is None  # no deposit or withdrawal is invented meanwhile
    sold = world.engine.liquidate()  # what the BROKER reports can still be sold
    assert [(item["symbol"], item["status"]) for item in sold] == [("TLT", "submitted")]
    world.fake.fill()
    world.engine.reconcile_open()  # the fill does not fit the ledger (it never held TLT); the books now agree
    assert world.engine.check_books(DAY1) == [] and not world.engine.needs_attention()
    assert len(told) == 2


def test_owner_can_acknowledge_a_difference_by_deleting_the_file(live_world):
    world = live_world()
    world.fake.holdings["TLT"] = 2.0
    world.engine.check_books(DAY1)
    assert world.engine.needs_attention()
    world.engine.attention_file.unlink()
    assert world.engine.check_books(DAY1) and not world.engine.needs_attention()  # same difference: not raised again
    world.fake.holdings["IWM"] = 1.0
    world.engine.check_books(DAY1)
    assert world.engine.needs_attention()  # a new difference is raised
    # Even when acknowledged, shares the broker reports count against the pot cap.
    world.engine.attention_file.unlink()
    world.engine.check_books(DAY1)
    results = statuses(world.engine.rebalance(DAY1))
    assert "refused" in results.values() and world.fake.dollars_placed() <= 300.0 - 2 * 80.0 - 50.0 + 0.01


def test_unreadable_positions_hold_buys_without_raising_the_alarm(live_world):
    world = live_world()
    world.fake.fail.add("get_equity_positions")
    results = world.engine.rebalance(DAY1)
    assert {item["blocked_by"] for item in results} == {"attention"} and world.fake.placed() == []
    assert not world.engine.needs_attention()
    world.fake.fail.clear()
    assert set(statuses(world.engine.rebalance(DAY1)).values()) == {"submitted"}


def test_order_open_for_more_than_a_trading_day_needs_attention(live_world):
    world = live_world()
    world.engine.rebalance(DAY1)
    assert world.engine.check_books(DAY1_LATE) == []
    issues = world.engine.check_books(DAY3)
    assert len(issues) == 3 and "still unresolved" in issues[0] and world.engine.needs_attention()


def test_cash_sync_records_owner_transfers_only_when_everything_is_settled(live_world):
    world = live_world()
    world.fake.buying_power = 350.0
    assert world.engine.sync_live_cash() == 50.0 and world.ledger.net_deposits_usd() == 350.0
    assert world.engine.sync_live_cash() == 0.0
    world.engine.rebalance(DAY1)
    world.fake.buying_power = 999.0
    assert world.engine.sync_live_cash() is None and world.ledger.net_deposits_usd() == 350.0  # orders are open
    assert len(world.ledger.activity(kind="sync")) == 1


# ---------------------------------------------------------------- D4: live books are never shown or traded as practice


def test_failed_account_check_shows_live_paused_not_practice(live_world):
    world = live_world()
    world.engine.rebalance(DAY1)
    world.fake.fill()
    world.engine.reconcile_open()
    world.fake.fail.add("get_accounts")
    world.engine.recheck_gate()
    status = world.engine.status()
    assert status["mode"] == "live" and status["live_paused"] is True and "get_accounts" in status["mode_reason"]
    assert set(status["positions"]) == {"GLD", "QQQ", "SPY"}
    before = len(world.fake.placed())
    assert world.engine.rebalance(DAY2) == []
    sold = world.engine.liquidate()
    assert {item["status"] for item in sold} == {"error"} and len(world.fake.placed()) == before
    app = DashboardApp(world.engine, world.ledger, world.approvals, "token-123456", 8123)
    headers = {"Authorization": "Bearer token-123456", "Host": "127.0.0.1:8123", "Content-Type": "application/json"}
    code = json.loads(app.handle("POST", "/api/liquidate", headers, b'{"symbol": null}')[2])["confirm_code"]
    answer = json.loads(app.handle("POST", "/api/liquidate/confirm", headers, json.dumps({"confirm_code": code}).encode())[2])
    assert answer["ok"] is False and answer["failed"] == 3 and "not allowed" in answer["message"]
    assert set(world.ledger.positions()) == {"GLD", "QQQ", "SPY"}


def test_real_orders_wait_for_market_hours_when_the_application_says_so(live_world):
    world = live_world()
    world.engine.market_open = lambda: False
    results = world.engine.rebalance(DAY1)
    assert {item["status"] for item in results} == {"refused"} and {item["blocked_by"] for item in results} == {"market_closed"}
    assert world.fake.placed() == [] and world.ledger.open_orders() == []
    world.engine.market_open = lambda: True
    assert set(statuses(world.engine.rebalance(DAY1)).values()) == {"submitted"}


# ---------------------------------------------------------------- D5: an approval covers one order


def test_approval_does_not_cover_a_different_amount(make_engine, ledger, approvals, real_orders):
    try:
        from .conftest import SYMBOLS, default_closes, falling
    except ImportError:
        from conftest import SYMBOLS, default_closes, falling

    engine = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA", approval_threshold_usd=1e9))
    engine.rebalance(DAY1)  # holds AAA, BBB, CCC, 100 USD each
    strict = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA"), deposit=0)  # every order needs approval
    strict.price_table["AAA"] = 112.0
    strict.quote = strict.price_table.__getitem__
    strict.broker.quote = strict.quote
    first = statuses(strict.rebalance(DAY1_LATE))
    assert first[("AAA", "sell")] == "pending_approval"
    (asked,) = [item for item in approvals.pending(DAY1_LATE) if item["order"]["side"] == "sell"]
    assert asked["order"]["notional_usd"] == pytest.approx(12.0)  # trim AAA back to its 100 USD target
    approvals.approve(asked["id"], by="owner", now=DAY1_LATE)
    closes = default_closes()
    closes["AAA"] = falling(112.0)  # the targets change: now the whole AAA position should go
    strict.month_end_closes = lambda: closes
    second = statuses(strict.rebalance(DAY1_LATE))
    assert second[("AAA", "sell")] == "pending_approval"  # a new request, not the old approval
    assert ledger.positions()["AAA"]["quantity"] == 1.0   # nothing was sold on the old "yes"
    fresh = [item for item in approvals.pending(DAY1_LATE) if item["order"]["side"] == "sell"]
    assert len(fresh) == 1 and fresh[0]["id"] != asked["id"] and fresh[0]["order"]["quantity"] == 1.0
    assert approvals.get(asked["id"])["consumed"] is True  # the old approval can never be used


def test_approval_is_void_after_its_trading_day(make_engine, ledger, approvals, real_orders):
    try:
        from .conftest import SYMBOLS, SpyBroker
    except ImportError:
        from conftest import SYMBOLS, SpyBroker

    spy = SpyBroker()
    engine = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA"), broker=spy)
    future = "2031-03-03T15:00:00+00:00"  # ahead of the real clock, so "a later day" is unambiguous
    engine.rebalance(future)
    for item in approvals.pending(now=future):
        approvals.approve(item["id"], by="owner", now="2031-03-03T15:05:00+00:00")
    engine.stop_file.write_text("stop", encoding="utf-8")
    assert {item["status"] for item in engine.rebalance("2031-03-03T15:10:00+00:00")} == {"refused"}
    engine.stop_file.unlink()
    weeks_later = "2031-03-28T15:00:00+00:00"
    results = engine.rebalance(weeks_later)
    assert {item["status"] for item in results} == {"pending_approval"} and spy.calls == []  # Resume revives nothing
    assert len(approvals.pending(now=weeks_later)) == 3
    for item in approvals.pending(now=weeks_later):
        approvals.approve(item["id"], by="owner", now=weeks_later)
    engine.rebalance(weeks_later)
    assert len(spy.calls) == 3


def test_approval_within_tolerance_is_used_and_buys_never_exceed_it(make_engine, ledger, approvals, real_orders):
    try:
        from .conftest import SYMBOLS
    except ImportError:
        from conftest import SYMBOLS

    engine = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA"))
    engine.rebalance(DAY1)
    for item in approvals.pending(DAY1):
        approvals.approve(item["id"], by="owner", now=DAY1)
    ledger.record_withdrawal(3.0, "small-change")  # targets shrink by 1 USD each: inside the tolerance
    results = engine.rebalance(DAY1)
    assert {item["status"] for item in results} == {"filled"}
    assert all(item["notional_usd"] <= 100.0 for item in results)
