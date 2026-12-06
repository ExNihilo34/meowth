"""Held-out tests for meowth.engine.Engine (R14-R18, R30, R-SAFE-4/5/6): other portfolios, failures and limits.

Same approach as the visible suite: a real Ledger, ApprovalStore and PaperBroker in tmp_path, with thin
recording subclasses of the broker and the approval store. Orders are read through 'symbol', 'side' and
their dollar size ('notional_usd', or 'quantity' times the quote).
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

_ROOT = os.environ.get("MEOWTH_PROJECT_ROOT")
if _ROOT and _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from meowth.approvals import ApprovalStore  # noqa: E402
from meowth.broker import PaperBroker  # noqa: E402
from meowth.config import Config  # noqa: E402
from meowth.engine import Engine  # noqa: E402
from meowth.ledger import Ledger  # noqa: E402

BASE = datetime(2026, 9, 1, 14, 0, 0, tzinfo=timezone.utc)
DAY = "2026-09-01"
ALLOW = ("SPY", "QQQ", "TLT", "GLD", "IWM")
PRICES = {"SPY": 40.0, "QQQ": 80.0, "TLT": 12.5, "GLD": 100.0, "IWM": 16.0, "OLD": 5.0, "ZZZ": 10.0, "SHY": 82.0}
NO_APPROVAL = 1000000.0


def ts(seconds=0):
    return (BASE + timedelta(seconds=seconds)).isoformat()


def rising(pct, n=18, base=64.0):
    return [base] * (n - 1) + [base * (1.0 + pct)]


# Momentum order: QQQ > SPY > GLD > IWM (flat, not in an uptrend) > TLT (falling).
CLOSES = {
    "QQQ": rising(0.6),
    "SPY": rising(0.45),
    "GLD": rising(0.2),
    "IWM": [64.0] * 18,
    "TLT": rising(-0.1),
}


def cents(value):
    return int(round(float(value) * 100))


class RecordingBroker(PaperBroker):
    def __init__(self, ledger, quote, fee_bps=0.0):
        super().__init__(ledger, quote, fee_bps)
        self.calls = []

    def submit(self, *args, **kwargs):
        call = dict(zip(("symbol", "side", "notional_usd", "quantity", "ref_id"), args))
        call.update(kwargs)
        self.calls.append(call)
        return super().submit(*args, **kwargs)


class RecordingApprovals(ApprovalStore):
    def __init__(self, db_path, ttl_seconds=86400):
        super().__init__(db_path, ttl_seconds=ttl_seconds)
        self.requested = []

    def request(self, *args, **kwargs):
        approval_id = super().request(*args, **kwargs)
        self.requested.append(approval_id)
        return approval_id


def make_cfg(**overrides):
    values = dict(
        allowlist=ALLOW,
        top_n=2,
        sma_months=10,
        pot_cap_usd=400.0,
        max_order_usd=250.0,
        max_orders_per_day=10,
        approval_threshold_usd=NO_APPROVAL,
        min_trade_usd=5.0,
    )
    values.update(overrides)
    cfg = Config(**values)
    cfg.validate()
    return cfg


def single_cfg(**overrides):
    """top_n = 1 with room for one 400-dollar order: the plan is a single buy of QQQ for 400."""
    values = dict(top_n=1, max_order_usd=400.0)
    values.update(overrides)
    return make_cfg(**values)


def build(tmp_path, cfg=None, closes=None, prices=None, deposit=2000.0, dry_run=False, ttl=86400, closes_fn=None, quote_fn=None):
    cfg = cfg or make_cfg()
    closes = closes or CLOSES
    prices = dict(prices or PRICES)
    tmp_path.mkdir(parents=True, exist_ok=True)
    home = tmp_path / "agent home"
    home.mkdir(exist_ok=True)
    ledger = Ledger(tmp_path / "book.sqlite")
    if deposit:
        ledger.record_deposit(deposit, "seed-deposit", ts=ts(-9 * 86400))

    def quote(symbol):
        return prices[symbol]

    def month_end_closes():
        return {symbol: list(series) for symbol, series in closes.items()}

    broker = RecordingBroker(ledger, quote_fn or quote)
    approvals = RecordingApprovals(tmp_path / "approvals.sqlite", ttl_seconds=ttl)
    engine = Engine(
        cfg=cfg,
        ledger=ledger,
        broker=broker,
        approvals=approvals,
        month_end_closes=closes_fn or month_end_closes,
        quote=quote_fn or quote,
        home=home,
        dry_run=dry_run,
    )
    return SimpleNamespace(cfg=cfg, home=home, ledger=ledger, broker=broker, approvals=approvals, engine=engine, prices=prices)


def seed(world, symbol, shares, price=None, when=-86400, tag="seed"):
    price = world.prices[symbol] if price is None else price
    world.ledger.record_fill(symbol, "buy", shares, price, 0.0, "%s-%s-%s" % (tag, symbol, when), ts=ts(when))


def qty(world, symbol):
    position = world.ledger.positions().get(symbol)
    return float(position["quantity"]) if position else 0.0


def held(world):
    return {s for s, p in world.ledger.positions().items() if float(p["quantity"]) > 1e-9}


def dollars(order, prices):
    notional = order.get("notional_usd")
    if notional is None:
        notional = float(order["quantity"]) * prices[order["symbol"]]
    return float(notional)


def plan_map(plan, prices):
    return {(o["symbol"], o["side"]): dollars(o, prices) for o in plan}


def sides(plan):
    return [o["side"] for o in plan]


def buys(world):
    return [c for c in world.broker.calls if c["side"] == "buy"]


def approval_item_id(item):
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        for key in ("id", "approval_id"):
            if key in item:
                return item[key]
    raise AssertionError("cannot read the approval id from a pending() item: %r" % (item,))


def pending_ids(world, now):
    if world.approvals.requested:
        return [i for i in world.approvals.requested if world.approvals.get(i, now=now)["status"] == "pending"]
    return [approval_item_id(item) for item in world.approvals.pending(now=now)]


def pending_count(value):
    return value if isinstance(value, int) else len(value)


def has_dry_run_flag(obj):
    if isinstance(obj, dict):
        if obj.get("dry_run") in (True, 1):
            return True
        return any(has_dry_run_flag(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return any(has_dry_run_flag(v) for v in obj)
    return False


def dry_run_entries(ledger):
    return [entry for entry in ledger.activity(limit=1000) if has_dry_run_flag(entry)]


def invested(world):
    return sum(float(p["quantity"]) * world.prices[s] for s, p in world.ledger.positions().items())


@pytest.fixture(autouse=True)
def no_dry_run_environment(monkeypatch):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)


# ------------------------------------------------------------------ plan_rebalance (R14)


def test_r14_two_targets_split_the_pot_cap(tmp_path):
    """R14: top_n = 2 with a 400 pot cap plans 200 for each of the two leaders."""
    world = build(tmp_path)
    plan = world.engine.plan_rebalance()
    assert sides(plan) == ["buy", "buy"]
    sized = plan_map(plan, world.prices)
    assert set(sized) == {("QQQ", "buy"), ("SPY", "buy")}
    assert sized[("QQQ", "buy")] == pytest.approx(200.0, abs=0.005)
    assert sized[("SPY", "buy")] == pytest.approx(200.0, abs=0.005)


@pytest.mark.parametrize("deposit,expected_each", [(100.0, 50.0), (399.0, 199.5), (400.0, 200.0), (401.0, 200.0), (90000.0, 200.0)])
def test_r14_base_is_the_smaller_of_pot_cap_and_account_value(tmp_path, deposit, expected_each):
    """R14: the targets are sized from min(pot cap, cash + invested value)."""
    world = build(tmp_path, deposit=deposit)
    sized = plan_map(world.engine.plan_rebalance(), world.prices)
    assert set(sized) == {("QQQ", "buy"), ("SPY", "buy")}
    for amount in sized.values():
        assert amount == pytest.approx(expected_each, abs=0.005)


def test_r14_account_value_includes_holdings_at_the_current_quote(tmp_path):
    """R14: holdings count at quote(symbol), not at what was paid for them."""
    prices = dict(PRICES, SPY=20.0)  # bought at 40, now quoted at 20
    world = build(tmp_path, prices=prices, deposit=300.0)
    seed(world, "SPY", 5.0, price=40.0)  # cash 100, SPY worth 100 now: account value 200
    plan = world.engine.plan_rebalance()
    sized = plan_map(plan, world.prices)
    # targets are 100 each: SPY is already there, QQQ needs 100
    assert set(sized) == {("QQQ", "buy")}
    assert sized[("QQQ", "buy")] == pytest.approx(100.0, abs=0.005)


def test_r14_sells_come_first_whatever_the_symbol_names(tmp_path):
    """R14: every sell is listed before every buy."""
    world = build(tmp_path)
    seed(world, "TLT", 8.0)  # 100, falling: not a target
    seed(world, "GLD", 1.5)  # 150, third in momentum: not a target with top_n = 2
    seed(world, "SPY", 7.5)  # 300, target is 200: trim by 100
    plan = world.engine.plan_rebalance()
    order_sides = sides(plan)
    assert order_sides == sorted(order_sides, key=lambda side: 0 if side == "sell" else 1)
    sized = plan_map(plan, world.prices)
    assert set(sized) == {("TLT", "sell"), ("GLD", "sell"), ("SPY", "sell"), ("QQQ", "buy")}
    assert sized[("TLT", "sell")] == pytest.approx(100.0, abs=0.005)
    assert sized[("GLD", "sell")] == pytest.approx(150.0, abs=0.005)
    assert sized[("SPY", "sell")] == pytest.approx(100.0, abs=0.005)
    assert sized[("QQQ", "buy")] == pytest.approx(200.0, abs=0.005)


@pytest.mark.parametrize("shares,expect_order", [(4.9, False), (5.1, False), (4.85, True), (5.15, True)])
def test_r14_min_trade_threshold_works_in_both_directions(tmp_path, shares, expect_order):
    """R14: a gap of 4 dollars to the 200 target gives no order; a gap of 6 dollars does (min_trade_usd = 5)."""
    world = build(tmp_path)
    seed(world, "SPY", shares)  # 196, 204, 194 or 206 dollars against a target of 200
    sized = plan_map(world.engine.plan_rebalance(), world.prices)
    spy_orders = [key for key in sized if key[0] == "SPY"]
    assert bool(spy_orders) is expect_order
    if expect_order:
        side = "buy" if shares < 5.0 else "sell"
        assert spy_orders == [("SPY", side)]
        assert sized[("SPY", side)] == pytest.approx(6.0, abs=0.005)
    assert ("QQQ", "buy") in sized


def test_r14_zero_min_trade_keeps_small_differences(tmp_path):
    """R14: with min_trade_usd = 0 even a 4-dollar difference becomes an order."""
    world = build(tmp_path, cfg=make_cfg(min_trade_usd=0.0))
    seed(world, "SPY", 4.9)
    sized = plan_map(world.engine.plan_rebalance(), world.prices)
    assert sized[("SPY", "buy")] == pytest.approx(4.0, abs=0.005)


def test_r14_symbols_outside_the_allowlist_are_never_targets(tmp_path):
    """R14: price history for a symbol that is not allow-listed is ignored, however strong it looks."""
    closes = dict(CLOSES, ZZZ=rising(5.0), SHY=rising(3.0))
    world = build(tmp_path, closes=closes)
    plan = world.engine.plan_rebalance()
    assert set(plan_map(plan, world.prices)) == {("QQQ", "buy"), ("SPY", "buy")}
    world.engine.rebalance(now=ts(0))
    assert held(world) == {"QQQ", "SPY"}
    assert {c["symbol"] for c in world.broker.calls} == {"QQQ", "SPY"}


def test_r14_nothing_rankable_means_everything_is_sold_and_nothing_bought(tmp_path):
    """R14: with too little history every weight is CASH: holdings are sold, no buy is planned."""
    closes = {symbol: [50.0 + i for i in range(9)] for symbol in ALLOW}
    world = build(tmp_path, closes=closes)
    seed(world, "QQQ", 2.0)
    plan = world.engine.plan_rebalance()
    sized = plan_map(plan, world.prices)
    assert set(sized) == {("QQQ", "sell")}
    assert sized[("QQQ", "sell")] == pytest.approx(160.0, abs=0.005)


def test_r14_empty_account_plans_nothing(tmp_path):
    """R14: with no cash and no holdings there is nothing to plan."""
    world = build(tmp_path, deposit=0.0)
    assert world.engine.plan_rebalance() == []
    assert world.engine.rebalance(now=ts(0)) == [] or world.broker.calls == []
    assert world.broker.calls == []


def test_r14_plan_uses_top_n_and_sma_months_from_the_config(tmp_path):
    """R14: the momentum rule runs with cfg.top_n and cfg.sma_months."""
    dip = [200.0, 190.0, 180.0, 170.0, 160.0, 150.0, 140.0, 130.0, 120.0, 110.0, 100.0, 90.0, 95.0]
    closes = {"SPY": dip, "QQQ": [64.0] * 13, "TLT": rising(-0.5, n=13), "GLD": rising(-0.6, n=13), "IWM": rising(-0.7, n=13)}
    # QQQ (flat, score 0) ranks first but is not above its average; SPY ranks second.
    short = build(tmp_path / "short", cfg=make_cfg(top_n=2, sma_months=2), closes=closes)
    sized = plan_map(short.engine.plan_rebalance(), short.prices)
    assert set(sized) == {("SPY", "buy")}
    assert sized[("SPY", "buy")] == pytest.approx(200.0, abs=0.005)
    long = build(tmp_path / "long", cfg=make_cfg(top_n=2, sma_months=12), closes=closes)
    assert long.engine.plan_rebalance() == []
    one = build(tmp_path / "one", cfg=make_cfg(top_n=1, sma_months=2), closes=closes)
    assert one.engine.plan_rebalance() == []


def test_r14_plan_does_not_trade(tmp_path):
    """R14: plan_rebalance only plans; nothing is sent, requested or recorded."""
    world = build(tmp_path, cfg=make_cfg(approval_threshold_usd=0.0))
    for _ in range(3):
        world.engine.plan_rebalance()
    assert world.broker.calls == []
    assert world.approvals.pending(now=ts(1)) == []
    assert held(world) == set()
    assert cents(world.ledger.cash_usd()) == 200000


# ----------------------------------------------------------------------- rebalance (R15)


def test_r15_rebalance_reaches_the_planned_portfolio(tmp_path):
    """R15: without an approval requirement a rebalance sells and buys to the targets."""
    world = build(tmp_path)
    seed(world, "TLT", 8.0)  # 100 dollars, not a target
    world.engine.rebalance(now=ts(0))
    assert held(world) == {"QQQ", "SPY"}
    assert qty(world, "QQQ") == pytest.approx(2.5)
    assert qty(world, "SPY") == pytest.approx(5.0)
    assert cents(world.ledger.cash_usd()) == 160000
    order = [(c["symbol"], c["side"]) for c in world.broker.calls]
    assert order.index(("TLT", "sell")) < min(order.index(("QQQ", "buy")), order.index(("SPY", "buy")))


def test_r15_second_run_after_reaching_targets_sends_nothing(tmp_path):
    """R15: once the targets are held, repeating the rebalance the same day places nothing more."""
    world = build(tmp_path)
    world.engine.rebalance(now=ts(0))
    calls_after_first = len(world.broker.calls)
    cash_after_first = cents(world.ledger.cash_usd())
    for offset in (60, 3600, 7200):
        world.engine.rebalance(now=ts(offset))
    assert qty(world, "QQQ") == pytest.approx(2.5)
    assert qty(world, "SPY") == pytest.approx(5.0)
    assert cents(world.ledger.cash_usd()) == cash_after_first
    fills_for = lambda symbol: {c.get("ref_id") for c in world.broker.calls if c["symbol"] == symbol}  # noqa: E731
    assert len(fills_for("QQQ")) == 1 and len(fills_for("SPY")) == 1
    assert calls_after_first == 2


def test_r15_same_day_sell_cannot_be_placed_twice(tmp_path):
    """R15: a (date, symbol, side) sell that was placed is not placed again when the plan asks for it again."""
    world = build(tmp_path)
    seed(world, "SPY", 7.5)  # 300 against a target of 200: sell 100
    world.engine.rebalance(now=ts(0))
    assert qty(world, "SPY") == pytest.approx(5.0)
    cash = cents(world.ledger.cash_usd())
    world.prices["SPY"] = 80.0  # SPY is now worth 400: the plan wants to sell again today
    world.engine.rebalance(now=ts(1800))
    assert qty(world, "SPY") == pytest.approx(5.0)
    assert cents(world.ledger.cash_usd()) == cash


def test_r15_denied_approval_keeps_the_order_back(tmp_path):
    """R15: a denied approval never releases its order."""
    world = build(tmp_path, cfg=single_cfg(approval_threshold_usd=0.0))
    world.engine.rebalance(now=ts(0))
    (approval_id,) = pending_ids(world, ts(1))
    assert world.approvals.deny(approval_id, "owner", now=ts(30)) is True
    for offset in (60, 120):
        world.engine.rebalance(now=ts(offset))
    assert world.broker.calls == []
    assert held(world) == set()
    assert world.approvals.get(approval_id, now=ts(121))["status"] == "denied"


def test_r15_expired_approval_keeps_the_order_back(tmp_path):
    """R15: an approval that expired before the owner answered cannot release its order."""
    world = build(tmp_path, cfg=single_cfg(approval_threshold_usd=0.0), ttl=60)
    world.engine.rebalance(now=ts(0))
    (approval_id,) = pending_ids(world, ts(1))
    assert world.approvals.approve(approval_id, "owner", now=ts(120)) is False
    world.engine.rebalance(now=ts(180))
    assert world.broker.calls == []
    assert held(world) == set()
    assert world.approvals.get(approval_id, now=ts(181))["status"] == "expired"


def test_r15_approval_consumed_elsewhere_cannot_be_used_again(tmp_path):
    """R15: an approval can be consumed once; one that is already used up does not release an order."""
    world = build(tmp_path, cfg=single_cfg(approval_threshold_usd=0.0))
    world.engine.rebalance(now=ts(0))
    (approval_id,) = pending_ids(world, ts(1))
    assert world.approvals.approve(approval_id, "owner", now=ts(30)) is True
    assert world.approvals.consume(approval_id) is True  # used up outside the engine
    world.engine.rebalance(now=ts(60))
    assert world.broker.calls == []
    assert held(world) == set()


def test_r15_one_approval_releases_one_order(tmp_path):
    """R15: approving one of two pending orders sends exactly one order; the other keeps waiting."""
    world = build(tmp_path, cfg=make_cfg(approval_threshold_usd=0.0))
    world.engine.rebalance(now=ts(0))
    ids = pending_ids(world, ts(1))
    assert len(ids) == 2
    assert world.approvals.approve(ids[0], "owner", now=ts(30)) is True
    world.engine.rebalance(now=ts(60))
    assert len(buys(world)) == 1
    assert len(held(world)) == 1
    assert len(world.approvals.pending(now=ts(61))) == 1
    world.engine.rebalance(now=ts(120))
    assert len(buys(world)) == 1
    assert len(world.approvals.pending(now=ts(121))) == 1


def test_r15_threshold_splits_orders_into_sent_and_waiting(tmp_path):
    """R15: orders below the threshold are sent at once, orders at or above it wait for approval."""
    world = build(tmp_path, cfg=make_cfg(approval_threshold_usd=150.0))
    seed(world, "TLT", 8.0)  # a 100-dollar sell: below the threshold
    world.engine.rebalance(now=ts(0))
    assert [(c["symbol"], c["side"]) for c in world.broker.calls] == [("TLT", "sell")]
    assert qty(world, "TLT") == pytest.approx(0.0)
    assert len(world.approvals.pending(now=ts(1))) == 2  # the two 200-dollar buys
    assert held(world) == set()


def test_r15_refused_orders_create_no_approval(tmp_path):
    """R15: an order the risk check refuses is skipped; it is neither sent nor queued for approval."""
    world = build(tmp_path, cfg=make_cfg(max_order_usd=199.0, approval_threshold_usd=0.0))
    for offset in (0, 60):
        world.engine.rebalance(now=ts(offset))
    assert world.broker.calls == []
    assert world.approvals.pending(now=ts(61)) == []
    assert held(world) == set()


def test_r15_no_order_when_quotes_cannot_be_read(tmp_path):
    """R15: when quote() fails no order is placed."""
    def broken_quote(symbol):
        raise RuntimeError("quote service unavailable")

    world = build(tmp_path, quote_fn=broken_quote)
    seed(world, "QQQ", 1.0)
    try:
        world.engine.rebalance(now=ts(0))
    except Exception:
        pass  # reporting the failure by raising is acceptable; placing an order is not
    assert world.broker.calls == []
    assert qty(world, "QQQ") == pytest.approx(1.0)
    assert cents(world.ledger.cash_usd()) == 200000 - 8000


def test_r15_no_order_when_price_history_cannot_be_read(tmp_path):
    """R15: when month_end_closes() fails no order is placed and holdings are left alone."""
    def broken_closes():
        raise OSError("price history unavailable")

    world = build(tmp_path, closes_fn=broken_closes)
    seed(world, "TLT", 8.0)
    try:
        world.engine.rebalance(now=ts(0))
    except Exception:
        pass
    assert world.broker.calls == []
    assert qty(world, "TLT") == pytest.approx(8.0)
    assert cents(world.ledger.cash_usd()) == 200000 - 10000


# -------------------------------------------------------------- STOP and liquidate (R16)


def test_r16_stop_file_blocks_buys_even_with_an_approved_approval(tmp_path):
    """R16: an approval given before the STOP file appeared does not let the buy through."""
    world = build(tmp_path, cfg=single_cfg(approval_threshold_usd=0.0))
    world.engine.rebalance(now=ts(0))
    (approval_id,) = pending_ids(world, ts(1))
    assert world.approvals.approve(approval_id, "owner", now=ts(30)) is True
    (world.home / "STOP").write_text("", encoding="utf-8")
    world.engine.rebalance(now=ts(60))
    assert buys(world) == []
    assert held(world) == set()
    assert cents(world.ledger.cash_usd()) == 200000


def test_r16_stop_file_between_runs_stops_the_next_buys(tmp_path):
    """R16: a STOP file created after a first run blocks the buys of the following run."""
    world = build(tmp_path, cfg=single_cfg())
    world.engine.rebalance(now=ts(0))
    assert qty(world, "QQQ") == pytest.approx(5.0)
    (world.home / "STOP").write_text("halt", encoding="utf-8")
    world.prices["QQQ"] = 40.0  # QQQ is worth 200 now: the plan wants 200 more
    world.engine.rebalance(now=ts(86400))
    assert qty(world, "QQQ") == pytest.approx(5.0)
    assert len(buys(world)) == 1


def test_r16_liquidate_sells_a_symbol_that_left_the_allowlist(tmp_path):
    """R16: a held symbol that is not allow-listed can still be liquidated."""
    world = build(tmp_path)
    seed(world, "OLD", 20.0)  # 100 dollars of a fund that is no longer allow-listed
    seed(world, "SPY", 2.0)
    world.engine.liquidate("OLD")
    assert qty(world, "OLD") == pytest.approx(0.0)
    assert qty(world, "SPY") == pytest.approx(2.0)
    assert cents(world.ledger.cash_usd()) == 200000 - 8000


def test_r16_liquidate_all_with_stop_file_and_default_threshold(tmp_path):
    """R16: liquidate(None) sells everything at once: no approval, no matter the STOP file."""
    world = build(tmp_path, cfg=make_cfg(approval_threshold_usd=0.0))
    for symbol, shares in (("SPY", 2.0), ("QQQ", 1.25), ("TLT", 8.0), ("OLD", 20.0)):
        seed(world, symbol, shares)
    (world.home / "STOP").write_text("", encoding="utf-8")
    world.engine.liquidate(None)
    assert held(world) == set()
    assert cents(world.ledger.cash_usd()) == 200000
    assert all(c["side"] == "sell" for c in world.broker.calls)
    assert {c["symbol"] for c in world.broker.calls} == {"SPY", "QQQ", "TLT", "OLD"}
    assert (world.home / "STOP").exists()


def test_r16_liquidate_sells_at_the_current_quote(tmp_path):
    """R16: the proceeds of a liquidation are quantity times the current quote."""
    world = build(tmp_path)
    seed(world, "GLD", 1.5, price=100.0)
    world.prices["GLD"] = 90.0
    world.engine.liquidate("GLD")
    assert qty(world, "GLD") == pytest.approx(0.0)
    assert cents(world.ledger.cash_usd()) == 200000 - 15000 + 13500
    assert cents(world.ledger.realized_pnl_usd()) == -1500


def test_r16_liquidating_a_symbol_that_is_not_held_sells_nothing(tmp_path):
    """R16: liquidate(symbol) for a symbol without a position leaves every holding alone."""
    world = build(tmp_path)
    seed(world, "SPY", 2.0)
    try:
        world.engine.liquidate("QQQ")
    except (ValueError, KeyError):
        pass
    assert world.broker.calls == []
    assert qty(world, "SPY") == pytest.approx(2.0)
    assert cents(world.ledger.cash_usd()) == 200000 - 8000


def test_r16_liquidate_with_nothing_held_does_nothing(tmp_path):
    """R16: liquidate(None) on an account without positions sends no order."""
    world = build(tmp_path)
    assert world.engine.liquidate() == []
    assert world.broker.calls == []
    assert cents(world.ledger.cash_usd()) == 200000


def test_r16_liquidate_never_buys(tmp_path):
    """R16: liquidation only sells; afterwards nothing is held and nothing was bought."""
    world = build(tmp_path)
    world.engine.rebalance(now=ts(0))
    bought_before = len(buys(world))
    world.engine.liquidate()
    assert held(world) == set()
    assert len(buys(world)) == bought_before
    assert cents(world.ledger.cash_usd()) == 200000


# ------------------------------------------------------------------------ dry run (R17)


def test_r17_dry_run_logs_sells_and_buys_and_moves_nothing(tmp_path):
    """R17: in dry-run the intended sell and buys are logged with dry_run true; holdings and cash stay."""
    world = build(tmp_path, dry_run=True)
    seed(world, "TLT", 8.0)
    before_cash = cents(world.ledger.cash_usd())
    world.engine.rebalance(now=ts(0))
    assert world.broker.calls == []
    assert held(world) == {"TLT"}
    assert qty(world, "TLT") == pytest.approx(8.0)
    assert cents(world.ledger.cash_usd()) == before_cash
    assert world.ledger.orders_today(DAY) == 0
    entries = dry_run_entries(world.ledger)
    assert len(entries) >= 3
    logged = " ".join(json.dumps(entry, default=str) for entry in entries)
    for symbol in ("TLT", "QQQ", "SPY"):
        assert symbol in logged


def test_r17_dry_run_liquidate_sells_nothing(tmp_path):
    """R17: liquidate in dry-run sends nothing to the broker and logs the intended sells."""
    world = build(tmp_path, dry_run=True)
    seed(world, "SPY", 2.0)
    seed(world, "QQQ", 1.25)
    world.engine.liquidate()
    assert world.broker.calls == []
    assert held(world) == {"SPY", "QQQ"}
    assert cents(world.ledger.cash_usd()) == 200000 - 8000 - 10000
    logged = " ".join(json.dumps(entry, default=str) for entry in dry_run_entries(world.ledger))
    assert "SPY" in logged and "QQQ" in logged


def test_r17_dry_run_env_blocks_liquidate_too(tmp_path, monkeypatch):
    """R17: DRY_RUN=1 keeps a liquidation from reaching the broker even when dry_run is False."""
    monkeypatch.setenv("DRY_RUN", "1")
    world = build(tmp_path, dry_run=False)
    seed(world, "SPY", 2.0)
    world.engine.liquidate("SPY")
    assert world.broker.calls == []
    assert qty(world, "SPY") == pytest.approx(2.0)


def test_r17_repeated_dry_runs_never_trade(tmp_path):
    """R17: any number of dry-run rebalances leaves the account exactly as it was."""
    world = build(tmp_path, dry_run=True)
    for offset in (0, 60, 86400, 172800):
        world.engine.rebalance(now=ts(offset))
    assert world.broker.calls == []
    assert held(world) == set()
    assert cents(world.ledger.cash_usd()) == 200000
    assert cents(world.ledger.realized_pnl_usd()) == 0


def test_r17_dry_run_respects_the_stop_file(tmp_path):
    """R17: a dry-run with the STOP file present still sends nothing and changes nothing."""
    world = build(tmp_path, dry_run=True)
    (world.home / "STOP").write_text("", encoding="utf-8")
    world.engine.rebalance(now=ts(0))
    assert world.broker.calls == []
    assert held(world) == set()
    assert cents(world.ledger.cash_usd()) == 200000


# ------------------------------------------------------------------------- status (R18)


def test_r18_status_after_a_rebalance(tmp_path):
    """R18: after trading, status() agrees with the ledger and the quotes to the cent."""
    world = build(tmp_path)
    world.engine.rebalance(now=ts(0))
    world.prices["QQQ"] = 88.0
    world.prices["SPY"] = 36.0
    status = world.engine.status()
    assert status["cash_usd"] == pytest.approx(1600.0, abs=0.005)
    assert status["invested_usd"] == pytest.approx(2.5 * 88.0 + 5.0 * 36.0, abs=0.005)
    assert status["equity_usd"] == pytest.approx(1600.0 + 400.0, abs=0.005)
    assert status["equity_usd"] == pytest.approx(world.ledger.equity_usd(world.prices), abs=0.005)
    assert status["unrealized_pnl_usd"] == pytest.approx(0.0, abs=0.005)
    assert status["lifetime_income_usd"] == pytest.approx(world.ledger.lifetime_income_usd(), abs=0.005)
    assert status["pot_cap_usd"] == pytest.approx(400.0)
    assert status["mode"] == "practice"


def test_r18_status_shows_loss_and_income_separately(tmp_path):
    """R18: unrealized P&L is market value minus cost; lifetime income is realized P&L plus dividends."""
    world = build(tmp_path)
    seed(world, "GLD", 2.0, price=100.0)
    world.ledger.record_fill("GLD", "sell", 1.0, 110.0, 0.0, "sell-1", ts=ts(-7200))
    world.ledger.record_dividend("GLD", 0.75, "div-1", ts=ts(-3600))
    world.prices["GLD"] = 85.0
    status = world.engine.status()
    assert status["lifetime_income_usd"] == pytest.approx(10.75, abs=0.005)
    assert status["unrealized_pnl_usd"] == pytest.approx(-15.0, abs=0.005)
    assert status["invested_usd"] == pytest.approx(85.0, abs=0.005)
    assert status["cash_usd"] == pytest.approx(2000.0 - 200.0 + 110.0 + 0.75, abs=0.005)
    assert status["equity_usd"] == pytest.approx(status["cash_usd"] + status["invested_usd"], abs=0.005)


def test_r18_pending_approvals_counts_only_undecided_ones(tmp_path):
    """R18: decided approvals drop out of status()['pending_approvals']."""
    world = build(tmp_path)
    first = world.approvals.request({"symbol": "SPY", "side": "buy", "notional_usd": 40.0})
    second = world.approvals.request({"symbol": "QQQ", "side": "buy", "notional_usd": 80.0})
    world.approvals.request({"symbol": "TLT", "side": "buy", "notional_usd": 12.5})
    assert pending_count(world.engine.status()["pending_approvals"]) == 3
    world.approvals.approve(first, "owner")
    world.approvals.deny(second, "owner")
    assert pending_count(world.engine.status()["pending_approvals"]) == 1


def test_r18_status_does_not_change_anything(tmp_path):
    """R18: reading the status is free of side effects."""
    world = build(tmp_path, cfg=make_cfg(approval_threshold_usd=0.0))
    seed(world, "SPY", 2.0)
    for _ in range(5):
        world.engine.status()
    assert world.broker.calls == []
    assert world.approvals.pending() == []
    assert qty(world, "SPY") == pytest.approx(2.0)
    assert not (world.home / "STOP").exists()


def test_r18_stopped_follows_the_file(tmp_path):
    """R18: 'stopped' is True exactly while a file named STOP is in the home folder."""
    world = build(tmp_path)
    assert world.engine.status()["stopped"] is False
    (world.home / "STOP.txt").write_text("not the stop file", encoding="utf-8")
    assert world.engine.status()["stopped"] is False
    (world.home / "STOP").write_text("", encoding="utf-8")
    assert world.engine.status()["stopped"] is True
    (world.home / "STOP").unlink()
    assert world.engine.status()["stopped"] is False


# --------------------------------------------------------------------- index core (R30)


def test_r30_core_quarter_with_one_momentum_target(tmp_path):
    """R30: core_weight 0.25 on SPY with top_n = 1: QQQ gets 75 % and SPY 25 % of the 400 pot."""
    world = build(tmp_path, cfg=make_cfg(top_n=1, core_symbol="SPY", core_weight=0.25, max_order_usd=400.0))
    sized = plan_map(world.engine.plan_rebalance(), world.prices)
    assert set(sized) == {("QQQ", "buy"), ("SPY", "buy")}
    assert sized[("QQQ", "buy")] == pytest.approx(300.0, abs=0.005)
    assert sized[("SPY", "buy")] == pytest.approx(100.0, abs=0.005)


def test_r30_core_is_held_even_when_momentum_is_all_cash(tmp_path):
    """R30: with every momentum share in CASH a core_weight of 0.5 still targets half the pot in the core."""
    closes = {symbol: rising(-0.2) for symbol in ALLOW}
    world = build(tmp_path, cfg=make_cfg(core_symbol="TLT", core_weight=0.5))
    world_closes = build(tmp_path / "bear", cfg=make_cfg(core_symbol="TLT", core_weight=0.5), closes=closes)
    sized = plan_map(world_closes.engine.plan_rebalance(), world_closes.prices)
    assert set(sized) == {("TLT", "buy")}
    assert sized[("TLT", "buy")] == pytest.approx(200.0, abs=0.005)
    # and in the normal market the same core sits next to the two momentum targets
    normal = plan_map(world.engine.plan_rebalance(), world.prices)
    assert set(normal) == {("TLT", "buy"), ("QQQ", "buy"), ("SPY", "buy")}
    assert normal[("TLT", "buy")] == pytest.approx(200.0, abs=0.005)
    assert normal[("QQQ", "buy")] == pytest.approx(100.0, abs=0.005)
    assert normal[("SPY", "buy")] == pytest.approx(100.0, abs=0.005)


def test_r30_full_core_sells_every_momentum_holding(tmp_path):
    """R30: core_weight 1.0 leaves the core as the only target; other holdings are sold."""
    world = build(tmp_path, cfg=make_cfg(core_symbol="GLD", core_weight=1.0, max_order_usd=400.0))
    seed(world, "QQQ", 2.5)
    seed(world, "SPY", 5.0)
    plan = world.engine.plan_rebalance()
    sized = plan_map(plan, world.prices)
    assert set(sized) == {("QQQ", "sell"), ("SPY", "sell"), ("GLD", "buy")}
    assert sides(plan) == ["sell", "sell", "buy"]
    assert sized[("GLD", "buy")] == pytest.approx(400.0, abs=0.005)
    world.engine.rebalance(now=ts(0))
    assert held(world) <= {"GLD"}
    assert qty(world, "QQQ") == pytest.approx(0.0) and qty(world, "SPY") == pytest.approx(0.0)
    assert invested(world) <= 400.0 + 0.005


def test_r30_zero_core_weight_plans_and_trades_like_no_core(tmp_path):
    """R30: core_weight 0.0 gives the same orders and the same fills as a config without a core."""
    plain = build(tmp_path / "plain", cfg=make_cfg())
    cored = build(tmp_path / "cored", cfg=make_cfg(core_symbol="GLD", core_weight=0.0))
    for world in (plain, cored):
        seed(world, "TLT", 8.0)
    plain_plan = plan_map(plain.engine.plan_rebalance(), PRICES)
    cored_plan = plan_map(cored.engine.plan_rebalance(), PRICES)
    assert set(plain_plan) == set(cored_plan)
    for key, amount in plain_plan.items():
        assert cored_plan[key] == pytest.approx(amount, abs=0.005)
    plain.engine.rebalance(now=ts(0))
    cored.engine.rebalance(now=ts(0))
    assert held(cored) == held(plain) == {"QQQ", "SPY"}
    assert qty(cored, "GLD") == pytest.approx(0.0)
    assert cents(cored.ledger.cash_usd()) == cents(plain.ledger.cash_usd())


def test_r30_core_buy_is_subject_to_the_same_risk_checks(tmp_path):
    """R30: the core order goes through the caps like any other order; an oversized core buy is not sent."""
    world = build(tmp_path, cfg=make_cfg(core_symbol="GLD", core_weight=1.0, max_order_usd=250.0))
    world.engine.rebalance(now=ts(0))
    for call in buys(world):
        assert dollars(call, world.prices) <= 250.0 + 0.005
    assert invested(world) <= 400.0 + 0.005


# ------------------------------------------------------------ safety limits in the engine


def test_r_safe_4_limit_reached_during_a_run_stops_further_orders(tmp_path):
    """R-SAFE-4: with max_orders_per_day = 1 a run that plans two orders places one."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    world = build(tmp_path, cfg=make_cfg(max_orders_per_day=1))
    world.engine.rebalance(now=now.isoformat())
    world.engine.rebalance(now=now.isoformat())
    assert len(held(world)) == 1
    assert len({(c["symbol"], c["side"]) for c in world.broker.calls}) == 1
    assert cents(world.ledger.cash_usd()) == 180000


