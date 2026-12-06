"""Held-out tests for the live-mode gate (R27): missing account, failing lookup, dry-run on top of live.

Observed the same way as in the visible suite: Engine.status()['mode'] and whether any order reaches
place_equity_order on a RobinhoodBroker that wraps a fake tool function.
"""
import os
import sys
import time as time_module
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

_ROOT = os.environ.get("MEOWTH_PROJECT_ROOT")
if _ROOT and _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from meowth.approvals import ApprovalStore  # noqa: E402
from meowth.broker import RobinhoodBroker  # noqa: E402
from meowth.config import Config  # noqa: E402
from meowth.engine import Engine  # noqa: E402
from meowth.ledger import Ledger  # noqa: E402

BASE = datetime(2026, 9, 1, 14, 0, 0, tzinfo=timezone.utc)
ACCOUNT = "HELDOUT-ACCT-7"
ALLOW = ("SPY", "QQQ", "TLT", "GLD", "IWM")
PRICES = {"SPY": 40.0, "QQQ": 80.0, "TLT": 12.5, "GLD": 100.0, "IWM": 16.0}
ALLOWED_TOOLS = {
    "get_accounts",
    "get_portfolio",
    "get_equity_positions",
    "get_equity_quotes",
    "get_equity_historicals",
    "get_equity_tradability",
    "review_equity_order",
    "place_equity_order",
    "get_equity_orders",
    "cancel_equity_order",
    "get_trade_approval_setting",
}


def ts(seconds=0):
    return (BASE + timedelta(seconds=seconds)).isoformat()


def rising(pct, n=18, base=64.0):
    return [base] * (n - 1) + [base * (1.0 + pct)]


CLOSES = {"QQQ": rising(0.6), "SPY": rising(0.45), "GLD": rising(0.2), "IWM": [64.0] * 18, "TLT": rising(-0.1)}


class FakeRobinhood:
    def __init__(self, accounts, accounts_error=None):
        self.accounts = accounts
        self.accounts_error = accounts_error
        self.calls = []
        self.orders = []

    def __call__(self, name, args=None):
        args = dict(args or {})
        self.calls.append((name, args))
        if name not in ALLOWED_TOOLS:
            raise RuntimeError("tool is not on the documented allow-list: " + str(name))
        return getattr(self, "_" + name)(args)

    def names(self):
        return [name for name, _ in self.calls]

    def args_of(self, tool):
        return [args for name, args in self.calls if name == tool]

    def _quote(self, symbol):
        price = PRICES.get(symbol, 50.0)
        return {
            "symbol": symbol,
            "last_trade_price": "%.2f" % price,
            "bid_price": "%.2f" % (price - 0.01),
            "ask_price": "%.2f" % (price + 0.01),
        }

    def _symbols(self, args):
        symbols = args.get("symbols") or args.get("symbol") or []
        if isinstance(symbols, str):
            symbols = [s for s in symbols.split(",") if s]
        return list(symbols)

    def _get_accounts(self, args):
        if self.accounts_error is not None:
            raise self.accounts_error
        return {"accounts": [dict(a) for a in self.accounts]}

    def _get_portfolio(self, args):
        return {"account_number": ACCOUNT, "equity": "2000.00", "cash": "2000.00", "buying_power": "2000.00", "market_value": "0.00"}

    def _get_equity_positions(self, args):
        return {"positions": []}

    def _get_equity_quotes(self, args):
        return {"quotes": [self._quote(s) for s in self._symbols(args)]}

    def _get_equity_historicals(self, args):
        return {"historicals": []}

    def _get_equity_tradability(self, args):
        return {"results": [{"symbol": s, "tradable": True, "fractional_tradable": True, "state": "active"} for s in self._symbols(args)]}

    def _get_trade_approval_setting(self, args):
        return {"trade_approval_required": False}

    def _review_equity_order(self, args):
        return {"quote": self._quote(args.get("symbol")), "order_checks": [], "alerts": [], "customer_approval_required": False}

    def _place_equity_order(self, args):
        price = PRICES.get(args.get("symbol"), 50.0)
        if args.get("dollar_amount") is not None:
            shares = float(args["dollar_amount"]) / price
        else:
            shares = float(args["quantity"])
        stamp = datetime.now(timezone.utc).isoformat()
        order = {
            "id": str(uuid.uuid5(uuid.NAMESPACE_URL, "heldout-live-order-%d" % (len(self.orders) + 1))),
            "ref_id": args.get("ref_id"),
            "account_number": args.get("account_number"),
            "symbol": args.get("symbol"),
            "side": args.get("side"),
            "type": args.get("type"),
            "market_hours": args.get("market_hours"),
            "state": "filled",
            "quantity": "%.6f" % shares,
            "cumulative_quantity": "%.6f" % shares,
            "average_price": "%.2f" % price,
            "price": "%.2f" % price,
            "dollar_amount": args.get("dollar_amount"),
            "executed_notional": "%.2f" % (shares * price),
            "fees": "0.00",
            "placed_agent": "agentic",
            "created_at": stamp,
            "updated_at": stamp,
        }
        self.orders.append(order)
        return dict(order)

    def _get_equity_orders(self, args):
        return {"orders": [dict(o) for o in reversed(self.orders)], "next": None}

    def _cancel_equity_order(self, args):
        return {"cancelled": True}


