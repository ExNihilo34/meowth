"""Round 2 (review findings G1-G4, G8, G10, G12, G14, H1, H2): one send gate, bounded re-sends, settling, approvals."""

import sqlite3
import time
from datetime import datetime, timedelta, timezone

import pytest

import meowth.engine as engine_module
from meowth import scheduler
from meowth.broker import review_verdict
from meowth.config import Config
from meowth.discord_adapter import describe

try:  # works with every pytest import mode
    from .conftest import SYMBOLS, SpyBroker
except ImportError:
    from conftest import SYMBOLS, SpyBroker

DAY1 = "2026-11-02T15:00:00+00:00"       # Monday 10:00 New York
DAY1_LATE = "2026-11-02T20:00:00+00:00"
DAY2 = "2026-11-03T16:30:00+00:00"       # more than 24 hours after the first send
DAY3 = "2026-11-04T16:30:00+00:00"
DAY4 = "2026-11-05T16:30:00+00:00"
DAY5 = "2026-11-06T16:30:00+00:00"


def statuses(results):
    return {(item["symbol"], item["side"]): item["status"] for item in results}


def one_fund(live_world, **overrides):
    return live_world(winners=("SPY",), top_n=1, max_order_usd=300.0, **overrides)


def no_order_id(world):
    """The place call answers, but without any order id, and the broker keeps no such order."""
    world.fake._place_equity_order = lambda args: {"status": "received"}


# ---------------------------------------------------------------- G1: every send passes the same gate


def test_a_resend_is_refused_while_stop_is_on(live_world):
    world = one_fund(live_world)
    world.fake.place_error = ConnectionError("dropped")
    assert statuses(world.engine.rebalance(DAY1)) == {("SPY", "buy"): "uncertain"}
    world.engine.stop_file.write_text("stop", encoding="utf-8")
    world.fake.now = DAY1_LATE
    (held,) = world.engine.rebalance(DAY1_LATE)  # looked up, not found: the re-send must pass the kill switch too
    assert held["status"] == "refused" and held["blocked_by"] == "stop" and len(world.fake.placed()) == 1
    world.engine.stop_file.unlink()
    assert statuses(world.engine.rebalance(DAY1_LATE)) == {("SPY", "buy"): "submitted"}
    first, second = world.fake.placed()
    assert first["ref_id"] == second["ref_id"]
    assert world.engine.status()["reserved_usd"] == 300.0  # the re-send replaced its own reservation


def test_a_resend_counts_for_the_daily_order_limit(live_world):
    world = one_fund(live_world, max_orders_per_day=1)
    world.fake.place_error = ConnectionError("dropped")
    world.engine.rebalance(DAY1)
    (held,) = world.engine.rebalance(DAY1_LATE)  # today's one order was used by the first send
    assert held["status"] == "refused" and held["blocked_by"] == "daily_limit" and len(world.fake.placed()) == 1
    world.fake.now = DAY2
    assert statuses(world.engine.rebalance(DAY2)) == {("SPY", "buy"): "submitted"}
    assert world.ledger.order_refs_on("2026-11-03") == 1  # the re-send is that day's order


def test_a_resend_is_held_while_meowth_needs_attention(live_world):
    world = one_fund(live_world)
    world.fake.place_error = ConnectionError("dropped")
    world.engine.rebalance(DAY1)
    world.fake.holdings["TLT"] = 2.0  # the broker holds something the ledger does not know
    (held,) = world.engine.rebalance(DAY1_LATE)
    assert held["status"] == "refused" and held["blocked_by"] == "attention" and len(world.fake.placed()) == 1


# ---------------------------------------------------------------- G2: a place answer without an order id