def test_r_safe_4_zero_orders_per_day_means_no_trading_at_all(tmp_path):
    """R-SAFE-4: max_orders_per_day = 0 lets a rebalance place nothing."""
    world = build(tmp_path, cfg=make_cfg(max_orders_per_day=0))
    for offset in (0, 60):
        world.engine.rebalance(now=ts(offset))
    assert buys(world) == []
    assert held(world) == set()
    assert cents(world.ledger.cash_usd()) == 200000


def test_r_safe_4_orders_placed_earlier_today_count(tmp_path):
    """R-SAFE-4: fills already recorded for today use up the daily limit."""
    world = build(tmp_path, cfg=make_cfg(max_orders_per_day=3))
    for n in range(3):
        seed(world, "QQQ", 0.5, when=-(n + 1) * 600, tag="today-%d" % n)  # 1.5 shares = 120 dollars
    assert world.ledger.orders_today(DAY) == 3
    world.engine.rebalance(now=ts(0))
    assert buys(world) == []
    assert qty(world, "QQQ") == pytest.approx(1.5)
    assert qty(world, "SPY") == pytest.approx(0.0)


def test_r_safe_5_zero_pot_cap_never_buys(tmp_path):
    """R-SAFE-5: pot_cap_usd = 0 means nothing is ever bought; existing holdings are sold down."""
    world = build(tmp_path, cfg=make_cfg(pot_cap_usd=0.0))
    seed(world, "QQQ", 2.5)
    assert plan_map(world.engine.plan_rebalance(), world.prices) == {("QQQ", "sell"): pytest.approx(200.0, abs=0.005)}
    world.engine.rebalance(now=ts(0))
    assert buys(world) == []
    assert held(world) == set()
    assert cents(world.ledger.cash_usd()) == 200000


