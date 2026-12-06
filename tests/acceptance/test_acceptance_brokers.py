"""Acceptance tests for meowth.broker.PaperBroker and RobinhoodBroker (R9, R10, R11, R12).

RobinhoodBroker is driven through a fake `call_tool(name, args)` written here; no network is used.
The fake answers in the shapes the Robinhood Trading MCP tools document: review_equity_order returns
a quote plus `order_checks` (pre-trade alerts), get_equity_orders returns `orders` (newest first),
get_accounts returns `accounts` with an `agentic_allowed` flag.
"""
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meowth.broker import PaperBroker, RobinhoodBroker  # noqa: E402
from meowth.ledger import Ledger  # noqa: E402

T1 = "2026-11-02T15:00:00+00:00"
ACCOUNT = "ACC-TEST-0001"
REF_A = "3f0e8a52-7c1d-4b9e-9a55-0d6c2b7e4f10"
REF_B = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d"
FAKE_PRICE = 50.0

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

ALERT = {
    "type": "alert",
    "code": "insufficient_buying_power",
    "severity": "alert",
    "message": "Not enough buying power for this order.",
}


def cents(value):
    return int(round(float(value) * 100))


def quantity(ledger, symbol):
    position = ledger.positions().get(symbol)
    return float(position["quantity"]) if position else 0.0


def now_iso():
    return datetime.now(timezone.utc).isoformat()


class FakeRobinhood:
    """A recording stand-in for the injected MCP tool-calling function."""

    def __init__(self, account=ACCOUNT, agentic_allowed=True, review_checks=(), place_errors=(), lost_orders_reach_broker=False):
        self.account = account
        self.agentic_allowed = agentic_allowed
        self.review_checks = list(review_checks)
        self.place_errors = list(place_errors)  # exceptions raised by the next place_equity_order calls
        self.lost_orders_reach_broker = lost_orders_reach_broker
        self.calls = []  # (tool name, args) in call order
        self.orders = []

    def __call__(self, name, args=None):
        args = dict(args or {})
        self.calls.append((name, args))
        if name not in ALLOWED_TOOLS:
            raise RuntimeError("tool is not on the documented allow-list: " + str(name))
        return getattr(self, "_" + name)(args)

    # -- helpers used by the tests -------------------------------------------------
    def names(self):
        return [name for name, _ in self.calls]

    def args_of(self, tool):
        return [args for name, args in self.calls if name == tool]

    def count(self, tool):
        return len(self.args_of(tool))

    # -- tool behaviour -------------------------------------------------------------
    def _quote(self, symbol):
        return {
            "symbol": symbol,
            "last_trade_price": "%.2f" % FAKE_PRICE,
            "bid_price": "%.2f" % (FAKE_PRICE - 0.01),
            "ask_price": "%.2f" % (FAKE_PRICE + 0.01),
        }

    def _symbols(self, args):
        symbols = args.get("symbols") or args.get("symbol") or []
        if isinstance(symbols, str):
            symbols = [s for s in symbols.split(",") if s]
        return list(symbols)

    def _get_accounts(self, args):
        return {
            "accounts": [
                {"account_number": "OTHER-9999", "agentic_allowed": False, "type": "individual", "state": "active"},
                {"account_number": self.account, "agentic_allowed": self.agentic_allowed, "type": "individual", "state": "active"},
            ]
        }

    def _get_portfolio(self, args):
        return {"account_number": self.account, "equity": "1000.00", "cash": "1000.00", "buying_power": "1000.00", "market_value": "0.00"}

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
        checks = [dict(c) for c in self.review_checks]
        return {
            "quote": self._quote(args.get("symbol")),
            "order_checks": checks,
            "alerts": [dict(c) for c in checks],
            "customer_approval_required": False,
        }

    def _make_order(self, args):
        if args.get("dollar_amount") is not None:
            shares = float(args["dollar_amount"]) / FAKE_PRICE
            notional = float(args["dollar_amount"])
        else:
            shares = float(args["quantity"])
            notional = shares * FAKE_PRICE
        stamp = now_iso()
        order = {
            "id": str(uuid.uuid5(uuid.NAMESPACE_URL, "fake-order-%d" % (len(self.orders) + 1))),
            "ref_id": args.get("ref_id"),
            "account_number": args.get("account_number"),
            "symbol": args.get("symbol"),
            "side": args.get("side"),
            "type": args.get("type"),
            "market_hours": args.get("market_hours"),
            "state": "filled",
            "quantity": "%.6f" % shares,
            "cumulative_quantity": "%.6f" % shares,
            "average_price": "%.2f" % FAKE_PRICE,
            "price": "%.2f" % FAKE_PRICE,
            "dollar_amount": args.get("dollar_amount"),
            "executed_notional": "%.2f" % notional,
            "fees": "0.00",
            "placed_agent": "agentic",
            "created_at": stamp,
            "updated_at": stamp,
        }
        self.orders.append(order)
        return order

    def _place_equity_order(self, args):
        if self.place_errors:
            error = self.place_errors.pop(0)
            if self.lost_orders_reach_broker:
                self._make_order(args)
            raise error
        return dict(self._make_order(args))

    def _get_equity_orders(self, args):
        orders = [dict(o) for o in reversed(self.orders)]
        if args.get("order_id"):
            orders = [o for o in orders if o["id"] == args["order_id"]]
        if args.get("symbol"):
            orders = [o for o in orders if o["symbol"] == args["symbol"]]
        if args.get("state"):
            orders = [o for o in orders if o["state"] == args["state"]]
        return {"orders": orders, "next": None}

    def _cancel_equity_order(self, args):
        return {"cancelled": True}