def test_an_order_without_an_id_is_sent_again_at_most_twice_then_needs_attention(live_world):
    world = one_fund(live_world)
    no_order_id(world)
    assert statuses(world.engine.rebalance(DAY1)) == {("SPY", "buy"): "uncertain"}
    world.engine.rebalance(DAY1_LATE)            # looked up, not found: first re-send
    assert len(world.fake.placed()) == 2
    world.engine.rebalance(DAY1_LATE)            # not twice on one day
    assert len(world.fake.placed()) == 2
    for moment in (DAY2, DAY3, DAY4):            # second re-send on the next day, then never again
        world.fake.now = moment
        last = world.engine.rebalance(moment)
    assert len(world.fake.placed()) == 3 and len({args["ref_id"] for args in world.fake.placed()}) == 1
    assert statuses(last) == {("SPY", "buy"): "open"} and "settle" in last[0]["reason"]
    assert world.engine.needs_attention() and world.engine.status()["reserved_usd"] == 300.0
    text = world.engine.attention_file.read_text(encoding="utf-8")
    (order,) = world.engine.open_orders()
    assert order["stuck"] and order["resends"] == 2 and "settle" in order["waiting_for"]
    assert order["settle_command"] in text and "python -m meowth orders" in text
    assert "Check the Robinhood app first, then run ONE of" in text


def test_an_order_waiting_in_the_robinhood_app_is_never_sent_again(live_world):
    world = one_fund(live_world)
    world.fake.review = {"order_checks": [], "customer_approval_required": True}
    no_order_id(world)
    told = []
    world.engine.notify = told.append
    world.engine.rebalance(DAY1)
    assert any("Approve or decline it" in line and "Robinhood app" in line for line in told)
    # shares arrive before any answer names the order: the owner is asked to settle it
    world.fake.holdings["SPY"] = 0.75
    (issue,) = world.engine.check_books(DAY1_LATE)
    assert "no confirmation" in issue and "settle" in issue and world.engine.needs_attention()
    world.fake.holdings["SPY"] = 0.0
    for moment in (DAY1_LATE, DAY2, DAY3):
        world.fake.now = moment
        again = world.engine.rebalance(moment)
        assert statuses(again) == {("SPY", "buy"): "open"} and "Robinhood app" in again[0]["reason"]
    assert len(world.fake.placed()) == 1  # held open, never re-sent
    (order,) = world.engine.open_orders()
    assert order["waiting_in_app"] and order["state"] == "uncertain" and "Robinhood app" in order["waiting_for"]
    assert world.engine.status()["reserved_usd"] == 300.0
    # the owner approves it in the app: the broker now lists it under our reference, with its id
    ref = world.fake.placed()[0]["ref_id"]
    world.fake.orders.append({"id": "order-9", "ref_id": ref, "symbol": "SPY", "side": "buy", "state": "queued",
                              "created_at": DAY3, "dollar_amount": "300.00", "quantity": None, "cumulative_quantity": "0",
                              "average_price": None})
    world.fake.fill()
    world.engine.reconcile_open()
    assert world.ledger.positions()["SPY"]["quantity"] == 0.75 and world.ledger.open_orders() == []


def test_an_unconfirmed_order_whose_fund_left_the_plan_is_not_forgotten(live_world):
    world = one_fund(live_world)
    world.fake.place_error = ConnectionError("dropped")
    world.engine.rebalance(DAY1)
    world.winners[:] = ["GLD"]               # the target changes: SPY is no longer planned, so it is never re-sent
    world.engine.stop_file.write_text("stop", encoding="utf-8")  # (keeps the GLD buy out of this picture)
    for moment in (DAY1_LATE, DAY2, DAY3):
        world.fake.now = moment
        world.engine.rebalance(moment)
        assert len(world.fake.placed()) == 1 and not world.engine.needs_attention()  # its re-send days
    world.fake.now = DAY4
    world.engine.rebalance(DAY4)
    assert world.engine.needs_attention() and "settle" in world.engine.attention_text()[0]
    assert world.engine.status()["reserved_usd"] == 300.0
    (order,) = world.engine.open_orders()
    assert order["state"] == "not_found" and order["stuck"]


# ---------------------------------------------------------------- G3: when the month is done


