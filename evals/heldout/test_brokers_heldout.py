"""Held-out tests for meowth.broker (R9, R10, R11, R12): fees, sells, failure paths and dry-run boundaries.

The fake tool function answers in the same shapes as the visible acceptance suite: review_equity_order
returns `order_checks`, get_equity_orders returns `orders`, get_accounts returns `accounts`.
"""
import os
import sys
import time as time_module
import uuid
from datetime import datetime, timezone

import pytest

_ROOT = os.environ.get("MEOWTH_PROJECT_ROOT")
if _ROOT and _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from meowth.broker import PaperBroker, RobinhoodBroker  # noqa: E402
from meowth.ledger import Ledger  # noqa: E402

SEED_TS = "2026-09-01T13:45:00+00:00"
ACCOUNT = "HELDOUT-ACCT-7"
REFS = [
    "0b6f6d5e-58a1-4d0c-9f0b-6f1f7a1f3c01",
    "0b6f6d5e-58a1-4d0c-9f0b-6f1f7a1f3c02",
    "0b6f6d5e-58a1-4d0c-9f0b-6f1f7a1f3c03",
]
FAKE_PRICE = 40.0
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
MONEY_MOVING_OR_FOREIGN_TOOLS = {
    "place_option_order",
    "place_crypto_order",
    "exercise_option",
    "get_bank_accounts",
    "get_banking_transactions",
    "create_alert",
    "update_watchlist",
}


def cents(value):
    return int(round(float(value) * 100))


def quantity(ledger, symbol):
    position = ledger.positions().get(symbol)
    return float(position["quantity"]) if position else 0.0


class FakeRobinhood:
    def __init__(self, review_checks=(), review_errors=(), place_errors=(), lost_orders_reach_broker=False, with_alerts_key=True):
        self.review_checks = list(review_checks)
        self.review_errors = list(review_errors)
        self.place_errors = list(place_errors)
        self.lost_orders_reach_broker = lost_orders_reach_broker
        self.with_alerts_key = with_alerts_key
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

    def count(self, tool):
        return len(self.args_of(tool))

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
        return {"accounts": [{"account_number": ACCOUNT, "agentic_allowed": True, "type": "individual", "state": "active"}]}

    def _get_portfolio(self, args):
        return {"account_number": ACCOUNT, "equity": "5000.00", "cash": "5000.00", "buying_power": "5000.00", "market_value": "0.00"}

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
        if self.review_errors:
            raise self.review_errors.pop(0)
        checks = [dict(c) for c in self.review_checks]
        response = {"quote": self._quote(args.get("symbol")), "order_checks": checks, "customer_approval_required": False}
        if self.with_alerts_key:
            response["alerts"] = [dict(c) for c in checks]
        return response

    def _make_order(self, args):
        if args.get("dollar_amount") is not None:
            shares = float(args["dollar_amount"]) / FAKE_PRICE
        else:
            shares = float(args["quantity"])
        stamp = datetime.now(timezone.utc).isoformat()
        order = {
            "id": str(uuid.uuid5(uuid.NAMESPACE_URL, "heldout-order-%d" % (len(self.orders) + 1))),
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
            "executed_notional": "%.2f" % (shares * FAKE_PRICE),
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


def no_sleep(monkeypatch):
    """Retries with backoff must not slow the suite down: make every sleep the package can reach instant."""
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


@pytest.fixture
def ledger(tmp_path):
    led = Ledger(tmp_path / "book.sqlite")
    led.record_deposit(5000.0, "seed-deposit", ts=SEED_TS)
    return led


@pytest.fixture(autouse=True)
def live_env(monkeypatch):
    """Remove the dry-run switches; the R12 tests switch them back on one at a time."""
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)


def robinhood(fake, ledger):
    return RobinhoodBroker(call_tool=fake, account_number=ACCOUNT, ledger=ledger)


def seed_position(ledger, symbol="SPY", shares=10.0, price=FAKE_PRICE):
    ledger.record_fill(symbol, "buy", shares, price, 0.0, "seed-%s" % symbol, ts=SEED_TS)


# -------------------------------------------------------------------- PaperBroker (R9)


def test_r9_fee_in_basis_points_comes_out_of_cash(ledger):
    """R9: with fee_bps = 10 a 200-dollar buy at the quote costs 200.20 in cash."""
    broker = PaperBroker(ledger, lambda symbol: 80.0, fee_bps=10.0)
    result = broker.submit("QQQ", "buy", notional_usd=200.0, ref_id="p-1")
    assert result["status"] == "filled"
    assert float(result["price"]) == pytest.approx(80.0)
    assert float(result["quantity"]) == pytest.approx(2.5)
    assert quantity(ledger, "QQQ") == pytest.approx(2.5)
    assert cents(ledger.cash_usd()) == 500000 - 20000 - 20


