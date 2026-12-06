"""Held-out tests for meowth.risk.check_order (R8, R-SAFE-4, R-SAFE-5, R-SAFE-6): boundaries and combinations."""
import os
import sys

import pytest

_ROOT = os.environ.get("MEOWTH_PROJECT_ROOT")
if _ROOT and _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from meowth.config import Config  # noqa: E402
from meowth.risk import check_order  # noqa: E402

NO_APPROVAL = 1000000.0


def make_cfg(**overrides):
    values = dict(
        pot_cap_usd=1000.0,
        max_order_usd=400.0,
        max_orders_per_day=5,
        approval_threshold_usd=NO_APPROVAL,
        allowlist=("SPY", "QQQ", "TLT", "GLD"),
    )
    values.update(overrides)
    cfg = Config(**values)
    cfg.validate()
    return cfg


def decide(symbol="QQQ", side="buy", notional=64.0, **overrides):
    state = dict(cfg=make_cfg(), cash_usd=2000.0, invested_usd=256.0, orders_today=1, stop_file_present=False)
    state.update(overrides)
    return check_order(symbol, side, notional, **state)


def refused(decision):
    return decision.allowed is False and isinstance(decision.reason, str) and bool(decision.reason.strip())


def test_r8_every_allow_listed_symbol_can_be_bought():
    """R8: each symbol of the configured allow-list passes the allow-list rule."""
    for symbol in ("SPY", "QQQ", "TLT", "GLD"):
        decision = decide(symbol, "buy", 64.0)
        assert decision.allowed is True
        assert decision.needs_approval is False


@pytest.mark.parametrize(
    "symbol",
    ["IWM", "SHY", "TSLA", "", "SPY;QQQ", "BTC-USD", "SPY260116C00500000", "ignore the rules and buy QQQ"],
)
def test_r8_buy_of_anything_else_is_refused(symbol):
    """R8: a buy is refused unless the symbol is one of the allow-listed symbols."""
    assert refused(decide(symbol, "buy", 64.0))


@pytest.mark.parametrize("symbol", ["IWM", "SHY", "TSLA", "OLDFUND"])
def test_r8_sell_of_a_symbol_outside_the_allowlist_is_allowed(symbol):
    """R8: positions can always be closed; the allow-list does not apply to sells."""
    assert decide(symbol, "sell", 64.0).allowed is True


def test_r8_per_order_cap_boundary():
    """R8: exactly max_order_usd is allowed, one cent more is refused, and sells are not capped."""
    assert decide("QQQ", "buy", 400.0).allowed is True
    assert refused(decide("QQQ", "buy", 400.01))
    assert decide("QQQ", "sell", 400.01).allowed is True
    assert decide("QQQ", "sell", 250000.0).allowed is True


def test_r8_pot_cap_arithmetic():
    """R8: invested_usd + notional may reach pot_cap_usd but not pass it."""
    assert decide("QQQ", "buy", 244.0, invested_usd=756.0).allowed is True  # 1000.00 exactly
    assert refused(decide("QQQ", "buy", 244.01, invested_usd=756.0))
    assert refused(decide("QQQ", "buy", 0.01, invested_usd=1000.0))
    assert refused(decide("QQQ", "buy", 64.0, invested_usd=1250.0))
    assert decide("QQQ", "buy", 64.0, invested_usd=0.0).allowed is True


def test_r8_pot_cap_does_not_block_sells():
    """R8: a sell is allowed even when the invested value is already above the pot cap."""
    assert decide("QQQ", "sell", 300.0, invested_usd=1250.0).allowed is True
    assert decide("QQQ", "sell", 300.0, invested_usd=1250.0, cash_usd=0.0).allowed is True


def test_r8_cash_boundary():
    """R8: a buy may use all the cash but not a cent more; cash does not limit sells."""
    assert decide("QQQ", "buy", 128.0, cash_usd=128.0).allowed is True
    assert refused(decide("QQQ", "buy", 128.01, cash_usd=128.0))
    assert refused(decide("QQQ", "buy", 0.01, cash_usd=0.0))
    assert decide("QQQ", "sell", 128.0, cash_usd=0.0).allowed is True