def test_a_skipped_attempt_is_told_apart_from_an_empty_plan(live_world):
    world = live_world()
    world.fake.agentic = False  # the account check fails: nothing is planned at all
    assert world.engine.rebalance(DAY1) == [] and world.engine.last_skip
    done, why = world.engine.month_settled(DAY1)
    assert done is False and why
    world.fake.agentic = True
    world.engine.recheck_gate()
    assert set(statuses(world.engine.rebalance(DAY1)).values()) == {"submitted"} and world.engine.last_skip is None
    assert world.engine.month_settled(DAY1) == (False, "3 order(s) are still to be carried out")
    world.fake.fill()
    world.engine.reconcile_open()
    assert world.engine.rebalance(DAY1_LATE) == [] and world.engine.last_skip is None
    assert world.engine.month_settled(DAY1_LATE) == (True, "")


def test_month_is_not_settled_while_an_approval_waits(make_engine, real_orders, approvals):
    engine = make_engine(broker=SpyBroker())
    engine.rebalance(DAY1)
    assert engine.month_settled(DAY1)[0] is False
    for item in approvals.pending(DAY1):
        approvals.approve(item["id"], by="owner", now=DAY1)
    assert engine.month_settled(DAY1)[0] is False  # approved and unused is not finished either


def test_a_denied_order_is_decided_and_leftover_requests_are_closed_with_a_word(make_engine, real_orders, approvals, ledger):
    engine = make_engine(broker=SpyBroker())
    engine.rebalance(DAY1)
    asked = {item["order"]["symbol"]: item["id"] for item in approvals.pending(DAY1)}
    for approval_id in asked.values():
        approvals.deny(approval_id, by="owner", now=DAY1)
    assert engine.month_settled(DAY1) == (True, "")        # the owner said no three times: nothing is left to do
    # Another month's picture: a yes and a request for orders that are no longer planned
    second = approvals.request({"symbol": "AAA", "side": "sell", "notional_usd": 10.0, "month": "2026-11"}, now=DAY1)
    third = approvals.request({"symbol": "BBB", "side": "sell", "notional_usd": 10.0, "month": "2026-11"}, now=DAY1)
    approvals.approve(second, by="owner", now=DAY1)
    assert engine.month_settled(DAY1) == (True, "")
    assert approvals.get(second)["consumed"] is True and approvals.get(third)["status"] == "denied"
    lines = [row["message"] for row in ledger.activity(kind="approval")]
    assert any("is void (the order is no longer needed)" in line for line in lines)
    assert any("was withdrawn: the order is no longer needed" in line for line in lines)
    assert engine.approved_waiting() == [] and approvals.pending(DAY1) == []


# ---------------------------------------------------------------- G4: the owner settles a stuck order


def stuck_order(live_world):
    world = one_fund(live_world)
    no_order_id(world)
    for moment in (DAY1, DAY1_LATE, DAY2, DAY3):
        world.fake.now = moment
        world.engine.rebalance(moment)
    (order,) = world.engine.open_orders()
    assert order["stuck"] and world.engine.needs_attention()
    return world, order["ref_id"]


def test_owner_settles_a_stuck_order_as_cancelled(live_world):
    world, ref = stuck_order(live_world)
    preview = world.engine.settle_order(ref[:8], filled=False)
    assert preview["recorded"] is False and "Would record" in preview["message"] and len(world.ledger.open_orders()) == 1
    done = world.engine.settle_order(ref[:8], filled=False, confirm=True)
    assert done["recorded"] is True and done["issues"] == []
    assert world.ledger.open_orders() == [] and world.engine.status()["reserved_usd"] == 0.0
    assert not world.engine.needs_attention()  # the books agree: buying is allowed again
    assert "settled by owner" in world.ledger.activity(kind="settle")[0]["message"]
    with pytest.raises(ValueError):
        world.engine.settle_order(ref[:8], filled=False, confirm=True)  # no longer open
    with pytest.raises(ValueError):
        world.engine.settle_order("ab", filled=False, confirm=True)     # too short to name one order