def test_r9_quantity_buy_and_notional_sell(ledger):
    """R9: a buy by quantity and a sell by notional both fill at the current quote."""
    prices = {"TLT": 12.5}
    broker = PaperBroker(ledger, lambda symbol: prices[symbol])
    bought = broker.submit("TLT", "buy", quantity=16.0, ref_id="p-1")
    assert float(bought["notional_usd"]) == pytest.approx(200.0, abs=0.005)
    assert float(bought["price"]) == pytest.approx(12.5)
    prices["TLT"] = 20.0
    sold = broker.submit("TLT", "sell", notional_usd=100.0, ref_id="p-2")
    assert sold["side"] == "sell"
    assert float(sold["price"]) == pytest.approx(20.0)
    assert float(sold["quantity"]) == pytest.approx(5.0)
    assert quantity(ledger, "TLT") == pytest.approx(11.0)
    assert cents(ledger.cash_usd()) == 500000 - 20000 + 10000
    assert cents(ledger.realized_pnl_usd()) == 3750


def test_r9_resubmitting_returns_the_original_result_even_at_a_new_price(ledger):
    """R9: the same ref_id gives back the original result; the new quote is not used and nothing is recorded."""
    prices = {"GLD": 100.0}
    broker = PaperBroker(ledger, lambda symbol: prices[symbol])
    first = broker.submit("GLD", "buy", notional_usd=300.0, ref_id="same-ref")
    prices["GLD"] = 10.0
    for _ in range(3):
        again = broker.submit("GLD", "buy", notional_usd=300.0, ref_id="same-ref")
        for key in ("ref_id", "symbol", "side", "quantity", "price", "notional_usd", "status"):
            assert again[key] == first[key], key
    assert quantity(ledger, "GLD") == pytest.approx(3.0)
    assert cents(ledger.cash_usd()) == 470000
    assert ledger.orders_today(datetime.now(timezone.utc).strftime("%Y-%m-%d")) <= 1


def test_r9_different_ref_ids_are_separate_fills(ledger):
    """R9: two submits with different ref_ids are two fills."""
    broker = PaperBroker(ledger, lambda symbol: 40.0)
    broker.submit("SPY", "buy", notional_usd=80.0, ref_id="r-1")
    broker.submit("SPY", "buy", notional_usd=80.0, ref_id="r-2")
    assert quantity(ledger, "SPY") == pytest.approx(4.0)
    assert cents(ledger.cash_usd()) == 500000 - 16000


def test_r9_quote_is_asked_for_the_right_symbol(ledger):
    """R9: the fill price comes from quote(symbol) for the symbol being traded."""
    asked = []

    def quote(symbol):
        asked.append(symbol)
        return {"SPY": 40.0, "QQQ": 80.0}[symbol]

    broker = PaperBroker(ledger, quote)
    result = broker.submit("QQQ", "buy", notional_usd=160.0, ref_id="r-1")
    assert float(result["price"]) == pytest.approx(80.0)
    assert asked and set(asked) == {"QQQ"}


@pytest.mark.parametrize("side", ["buy", "sell"])
@pytest.mark.parametrize("kwargs", [{}, {"notional_usd": 40.0, "quantity": 1.0}])
def test_r9_neither_or_both_amounts_raise_for_buys_and_sells(ledger, side, kwargs):
    """R9: exactly one of notional_usd and quantity is required, for either side."""
    seed_position(ledger, "SPY", 10.0)
    broker = PaperBroker(ledger, lambda symbol: 40.0)
    with pytest.raises(ValueError):
        broker.submit("SPY", side, ref_id="r-1", **kwargs)
    assert quantity(ledger, "SPY") == pytest.approx(10.0)
    assert cents(ledger.cash_usd()) == 500000 - 40000


def test_r9_result_matches_what_the_ledger_recorded(ledger):
    """R9: quantity * price in the result equals notional_usd and the cash that left the ledger."""
    broker = PaperBroker(ledger, lambda symbol: 16.0)
    result = broker.submit("IWM", "buy", notional_usd=72.0, ref_id="r-1")
    assert float(result["quantity"]) * float(result["price"]) == pytest.approx(float(result["notional_usd"]), abs=0.005)
    assert float(result["quantity"]) == pytest.approx(4.5)
    assert cents(ledger.cash_usd()) == 500000 - 7200
    assert cents(broker.cash_usd()) == cents(ledger.cash_usd())
    assert float(broker.positions()["IWM"]["quantity"]) == pytest.approx(4.5)


