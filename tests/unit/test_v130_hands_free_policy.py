"""1.3.0: which orders may skip the owner's approval (risk.may_skip_approval), alone and through the engine."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from meowth import risk
from meowth.config import Config

SYMBOLS = ("AAA", "BBB", "CCC", "DDD")
NOW = datetime(2026, 3, 2, 15, 30, tzinfo=timezone.utc).isoformat()  # a Monday inside the trading window


def test_a_zero_pot_does_not_stall_sells_unless_the_owner_typed_a_zero_ceiling():
    assert risk.hands_free_month_cap(Config(pot_cap_usd=0.0)) == float("inf")
    assert skip("sell", 100.0, used=5000.0, approval_threshold_usd=250.0, pot_cap_usd=0.0) is True
    assert skip("sell", 100.0, approval_threshold_usd=250.0, pot_cap_usd=0.0, hands_free_month_cap_usd=0.0) is False


def skip(side, notional, used=0.0, **cfg):
    return risk.may_skip_approval(side, notional, cfg=Config(**cfg), hands_free_usd_this_month=used)


def test_the_shipped_settings_ask_about_everything():
    assert skip("buy", 1.0) is False and skip("sell", 1.0) is False  # approval_threshold_usd = 0.0


def test_an_order_under_the_dial_and_under_the_ceiling_goes_out():
    assert skip("buy", 100.0, approval_threshold_usd=250.0) is True
    assert skip("sell", 100.0, approval_threshold_usd=250.0) is True


def test_an_order_at_or_above_the_dial_always_asks():
    assert skip("buy", 250.0, approval_threshold_usd=250.0) is False
    assert skip("buy", 249.99, approval_threshold_usd=250.0) is True


def test_the_ceiling_is_never_crossed_not_even_by_the_last_order():
    cfg = dict(approval_threshold_usd=250.0, hands_free_month_cap_usd=150.0)
    assert skip("buy", 100.0, used=0.0, **cfg) is True
    assert skip("buy", 100.0, used=50.0, **cfg) is True    # lands exactly on 150
    assert skip("buy", 100.0, used=50.01, **cfg) is False  # would end at 150.01
    assert skip("buy", 100.0, used=150.0, **cfg) is False
    assert skip("buy", 1.0, used=1000.0, **cfg) is False


def test_sells_count_like_buys():
    cfg = dict(approval_threshold_usd=250.0, hands_free_month_cap_usd=150.0)
    assert skip("sell", 100.0, used=100.0, **cfg) is False
    assert skip("sell", 50.0, used=100.0, **cfg) is True


def test_either_dial_at_zero_means_always_ask():
    assert skip("buy", 10.0, approval_threshold_usd=250.0, hands_free_month_cap_usd=0.0) is False
    assert skip("buy", 10.0, approval_threshold_usd=0.0, hands_free_month_cap_usd=1e9) is False


def test_default_ceiling_is_twice_the_pot():
    cfg = dict(approval_threshold_usd=250.0)  # pot 300 -> ceiling 600
    assert skip("buy", 100.0, used=500.0, **cfg) is True
    assert skip("buy", 100.0, used=500.01, **cfg) is False


def test_float_dust_does_not_turn_a_fitting_order_into_a_question():
    cfg = dict(approval_threshold_usd=250.0, hands_free_month_cap_usd=300.0)
    assert skip("buy", 100.0, used=0.1 + 0.2 + 199.7, **cfg) is True  # 200.00000000000003 + 100


# --------------------------------------------------------------------------- through the engine (practice broker)


def test_engine_sends_freely_up_to_the_ceiling_then_asks(make_engine, real_orders, ledger, approvals):
    cfg = Config(allowlist=SYMBOLS, core_symbol="AAA", approval_threshold_usd=1e9, hands_free_month_cap_usd=150.0)
    engine = make_engine(cfg)  # 300 deposited: three buys of 100 each
    results = engine.rebalance(NOW)
    assert [r["status"] for r in results] == ["filled", "pending_approval", "pending_approval"]
    assert engine.hands_free_usd("2026-03") == pytest.approx(100.0, abs=0.5)
    assert len(approvals.pending(now=NOW)) == 2 and len(ledger.positions()) == 1
    # the owner says yes to both: they go out, and approved orders do not use up the hands-free ceiling
    for item in approvals.pending(now=NOW):
        approvals.approve(item["id"], by="test", now=NOW)
    again = engine.rebalance(NOW)
    assert sorted(r["status"] for r in again) == ["filled", "filled"]
    assert len(ledger.positions()) == 3
    assert engine.hands_free_usd("2026-03") == pytest.approx(100.0, abs=0.5)


def test_engine_with_room_under_the_ceiling_never_asks(make_engine, real_orders, approvals):
    cfg = Config(allowlist=SYMBOLS, core_symbol="AAA", approval_threshold_usd=1e9)  # ceiling 600
    engine = make_engine(cfg)
    assert [r["status"] for r in engine.rebalance(NOW)] == ["filled"] * 3
    assert approvals.pending(now=NOW) == []
    assert engine.hands_free_usd("2026-03") == pytest.approx(300.0, abs=1.0)


def test_engine_with_the_shipped_settings_asks_for_all_three(make_engine, real_orders, approvals):
    engine = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA"))
    assert [r["status"] for r in engine.rebalance(NOW)] == ["pending_approval"] * 3
    assert engine.hands_free_usd("2026-03") == 0.0