def test_owner_settles_a_stuck_order_as_filled_and_the_books_must_agree(live_world):
    world, ref = stuck_order(live_world)
    with pytest.raises(ValueError):
        world.engine.settle_order(ref[:8], filled=True, quantity=0.75, confirm=True)  # a fill needs a price
    told = world.engine.settle_order(ref[:8], filled=True, quantity=0.75, price=400.0, confirm=True)
    assert world.ledger.positions()["SPY"]["quantity"] == 0.75 and world.ledger.open_orders() == []
    # Robinhood holds no such shares: the positions comparison stays the safety net
    assert told["issues"] and "still differ" in told["message"] and world.engine.needs_attention()
    world.fake.holdings["SPY"] = 0.75
    assert world.engine.check_books(DAY3) == [] and not world.engine.needs_attention()


def test_a_stuck_order_is_named_again_every_day_after_the_file_is_deleted(live_world, monkeypatch):
    world, _ref = stuck_order(live_world)
    told = []
    world.engine.notify = told.append
    world.engine.attention_file.unlink()   # the owner read it and deleted it
    world.engine.check_books(DAY3)
    world.engine.check_books(DAY3)
    assert told == [] and not world.engine.attention_file.exists()  # acknowledged: not raised twice the same day
    real = engine_module.utc_now()
    monkeypatch.setattr(engine_module, "utc_now", lambda: real + timedelta(days=1))
    world.engine.check_books(DAY4)
    world.engine.check_books(DAY4)
    assert len(told) == 1 and "Still unresolved" in told[0] and "settle" in told[0]  # once a day, never silent
    assert world.engine.status()["reserved_usd"] == 300.0


# ---------------------------------------------------------------- G12: attention is not cleared while an order is in flight


def test_attention_stays_while_the_differing_fund_has_an_order_in_flight(live_world):
    world = one_fund(live_world)
    world.engine.rebalance(DAY1)
    world.fake.fill()
    world.engine.reconcile_open()
    told = []
    world.engine.notify = told.append
    world.fake.holdings["SPY"] = 1.0  # the broker holds more SPY than the ledger's 0.75
    assert world.engine.check_books(DAY1_LATE) and world.engine.needs_attention()
    world.fake.now = DAY1_LATE
    assert world.engine.liquidate("SPY")[0]["status"] == "submitted"   # an order for SPY is now in flight
    assert world.engine.check_books(DAY1_LATE) == []                   # SPY is "not yet known" ...
    assert world.engine.needs_attention()                              # ... which clears nothing
    assert not any("agree with Robinhood again" in line for line in told)
    world.winners[:] = ["GLD"]
    blocked = statuses(world.engine.rebalance(DAY1_LATE))
    assert blocked[("GLD", "buy")] == "refused" and world.fake.dollars_placed() == 300.0  # no buy for any fund


# ---------------------------------------------------------------- G8 / G10 / H1 / H2: approvals


def at(text):
    return datetime.fromisoformat(text)


def test_next_window_and_approval_validity():
    opens, closes = scheduler.next_window(at("2026-11-02T15:00:00+00:00"))        # Monday, inside the window
    assert (opens.isoformat(), closes.isoformat()) == ("2026-11-03T15:00:00+00:00", "2026-11-03T20:30:00+00:00")
    friday_evening = at("2026-11-07T02:00:00+00:00")                               # Friday 18:00 in Seattle
    assert scheduler.approval_good_until(friday_evening).isoformat() == "2026-11-09T20:30:00+00:00"  # Monday's close
    before_open = at("2026-11-03T13:00:00+00:00")
    assert scheduler.next_window(before_open)[0].isoformat() == "2026-11-03T15:00:00+00:00"
    half_day = scheduler.approval_good_until(at("2026-11-26T20:00:00+00:00"))      # Thanksgiving -> Friday, early close
    assert half_day.isoformat() == "2026-11-27T17:30:00+00:00"
    assert half_day.tzinfo == timezone.utc


def approving_engine(make_engine):
    spy = SpyBroker()
    return make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA"), broker=spy), spy