@pytest.fixture
def ledger(tmp_path):
    led = Ledger(tmp_path / "ledger.db")
    led.record_deposit(1000.0, "seed-deposit", ts=T1)
    return led


@pytest.fixture
def live_env(monkeypatch):
    """Remove the dry-run switches so the fake tool path is really exercised."""
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)


def make_robinhood(fake, ledger):
    return RobinhoodBroker(call_tool=fake, account_number=ACCOUNT, ledger=ledger)


# ---------------------------------------------------------------- PaperBroker (R9)


def test_r9_paper_buy_fills_at_the_quoted_price(ledger, live_env):
    """R9: a paper buy fills at quote(symbol) and returns the documented result."""
    broker = PaperBroker(ledger, lambda symbol: {"SPY": 50.0}[symbol])
    result = broker.submit("SPY", "buy", notional_usd=100.0, ref_id="paper-1")
    assert {"ref_id", "symbol", "side", "quantity", "price", "notional_usd", "status"} <= set(result)
    assert result["status"] == "filled"
    assert result["ref_id"] == "paper-1"
    assert result["symbol"] == "SPY"
    assert result["side"] == "buy"
    assert float(result["price"]) == pytest.approx(50.0)
    assert float(result["quantity"]) == pytest.approx(2.0)
    assert float(result["notional_usd"]) == pytest.approx(100.0, abs=0.005)
    assert quantity(ledger, "SPY") == pytest.approx(2.0)
    assert cents(ledger.cash_usd()) == 90000


def test_r9_paper_sell_by_quantity_fills_at_the_quoted_price(ledger, live_env):
    """R9: a paper sell given as a quantity fills at the quote and adds the proceeds to cash."""
    prices = {"SPY": 50.0}
    broker = PaperBroker(ledger, lambda symbol: prices[symbol])
    broker.submit("SPY", "buy", notional_usd=200.0, ref_id="paper-1")
    prices["SPY"] = 60.0
    result = broker.submit("SPY", "sell", quantity=1.5, ref_id="paper-2")
    assert result["status"] == "filled"
    assert float(result["price"]) == pytest.approx(60.0)
    assert float(result["quantity"]) == pytest.approx(1.5)
    assert float(result["notional_usd"]) == pytest.approx(90.0, abs=0.005)
    assert quantity(ledger, "SPY") == pytest.approx(2.5)
    assert cents(ledger.cash_usd()) == 100000 - 20000 + 9000


def test_r9_paper_fill_is_recorded_once_per_ref_id(ledger, live_env):
    """R9: re-submitting a ref_id returns the original result and records nothing new."""
    prices = {"SPY": 50.0}
    broker = PaperBroker(ledger, lambda symbol: prices[symbol])
    first = broker.submit("SPY", "buy", notional_usd=100.0, ref_id="paper-1")
    prices["SPY"] = 80.0
    second = broker.submit("SPY", "buy", notional_usd=100.0, ref_id="paper-1")
    assert second["status"] == "filled"
    assert second["ref_id"] == first["ref_id"]
    assert float(second["price"]) == pytest.approx(float(first["price"]))
    assert float(second["quantity"]) == pytest.approx(float(first["quantity"]))
    assert quantity(ledger, "SPY") == pytest.approx(2.0)
    assert cents(ledger.cash_usd()) == 90000


def test_r9_paper_fill_uses_ref_id_as_ledger_external_id(ledger, live_env):
    """R9: the fill is stored in the ledger under external_id = ref_id."""
    broker = PaperBroker(ledger, lambda symbol: 50.0)
    broker.submit("SPY", "buy", notional_usd=100.0, ref_id="paper-xyz")
    try:
        stored_again = ledger.record_fill("SPY", "buy", 2.0, 50.0, 0.0, "paper-xyz")
    except ValueError:
        stored_again = False  # the id exists with a differently rounded amount: also proves it is taken
    assert stored_again is False
    assert quantity(ledger, "SPY") == pytest.approx(2.0)


