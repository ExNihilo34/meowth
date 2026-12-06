"""1.3.0: the plumbing around hands-free (approval-free) orders: the month's ceiling and its counter.

The policy itself, risk.may_skip_approval, has its own tests in test_v130_hands_free_policy.py.
"""

from __future__ import annotations

import dataclasses

import pytest

from meowth import risk
from meowth.config import DEFAULT_CONFIG_TOML, Config, load_config
from meowth.engine import Engine
from meowth.ledger import Ledger


def test_ceiling_defaults_to_one_full_change_of_holdings():
    assert risk.hands_free_month_cap(Config()) == 600.0  # twice the 300 pot
    assert risk.hands_free_month_cap(Config(pot_cap_usd=1000.0, max_order_usd=1000.0)) == 2000.0


def test_owner_can_set_the_ceiling_including_zero():
    assert risk.hands_free_month_cap(Config(hands_free_month_cap_usd=150.0)) == 150.0
    assert risk.hands_free_month_cap(Config(hands_free_month_cap_usd=0.0)) == 0.0


@pytest.mark.parametrize("bad", [-1.0, float("nan"), float("inf"), "600", True])
def test_ceiling_must_be_a_sane_number(bad):
    with pytest.raises(ValueError):
        Config(hands_free_month_cap_usd=bad).validate()


def test_ceiling_loads_from_config_toml_and_the_shipped_file_leaves_it_out(tmp_path):
    shipped = tmp_path / "config.toml"
    shipped.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
    assert load_config(shipped).hands_free_month_cap_usd is None
    chosen = tmp_path / "chosen.toml"
    chosen.write_text(DEFAULT_CONFIG_TOML + "\nhands_free_month_cap_usd = 450\n", encoding="utf-8")
    assert load_config(chosen).hands_free_month_cap_usd == 450.0


def test_check_order_refuses_a_nonsense_counter():
    for bad in (-1.0, float("nan")):
        decision = risk.check_order(
            "SPY", "buy", 50.0, cfg=Config(), cash_usd=300.0, invested_usd=0.0, orders_today=0,
            stop_file_present=False, hands_free_usd_this_month=bad,
        )
        assert decision.allowed is False and "hands_free_usd_this_month" in decision.reason


def test_check_order_asks_the_policy_and_nothing_else(monkeypatch):
    seen = {}

    def policy(side, notional_usd, *, cfg, hands_free_usd_this_month):
        seen.update(side=side, notional=notional_usd, used=hands_free_usd_this_month)
        return True

    monkeypatch.setattr(risk, "may_skip_approval", policy)
    decision = risk.check_order(
        "SPY", "buy", 50.0, cfg=Config(), cash_usd=300.0, invested_usd=0.0, orders_today=0,
        stop_file_present=False, hands_free_usd_this_month=120.0,
    )
    assert decision.allowed and decision.needs_approval is False
    assert seen == {"side": "buy", "notional": 50.0, "used": 120.0}


def test_the_policy_can_never_let_a_refused_order_through(monkeypatch):
    monkeypatch.setattr(risk, "may_skip_approval", lambda *args, **kwargs: True)
    decision = risk.check_order(
        "SPY", "buy", 500.0, cfg=Config(), cash_usd=1000.0, invested_usd=0.0, orders_today=0,
        stop_file_present=False,
    )
    assert decision.allowed is False  # the per-order cap still refuses; approval is a second question


# --------------------------------------------------------------------------- the month's counter


def _engine_with_book(tmp_path):
    ledger = Ledger(tmp_path / "ledger.db")
    engine = Engine.__new__(Engine)  # only the ledger is needed to count the book
    engine.ledger = ledger
    return engine, ledger


def test_counter_counts_only_this_months_approval_free_rebalance_orders(tmp_path):
    engine, ledger = _engine_with_book(tmp_path)
    try:
        book = dict(kind="rebalance", month="2026-11")
        ledger.update_order("a", "filled", symbol="SPY", side="buy", notional_usd=100.0, filled_usd=99.4, **book)
        ledger.update_order("b", "submitted", symbol="TLT", side="sell", notional_usd=50.0, **book)
        ledger.update_order("c", "uncertain", symbol="GLD", side="buy", notional_usd=25.0, **book)
        # not counted: approved by the owner, another month, a liquidation, and orders proven dead
        ledger.update_order("d", "filled", symbol="QQQ", side="buy", notional_usd=80.0, filled_usd=80.0,
                            approval_id="ap-1", **book)
        ledger.update_order("e", "filled", symbol="IWM", side="buy", notional_usd=70.0, filled_usd=70.0,
                            kind="rebalance", month="2026-10")
        ledger.update_order("f", "filled", symbol="EFA", side="sell", notional_usd=60.0, filled_usd=60.0,
                            kind="liquidate", month="2026-11")
        for ref, status in (("g", "closed"), ("h", "rejected"), ("i", "error"), ("j", "retry"), ("k", "dry_run")):
            ledger.update_order(ref, status, symbol="VNQ", side="buy", notional_usd=40.0, **book)
        assert engine.hands_free_usd("2026-11") == pytest.approx(99.4 + 50.0 + 25.0)
        assert engine.hands_free_usd("2026-12") == 0.0
    finally:
        ledger.close()


def test_config_field_is_frozen_like_every_other_limit():
    cfg = Config()
    with pytest.raises(dataclasses.FrozenInstanceError):
        cfg.hands_free_month_cap_usd = 10_000.0  # type: ignore[misc]