def test_a_yes_given_in_the_evening_is_used_the_next_morning(make_engine, approvals, real_orders):
    engine, spy = approving_engine(make_engine)
    engine.rebalance("2031-03-03T15:00:00+00:00")          # Monday 10:00 New York
    evening = "2031-03-04T02:00:00+00:00"                  # Monday 18:00 in Seattle: the market is closed
    for item in approvals.pending(evening):
        assert approvals.approve(item["id"], by="owner", now=evening)
    results = engine.rebalance("2031-03-04T15:00:00+00:00")  # Tuesday's window
    assert {item["status"] for item in results} == {"filled"} and len(spy.calls) == 3


def test_an_approval_is_void_after_the_next_window_and_void_never_releases(make_engine, approvals, ledger, real_orders):
    engine, spy = approving_engine(make_engine)
    engine.rebalance("2031-03-03T15:00:00+00:00")
    given = "2031-03-03T15:05:00+00:00"                    # good until Tuesday's close
    old = [item["id"] for item in approvals.pending(given)]
    for approval_id in old:
        approvals.approve(approval_id, by="owner", now=given)
    wednesday = "2031-03-05T15:00:00+00:00"
    results = engine.rebalance(wednesday)
    assert {item["status"] for item in results} == {"pending_approval"} and spy.calls == []
    assert all(approvals.get(approval_id)["consumed"] for approval_id in old)
    voided = [row for row in ledger.activity(kind="approval") if row["data"].get("void")]
    assert len(voided) == 3 and "a new one is needed" in voided[0]["message"]
    again = engine.rebalance("2031-03-05T15:01:00+00:00")  # the same day: a void approval is not "sent"
    assert {item["status"] for item in again} == {"pending_approval"} and spy.calls == []
    assert len(approvals.pending("2031-03-05T15:01:00+00:00")) == 3


def test_stop_then_resume_on_the_same_day_needs_new_approvals(make_engine, approvals, real_orders):
    engine, spy = approving_engine(make_engine)
    engine.rebalance(DAY1)
    for item in approvals.pending(DAY1):
        approvals.approve(item["id"], by="owner", now=DAY1)
    engine.stop_file.write_text("stop", encoding="utf-8")
    assert {item["status"] for item in engine.rebalance("2026-11-02T15:10:00+00:00")} == {"refused"}
    engine.stop_file.unlink()
    resumed = engine.rebalance("2026-11-02T15:20:00+00:00")
    assert {item["status"] for item in resumed} == {"pending_approval"} and spy.calls == []


def test_approvals_are_requested_at_the_engines_clock(make_engine, approvals, real_orders):
    approvals.ttl_seconds = 60
    engine, spy = approving_engine(make_engine)
    engine.rebalance(DAY1)
    asked = approvals.all(DAY1)
    assert len(asked) == 3 and {item["created_at"] for item in asked} == {DAY1}  # H1: not the real clock
    late = "2026-11-02T15:02:00+00:00"
    assert all(approvals.approve(item["id"], "owner", now=late) is False for item in asked)  # expired after 60 s
    engine.rebalance(late)
    assert spy.calls == []


def test_an_approval_consumed_elsewhere_releases_nothing(make_engine, approvals, real_orders):
    engine, spy = approving_engine(make_engine)
    engine.rebalance(DAY1)
    for item in approvals.pending(DAY1):
        assert approvals.approve(item["id"], by="owner", now=DAY1)
        assert approvals.consume(item["id"]) is True  # H2: used up by someone other than the engine
    results = engine.rebalance("2026-11-02T15:01:00+00:00")
    assert spy.calls == [] and {item["status"] for item in results} == {"pending_approval"}  # a new yes is needed


def test_requests_say_until_when_a_yes_is_good():
    text = describe({"order": {"symbol": "SPY", "side": "buy", "notional_usd": 100.0}, "expires_at": "2026-11-03T15:00:00+00:00"})
    assert "good until" in text and "asks again" in text


