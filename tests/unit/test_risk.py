import math

import pytest

from meowth.config import Config
from meowth.risk import Decision, check_liquidation, check_order

CFG = Config(pot_cap_usd=300.0, max_order_usd=150.0, max_orders_per_day=3, approval_threshold_usd=50.0)
FACTS = dict(cfg=CFG, cash_usd=500.0, invested_usd=0.0, orders_today=0, stop_file_present=False)


def check(symbol="SPY", side="buy", notional=40.0, **overrides):
    return check_order(symbol, side, notional, **{**FACTS, **overrides})


def test_allowed_small_order_needs_no_approval():
    decision = check()
    assert decision == Decision(True, False, decision.reason) and decision.reason


def test_approval_threshold_is_inclusive_and_zero_means_always():
    assert check(notional=49.99).needs_approval is False
    assert check(notional=50.0).needs_approval is True
    assert check(notional=0.01, cfg=Config()).needs_approval is True


@pytest.mark.parametrize("side", ["hold", "BUY", "", None])
def test_invalid_side(side):
    decision = check(side=side)
    assert not decision.allowed and not decision.needs_approval and "side" in decision.reason


@pytest.mark.parametrize("notional", [0, -5.0, math.nan, math.inf, "40", None, True])
def test_invalid_notional(notional):
    decision = check(notional=notional)
    assert not decision.allowed and "notional" in decision.reason


def test_allowlist_applies_to_buys_only():
    assert "allow" in check(symbol="TSLA").reason and not check(symbol="TSLA").allowed
    assert check(symbol="TSLA", side="sell").allowed


def test_stop_file_blocks_buys_not_sells():
    blocked = check(stop_file_present=True)
    assert not blocked.allowed and "STOP" in blocked.reason
    assert check(side="sell", stop_file_present=True).allowed


def test_daily_order_limit_and_zero_limit():
    assert check(orders_today=2).allowed
    refused = check(orders_today=3)
    assert not refused.allowed and "max_orders_per_day" in refused.reason
    assert not check(side="sell", orders_today=3).allowed
    assert not check(cfg=Config(max_orders_per_day=0)).allowed


def test_per_order_cap_buys_only_and_zero_cap():
    assert check(notional=150.0).allowed
    refused = check(notional=150.01)
    assert not refused.allowed and "max_order_usd" in refused.reason
    assert check(side="sell", notional=10_000.0).allowed
    assert not check(notional=0.01, cfg=Config(max_order_usd=0.0)).allowed


def test_pot_cap_and_zero_cap():
    assert check(notional=100.0, invested_usd=200.0).allowed
    refused = check(notional=100.01, invested_usd=200.0)
    assert not refused.allowed and "pot" in refused.reason
    assert not check(notional=0.01, cfg=Config(pot_cap_usd=0.0)).allowed


def test_cash_limit():
    assert check(notional=40.0, cash_usd=40.0).allowed
    refused = check(notional=40.01, cash_usd=40.0)
    assert not refused.allowed and "cash" in refused.reason


def test_non_finite_facts_or_limits_never_allow():
    assert not check(cash_usd=math.nan).allowed
    assert not check(invested_usd=math.inf).allowed
    assert not check(cfg=Config(pot_cap_usd=math.nan)).allowed
    assert not check(cfg=Config(max_order_usd=math.inf)).allowed


def test_liquidation_check_validates_only_the_order():
    assert check_liquidation("SPY", 10.0) == Decision(True, False, check_liquidation("SPY", 10.0).reason)
    assert not check_liquidation("SPY", math.nan).allowed and not check_liquidation("", 5.0).allowed
