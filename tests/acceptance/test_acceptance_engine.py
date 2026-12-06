"""Acceptance tests for meowth.engine.Engine (R14, R15, R16, R17, R18, R30, R-SAFE-4, R-SAFE-5, R-SAFE-6).

The engine runs against a real Ledger, ApprovalStore and PaperBroker in tmp_path. The broker and the
approval store are thin recording subclasses so the tests can see what the engine sent and requested.
Orders returned by plan_rebalance() are read through their 'symbol' and 'side' keys and their dollar
size ('notional_usd', or 'quantity' times the quote when no notional is given).
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meowth.approvals import ApprovalStore  # noqa: E402
from meowth.broker import PaperBroker  # noqa: E402
from meowth.config import Config  # noqa: E402
from meowth.engine import Engine  # noqa: E402
from meowth.ledger import Ledger  # noqa: E402

BASE = datetime(2026, 11, 2, 15, 0, 0, tzinfo=timezone.utc)
DAY = "2026-11-02"
ALLOW = ("AAA", "BBB", "CCC", "DDD")
PRICES = {"AAA": 50.0, "BBB": 25.0, "CCC": 10.0, "DDD": 20.0}
NO_APPROVAL = 1000000.0  # a threshold no test order reaches
STATUS_KEYS = {
    "mode",
    "cash_usd",
    "invested_usd",
    "equity_usd",
    "lifetime_income_usd",
    "unrealized_pnl_usd",
    "positions",
    "pending_approvals",
    "stopped",
    "pot_cap_usd",
}


def ts(seconds=0):
    return (BASE + timedelta(seconds=seconds)).isoformat()


def rising(pct, n=14, base=100.0):
    """Closes flat at `base` with a final close `pct` above it: score == pct, uptrend when pct > 0."""
    return [base] * (n - 1) + [base * (1.0 + pct)]


# Momentum order AAA > BBB > CCC > DDD, all four in an uptrend.
CLOSES = {"AAA": rising(0.5), "BBB": rising(0.4), "CCC": rising(0.3), "DDD": rising(0.1)}


def cents(value):
    return int(round(float(value) * 100))


class RecordingBroker(PaperBroker):
    """PaperBroker that remembers every submit() call."""

    def __init__(self, ledger, quote, fee_bps=0.0):
        super().__init__(ledger, quote, fee_bps)
        self.calls = []

    def submit(self, *args, **kwargs):
        call = dict(zip(("symbol", "side", "notional_usd", "quantity", "ref_id"), args))
        call.update(kwargs)
        self.calls.append(call)
        return super().submit(*args, **kwargs)


class RecordingApprovals(ApprovalStore):
    """ApprovalStore that remembers the ids returned by request()."""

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
        top_n=3,
        sma_months=10,
        pot_cap_usd=300.0,
        max_order_usd=150.0,
        max_orders_per_day=10,
        approval_threshold_usd=NO_APPROVAL,
        min_trade_usd=5.0,
    )
    values.update(overrides)
    cfg = Config(**values)
    cfg.validate()
    return cfg


def build(tmp_path, cfg=None, closes=None, prices=None, deposit=1000.0, dry_run=False):
    cfg = cfg or make_cfg()
    closes = closes or CLOSES
    prices = dict(prices or PRICES)
    tmp_path.mkdir(parents=True, exist_ok=True)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    ledger = Ledger(tmp_path / "ledger.db")
    if deposit:
        ledger.record_deposit(deposit, "seed-deposit", ts=ts(-5 * 86400))

    def quote(symbol):
        return prices[symbol]

    broker = RecordingBroker(ledger, quote)
    approvals = RecordingApprovals(tmp_path / "approvals.db")
    engine = Engine(
        cfg=cfg,
        ledger=ledger,
        broker=broker,
        approvals=approvals,
        month_end_closes=lambda: {symbol: list(series) for symbol, series in closes.items()},
        quote=quote,
        home=home,
        dry_run=dry_run,
    )
    return SimpleNamespace(
        cfg=cfg, home=home, ledger=ledger, broker=broker, approvals=approvals, engine=engine, prices=prices
    )


def seed(world, symbol, shares, price=None, when=-86400, tag="seed"):
    """Put an existing position into the ledger (bought on an earlier day, no fee)."""
    price = world.prices[symbol] if price is None else price
    world.ledger.record_fill(symbol, "buy", shares, price, 0.0, "%s-%s-%s" % (tag, symbol, when), ts=ts(when))


def qty(world, symbol):
    position = world.ledger.positions().get(symbol)
    return float(position["quantity"]) if position else 0.0


def dollars(order, prices):
    notional = order.get("notional_usd")
    if notional is None:
        notional = float(order["quantity"]) * prices[order["symbol"]]
    return float(notional)


def plan_map(plan, prices):
    """{(symbol, side): dollars} for a list of orders or of recorded submit() calls."""
    return {(o["symbol"], o["side"]): dollars(o, prices) for o in plan}


def sides(plan):
    return [o["side"] for o in plan]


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
    """status()['pending_approvals'] is read as a count (a list of approvals is also accepted)."""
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


@pytest.fixture(autouse=True)
def no_dry_run_environment(monkeypatch):
    """The paper broker must really fill in these tests; single tests switch DRY_RUN back on."""
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)


# ------------------------------------------------------------------ plan_rebalance (R14)


def test_r14_plan_sizes_targets_from_pot_cap_when_account_is_larger(tmp_path):
    """R14: with 1000 in the account and a 300 pot cap, three targets get 100 each."""
    world = build(tmp_path)
    plan = world.engine.plan_rebalance()
    assert sides(plan) == ["buy", "buy", "buy"]
    sized = plan_map(plan, world.prices)
    assert set(sized) == {("AAA", "buy"), ("BBB", "buy"), ("CCC", "buy")}
    for amount in sized.values():
        assert amount == pytest.approx(100.0, abs=0.005)


def test_r14_plan_sizes_targets_from_account_value_when_below_pot_cap(tmp_path):
    """R14: with only 240 in the account (pot cap 300) three targets get 80 each."""
    world = build(tmp_path, deposit=240.0)
    sized = plan_map(world.engine.plan_rebalance(), world.prices)
    assert set(sized) == {("AAA", "buy"), ("BBB", "buy"), ("CCC", "buy")}
    for amount in sized.values():
        assert amount == pytest.approx(80.0, abs=0.005)


def test_r14_plan_counts_invested_value_at_the_quote_and_lists_sells_first(tmp_path):
    """R14: targets use cash + invested value (at the quote); sells come before buys."""
    prices = dict(PRICES, AAA=60.0)
    world = build(tmp_path, prices=prices, deposit=240.0)
    seed(world, "AAA", 2.0, price=50.0)  # cash 140, AAA now worth 120: account value 260
    plan = world.engine.plan_rebalance()
    assert sides(plan) == ["sell", "buy", "buy"]
    sized = plan_map(plan, world.prices)
    target = 260.0 / 3.0
    assert sized[("AAA", "sell")] == pytest.approx(120.0 - target, abs=0.005)
    assert sized[("BBB", "buy")] == pytest.approx(target, abs=0.005)
    assert sized[("CCC", "buy")] == pytest.approx(target, abs=0.005)


def test_r14_plan_sells_holdings_that_are_no_longer_targets(tmp_path):
    """R14: a held symbol with no target weight is sold, and that sell is listed before the buys."""
    world = build(tmp_path)
    seed(world, "DDD", 5.0)  # worth 100, not among the top three
    plan = world.engine.plan_rebalance()
    assert sides(plan) == ["sell", "buy", "buy", "buy"]
    sized = plan_map(plan, world.prices)
    assert sized[("DDD", "sell")] == pytest.approx(100.0, abs=0.005)
    for symbol in ("AAA", "BBB", "CCC"):
        assert sized[(symbol, "buy")] == pytest.approx(100.0, abs=0.005)


def test_r14_plan_only_targets_allow_listed_symbols(tmp_path):
    """R14: momentum runs over cfg.allowlist; other symbols in the price history are never planned."""
    closes = dict(CLOSES, ZZZ=rising(3.0), SHY=rising(2.0))
    prices = dict(PRICES, ZZZ=10.0, SHY=82.0)
    world = build(tmp_path, closes=closes, prices=prices)
    sized = plan_map(world.engine.plan_rebalance(), world.prices)
    assert set(sized) == {("AAA", "buy"), ("BBB", "buy"), ("CCC", "buy")}


def test_r14_plan_skips_differences_below_min_trade(tmp_path):
    """R14: a 2-dollar gap to the target is below min_trade_usd = 5 and gives no order."""
    world = build(tmp_path)
    seed(world, "AAA", 1.96)  # worth 98 against a target of 100
    sized = plan_map(world.engine.plan_rebalance(), world.prices)
    assert set(sized) == {("BBB", "buy"), ("CCC", "buy")}


def test_r14_plan_keeps_the_cash_share_out_of_the_market(tmp_path):
    """R14: the share that momentum_trend_targets gives to CASH is not invested."""
    closes = {"AAA": rising(0.5), "BBB": [100.0] * 14, "CCC": rising(-0.2), "DDD": rising(-0.3)}
    world = build(tmp_path, cfg=make_cfg(top_n=2), closes=closes)
    sized = plan_map(world.engine.plan_rebalance(), world.prices)
    assert set(sized) == {("AAA", "buy")}
    assert sized[("AAA", "buy")] == pytest.approx(150.0, abs=0.005)


# ----------------------------------------------------------------------- rebalance (R15)


def single_order_cfg(**overrides):
    """top_n = 1 with a 200 pot cap: the plan is one buy of AAA for 200."""
    values = dict(top_n=1, pot_cap_usd=200.0, max_order_usd=200.0)
    values.update(overrides)
    return make_cfg(**values)


def test_r15_orders_that_need_no_approval_are_sent(tmp_path):
    """R15: orders passing the risk check and below the approval threshold reach the broker."""
    world = build(tmp_path)
    world.engine.rebalance(now=ts(0))
    sent = plan_map(world.broker.calls, world.prices)
    assert set(sent) == {("AAA", "buy"), ("BBB", "buy"), ("CCC", "buy")}
    assert qty(world, "AAA") == pytest.approx(2.0)
    assert qty(world, "BBB") == pytest.approx(4.0)
    assert qty(world, "CCC") == pytest.approx(10.0)
    assert cents(world.ledger.cash_usd()) == 70000


def test_r15_order_refused_by_risk_check_is_not_sent(tmp_path):
    """R15: an order that fails risk.check_order (here: above max_order_usd) is skipped."""
    world = build(tmp_path, cfg=make_cfg(max_order_usd=50.0))
    world.engine.rebalance(now=ts(0))
    assert world.broker.calls == []
    assert world.ledger.positions() == {} or all(qty(world, s) == 0.0 for s in ALLOW)
    assert cents(world.ledger.cash_usd()) == 100000
    assert world.approvals.pending(now=ts(1)) == []


def test_r15_order_needing_approval_creates_one_pending_approval_and_is_not_sent(tmp_path):
    """R15: an order needing approval is held back with exactly one pending approval, also after a repeat."""
    world = build(tmp_path, cfg=single_order_cfg(approval_threshold_usd=0.0))
    world.engine.rebalance(now=ts(0))
    assert world.broker.calls == []
    assert len(world.approvals.pending(now=ts(1))) == 1
    world.engine.rebalance(now=ts(60))
    world.engine.rebalance(now=ts(120))
    assert world.broker.calls == []
    assert len(world.approvals.pending(now=ts(121))) == 1
    assert qty(world, "AAA") == pytest.approx(0.0)


def test_r15_one_pending_approval_per_order(tmp_path):
    """R15: three orders needing approval give three pending approvals, not more after a repeat."""
    world = build(tmp_path, cfg=make_cfg(approval_threshold_usd=0.0))
    world.engine.rebalance(now=ts(0))
    world.engine.rebalance(now=ts(60))
    assert world.broker.calls == []
    assert len(world.approvals.pending(now=ts(61))) == 3


def test_r15_approved_order_is_submitted_once(tmp_path):
    """R15: after its approval is approved the order is submitted, and only once."""
    world = build(tmp_path, cfg=single_order_cfg(approval_threshold_usd=0.0))
    world.engine.rebalance(now=ts(0))
    (approval_id,) = pending_ids(world, ts(1))
    assert world.approvals.approve(approval_id, "owner", now=ts(60)) is True
    world.engine.rebalance(now=ts(120))
    sent = plan_map(world.broker.calls, world.prices)
    assert set(sent) == {("AAA", "buy")}
    assert sent[("AAA", "buy")] == pytest.approx(200.0, abs=0.005)
    assert qty(world, "AAA") == pytest.approx(4.0)
    assert cents(world.ledger.cash_usd()) == 80000
    # The engine used the approval up: nobody can consume it a second time.
    assert world.approvals.consume(approval_id) is False
    world.engine.rebalance(now=ts(180))
    assert qty(world, "AAA") == pytest.approx(4.0)
    assert cents(world.ledger.cash_usd()) == 80000


def test_r15_same_day_repeat_cannot_place_the_same_order_twice(tmp_path):
    """R15: a second run on the same day cannot place the same (date, symbol, side) order again."""
    world = build(tmp_path, cfg=single_order_cfg())
    world.engine.rebalance(now=ts(0))
    assert qty(world, "AAA") == pytest.approx(4.0)
    assert cents(world.ledger.cash_usd()) == 80000
    # The price halves, so the plan wants to buy AAA again on the same day.
    world.prices["AAA"] = 25.0
    world.engine.rebalance(now=ts(3600))
    assert qty(world, "AAA") == pytest.approx(4.0)
    assert cents(world.ledger.cash_usd()) == 80000
    ref_ids = {c.get("ref_id") for c in world.broker.calls if (c["symbol"], c["side"]) == ("AAA", "buy")}
    assert len(ref_ids) == 1


# -------------------------------------------------------------- STOP and liquidate (R16)


def test_r16_stop_file_blocks_every_buy_in_rebalance(tmp_path):
    """R16: with a STOP file in the home folder rebalance sends no buy."""
    world = build(tmp_path)
    (world.home / "STOP").write_text("", encoding="utf-8")
    world.engine.rebalance(now=ts(0))
    assert [c for c in world.broker.calls if c["side"] == "buy"] == []
    assert all(qty(world, s) == 0.0 for s in ALLOW)
    assert cents(world.ledger.cash_usd()) == 100000


def test_r16_liquidate_still_sells_while_stop_file_exists(tmp_path):
    """R16: liquidate sells even when the STOP file exists and needs no approval."""
    world = build(tmp_path, cfg=make_cfg(approval_threshold_usd=0.0))
    seed(world, "AAA", 2.0)
    (world.home / "STOP").write_text("", encoding="utf-8")
    world.engine.liquidate("AAA")
    assert qty(world, "AAA") == pytest.approx(0.0)
    assert cents(world.ledger.cash_usd()) == 100000
    assert (world.home / "STOP").exists()


def test_r16_liquidate_none_sells_every_held_symbol(tmp_path):
    """R16: liquidate(None) sells every held symbol."""
    world = build(tmp_path, cfg=make_cfg(approval_threshold_usd=0.0))
    seed(world, "AAA", 2.0)
    seed(world, "BBB", 4.0)
    seed(world, "DDD", 1.5)
    assert cents(world.ledger.cash_usd()) == 100000 - 10000 - 10000 - 3000
    result = world.engine.liquidate()
    assert isinstance(result, list)
    for symbol in ("AAA", "BBB", "DDD"):
        assert qty(world, symbol) == pytest.approx(0.0)
    assert cents(world.ledger.cash_usd()) == 100000
    assert {c["symbol"] for c in world.broker.calls} == {"AAA", "BBB", "DDD"}
    assert all(c["side"] == "sell" for c in world.broker.calls)


def test_r16_liquidate_symbol_sells_only_that_symbol(tmp_path):
    """R16: liquidate(symbol) sells that position and leaves the others alone."""
    world = build(tmp_path, cfg=make_cfg(approval_threshold_usd=0.0))
    seed(world, "AAA", 2.0)
    seed(world, "BBB", 4.0)
    world.engine.liquidate("BBB")
    assert qty(world, "BBB") == pytest.approx(0.0)
    assert qty(world, "AAA") == pytest.approx(2.0)
    assert cents(world.ledger.cash_usd()) == 90000
    assert {c["symbol"] for c in world.broker.calls} == {"BBB"}


# ------------------------------------------------------------------------ dry run (R17)


def test_r17_dry_run_rebalance_sends_nothing_and_logs_every_intended_order(tmp_path):
    """R17: with dry_run=True nothing reaches the broker and each intended order is logged with dry_run true."""
    world = build(tmp_path, dry_run=True)
    world.engine.rebalance(now=ts(0))
    assert world.broker.calls == []
    assert all(qty(world, s) == 0.0 for s in ALLOW)
    assert cents(world.ledger.cash_usd()) == 100000
    assert world.ledger.orders_today(DAY) == 0
    entries = dry_run_entries(world.ledger)
    assert len(entries) >= 3
    logged = " ".join(json.dumps(entry, default=str) for entry in entries)
    for symbol in ("AAA", "BBB", "CCC"):
        assert symbol in logged


def test_r17_dry_run_environment_variable_keeps_orders_from_the_broker(tmp_path, monkeypatch):
    """R17: DRY_RUN=1 has the same effect as dry_run=True."""
    monkeypatch.setenv("DRY_RUN", "1")
    world = build(tmp_path, dry_run=False)
    world.engine.rebalance(now=ts(0))
    assert world.broker.calls == []
    assert all(qty(world, s) == 0.0 for s in ALLOW)
    assert cents(world.ledger.cash_usd()) == 100000
    assert len(dry_run_entries(world.ledger)) >= 3


def test_r17_without_dry_run_nothing_is_logged_as_dry_run(tmp_path):
    """R17: a real (paper) rebalance does not mark its orders as dry-run."""
    world = build(tmp_path)
    world.engine.rebalance(now=ts(0))
    assert len(world.broker.calls) == 3
    assert dry_run_entries(world.ledger) == []


# ------------------------------------------------------------------------- status (R18)


def test_r18_status_has_the_documented_keys(tmp_path):
    """R18: status() returns every documented key."""
    world = build(tmp_path)
    status = world.engine.status()
    assert STATUS_KEYS <= set(status)
    assert status["mode"] == "practice"
    assert status["stopped"] is False
    assert pending_count(status["pending_approvals"]) == 0
    assert status["pot_cap_usd"] == pytest.approx(300.0)
    assert status["cash_usd"] == pytest.approx(1000.0, abs=0.005)
    assert status["invested_usd"] == pytest.approx(0.0, abs=0.005)
    assert status["equity_usd"] == pytest.approx(1000.0, abs=0.005)


def test_r18_status_values_match_the_ledger_and_the_quotes(tmp_path):
    """R18: cash, invested, equity, income and unrealized P&L agree with the ledger and the quotes."""
    prices = dict(PRICES, AAA=60.0, BBB=20.0)
    world = build(tmp_path, prices=prices)
    seed(world, "AAA", 4.0, price=50.0)  # cost 200, now worth 240
    seed(world, "BBB", 4.0, price=25.0)  # cost 100, now worth 80
    world.ledger.record_dividend("AAA", 3.0, "div-1", ts=ts(-3600))
    status = world.engine.status()
    assert status["cash_usd"] == pytest.approx(703.0, abs=0.005)
    assert status["cash_usd"] == pytest.approx(world.ledger.cash_usd(), abs=0.005)
    assert status["invested_usd"] == pytest.approx(320.0, abs=0.005)
    assert status["equity_usd"] == pytest.approx(1023.0, abs=0.005)
    assert status["equity_usd"] == pytest.approx(world.ledger.equity_usd(prices), abs=0.005)
    assert status["lifetime_income_usd"] == pytest.approx(3.0, abs=0.005)
    assert status["unrealized_pnl_usd"] == pytest.approx(20.0, abs=0.005)
    held = json.dumps(status["positions"], default=str)
    assert "AAA" in held and "BBB" in held


def test_r18_status_reports_stop_file_and_pending_approvals(tmp_path):
    """R18: stopped follows the STOP file and pending_approvals follows the approval store."""
    world = build(tmp_path)
    world.approvals.request({"symbol": "AAA", "side": "buy", "notional_usd": 100.0})
    (world.home / "STOP").write_text("", encoding="utf-8")
    status = world.engine.status()
    assert status["stopped"] is True
    assert pending_count(status["pending_approvals"]) == 1


# --------------------------------------------------------------------- index core (R30)


def test_r30_plan_with_zero_core_weight_equals_the_plain_momentum_plan(tmp_path):
    """R30: core_weight 0.0 leaves the plan exactly as the momentum plan, whatever core_symbol is."""
    plain = build(tmp_path / "plain", cfg=make_cfg())
    cored = build(tmp_path / "cored", cfg=make_cfg(core_symbol="DDD", core_weight=0.0))
    plain_plan = plan_map(plain.engine.plan_rebalance(), PRICES)
    cored_plan = plan_map(cored.engine.plan_rebalance(), PRICES)
    assert set(cored_plan) == set(plain_plan) == {("AAA", "buy"), ("BBB", "buy"), ("CCC", "buy")}
    for key, amount in plain_plan.items():
        assert cored_plan[key] == pytest.approx(amount, abs=0.005)


def test_r30_plan_with_full_core_weight_targets_only_the_core_symbol(tmp_path):
    """R30: core_weight 1.0 makes core_symbol the only target."""
    world = build(tmp_path, cfg=make_cfg(core_symbol="DDD", core_weight=1.0))
    seed(world, "AAA", 2.0)  # a momentum holding that is no longer a target
    plan = world.engine.plan_rebalance()
    assert sides(plan) == ["sell", "buy"]
    sized = plan_map(plan, world.prices)
    assert set(sized) == {("AAA", "sell"), ("DDD", "buy")}
    assert sized[("AAA", "sell")] == pytest.approx(100.0, abs=0.005)
    assert sized[("DDD", "buy")] == pytest.approx(300.0, abs=0.005)


def test_r30_plan_is_sized_from_the_blended_weights(tmp_path):
    """R30: with core_weight 0.4 the momentum targets shrink to 60 % and the core gets 40 % of the pot."""
    world = build(tmp_path, cfg=make_cfg(core_symbol="DDD", core_weight=0.4))
    sized = plan_map(world.engine.plan_rebalance(), world.prices)
    assert set(sized) == {("AAA", "buy"), ("BBB", "buy"), ("CCC", "buy"), ("DDD", "buy")}
    for symbol in ("AAA", "BBB", "CCC"):
        assert sized[(symbol, "buy")] == pytest.approx(60.0, abs=0.005)
    assert sized[("DDD", "buy")] == pytest.approx(120.0, abs=0.005)


def test_r30_core_weight_is_added_to_a_core_symbol_that_is_also_a_momentum_target(tmp_path):
    """R30: when the core symbol is already a momentum target both shares are added together."""
    world = build(tmp_path, cfg=make_cfg(core_symbol="AAA", core_weight=0.4))
    sized = plan_map(world.engine.plan_rebalance(), world.prices)
    assert set(sized) == {("AAA", "buy"), ("BBB", "buy"), ("CCC", "buy")}
    assert sized[("AAA", "buy")] == pytest.approx(180.0, abs=0.005)
    assert sized[("BBB", "buy")] == pytest.approx(60.0, abs=0.005)
    assert sized[("CCC", "buy")] == pytest.approx(60.0, abs=0.005)


# ------------------------------------------------------------ safety limits in the engine


def test_r_safe_4_engine_stops_when_the_daily_order_limit_is_reached(tmp_path):
    """R-SAFE-4: with max_orders_per_day already used up today, rebalance sends nothing."""
    world = build(tmp_path, cfg=make_cfg(max_orders_per_day=2))
    seed(world, "AAA", 1.0, when=-600, tag="today-1")
    seed(world, "AAA", 1.0, when=-300, tag="today-2")  # AAA is now at its 100 target
    assert world.ledger.orders_today(DAY) == 2
    world.engine.rebalance(now=ts(0))
    assert world.broker.calls == []
    assert qty(world, "BBB") == 0.0 and qty(world, "CCC") == 0.0
    assert cents(world.ledger.cash_usd()) == 90000


def test_r_safe_4_engine_trades_while_below_the_daily_order_limit(tmp_path):
    """R-SAFE-4: the same situation with room left under the limit does trade (the limit was the cause)."""
    world = build(tmp_path, cfg=make_cfg(max_orders_per_day=10))
    seed(world, "AAA", 1.0, when=-600, tag="today-1")
    seed(world, "AAA", 1.0, when=-300, tag="today-2")
    world.engine.rebalance(now=ts(0))
    assert set(plan_map(world.broker.calls, world.prices)) == {("BBB", "buy"), ("CCC", "buy")}


def test_r_safe_5_order_at_or_above_threshold_waits_for_human_approval(tmp_path):
    """R-SAFE-5: 100-dollar orders with a 99-dollar threshold are held for approval, not sent."""
    world = build(tmp_path, cfg=make_cfg(approval_threshold_usd=99.0))
    world.engine.rebalance(now=ts(0))
    assert world.broker.calls == []
    assert len(world.approvals.pending(now=ts(1))) == 3
    assert cents(world.ledger.cash_usd()) == 100000


def test_r_safe_5_order_below_threshold_is_sent_without_approval(tmp_path):
    """R-SAFE-5: the same orders with a 101-dollar threshold are sent and create no approval."""
    world = build(tmp_path, cfg=make_cfg(approval_threshold_usd=101.0))
    world.engine.rebalance(now=ts(0))
    assert len(world.broker.calls) == 3
    assert world.approvals.pending(now=ts(1)) == []


def test_r_safe_5_engine_never_invests_more_than_the_pot_cap(tmp_path):
    """R-SAFE-5: after a rebalance the invested value is within pot_cap_usd and no buy exceeds max_order_usd."""
    world = build(tmp_path, cfg=make_cfg(pot_cap_usd=300.0, max_order_usd=150.0), deposit=5000.0)
    world.engine.rebalance(now=ts(0))
    world.engine.rebalance(now=ts(600))
    status = world.engine.status()
    assert status["invested_usd"] <= 300.0 + 0.005
    assert status["invested_usd"] == pytest.approx(300.0, abs=0.005)
    for call in world.broker.calls:
        if call["side"] == "buy":
            assert dollars(call, world.prices) <= 150.0 + 0.005


def test_r_safe_6_stop_file_blocks_buys_until_it_is_removed(tmp_path):
    """R-SAFE-6: the STOP file halts new buys at once; removing it lets the next run trade."""
    world = build(tmp_path)
    stop = world.home / "STOP"
    stop.write_text("stop", encoding="utf-8")
    world.engine.rebalance(now=ts(0))
    assert world.broker.calls == []
    assert world.engine.status()["stopped"] is True
    stop.unlink()
    world.engine.rebalance(now=ts(60))
    assert set(plan_map(world.broker.calls, world.prices)) == {("AAA", "buy"), ("BBB", "buy"), ("CCC", "buy")}
    assert world.engine.status()["stopped"] is False