def test_discord_shows_good_until_in_the_pcs_own_time_zone():
    # 1.3.0: was skipped on Windows (no time.tzset there). The zone is now handed in, so it runs everywhere.
    from zoneinfo import ZoneInfo

    from meowth.discord_adapter import good_until

    seattle = ZoneInfo("America/Los_Angeles")
    shown = good_until(at("2026-11-07T02:00:00+00:00"), tz=seattle)   # Friday evening in Seattle
    assert shown == "Mon 09 Nov 12:30 PST"                            # Monday's window closes 15:30 New York = 12:30 Seattle
    assert "PDT" in good_until(at("2026-07-10T02:00:00+00:00"), tz=seattle)
    # with no zone named it is the PC's own zone: same moment, and the zone's own name is on the end
    moment = at("2026-11-07T02:00:00+00:00")
    here = good_until(moment)
    local_name = scheduler.approval_good_until(moment).astimezone().tzname()
    assert here.endswith(local_name) and here[:3] in {"Mon", "Sun", "Tue"}


# ---------------------------------------------------------------- G14: review answers fail closed


@pytest.mark.parametrize("extra", [
    {"warnings": ["price moved"]}, {"alerts": [{"text": "x"}]}, {"errors": ["no"]}, {"error": "not allowed"},
    {"warnings": "check this"},
])
def test_review_with_a_warning_beside_empty_order_checks_is_not_clean(extra):
    clean, reason, _app = review_verdict({"order_checks": [], **extra})
    assert clean is False and reason
    wrapped = review_verdict({"data": {"order_checks": [], **extra}, "guide": "text"})
    assert wrapped[0] is False


def test_review_with_empty_alert_fields_is_clean():
    assert review_verdict({"order_checks": [], "alerts": [], "warnings": [], "errors": None, "error": ""})[0] is True
    assert review_verdict({"order_checks": [], "alerts": [], "customer_approval_required": True}) == (True, "", True)


# ---------------------------------------------------------------- K1: settle is neutral, checked and can be undone


def test_the_suggested_settle_command_assumes_nothing_and_never_carries_yes(live_world):
    world, ref = stuck_order(live_world)
    command = world.engine.open_orders()[0]["settle_command"]
    short = ref[:8]
    assert f"--ref {short} --cancelled " in command and f"--ref {short} --filled --quantity Q --price P" in command
    assert "add --yes only after reading the preview" in command
    for text in (command, world.engine.attention_file.read_text(encoding="utf-8"), world.engine.attention_text()[0]):
        assert "--cancelled --yes" not in text and "--price P --yes" not in text and "--yes " not in text.replace("add --yes only", "")


def test_the_settle_command_is_offered_only_when_meowth_has_stopped_trying(live_world, monkeypatch):
    world = one_fund(live_world)
    world.fake.place_error = ConnectionError("dropped")
    now = engine_module.utc_now()
    world.engine.rebalance(now.isoformat())
    (order,) = world.engine.open_orders()
    assert order["state"] == "uncertain" and order["stuck"] is False and order["still_checking"] is True
    assert order["settle_command"] == ""                   # Meowth is still looking it up
    world.engine.check_books(now.isoformat())
    world.fake.holdings["SPY"] = 0.75                      # needs-attention is raised for this very order
    world.engine.check_books(now.isoformat())
    (order,) = world.engine.open_orders()
    assert order["stuck"] is True and order["still_checking"] is False and "--filled" in order["settle_command"]
    world.fake.holdings["SPY"] = 0.0
    world.engine.check_books(now.isoformat())
    assert world.engine.open_orders()[0]["stuck"] is False
    monkeypatch.setattr(engine_module, "utc_now", lambda: now + timedelta(days=5))
    assert world.engine.open_orders()[0]["stuck"] is True  # open for more than a trading day


def test_an_order_waiting_in_the_app_gets_the_command_only_after_a_trading_day(live_world, monkeypatch):
    world = one_fund(live_world)
    world.fake.review = {"order_checks": [], "customer_approval_required": True}
    no_order_id(world)
    now = engine_module.utc_now()
    world.engine.rebalance(now.isoformat())
    world.engine.rebalance(now.isoformat())
    (order,) = world.engine.open_orders()
    assert order["waiting_in_app"] and not order["stuck"] and order["settle_command"] == ""
    monkeypatch.setattr(engine_module, "utc_now", lambda: now + timedelta(days=5))
    assert world.engine.open_orders()[0]["stuck"] and world.engine.open_orders()[0]["settle_command"]