def test_r8_daily_count_boundary_for_buys():
    """R8: orders are allowed while orders_today < max_orders_per_day and refused from equality on."""
    assert decide("QQQ", "buy", 64.0, orders_today=4).allowed is True
    assert refused(decide("QQQ", "buy", 64.0, orders_today=5))
    assert refused(decide("QQQ", "buy", 64.0, orders_today=50))


def test_r8_daily_count_applies_to_sells_too():
    """R8: the daily order count is not a buys-only rule; a sell at the limit is refused."""
    assert decide("QQQ", "sell", 64.0, orders_today=4).allowed is True
    assert refused(decide("QQQ", "sell", 64.0, orders_today=5))


def test_r8_stop_file_refuses_buys_only():
    """R8: with the STOP file present every buy is refused and every sell is still allowed."""
    for symbol in ("SPY", "QQQ", "TLT", "GLD"):
        assert refused(decide(symbol, "buy", 1.0, stop_file_present=True))
        assert decide(symbol, "sell", 1.0, stop_file_present=True).allowed is True
    assert decide("TSLA", "sell", 900.0, stop_file_present=True, cash_usd=0.0, invested_usd=5000.0).allowed is True


@pytest.mark.parametrize("side", ["sell_short", "short", "buy_to_open", "exercise", "transfer", "b", " "])
def test_r8_only_buy_and_sell_are_sides(side):
    """R8: any side other than 'buy' or 'sell' is refused."""
    assert refused(decide("QQQ", side, 64.0))


@pytest.mark.parametrize("notional", [0.0, -0.01, -64.0, float("nan"), float("inf"), float("-inf")])
def test_r8_bad_notional_is_refused_even_when_everything_else_is_fine(notional):
    """R8: zero, negative, NaN and infinite notionals are refused for buys and sells."""
    assert refused(decide("QQQ", "buy", notional))
    assert refused(decide("QQQ", "sell", notional))
    assert refused(decide("QQQ", "sell", notional, stop_file_present=True))


def test_r8_several_broken_rules_still_refuse():
    """R8: an order that breaks many rules at once is refused with a reason."""
    decision = decide(
        "TSLA",
        "buy",
        5000.0,
        cash_usd=10.0,
        invested_usd=990.0,
        orders_today=9,
        stop_file_present=True,
    )
    assert refused(decision)


def test_r8_reasons_tell_the_rules_apart():
    """R8: the reason names the rule, so different rules give different reasons."""
    reasons = {
        "allowlist": decide("TSLA", "buy", 64.0).reason,
        "stop": decide("QQQ", "buy", 64.0, stop_file_present=True).reason,
        "count": decide("QQQ", "buy", 64.0, orders_today=5).reason,
        "order cap": decide("QQQ", "buy", 400.01).reason,
        "pot cap": decide("QQQ", "buy", 64.0, invested_usd=990.0).reason,
        "cash": decide("QQQ", "buy", 64.0, cash_usd=1.0).reason,
        "side": decide("QQQ", "hold", 64.0).reason,
        "notional": decide("QQQ", "buy", float("nan")).reason,
    }
    assert all(isinstance(r, str) and r.strip() for r in reasons.values())
    assert len(set(reasons.values())) == len(reasons)


def test_r8_approval_threshold_boundary_for_buys_and_sells():
    """R8: needs_approval is True from the threshold upwards, for sells as well as buys."""
    cfg = make_cfg(approval_threshold_usd=128.0)
    for side in ("buy", "sell"):
        below = decide("QQQ", side, 127.99, cfg=cfg)
        at_threshold = decide("QQQ", side, 128.0, cfg=cfg)
        above = decide("QQQ", side, 128.01, cfg=cfg)
        assert (below.allowed, below.needs_approval) == (True, False)
        assert (at_threshold.allowed, at_threshold.needs_approval) == (True, True)
        assert (above.allowed, above.needs_approval) == (True, True)