@pytest.mark.parametrize("kwargs", [{}, {"notional_usd": 100.0, "quantity": 2.0}])
def test_r9_paper_requires_exactly_one_of_notional_or_quantity(ledger, live_env, kwargs):
    """R9: giving neither or both of notional_usd and quantity raises ValueError and records nothing."""
    broker = PaperBroker(ledger, lambda symbol: 50.0)
    with pytest.raises(ValueError):
        broker.submit("SPY", "buy", ref_id="paper-1", **kwargs)
    assert quantity(ledger, "SPY") == pytest.approx(0.0)
    assert cents(ledger.cash_usd()) == 100000


def test_r9_paper_positions_and_cash_read_the_ledger(ledger, live_env):
    """R9: PaperBroker.positions() and cash_usd() report what the ledger holds."""
    broker = PaperBroker(ledger, lambda symbol: 25.0)
    broker.submit("QQQ", "buy", notional_usd=100.0, ref_id="paper-1")
    assert cents(broker.cash_usd()) == cents(ledger.cash_usd()) == 90000
    assert float(broker.positions()["QQQ"]["quantity"]) == pytest.approx(4.0)
    assert set(broker.positions()) == set(ledger.positions())


# ------------------------------------------------------------ RobinhoodBroker (R10)


def test_r10_review_is_called_before_place(ledger, live_env):
    """R10: review_equity_order comes before place_equity_order and exactly one order is placed."""
    fake = FakeRobinhood()
    broker = make_robinhood(fake, ledger)
    result = broker.submit("SPY", "buy", notional_usd=25.0, ref_id=REF_A)
    names = fake.names()
    assert "review_equity_order" in names
    assert names.count("place_equity_order") == 1
    assert names.index("review_equity_order") < names.index("place_equity_order")
    assert result["status"] not in ("rejected", "uncertain", "dry_run")


def test_r10_nothing_is_placed_when_review_reports_a_check(ledger, live_env):
    """R10: a review that reports an order check or alert gives status 'rejected' and places nothing."""
    fake = FakeRobinhood(review_checks=[ALERT])
    broker = make_robinhood(fake, ledger)
    result = broker.submit("SPY", "buy", notional_usd=25.0, ref_id=REF_A)
    assert result["status"] == "rejected"
    assert fake.count("review_equity_order") >= 1
    assert fake.count("place_equity_order") == 0
    assert quantity(ledger, "SPY") == pytest.approx(0.0)
    assert cents(ledger.cash_usd()) == 100000


def test_r10_place_sends_market_regular_hours_string_dollar_amount_and_uuid(ledger, live_env):
    """R10: place_equity_order gets type market, regular_hours, a string dollar_amount and a UUID ref_id."""
    fake = FakeRobinhood()
    broker = make_robinhood(fake, ledger)
    broker.submit("SPY", "buy", notional_usd=25.0, ref_id=REF_A)
    (args,) = fake.args_of("place_equity_order")
    assert args["type"] == "market"
    assert args["market_hours"] == "regular_hours"
    assert args["symbol"] == "SPY"
    assert args["side"] == "buy"
    assert ACCOUNT in args.values()
    assert isinstance(args["dollar_amount"], str)
    assert float(args["dollar_amount"]) == pytest.approx(25.0)
    assert args.get("quantity") is None
    assert isinstance(args["ref_id"], str)
    uuid.UUID(args["ref_id"])  # raises ValueError when the ref_id is not a UUID


def test_r10_place_sends_string_quantity_when_quantity_is_given(ledger, live_env):
    """R10: with a quantity the order carries a string quantity and no dollar_amount."""
    fake = FakeRobinhood()
    broker = make_robinhood(fake, ledger)
    broker.submit("SPY", "buy", quantity=0.5, ref_id=REF_A)
    (args,) = fake.args_of("place_equity_order")
    assert isinstance(args["quantity"], str)
    assert float(args["quantity"]) == pytest.approx(0.5)
    assert args.get("dollar_amount") is None
    assert args["type"] == "market"
    assert args["market_hours"] == "regular_hours"


def test_r10_only_documented_tools_are_called(ledger, live_env):
    """R10: every tool the broker calls is on the documented allow-list."""
    fake = FakeRobinhood()
    broker = make_robinhood(fake, ledger)
    broker.submit("SPY", "buy", notional_usd=25.0, ref_id=REF_A)
    broker.submit("QQQ", "buy", quantity=0.25, ref_id=REF_B)
    assert fake.calls, "the fake tool function was never called"
    assert set(fake.names()) <= ALLOWED_TOOLS


