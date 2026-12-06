"""1.6.1: split_orders = true: a buy above max_order_usd goes out in pieces, one after the other, also on one day."""

import pytest

from meowth.config import Config, load_config, unreachable_settings

DAY1 = "2026-11-02T15:00:00+00:00"       # Monday 10:00 New York
DAY1_B = "2026-11-02T15:05:00+00:00"
DAY1_C = "2026-11-02T15:10:00+00:00"
DAY1_D = "2026-11-02T15:15:00+00:00"


def statuses(results):
    return {(item["symbol"], item["side"]): item["status"] for item in results}


def spy_world(live_world, **overrides):
    """One fund only: 600 USD of SPY wanted, at most 250 USD per order."""
    settings = dict(deposit=600.0, pot_cap_usd=600.0, max_order_usd=250.0, split_orders=True,
                    winners=("SPY",), top_n=1)
    settings.update(overrides)
    return live_world(**settings)


def test_config_default_is_off_and_must_be_true_or_false(tmp_path):
    assert Config().split_orders is False
    path = tmp_path / "config.toml"
    path.write_text("split_orders = true\n", encoding="utf-8")
    assert load_config(path).split_orders is True
    path.write_text("split_orders = 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="split_orders"):
        load_config(path)


def test_the_cap_no_longer_makes_a_target_unreachable():
    blocked = Config(pot_cap_usd=1200.0, max_order_usd=250.0, core_weight=0.5)
    assert unreachable_settings(blocked)
    assert unreachable_settings(Config(pot_cap_usd=1200.0, max_order_usd=250.0, core_weight=0.5, split_orders=True)) == []


def test_without_the_setting_a_large_buy_is_refused_as_before(live_world):
    world = spy_world(live_world, split_orders=False)
    results = world.engine.rebalance(DAY1)
    assert statuses(results) == {("SPY", "buy"): "refused"} and world.fake.placed() == []


def test_a_large_buy_goes_out_in_pieces_one_after_the_other(live_world):
    world = spy_world(live_world)
    first = world.engine.rebalance(DAY1)
    assert statuses(first) == {("SPY", "buy"): "submitted"} and first[0]["notional_usd"] == 250.0
    assert [o["dollar_amount"] for o in world.fake.placed()] == ["250.00"]
    # while the first piece is open nothing follows it
    assert statuses(world.engine.rebalance(DAY1_B)) == {("SPY", "buy"): "open"} and len(world.fake.placed()) == 1
    world.fake.fill()
    second = world.engine.rebalance(DAY1_B)          # reconciles the fill, then sends the next piece the same day
    assert statuses(second) == {("SPY", "buy"): "submitted"}
    world.fake.fill()
    third = world.engine.rebalance(DAY1_C)
    assert statuses(third) == {("SPY", "buy"): "submitted"}
    world.fake.fill()
    assert world.engine.rebalance(DAY1_D) == []      # nothing is left to buy
    amounts = [float(o["dollar_amount"]) for o in world.fake.placed()]
    assert amounts == [250.0, 250.0, pytest.approx(100.0, abs=0.5)] and sum(amounts) <= 600.0
    assert len({o["ref_id"] for o in world.fake.placed()}) == 3      # three orders, three references
    assert world.ledger.positions()["SPY"]["quantity"] == pytest.approx(1.5, abs=0.01)
    assert world.engine.check_books(DAY1_D) == [] and not world.engine.needs_attention()


def test_pieces_count_against_the_daily_order_limit(live_world):
    world = spy_world(live_world, max_orders_per_day=2)
    world.engine.rebalance(DAY1)
    world.fake.fill()
    world.engine.rebalance(DAY1_B)
    world.fake.fill()
    third = world.engine.rebalance(DAY1_C)
    assert third[0]["status"] == "refused" and third[0]["blocked_by"] == "daily_limit" and len(world.fake.placed()) == 2
    next_day = "2026-11-03T15:00:00+00:00"
    world.fake.now = next_day
    assert statuses(world.engine.rebalance(next_day)) == {("SPY", "buy"): "submitted"}


def test_a_piece_that_did_not_fill_is_not_followed_by_another(live_world):
    world = spy_world(live_world)
    world.fake.review = {"order_checks": [{"alert": "no"}], "customer_approval_required": False}
    assert statuses(world.engine.rebalance(DAY1)) == {("SPY", "buy"): "rejected"}
    world.fake.review = {"order_checks": [], "customer_approval_required": False}
    assert statuses(world.engine.rebalance(DAY1_B)) == {("SPY", "buy"): "skipped"} and world.fake.placed() == []


def test_pieces_below_the_approval_dial_need_no_approval_and_one_at_it_does(live_world):
    free = spy_world(live_world, threshold=250.01)
    assert statuses(free.engine.rebalance(DAY1)) == {("SPY", "buy"): "submitted"}
    assert free.approvals.pending(DAY1) == []


def test_a_piece_at_the_dial_asks(live_world):
    asks = spy_world(live_world, threshold=250.0)
    assert statuses(asks.engine.rebalance(DAY1)) == {("SPY", "buy"): "pending_approval"}
    (asked,) = asks.approvals.pending(DAY1)
    assert asked["order"]["notional_usd"] == 250.0


def test_with_the_whole_account_as_the_pot_the_owners_cap_stands(live_world):
    world = spy_world(live_world, pot_source="buying_power", pot_cap_usd=300.0)
    world.fake.buying_power = 600.0
    world.engine.supervised_live = False
    first = world.engine.rebalance(DAY1)
    assert world.engine.cfg.max_order_usd == 250.0
    assert statuses(first) == {("SPY", "buy"): "submitted"} and world.fake.placed()[0]["dollar_amount"] == "250.00"