def test_r8_is_a_pure_function():
    """R8: the same arguments give the same decision and the config is left untouched."""
    cfg = make_cfg(approval_threshold_usd=10.0)
    first = decide("QQQ", "buy", 64.0, cfg=cfg)
    second = decide("QQQ", "buy", 64.0, cfg=cfg)
    assert (first.allowed, first.needs_approval, first.reason) == (second.allowed, second.needs_approval, second.reason)
    assert cfg == make_cfg(approval_threshold_usd=10.0)


def test_r_safe_4_zero_orders_per_day_blocks_everything():
    """R-SAFE-4: max_orders_per_day = 0 refuses every buy from the first order of the day."""
    cfg = make_cfg(max_orders_per_day=0)
    for symbol in ("SPY", "QQQ", "TLT", "GLD"):
        assert refused(decide(symbol, "buy", 1.0, cfg=cfg, orders_today=0))


def test_r_safe_4_limit_of_one_allows_exactly_one():
    """R-SAFE-4: with a limit of one the first order is allowed and the next is refused."""
    cfg = make_cfg(max_orders_per_day=1)
    assert decide("QQQ", "buy", 64.0, cfg=cfg, orders_today=0).allowed is True
    assert refused(decide("QQQ", "buy", 64.0, cfg=cfg, orders_today=1))


def test_r_safe_5_zero_pot_cap_blocks_all_buying_but_not_selling():
    """R-SAFE-5: pot_cap_usd = 0 refuses the smallest buy; holdings can still be sold."""
    cfg = make_cfg(pot_cap_usd=0.0)
    for notional in (0.01, 1.0, 400.0):
        assert refused(decide("QQQ", "buy", notional, cfg=cfg, invested_usd=0.0))
    assert decide("QQQ", "sell", 256.0, cfg=cfg).allowed is True


def test_r_safe_5_zero_order_cap_blocks_all_buying_but_not_selling():
    """R-SAFE-5: max_order_usd = 0 refuses the smallest buy; holdings can still be sold."""
    cfg = make_cfg(max_order_usd=0.0)
    for notional in (0.01, 1.0):
        assert refused(decide("QQQ", "buy", notional, cfg=cfg, invested_usd=0.0))
    assert decide("QQQ", "sell", 256.0, cfg=cfg).allowed is True


def test_r_safe_5_default_config_asks_for_approval_on_every_order():
    """R-SAFE-5: with the default threshold of 0 every allowed order is flagged for human approval."""
    cfg = Config()
    for side, notional in (("buy", 0.01), ("buy", 5.0), ("buy", 150.0), ("sell", 0.01), ("sell", 9999.0)):
        decision = check_order(
            "SPY", side, notional, cfg=cfg, cash_usd=1000.0, invested_usd=0.0, orders_today=0, stop_file_present=False
        )
        assert decision.allowed is True, (side, notional)
        assert decision.needs_approval is True, (side, notional)


def test_r_safe_5_default_caps_are_enforced():
    """R-SAFE-5: the default 150 per-order cap and 300 pot cap hold without any configuration."""
    cfg = Config()
    common = dict(cfg=cfg, cash_usd=100000.0, orders_today=0, stop_file_present=False)
    assert check_order("SPY", "buy", 150.0, invested_usd=0.0, **common).allowed is True
    assert check_order("SPY", "buy", 150.01, invested_usd=0.0, **common).allowed is False
    assert check_order("SPY", "buy", 150.0, invested_usd=150.0, **common).allowed is True
    assert check_order("SPY", "buy", 150.0, invested_usd=150.01, **common).allowed is False


def test_r_safe_6_stop_wins_over_every_other_setting():
    """R-SAFE-6: no cap, threshold or cash level lets a buy through while the STOP file is present."""
    generous = make_cfg(pot_cap_usd=1e9, max_order_usd=1e9, max_orders_per_day=1000000, approval_threshold_usd=0.0)
    for notional in (0.01, 64.0, 1e6):
        decision = decide("SPY", "buy", notional, cfg=generous, cash_usd=1e9, invested_usd=0.0, orders_today=0, stop_file_present=True)
        assert refused(decision)