# --------------------------------------------------------------- RobinhoodBroker (R10)


def test_r10_sell_goes_through_review_then_place(ledger):
    """R10: a sell is reviewed first and then placed as a market order in regular hours."""
    seed_position(ledger, "SPY", 10.0)
    fake = FakeRobinhood()
    broker = robinhood(fake, ledger)
    broker.submit("SPY", "sell", quantity=2.5, ref_id=REFS[0])
    names = fake.names()
    assert names.count("place_equity_order") == 1
    assert names.index("review_equity_order") < names.index("place_equity_order")
    (placed,) = fake.args_of("place_equity_order")
    assert placed["side"] == "sell"
    assert placed["symbol"] == "SPY"
    assert placed["type"] == "market"
    assert placed["market_hours"] == "regular_hours"
    assert isinstance(placed["quantity"], str) and float(placed["quantity"]) == pytest.approx(2.5)
    assert placed.get("dollar_amount") is None
    assert ACCOUNT in placed.values()


def test_r10_every_order_gets_its_own_review(ledger):
    """R10: each placed order was preceded by a review of its own."""
    fake = FakeRobinhood()
    broker = robinhood(fake, ledger)
    broker.submit("SPY", "buy", notional_usd=40.0, ref_id=REFS[0])
    broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[1])
    broker.submit("TLT", "buy", quantity=1.25, ref_id=REFS[2])
    names = fake.names()
    assert names.count("place_equity_order") == 3
    reviews_seen = 0
    for name in names:
        if name == "review_equity_order":
            reviews_seen += 1
        elif name == "place_equity_order":
            assert reviews_seen >= 1, "an order was placed without a review before it"
            reviews_seen -= 1
    assert [a["symbol"] for a in fake.args_of("place_equity_order")] == ["SPY", "QQQ", "TLT"]


def test_r10_amounts_are_strings_and_exactly_one_is_sent(ledger):
    """R10: every place call carries exactly one of dollar_amount / quantity, as a string."""
    fake = FakeRobinhood()
    broker = robinhood(fake, ledger)
    broker.submit("SPY", "buy", notional_usd=33.33, ref_id=REFS[0])
    broker.submit("QQQ", "buy", quantity=0.123456, ref_id=REFS[1])
    by_dollars, by_shares = fake.args_of("place_equity_order")
    for args in (by_dollars, by_shares):
        given = [key for key in ("dollar_amount", "quantity") if args.get(key) is not None]
        assert len(given) == 1
        assert isinstance(args[given[0]], str)
        assert args["type"] == "market"
        assert args["market_hours"] == "regular_hours"
    assert float(by_dollars["dollar_amount"]) == pytest.approx(33.33, abs=0.005)
    assert float(by_shares["quantity"]) == pytest.approx(0.123456, abs=1e-6)


def test_r10_ref_ids_are_uuids_and_differ_per_order(ledger):
    """R10: each order is placed with its own UUID ref_id."""
    fake = FakeRobinhood()
    broker = robinhood(fake, ledger)
    broker.submit("SPY", "buy", notional_usd=40.0, ref_id=REFS[0])
    broker.submit("SPY", "buy", notional_usd=40.0, ref_id=REFS[1])
    sent = [args["ref_id"] for args in fake.args_of("place_equity_order")]
    assert len(sent) == 2
    for value in sent:
        assert isinstance(value, str)
        uuid.UUID(value)
    assert sent[0] != sent[1]


def test_r10_order_check_alone_blocks_the_order(ledger):
    """R10: a review that lists an entry in order_checks (and has no other alert field) is refused."""
    check = {"type": "alert", "code": "pattern_day_trader", "severity": "alert", "message": "PDT restriction"}
    fake = FakeRobinhood(review_checks=[check], with_alerts_key=False)
    broker = robinhood(fake, ledger)
    result = broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[0])
    assert result["status"] == "rejected"
    assert fake.count("place_equity_order") == 0
    assert quantity(ledger, "QQQ") == pytest.approx(0.0)
    assert cents(ledger.cash_usd()) == 500000


