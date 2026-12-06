"""Acceptance tests for meowth.risk.check_order (R8, R-SAFE-4, R-SAFE-5, R-SAFE-6)."""
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meowth.config import Config  # noqa: E402
from meowth.risk import check_order  # noqa: E402


def make_cfg(**overrides):
    values = dict(
        pot_cap_usd=300.0,
        max_order_usd=150.0,
        max_orders_per_day=10,
        approval_threshold_usd=0.0,
    )
    values.update(overrides)
    cfg = Config(**values)
    cfg.validate()
    return cfg


def decide(symbol="SPY", side="buy", notional=100.0, **overrides):
    """check_order with a healthy default situation; keyword overrides change one thing at a time."""
    state = dict(
        cfg=make_cfg(),
        cash_usd=1000.0,
        invested_usd=0.0,
        orders_today=0,
        stop_file_present=False,
    )
    state.update(overrides)
    return check_order(symbol, side, notional, **state)


def assert_refused(decision):
    assert decision.allowed is False
    assert isinstance(decision.reason, str)
    assert decision.reason.strip(), "a refusal must carry a reason naming the rule"


def test_r8_allows_a_valid_buy():
    """R8: an allow-listed buy within every limit is allowed."""
    decision = decide("SPY", "buy", 100.0)
    assert decision.allowed is True


def test_r8_blocks_buy_outside_allowlist():
    """R8: a buy of a symbol outside the allow-list is refused with a reason."""
    assert_refused(decide("TSLA", "buy", 50.0))


def test_r8_allows_sell_outside_allowlist():
    """R8: the allow-list applies to buys only; any held symbol can be sold."""
    assert decide("TSLA", "sell", 50.0).allowed is True


def test_r8_blocks_buy_above_per_order_cap():
    """R8: a buy above max_order_usd is refused; a buy equal to it is allowed."""
    assert_refused(decide("SPY", "buy", 150.01))
    assert decide("SPY", "buy", 150.0).allowed is True


def test_r8_per_order_cap_applies_to_buys_only():
    """R8: a sell above max_order_usd stays allowed."""
    assert decide("SPY", "sell", 500.0).allowed is True


def test_r8_blocks_buy_that_would_exceed_pot_cap():
    """R8: a buy that would take invested_usd above pot_cap_usd is refused; reaching it exactly is allowed."""
    assert_refused(decide("SPY", "buy", 100.01, invested_usd=200.0))
    assert decide("SPY", "buy", 100.0, invested_usd=200.0).allowed is True


def test_r8_blocks_buy_larger_than_cash():
    """R8: a buy larger than the available cash is refused; a buy equal to it is allowed."""
    assert_refused(decide("SPY", "buy", 80.01, cash_usd=80.0))
    assert decide("SPY", "buy", 80.0, cash_usd=80.0).allowed is True


def test_r8_blocks_order_when_daily_order_count_is_reached():
    """R8: no order is allowed once orders_today reaches max_orders_per_day."""
    cfg = make_cfg(max_orders_per_day=3)
    assert decide("SPY", "buy", 50.0, cfg=cfg, orders_today=2).allowed is True
    assert_refused(decide("SPY", "buy", 50.0, cfg=cfg, orders_today=3))
    assert_refused(decide("SPY", "buy", 50.0, cfg=cfg, orders_today=4))


def test_r8_daily_order_count_also_limits_sells():
    """R8: the daily order count has no buys-only exception; a sell at the limit is refused too."""
    cfg = make_cfg(max_orders_per_day=3)
    assert decide("SPY", "sell", 50.0, cfg=cfg, orders_today=2).allowed is True
    assert_refused(decide("SPY", "sell", 50.0, cfg=cfg, orders_today=3))


def test_r8_refusal_reasons_name_different_rules():
    """R8: the reason names the rule that refused the order, so different rules give different reasons."""
    reasons = [
        decide("TSLA", "buy", 50.0).reason,
        decide("SPY", "buy", 50.0, stop_file_present=True).reason,
        decide("SPY", "buy", 50.0, orders_today=10).reason,
        decide("SPY", "buy", 150.01).reason,
        decide("SPY", "buy", 100.0, invested_usd=250.0).reason,
        decide("SPY", "buy", 100.0, cash_usd=10.0).reason,
        decide("SPY", "hold", 50.0).reason,
        decide("SPY", "buy", float("nan")).reason,
    ]
    assert all(isinstance(reason, str) and reason.strip() for reason in reasons)
    assert len(set(reasons)) == len(reasons)