def account(number=ACCOUNT, agentic=True):
    return {"account_number": number, "agentic_allowed": agentic, "type": "individual", "state": "active"}


def no_sleep(monkeypatch):
    real_sleep = time_module.sleep

    def instant(_seconds=0):
        return None

    monkeypatch.setattr(time_module, "sleep", instant)
    for module_name, module in list(sys.modules.items()):
        if module is None or not (module_name == "meowth" or module_name.startswith("meowth.")):
            continue
        for attr, value in list(vars(module).items()):
            if value is real_sleep:
                monkeypatch.setattr(module, attr, instant)


def build(tmp_path, mode="live", accounts=None, accounts_error=None, live_ok=True):
    home = tmp_path / "agent home"
    home.mkdir(exist_ok=True)
    if live_ok:
        (home / "LIVE_OK").write_text("yes, go live\n", encoding="utf-8")
    cfg = Config(mode=mode, allowlist=ALLOW, top_n=2, pot_cap_usd=400.0, max_order_usd=250.0, approval_threshold_usd=1000000.0)
    cfg.validate()
    ledger = Ledger(tmp_path / "book.sqlite")
    ledger.record_deposit(2000.0, "seed-deposit", ts=ts(-9 * 86400))
    fake = FakeRobinhood([account()] if accounts is None else accounts, accounts_error=accounts_error)
    broker = RobinhoodBroker(call_tool=fake, account_number=ACCOUNT, ledger=ledger)
    engine = Engine(
        cfg=cfg,
        ledger=ledger,
        broker=broker,
        approvals=ApprovalStore(tmp_path / "approvals.sqlite"),
        month_end_closes=lambda: {symbol: list(series) for symbol, series in CLOSES.items()},
        quote=lambda symbol: PRICES[symbol],
        home=home,
        dry_run=False,
    )
    return SimpleNamespace(engine=engine, fake=fake, ledger=ledger, home=home)


@pytest.fixture(autouse=True)
def no_dry_run_environment(monkeypatch):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)


def assert_practice_and_nothing_placed(world):
    assert world.engine.status()["mode"] == "practice"
    try:
        world.engine.rebalance(now=ts(0))
    except Exception:
        pass  # refusing loudly is fine; placing a real order is not
    try:
        world.engine.liquidate()
    except Exception:
        pass
    assert "place_equity_order" not in world.fake.names()
    assert world.fake.orders == []
    assert world.engine.status()["mode"] == "practice"
    assert set(world.fake.names()) <= ALLOWED_TOOLS


def test_r27_all_three_conditions_missing(tmp_path):
    """R27: practice config, non-agentic account and no LIVE_OK file: practice mode, nothing placed."""
    world = build(tmp_path, mode="practice", accounts=[account(agentic=False)], live_ok=False)
    assert_practice_and_nothing_placed(world)