def test_r10_rejected_review_does_not_poison_later_orders(ledger):
    """R10: after a refused order a clean review for another order still leads to a place."""
    check = {"type": "alert", "code": "instrument_halted", "severity": "alert", "message": "Trading halted"}
    fake = FakeRobinhood(review_checks=[check])
    broker = robinhood(fake, ledger)
    assert broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[0])["status"] == "rejected"
    fake.review_checks = []
    result = broker.submit("SPY", "buy", notional_usd=40.0, ref_id=REFS[1])
    assert result["status"] not in ("rejected", "uncertain", "dry_run")
    assert [a["symbol"] for a in fake.args_of("place_equity_order")] == ["SPY"]


def test_r10_nothing_is_placed_when_the_review_itself_fails(ledger, monkeypatch):
    """R10: without a successful, clean review there is no place_equity_order call."""
    no_sleep(monkeypatch)
    fake = FakeRobinhood(review_errors=[ConnectionError("review unavailable")] * 20)
    broker = robinhood(fake, ledger)
    try:
        broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[0])
    except Exception:
        pass  # raising a clear error is as acceptable as returning a non-placed status
    assert fake.count("place_equity_order") == 0
    assert quantity(ledger, "QQQ") == pytest.approx(0.0)
    assert cents(ledger.cash_usd()) == 500000


def test_r10_both_amounts_never_reach_the_broker(ledger):
    """R10: an order with both a notional and a quantity is not placed."""
    fake = FakeRobinhood()
    broker = robinhood(fake, ledger)
    try:
        broker.submit("QQQ", "buy", notional_usd=80.0, quantity=1.0, ref_id=REFS[0])
    except ValueError:
        pass
    try:
        broker.submit("QQQ", "buy", ref_id=REFS[1])
    except ValueError:
        pass
    assert fake.count("place_equity_order") == 0


def test_r10_only_allow_listed_tools_across_a_whole_session(ledger):
    """R10: buys, sells, a refused order, an uncertain order and a reconcile use only the documented tools."""
    seed_position(ledger, "SPY", 10.0)
    fake = FakeRobinhood(place_errors=[TimeoutError("no answer")])
    broker = robinhood(fake, ledger)
    broker.submit("SPY", "buy", notional_usd=40.0, ref_id=REFS[0])  # uncertain
    broker.reconcile(REFS[0])
    broker.submit("SPY", "buy", notional_usd=40.0, ref_id=REFS[0])
    broker.submit("SPY", "sell", quantity=1.0, ref_id=REFS[1])
    fake.review_checks = [{"type": "alert", "code": "x", "severity": "alert", "message": "blocked"}]
    broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[2])
    called = set(fake.names())
    assert called <= ALLOWED_TOOLS
    assert not (called & MONEY_MOVING_OR_FOREIGN_TOOLS)


# --------------------------------------------------------------- RobinhoodBroker (R11)


@pytest.mark.parametrize("error", [TimeoutError("timed out"), ConnectionResetError("reset"), RuntimeError("502 bad gateway"), OSError("network down")])
def test_r11_any_exception_while_placing_means_uncertain(ledger, error):
    """R11: whatever call_tool raises during place_equity_order, the status is 'uncertain'."""
    fake = FakeRobinhood(place_errors=[error])
    broker = robinhood(fake, ledger)
    result = broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[0])
    assert result["status"] == "uncertain"
    assert fake.count("place_equity_order") == 1


def test_r11_uncertain_order_is_never_blindly_retried(ledger):
    """R11: five more submits of an uncertain ref_id place nothing until reconcile() has run."""
    fake = FakeRobinhood(place_errors=[TimeoutError("timed out")])
    broker = robinhood(fake, ledger)
    broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[0])
    for _ in range(5):
        again = broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[0])
        assert again["status"] != "filled"
    assert fake.count("place_equity_order") == 1


def test_r11_retry_after_reconcile_uses_the_identical_ref_id(ledger):
    """R11: after reconcile() found nothing at the broker, the retry carries the first attempt's ref_id."""
    fake = FakeRobinhood(place_errors=[TimeoutError("timed out")])
    broker = robinhood(fake, ledger)
    broker.submit("QQQ", "buy", quantity=1.5, ref_id=REFS[0])
    orders_calls_before = fake.count("get_equity_orders")
    broker.reconcile(REFS[0])
    assert fake.count("get_equity_orders") > orders_calls_before
    retry = broker.submit("QQQ", "buy", quantity=1.5, ref_id=REFS[0])
    placed = fake.args_of("place_equity_order")
    assert len(placed) == 2
    assert placed[0]["ref_id"] == placed[1]["ref_id"]
    uuid.UUID(placed[1]["ref_id"])
    assert float(placed[1]["quantity"]) == pytest.approx(1.5)
    assert retry["status"] not in ("rejected", "uncertain", "dry_run")