# ------------------------------------------------------------ RobinhoodBroker (R11)


def test_r11_status_is_uncertain_when_placing_raises(ledger, live_env):
    """R11: an exception from place_equity_order gives status 'uncertain'."""
    fake = FakeRobinhood(place_errors=[RuntimeError("connection reset")])
    broker = make_robinhood(fake, ledger)
    result = broker.submit("SPY", "buy", notional_usd=25.0, ref_id=REF_A)
    assert result["status"] == "uncertain"
    assert fake.count("place_equity_order") == 1


def test_r11_no_second_place_before_reconcile(ledger, live_env):
    """R11: an uncertain order is not placed again until reconcile() has queried get_equity_orders."""
    fake = FakeRobinhood(place_errors=[RuntimeError("connection reset")])
    broker = make_robinhood(fake, ledger)
    broker.submit("SPY", "buy", notional_usd=25.0, ref_id=REF_A)
    broker.submit("SPY", "buy", notional_usd=25.0, ref_id=REF_A)
    broker.submit("SPY", "buy", notional_usd=25.0, ref_id=REF_A)
    assert fake.count("place_equity_order") == 1


def test_r11_reconcile_queries_orders_and_retry_reuses_the_ref_id(ledger, live_env):
    """R11: reconcile() looks the order up through get_equity_orders; the retry sends the same ref_id."""
    fake = FakeRobinhood(place_errors=[RuntimeError("connection reset")])
    broker = make_robinhood(fake, ledger)
    first = broker.submit("SPY", "buy", notional_usd=25.0, ref_id=REF_A)
    assert first["status"] == "uncertain"
    broker.reconcile(REF_A)
    assert fake.count("get_equity_orders") >= 1
    # The fake broker never received the order, so placing it again is now allowed.
    second = broker.submit("SPY", "buy", notional_usd=25.0, ref_id=REF_A)
    placed = fake.args_of("place_equity_order")
    assert len(placed) == 2
    assert placed[0]["ref_id"] == placed[1]["ref_id"]
    assert second["status"] not in ("rejected", "uncertain", "dry_run")
    assert set(fake.names()) <= ALLOWED_TOOLS


def test_r11_order_found_by_reconcile_is_not_placed_again(ledger, live_env):
    """R11: when reconcile() finds the order at the broker, the same ref_id is never placed a second time."""
    fake = FakeRobinhood(place_errors=[RuntimeError("timed out")], lost_orders_reach_broker=True)
    broker = make_robinhood(fake, ledger)
    first = broker.submit("SPY", "buy", notional_usd=25.0, ref_id=REF_A)
    assert first["status"] == "uncertain"
    broker.reconcile(REF_A)
    assert fake.count("get_equity_orders") >= 1
    broker.submit("SPY", "buy", notional_usd=25.0, ref_id=REF_A)
    assert fake.count("place_equity_order") == 1


# ------------------------------------------------------------ RobinhoodBroker (R12)


@pytest.mark.parametrize(
    "variables",
    [("DRY_RUN",), ("TRIUMVIRATE_SANDBOX",), ("DRY_RUN", "TRIUMVIRATE_SANDBOX")],
)
def test_r12_dry_run_environment_calls_no_tool(ledger, monkeypatch, variables):
    """R12: with DRY_RUN=1 or TRIUMVIRATE_SANDBOX=1 submit() calls no tool and returns 'dry_run'."""
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    for name in variables:
        monkeypatch.setenv(name, "1")
    fake = FakeRobinhood()
    broker = make_robinhood(fake, ledger)
    calls_before_submit = len(fake.calls)
    result = broker.submit("SPY", "buy", notional_usd=25.0, ref_id=REF_A)
    assert result["status"] == "dry_run"
    assert fake.calls[calls_before_submit:] == []
    assert quantity(ledger, "SPY") == pytest.approx(0.0)
    assert cents(ledger.cash_usd()) == 100000


def test_r12_dry_run_switch_is_checked_when_submit_is_called(ledger, monkeypatch):
    """R12: DRY_RUN=1 set after the broker was created still makes submit() call no tool."""
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    fake = FakeRobinhood()
    broker = make_robinhood(fake, ledger)
    monkeypatch.setenv("DRY_RUN", "1")
    calls_before_submit = len(fake.calls)
    result = broker.submit("SPY", "sell", quantity=1.0, ref_id=REF_B)
    assert result["status"] == "dry_run"
    assert fake.calls[calls_before_submit:] == []