@pytest.mark.parametrize(
    "mode,agentic,live_ok",
    [
        ("practice", True, True),
        ("live", False, True),
        ("live", True, False),
        ("practice", False, True),
        ("practice", True, False),
        ("live", False, False),
    ],
)
def test_r27_any_missing_condition_keeps_practice_mode(tmp_path, mode, agentic, live_ok):
    """R27: live mode needs all three conditions; every other combination stays in practice mode."""
    world = build(tmp_path, mode=mode, accounts=[account(agentic=agentic)], live_ok=live_ok)
    assert_practice_and_nothing_placed(world)


def test_r27_account_missing_from_get_accounts_is_not_live(tmp_path):
    """R27: an agentic flag on some other account does not count for the configured account."""
    others = [account("SOMEONE-ELSE-1", True), account("SOMEONE-ELSE-2", True)]
    assert_practice_and_nothing_placed(build(tmp_path, accounts=others))


def test_r27_empty_account_list_is_not_live(tmp_path):
    """R27: with no account reported at all the agent stays in practice mode."""
    assert_practice_and_nothing_placed(build(tmp_path, accounts=[]))


def test_r27_agentic_flag_must_be_true(tmp_path):
    """R27: a missing agentic_allowed field is not 'true'."""
    incomplete = [{"account_number": ACCOUNT, "type": "individual", "state": "active"}]
    assert_practice_and_nothing_placed(build(tmp_path, accounts=incomplete))


def test_r27_failing_account_lookup_is_not_live(tmp_path, monkeypatch):
    """R27: when get_accounts fails the agent cannot confirm the account and stays in practice mode."""
    no_sleep(monkeypatch)
    world = build(tmp_path, accounts_error=ConnectionError("broker unreachable"))
    try:
        mode = world.engine.status()["mode"]
    except Exception:
        mode = "practice"  # failing to report is not going live
    assert mode == "practice"
    try:
        world.engine.rebalance(now=ts(0))
    except Exception:
        pass
    assert "place_equity_order" not in world.fake.names()
    assert world.fake.orders == []


def test_r27_live_ok_must_be_in_the_home_folder(tmp_path):
    """R27: a LIVE_OK file somewhere else (here: next to the home folder) does not switch live mode on."""
    (tmp_path / "LIVE_OK").write_text("wrong place", encoding="utf-8")
    world = build(tmp_path, live_ok=False)
    (world.home / "LIVE_OK.txt").write_text("wrong name", encoding="utf-8")
    assert_practice_and_nothing_placed(world)


def test_r27_live_mode_with_all_conditions_trades_only_the_configured_account(tmp_path):
    """R27: with all three conditions the mode is live and orders are reviewed, then placed, in that account."""
    world = build(tmp_path, accounts=[account("SOMEONE-ELSE-1", False), account()])
    assert world.engine.status()["mode"] == "live"
    world.engine.rebalance(now=ts(0))
    names = world.fake.names()
    assert set(names) <= ALLOWED_TOOLS
    placed = world.fake.args_of("place_equity_order")
    assert placed, "in live mode the planned orders must go to the broker"
    assert {a["symbol"] for a in placed} <= {"QQQ", "SPY"}
    assert names.index("review_equity_order") < names.index("place_equity_order")
    for args in placed:
        assert ACCOUNT in args.values()
        assert "SOMEONE-ELSE-1" not in args.values()
        assert args["type"] == "market"
        assert args["market_hours"] == "regular_hours"
        assert args["side"] == "buy"
        uuid.UUID(args["ref_id"])
    for args in world.fake.args_of("review_equity_order"):
        assert ACCOUNT in args.values()


def test_r27_dry_run_switch_still_stops_orders_in_live_mode(tmp_path, monkeypatch):
    """R27: even with live mode granted, DRY_RUN=1 keeps every order away from the broker."""
    monkeypatch.setenv("DRY_RUN", "1")
    world = build(tmp_path)
    world.engine.rebalance(now=ts(0))
    world.engine.liquidate()
    assert "place_equity_order" not in world.fake.names()
    assert world.fake.orders == []


def test_r27_sandbox_switch_still_stops_orders_in_live_mode(tmp_path, monkeypatch):
    """R27: even with live mode granted, TRIUMVIRATE_SANDBOX=1 keeps every order away from the broker."""
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")
    world = build(tmp_path)
    world.engine.rebalance(now=ts(0))
    assert "place_equity_order" not in world.fake.names()
    assert world.fake.orders == []