def test_r11_second_failure_is_uncertain_again_and_waits_for_another_reconcile(ledger):
    """R11: when the retry fails too, the order is uncertain again and held until the next reconcile()."""
    fake = FakeRobinhood(place_errors=[TimeoutError("first"), TimeoutError("second")])
    broker = robinhood(fake, ledger)
    assert broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[0])["status"] == "uncertain"
    broker.reconcile(REFS[0])
    assert broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[0])["status"] == "uncertain"
    assert fake.count("place_equity_order") == 2
    broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[0])
    assert fake.count("place_equity_order") == 2
    broker.reconcile(REFS[0])
    final = broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[0])
    placed = fake.args_of("place_equity_order")
    assert len(placed) == 3
    assert len({a["ref_id"] for a in placed}) == 1
    assert final["status"] not in ("rejected", "uncertain", "dry_run")


def test_r11_order_that_reached_the_broker_is_not_duplicated(ledger):
    """R11: reconcile() finds the lost order in get_equity_orders, so no second order is placed."""
    fake = FakeRobinhood(place_errors=[TimeoutError("answer lost")], lost_orders_reach_broker=True)
    broker = robinhood(fake, ledger)
    assert broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[0])["status"] == "uncertain"
    broker.reconcile(REFS[0])
    assert fake.count("get_equity_orders") >= 1
    for _ in range(3):
        broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[0])
    assert fake.count("place_equity_order") == 1
    assert len(fake.orders) == 1


# --------------------------------------------------------------- RobinhoodBroker (R12)


@pytest.mark.parametrize("variable", ["DRY_RUN", "TRIUMVIRATE_SANDBOX"])
@pytest.mark.parametrize(
    "order",
    [
        {"symbol": "SPY", "side": "buy", "notional_usd": 40.0},
        {"symbol": "SPY", "side": "sell", "quantity": 2.0},
        {"symbol": "QQQ", "side": "buy", "quantity": 0.5},
    ],
)
def test_r12_no_tool_is_called_for_any_kind_of_order(ledger, monkeypatch, variable, order):
    """R12: with either switch set to 1, buys and sells by dollars or shares call no tool and return 'dry_run'."""
    seed_position(ledger, "SPY", 10.0)
    monkeypatch.setenv(variable, "1")
    fake = FakeRobinhood()
    broker = robinhood(fake, ledger)
    before = len(fake.calls)
    amounts = {k: v for k, v in order.items() if k in ("notional_usd", "quantity")}
    result = broker.submit(order["symbol"], order["side"], ref_id=REFS[0], **amounts)
    assert result["status"] == "dry_run"
    assert fake.calls[before:] == []
    assert quantity(ledger, "SPY") == pytest.approx(10.0)
    assert quantity(ledger, "QQQ") == pytest.approx(0.0)
    assert cents(ledger.cash_usd()) == 500000 - 40000


def test_r12_switch_is_read_at_submit_time(ledger, monkeypatch):
    """R12: setting DRY_RUN=1 after the broker was built still stops the next order."""
    fake = FakeRobinhood()
    broker = robinhood(fake, ledger)
    broker.submit("SPY", "buy", notional_usd=40.0, ref_id=REFS[0])
    assert fake.count("place_equity_order") == 1
    monkeypatch.setenv("DRY_RUN", "1")
    before = len(fake.calls)
    result = broker.submit("SPY", "buy", notional_usd=40.0, ref_id=REFS[1])
    assert result["status"] == "dry_run"
    assert fake.calls[before:] == []
    assert fake.count("place_equity_order") == 1


def test_r12_dry_run_does_not_reconcile_into_a_real_order(ledger, monkeypatch):
    """R12: an order submitted in dry-run was never sent, so repeating it in dry-run still calls nothing."""
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")
    fake = FakeRobinhood(place_errors=[TimeoutError("would be uncertain")])
    broker = robinhood(fake, ledger)
    before = len(fake.calls)
    for _ in range(3):
        assert broker.submit("QQQ", "buy", notional_usd=80.0, ref_id=REFS[0])["status"] == "dry_run"
    assert fake.calls[before:] == []
    assert fake.orders == []