def test_a_fill_far_from_the_orders_amount_is_refused_unless_forced(live_world):
    world, ref = stuck_order(live_world)                   # a 300 USD buy
    preview = world.engine.settle_order(ref[:8], filled=True, quantity=0.75, price=4.0)   # 400 typed as 4
    assert preview["recorded"] is False and "does NOT fit" in preview["message"] and "--force" in preview["message"]
    assert "about $300.00" in preview["message"] and "is $3.00" in preview["message"]
    with pytest.raises(ValueError, match="does NOT fit"):
        world.engine.settle_order(ref[:8], filled=True, quantity=0.75, price=4.0, confirm=True)
    assert len(world.ledger.open_orders()) == 1 and world.ledger.positions() == {}
    good = world.engine.settle_order(ref[:8], filled=True, quantity=0.74, price=400.0)    # within 10%
    assert "That fits the order" in good["message"] and "Add --yes" in good["message"]
    forced = world.engine.settle_order(ref[:8], filled=True, quantity=0.5, price=400.0, confirm=True, force=True)
    assert forced["recorded"] is True and world.ledger.positions()["SPY"]["quantity"] == 0.5
    assert world.ledger.activity(kind="settle")[0]["data"]["forced"] is True


def test_a_share_quantity_sell_is_checked_by_quantity_and_last_price(live_world):
    world = one_fund(live_world)
    world.engine.rebalance(DAY1)
    world.fake.fill()
    world.engine.reconcile_open()                          # holds 0.75 SPY (last price 400)
    world.fake.now = DAY1_LATE
    (sell,) = world.engine.liquidate("SPY")
    assert sell["status"] == "submitted"
    ref = sell["ref_id"][:8]
    for quantity, price in ((0.5, 400.0), (0.75, 300.0)):  # shares off by more than 1%; price off by more than 10%
        with pytest.raises(ValueError, match="does NOT fit"):
            world.engine.settle_order(ref, filled=True, quantity=quantity, price=price, confirm=True)
    text = world.engine.settle_order(ref, filled=True, quantity=0.75, price=300.0)["message"]
    assert "0.75 shares" in text and "last known price is 400.00 USD" in text
    done = world.engine.settle_order(ref, filled=True, quantity=0.75, price=395.0, confirm=True)
    assert done["recorded"] is True and world.ledger.positions() == {}


def money_state(ledger):
    return (ledger.cash_usd(), ledger.positions(), ledger.realized_pnl_usd(), ledger.lifetime_income_usd(),
            ledger.summary("2000-01-01", "2100-01-01")["realized_pnl_usd"], ledger.summary("2000-01-01", "2100-01-01")["fills"])


def test_a_wrong_cancelled_can_be_undone_and_settled_again(live_world):
    world = one_fund(live_world)
    world.engine.rebalance(DAY1)                           # acknowledged by the broker (order id known)
    for order in world.fake.orders:                        # filled, but under field names Meowth cannot read
        order.update(state="filled", filled_shares="0.75")
    world.fake.holdings["SPY"] = 0.75
    world.fake.now = DAY3
    world.engine.rebalance(DAY3)
    (order,) = world.engine.open_orders()
    assert order["state"] == "submitted" and order["stuck"]
    ref = order["ref_id"][:8]
    before = money_state(world.ledger)
    wrong = world.engine.settle_order(ref, filled=False, confirm=True)       # the owner picks the wrong form
    assert wrong["issues"] and "--undo" in wrong["message"] and world.engine.needs_attention()
    with pytest.raises(ValueError, match="no open order"):
        world.engine.settle_order(ref, filled=True, quantity=0.75, price=400.0, confirm=True)
    preview = world.engine.settle_order(ref, filled=False, undo=True)
    assert preview["recorded"] is False and "Would undo" in preview["message"] and world.ledger.open_orders() == []
    undone = world.engine.settle_order(ref, filled=False, undo=True, confirm=True)
    assert undone["recorded"] is True and money_state(world.ledger) == before
    (order,) = world.engine.open_orders()
    assert order["state"] == "submitted" and order["order_id_known"]         # back in the state it had
    assert "Settlement undone by owner" in world.ledger.activity(kind="settle")[0]["message"]
    with pytest.raises(ValueError, match="no order with that reference has a settlement"):
        world.engine.settle_order(ref, filled=False, undo=True, confirm=True)  # only the latest, only once
    world.engine.settle_order(ref, filled=True, quantity=0.75, price=400.0, confirm=True)
    assert world.ledger.positions()["SPY"]["quantity"] == 0.75 and world.engine.check_books(DAY3) == []
    assert not world.engine.needs_attention()


