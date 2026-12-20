"""1.11.0: the quiet rebalance (meowth/drift.py, the rebalance_band setting)."""
import pytest

from meowth import drift
from meowth.config import Config, load_config

try:  # works with every pytest import mode
    from .conftest import SYMBOLS
except ImportError:
    from conftest import SYMBOLS

NO_APPROVAL = dict(allowlist=SYMBOLS, core_symbol="AAA", approval_threshold_usd=1e9)
NOW = "2026-03-02T15:30:00+00:00"


def order(symbol, side, usd, weight=0.2, current=500.0):
    return {"symbol": symbol, "side": side, "notional_usd": usd, "quantity": None, "price": 10.0,
            "target_usd": current + (usd if side == "buy" else -usd), "current_usd": current, "target_weight": weight}


def names(plan):
    return [(o["symbol"], o["side"], round(o["notional_usd"], 2)) for o in plan]


def test_band_zero_returns_the_plan_unchanged():
    plan = [order("A", "sell", 7.0), order("B", "buy", 6.0)]
    assert drift.quiet_orders(plan, cash=0.0, spendable=0.0, band_usd=0.0, min_trade_usd=5.0) == plan


def test_the_deposit_of_2026_12_15_is_invested_without_one_sell():
    # 100 dollars arrived; every difference was under 1% of the 5,935 dollar pot.
    plan = [order("SBIT", "sell", 48.67), order("TXG", "sell", 21.52),
            order("MRNA", "buy", 58.29), order("PBPH", "buy", 29.94), order("SN", "buy", 11.18),
            order("OKTA", "buy", 45.14), order("XBI", "buy", 9.99), order("XLV", "buy", 19.72)]
    quiet = drift.quiet_orders(plan, cash=100.05, spendable=170.07, band_usd=59.35, min_trade_usd=5.0)
    assert names(quiet) == [("MRNA", "buy", 58.29), ("OKTA", "buy", 41.76)]
    assert all(o["side"] == "buy" for o in quiet)
    assert sum(o["notional_usd"] for o in quiet) == pytest.approx(100.05)


def test_leaving_a_position_and_a_new_holding_are_always_traded():
    plan = [order("OLD", "sell", 12.0, weight=0.0), order("TRIM", "sell", 12.0),
            order("NEW", "buy", 12.0, current=0.0), order("TOPUP", "buy", 12.0)]
    quiet = drift.quiet_orders(plan, cash=0.0, spendable=0.0, band_usd=50.0, min_trade_usd=5.0)
    assert names(quiet) == [("OLD", "sell", 12.0), ("NEW", "buy", 12.0)]


def test_large_differences_are_traded_as_before():
    plan = [order("A", "sell", 80.0), order("B", "buy", 80.0)]
    assert drift.quiet_orders(plan, cash=0.0, spendable=0.0, band_usd=50.0, min_trade_usd=5.0) == plan


def test_a_buy_that_must_happen_gets_its_money_from_the_largest_dropped_trim():
    plan = [order("T1", "sell", 20.0), order("T2", "sell", 40.0),
            order("NEW", "buy", 35.0, current=0.0), order("B", "buy", 25.0)]
    quiet = drift.quiet_orders(plan, cash=0.0, spendable=0.0, band_usd=50.0, min_trade_usd=5.0)
    # T2 alone pays for NEW; the 5 dollars left over top up B; T1 is not sold
    assert names(quiet) == [("T2", "sell", 40.0), ("NEW", "buy", 35.0), ("B", "buy", 5.0)]


def test_spare_money_below_min_trade_buys_nothing():
    plan = [order("A", "buy", 30.0)]
    assert drift.quiet_orders(plan, cash=4.0, spendable=30.0, band_usd=50.0, min_trade_usd=5.0) == []


def test_money_that_must_stay_cash_is_not_spent():
    # 200 of cash, but the targets only want 0 more in holdings (the cash share of the rule): nothing is topped up
    plan = [order("A", "buy", 30.0), order("B", "sell", 30.0)]
    assert drift.quiet_orders(plan, cash=200.0, spendable=0.0, band_usd=50.0, min_trade_usd=5.0) == []


def test_the_original_order_dicts_are_not_changed():
    plan = [order("A", "buy", 30.0)]
    quiet = drift.quiet_orders(plan, cash=10.0, spendable=30.0, band_usd=50.0, min_trade_usd=5.0)
    assert names(quiet) == [("A", "buy", 10.0)] and plan[0]["notional_usd"] == 30.0


@pytest.mark.parametrize("value", [-0.01, 0.26, float("nan"), True, "0.01"])
def test_config_refuses_a_band_outside_its_range(value):
    with pytest.raises(ValueError, match="rebalance_band"):
        Config(rebalance_band=value).validate()


def test_config_reads_the_band(tmp_path):
    assert Config().rebalance_band == 0.0
    path = tmp_path / "config.toml"
    path.write_text("rebalance_band = 0.01\n", encoding="utf-8")
    cfg = load_config(path)
    cfg.validate()
    assert cfg.rebalance_band == 0.01


def test_engine_default_plan_is_the_1_10_plan(make_engine, real_orders, ledger):
    engine = make_engine(Config(**NO_APPROVAL))
    ledger.record_fill("AAA", "buy", 0.90, 100.0, 0.0, "seed-aaa")  # 90 of a 100 target
    assert ("AAA", "buy") in [(o["symbol"], o["side"]) for o in engine.plan_rebalance()]


def test_engine_with_a_band_leaves_small_drift_alone_and_finishes_the_month(make_engine, real_orders, ledger):
    engine = make_engine(Config(**NO_APPROVAL, pot_cap_usd=1e6, rebalance_band=0.05))
    assert [r["status"] for r in engine.rebalance(NOW)] == ["filled"] * 3
    engine.price_table["AAA"] = engine.price_table["AAA"] * 1.2   # AAA runs 13 dollars over its target
    assert engine.plan_rebalance() == []                          # pot 320: differences under 16 are small
    assert engine.month_settled(NOW)[0] is True
    loud = make_engine(Config(**NO_APPROVAL, pot_cap_usd=1e6), deposit=0, prices=engine.price_table)
    assert {(o["symbol"], o["side"]) for o in loud.plan_rebalance()} == {("AAA", "sell"), ("BBB", "buy"), ("CCC", "buy")}


def test_engine_with_a_band_still_invests_new_cash(make_engine, real_orders, ledger):
    engine = make_engine(Config(**NO_APPROVAL, pot_cap_usd=1e6, rebalance_band=0.05))
    assert [r["status"] for r in engine.rebalance(NOW)] == ["filled"] * 3
    ledger.record_deposit(30.0, "extra-30")
    plan = engine.plan_rebalance()
    assert plan and all(o["side"] == "buy" for o in plan)
    assert sum(o["notional_usd"] for o in plan) == pytest.approx(30.0, abs=0.05)
    assert [r["status"] for r in engine.rebalance("2026-03-03T15:30:00+00:00")] == ["filled"] * len(plan)
    assert engine.plan_rebalance() == [] and ledger.cash_usd() == pytest.approx(0.0, abs=0.05)