def test_r_safe_5_zero_order_cap_never_buys(tmp_path):
    """R-SAFE-5: max_order_usd = 0 refuses every buy the plan contains."""
    world = build(tmp_path, cfg=make_cfg(max_order_usd=0.0))
    world.engine.rebalance(now=ts(0))
    assert buys(world) == []
    assert held(world) == set()
    assert world.approvals.pending(now=ts(1)) == []


def test_r_safe_5_invested_value_stays_within_the_cap_through_a_rotation(tmp_path):
    """R-SAFE-5: rotating a full pot into new targets never leaves more than pot_cap_usd invested."""
    world = build(tmp_path)
    seed(world, "GLD", 4.0)  # the whole 400 pot in a fund that is no longer a target
    for offset in (0, 60, 120):
        world.engine.rebalance(now=ts(offset))
        assert invested(world) <= 400.0 + 0.005
    for call in buys(world):
        assert dollars(call, world.prices) <= 250.0 + 0.005
    assert qty(world, "GLD") == pytest.approx(0.0)


def test_r_safe_5_cash_limits_the_buys(tmp_path):
    """R-SAFE-5: the engine never spends more cash than the account has."""
    world = build(tmp_path, deposit=150.0, cfg=make_cfg(pot_cap_usd=400.0))
    world.engine.rebalance(now=ts(0))
    assert world.ledger.cash_usd() >= -0.005
    assert invested(world) <= 150.0 + 0.005
    assert cents(world.ledger.cash_usd()) + cents(invested(world)) == 15000