def test_undoing_a_mistyped_fill_restores_every_number_exactly(live_world):
    world = one_fund(live_world)
    world.engine.rebalance(DAY1)
    world.fake.fill()
    world.engine.reconcile_open()                          # holds 0.75 SPY, cost 300
    world.fake.now = DAY1_LATE
    ref = world.engine.liquidate("SPY")[0]["ref_id"][:8]   # a sell that then gets stuck
    before = money_state(world.ledger)
    world.engine.settle_order(ref, filled=True, quantity=0.75, price=4000.0, confirm=True, force=True)  # 400 typed as 4000
    assert world.ledger.lifetime_income_usd() == pytest.approx(2700.0) and world.ledger.positions() == {}
    world.engine.settle_order(ref, filled=True, undo=True, confirm=True)
    assert money_state(world.ledger) == before             # cash, position and cost, realized, lifetime income, summary
    assert world.ledger.lifetime_income_usd() == 0.0
    assert [row["kind"] for row in world.ledger.activity(limit=3)][:2] == ["settle", "reversal"]
    world.engine.settle_order(ref, filled=True, quantity=0.75, price=400.0, confirm=True)  # and settled again, correctly
    assert world.ledger.positions() == {} and world.ledger.lifetime_income_usd() == 0.0
    assert world.ledger.cash_usd() == pytest.approx(300.0)


def test_a_settlement_cannot_be_undone_once_its_shares_were_sold(live_world):
    world, ref = stuck_order(live_world)
    world.engine.settle_order(ref[:8], filled=True, quantity=0.75, price=400.0, confirm=True)
    world.ledger.record_fill("SPY", "sell", 0.25, 410.0, 0.0, "later-sale")
    state = money_state(world.ledger)
    with pytest.raises(ValueError, match="sold after it"):
        world.engine.settle_order(ref[:8], filled=True, undo=True, confirm=True)
    assert money_state(world.ledger) == state and world.ledger.open_orders() == []  # nothing changed


def test_reverse_fill_is_exact_with_an_earlier_position_and_refuses_spent_cash(ledger):
    ledger.record_deposit(1000.0, "d")
    ledger.record_fill("AAA", "buy", 3, 100.0, 1.0, "first")
    before = (ledger.cash_usd(), ledger.positions(), ledger.realized_pnl_usd())
    ledger.record_fill("AAA", "buy", 2, 7.77, 0.5, "typo")                  # blends into the average cost
    assert ledger.reverse_fill("typo") is True and ledger.reverse_fill("typo") is False
    assert (ledger.cash_usd(), ledger.positions(), ledger.realized_pnl_usd()) == before
    ledger.record_fill("AAA", "sell", 1, 150.0, 0.25, "wrong-sale")
    ledger.record_fill("BBB", "buy", 8, 100.0, 0.0, "spends-it")            # uses the cash that sale brought in
    with pytest.raises(ValueError, match="already been spent"):
        ledger.reverse_fill("wrong-sale")
    with pytest.raises(ValueError, match="no fill"):
        ledger.reverse_fill("nothing")
    with pytest.raises(sqlite3.IntegrityError):
        ledger._conn.execute("DELETE FROM entries")                         # still append-only