def test_r8_stop_file_blocks_buys_but_not_sells():
    """R8: with the STOP file present buys are refused and sells stay allowed."""
    assert_refused(decide("SPY", "buy", 50.0, stop_file_present=True))
    assert decide("SPY", "sell", 50.0, stop_file_present=True).allowed is True


@pytest.mark.parametrize("side", ["short", "hold", "", "cover"])
def test_r8_rejects_invalid_side(side):
    """R8: a side other than 'buy' or 'sell' is refused."""
    assert_refused(decide("SPY", side, 50.0))


@pytest.mark.parametrize("notional", [0.0, -10.0, float("nan"), float("inf"), float("-inf")])
@pytest.mark.parametrize("side", ["buy", "sell"])
def test_r8_rejects_invalid_notional(side, notional):
    """R8: a notional that is not finite or not above zero is refused."""
    assert_refused(decide("SPY", side, notional))


def test_r8_needs_approval_follows_the_threshold():
    """R8: needs_approval is True when the order is allowed and notional >= approval_threshold_usd."""
    cfg = make_cfg(approval_threshold_usd=50.0)
    below = decide("SPY", "buy", 49.99, cfg=cfg)
    assert below.allowed is True and below.needs_approval is False
    equal = decide("SPY", "buy", 50.0, cfg=cfg)
    assert equal.allowed is True and equal.needs_approval is True
    above = decide("SPY", "buy", 120.0, cfg=cfg)
    assert above.allowed is True and above.needs_approval is True


def test_r8_zero_threshold_means_every_order_needs_approval():
    """R8: with approval_threshold_usd = 0 every allowed order needs approval."""
    for side, notional in (("buy", 0.01), ("buy", 150.0), ("sell", 75.0)):
        decision = decide("SPY", side, notional)
        assert decision.allowed is True
        assert decision.needs_approval is True


def test_r_safe_4_daily_action_limit_is_enforced_in_code():
    """R-SAFE-4: with max_orders_per_day = 0 nothing is allowed; at the limit every further buy is refused."""
    zero = make_cfg(max_orders_per_day=0)
    assert_refused(decide("SPY", "buy", 10.0, cfg=zero, orders_today=0))
    ten = make_cfg(max_orders_per_day=10)
    assert decide("SPY", "buy", 10.0, cfg=ten, orders_today=9).allowed is True
    assert_refused(decide("SPY", "buy", 10.0, cfg=ten, orders_today=10))


def test_r_safe_5_zero_caps_block_all_buying():
    """R-SAFE-5: a zero pot cap or a zero per-order cap refuses every buy."""
    assert_refused(decide("SPY", "buy", 0.01, cfg=make_cfg(pot_cap_usd=0.0)))
    assert_refused(decide("SPY", "buy", 0.01, cfg=make_cfg(max_order_usd=0.0)))
    assert decide("SPY", "sell", 25.0, cfg=make_cfg(pot_cap_usd=0.0, max_order_usd=0.0)).allowed is True


def test_r_safe_5_orders_at_or_above_threshold_need_human_approval():
    """R-SAFE-5: an allowed order at or above the configured threshold is flagged for approval."""
    cfg = make_cfg(approval_threshold_usd=25.0)
    assert decide("SPY", "buy", 25.0, cfg=cfg).needs_approval is True
    assert decide("SPY", "buy", 24.99, cfg=cfg).needs_approval is False


def test_r_safe_6_stop_file_blocks_buys():
    """R-SAFE-6: the STOP flag refuses every new buy whatever the other limits say."""
    cfg = make_cfg(pot_cap_usd=10000.0, max_order_usd=10000.0, approval_threshold_usd=1000000.0)
    for symbol in ("SPY", "QQQ", "TLT"):
        assert_refused(decide(symbol, "buy", 1.0, cfg=cfg, cash_usd=5000.0, stop_file_present=True))