def test_r_safe_5_large_orders_wait_and_small_ones_go(tmp_path):
    """R-SAFE-5: only orders at or above the threshold need the owner; nothing above it is sent unapproved."""
    world = build(tmp_path, cfg=make_cfg(top_n=1, core_symbol="SPY", core_weight=0.25, max_order_usd=400.0, approval_threshold_usd=250.0))
    world.engine.rebalance(now=ts(0))
    sent = plan_map(world.broker.calls, world.prices)
    assert set(sent) == {("SPY", "buy")}  # the 100-dollar core buy
    assert sent[("SPY", "buy")] == pytest.approx(100.0, abs=0.005)
    assert len(world.approvals.pending(now=ts(1))) == 1  # the 300-dollar QQQ buy
    assert qty(world, "QQQ") == pytest.approx(0.0)


def test_r_safe_6_stop_file_halts_buys_but_lets_the_owner_get_out(tmp_path):
    """R-SAFE-6: with STOP present no buy is placed by any run, and liquidation still works."""
    world = build(tmp_path)
    seed(world, "SPY", 2.0)
    (world.home / "STOP").write_text("", encoding="utf-8")
    for offset in (0, 60, 86400):
        world.engine.rebalance(now=ts(offset))
    assert buys(world) == []
    assert qty(world, "QQQ") == pytest.approx(0.0)
    world.engine.liquidate()
    assert held(world) == set()
    assert cents(world.ledger.cash_usd()) == 200000
