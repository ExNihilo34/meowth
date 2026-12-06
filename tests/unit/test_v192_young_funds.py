"""1.9.2: a young fund is judged on the price history it has instead of being left out (and so sold)."""
from datetime import datetime, timezone

from meowth.app import HistorySource
from meowth.strategy import CASH, momentum_score, momentum_trend_targets, wide_targets

NOW = datetime(2026, 11, 25, 15, 0, tzinfo=timezone.utc)
MONTHS = [f"2025-{m:02d}" for m in range(8, 13)] + [f"2026-{m:02d}" for m in range(1, 11)]
FLAT = [100.0] * 13
UP = [100.0 + i for i in range(13)]


def test_a_full_history_scores_exactly_as_before():
    closes = [50.0, 52, 51, 55, 58, 57, 60, 63, 61, 66, 70, 69, 75]
    old = sum(closes[-1] / closes[-1 - m] - 1.0 for m in (1, 3, 6, 12)) / 4
    assert momentum_score(closes) == old


def test_a_short_history_uses_the_returns_it_has():
    assert abs(momentum_score([100.0, 110.0]) - 0.10) < 1e-12  # 1 month only
    five = [100.0, 100.0, 100.0, 100.0, 120.0]
    assert abs(momentum_score(five) - 0.20) < 1e-12  # mean of the 1 and 3-month returns
    seven = [100.0, 80.0, 80.0, 100.0, 100.0, 100.0, 120.0]
    assert abs(momentum_score(seven) - 0.20) < 1e-12  # 1, 3 and 6 months


def test_a_young_fund_is_ranked_only_when_it_is_named():
    table = {"OLD": UP, "FLAT": FLAT, "NEW": [100.0, 110.0, 130.0]}
    assert "NEW" not in momentum_trend_targets(table, top_n=1)
    assert momentum_trend_targets(table, top_n=1, short_ok=("NEW",)) == {"NEW": 1.0, CASH: 0.0}
    assert wide_targets(table, top_n=1, short_ok=("NEW",)) == {"NEW": 1.0, CASH: 0.0}
    assert "NEW" not in wide_targets({"OLD": UP, "NEW": [100.0]}, top_n=2, short_ok=("NEW",))  # one close: no judgement


def test_a_falling_young_fund_goes_to_cash_like_any_other():
    table = {"FLAT": FLAT, "NEW": [100.0, 150.0, 140.0, 120.0]}  # still the best score, but under its own average
    assert wide_targets(table, top_n=1, short_ok=("NEW",)) == {CASH: 1.0}


def test_caps_and_families_apply_to_a_young_fund():
    table = {"SMH": UP, "NVPS": [100.0, 150.0, 200.0], "FLAT": FLAT}
    got = wide_targets(table, top_n=2, short_ok=("NVPS",), families={"SMH": "SMH", "NVPS": "SMH"},
                       groups={"NVPS": ["leveraged"]}, group_caps={"leveraged": 0.25})
    assert got["NVPS"] == 0.25 and "SMH" not in got  # one of a family, and the group cap holds


class Reader:
    def __init__(self, table):
        self.table = table

    def monthly_closes(self, symbols, start_time):
        return {s: self.table[s] for s in symbols if s in self.table}


def bars(months=MONTHS):
    return [(m, 100.0 + i) for i, m in enumerate(months)]


def test_history_keeps_the_unbroken_run_that_ends_last_month():
    gap = [b for b in bars(MONTHS[-6:]) if b[0] != "2026-07"]  # a hole: only the 3 months after it count
    table = {"SPY": bars(), "NEWF": bars(MONTHS[-4:]), "GAP": gap, "ONE": bars(MONTHS[-1:]), "NONE": []}
    hist = HistorySource(None, Reader(table), tuple(table), live=True, clock=lambda: NOW,
                         optional_funds=("NEWF", "GAP", "ONE", "NONE"))
    closes = hist.closes()
    assert len(closes["SPY"]) == 13 and len(closes["NEWF"]) == 4 and len(closes["GAP"]) == 3
    assert "ONE" not in closes and "NONE" not in closes
    assert hist.short_funds == ("NEWF", "GAP") and hist.young_funds == ("ONE", "NONE")


def test_a_held_fund_too_new_to_judge_is_left_as_it_is(live_world):
    world = live_world(adopt_transfers=True, optional_funds=("TLT",))
    world.fake.holdings["TLT"] = 1.0
    assert world.engine.check_books("2026-01-05T15:00:00+00:00") == []
    full = world.engine.month_end_closes
    world.engine.month_end_closes = lambda: {s: c for s, c in full().items() if s != "TLT"}  # no history yet
    plan = world.engine.plan_rebalance()
    assert plan and all(order["symbol"] != "TLT" for order in plan)  # not sold, not added to
    spend = sum(o["notional_usd"] for o in plan if o["side"] == "buy")
    assert spend <= world.ledger.cash_usd() + 0.01  # the rest still fits the cash there is


def test_a_held_young_fund_with_history_is_judged_not_sold_blindly(live_world):
    world = live_world(adopt_transfers=True, optional_funds=("TLT",), core_weight=0.0, top_n=1)
    world.fake.holdings["TLT"] = 1.0
    world.engine.check_books("2026-01-05T15:00:00+00:00")
    full = world.engine.month_end_closes
    world.engine.month_end_closes = lambda: {**full(), "TLT": [10.0, 20.0, 40.0]}  # 3 months, the strongest of all
    plan = world.engine.plan_rebalance()
    assert all(not (o["symbol"] == "TLT" and o["side"] == "sell") for o in plan)
    assert world.engine.target_weights().get("TLT") == 1.0
