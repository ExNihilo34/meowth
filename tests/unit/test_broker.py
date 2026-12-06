import uuid

import pytest

import json
from pathlib import Path

from meowth import broker as broker_module
from meowth.broker import ALLOWED_TOOLS, PaperBroker, RobinhoodBroker, ShapeError, order_ref, review_verdict

try:  # works with every pytest import mode
    from .conftest import SlowRobinhood
except ImportError:
    from conftest import SlowRobinhood

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def quotes(table):
    return table.__getitem__


# ---------------------------------------------------------------- practice broker


def test_paper_fills_at_quote_and_records_once(ledger):
    ledger.record_deposit(1000.0, "d")
    broker = PaperBroker(ledger, quotes({"SPY": 50.0}))
    result = broker.submit("SPY", "buy", notional_usd=100.0, ref_id="r1")
    assert result == {"ref_id": "r1", "symbol": "SPY", "side": "buy", "quantity": 2.0, "price": 50.0,
                      "notional_usd": 100.0, "status": "filled"}
    assert broker.submit("SPY", "buy", notional_usd=999.0, ref_id="r1") == result
    assert broker.cash_usd() == 900.0 and broker.positions()["SPY"]["quantity"] == 2.0
    sold = broker.submit("SPY", "sell", quantity=0.5, ref_id="r2")
    assert sold["notional_usd"] == 25.0 and ledger.cash_usd() == 925.0


def test_paper_resubmit_after_restart_returns_original(ledger):
    ledger.record_deposit(1000.0, "d")
    first = PaperBroker(ledger, quotes({"SPY": 33.33})).submit("SPY", "buy", notional_usd=100.0, ref_id="r1")
    again = PaperBroker(ledger, quotes({"SPY": 99.0})).submit("SPY", "buy", notional_usd=100.0, ref_id="r1")
    assert again["quantity"] == first["quantity"] and again["price"] == pytest.approx(33.33)
    assert ledger.cash_usd() == pytest.approx(900.0)


def test_paper_fee_and_validation(ledger):
    ledger.record_deposit(1000.0, "d")
    broker = PaperBroker(ledger, quotes({"SPY": 100.0, "BAD": float("nan")}), fee_bps=10)
    broker.submit("SPY", "buy", notional_usd=100.0, ref_id="r1")
    assert ledger.cash_usd() == pytest.approx(899.90)
    for kwargs in ({}, {"notional_usd": 10, "quantity": 1}, {"notional_usd": -1}, {"quantity": float("inf")}):
        with pytest.raises(ValueError):
            broker.submit("SPY", "buy", ref_id="x", **kwargs)
    with pytest.raises(ValueError):
        broker.submit("SPY", "hold", notional_usd=1, ref_id="x")
    with pytest.raises(ValueError):
        broker.submit("BAD", "buy", notional_usd=1, ref_id="x")
    with pytest.raises(ValueError):
        broker.submit("SPY", "buy", notional_usd=5000, ref_id="x")  # more than cash
    with pytest.raises(ValueError):
        PaperBroker(ledger, quotes({}), fee_bps=-1)


# ---------------------------------------------------------------- strict parsing of broker answers (D3)


def test_real_quote_sample_parses():
    answer = json.loads((FIXTURES / "robinhood_quotes_sample.json").read_text(encoding="utf-8"))
    assert broker_module.parse_quotes(answer) == {"SPY": 752.64, "TLT": 81.96}


def test_real_month_bar_sample_parses_and_october_matches_the_bundled_close():
    from meowth.data import PriceBook

    answer = json.loads((FIXTURES / "robinhood_historicals_sample.json").read_text(encoding="utf-8"))
    bars = broker_module.parse_month_bars(answer)
    assert [month for month, _ in bars["SPY"]] == ["2026-07", "2026-08", "2026-09", "2026-10"]
    assert dict(bars["SPY"])["2026-10"] == 755.72 == PriceBook().month_end_closes(["SPY"])["SPY"][-1]
    assert dict(bars["TLT"])["2026-10"] == 81.84


def test_quotes_that_have_not_traded_or_are_not_active_are_unusable():
    def entry(symbol, **quote):
        return {"quote": {"symbol": symbol, "last_trade_price": "10.00", "has_traded": True, "state": "active", **quote}}

    answer = {"data": {"results": [entry("A"), entry("B", has_traded=False), entry("C", state="halted"),
                                   entry("D", last_trade_price="0")]}}
    assert broker_module.parse_quotes(answer) == {"A": 10.0}
    for bad in ({}, {"quotes": []}, {"data": {"results": [{"symbol": "A", "last_trade_price": "1"}]}}, "text"):
        with pytest.raises(ShapeError):
            broker_module.parse_quotes(bad)


def test_month_bars_skip_interpolated_and_reject_other_shapes():
    bars = [{"begins_at": "2026-09-01T00:00:00Z", "close_price": "5"},
            {"begins_at": "2026-10-01T00:00:00Z", "close_price": "6", "interpolated": True},
            {"begins_at": "2026-10-15T00:00:00Z", "close_price": "7"}]
    answer = {"data": {"results": [{"symbol": "A", "interval": "month", "bars": bars}]}}
    assert broker_module.parse_month_bars(answer) == {"A": [("2026-09", 5.0)]}
    for bad in ({"data": {}}, {"data": {"results": [{"symbol": "A"}]}},
                {"data": {"results": [{"symbol": "A", "interval": "day", "bars": []}]}},
                {"data": {"results": [{"symbol": "A", "bars": [{"begins_at": "2026-09-01T00:00:00Z"}]}]}}):
        with pytest.raises(ShapeError):
            broker_module.parse_month_bars(bad)


@pytest.mark.parametrize(
    "review",
    [{}, {"text": "Order cannot be placed: insufficient buying power."}, {"messages": ["hello"]},
     {"can_submit": False, "reason": "Account restricted"}, {"eligible": False}, "plain text", None,
     {"data": {}}, {"order_checks": "none"}, {"order_checks": 0}, {"alerts": []},
     {"order_checks": [{"name": "buying_power", "passed": True}]},
     {"data": {"order_checks": [{"code": "pdt"}]}}, {"order_checks": [], "alerts": ["market closed"]},
     {"data": {"review": {"order_checks": []}}}],
)
def test_every_unclear_review_places_nothing(ledger, real_orders, review):
    calls = []

    def raw_tools(name, args):
        calls.append(name)
        return review if name == "review_equity_order" else {"data": {"id": "order-1", "state": "queued"}}

    result = RobinhoodBroker(raw_tools, "ACC1", ledger).submit("SPY", "buy", notional_usd=100.0)
    assert result["status"] == "rejected" and result["reason"]
    assert calls == ["review_equity_order"]
    assert review_verdict(review)[0] is False


@pytest.mark.parametrize("review", [{"order_checks": []}, {"data": {"order_checks": []}, "guide": "x"},
                                    {"quote": {}, "order_checks": [], "alerts": [], "customer_approval_required": False}])
def test_only_an_empty_order_checks_list_is_clean(review):
    assert review_verdict(review) == (True, "", False)


def test_review_then_place_with_documented_arguments(ledger, real_orders):
    fake = SlowRobinhood({"SPY": 400.0, "TLT": 80.0})
    broker = RobinhoodBroker(fake, "ACC1", ledger)
    result = broker.submit("SPY", "buy", notional_usd=100.0)
    assert fake.names() == ["review_equity_order", "place_equity_order"]
    args = fake.placed()[0]
    assert args["type"] == "market" and args["market_hours"] == "regular_hours"
    assert args["dollar_amount"] == "100.00" and "quantity" not in args and args["account_number"] == "ACC1"
    assert str(uuid.UUID(args["ref_id"])) == args["ref_id"] == result["broker_ref_id"]
    assert result["status"] == "submitted" and result["order_id"] == "order-1"
    broker.submit("TLT", "sell", quantity=1.2345678, ref_id=str(uuid.uuid4()))
    assert fake.placed()[-1]["quantity"] == "1.234567" and "dollar_amount" not in fake.placed()[-1]
    assert set(fake.names()) <= ALLOWED_TOOLS


def test_customer_approval_in_the_app_is_recorded_as_waiting(ledger, real_orders):
    fake = SlowRobinhood({"SPY": 400.0})
    fake.review = {"order_checks": [], "customer_approval_required": True}
    result = RobinhoodBroker(fake, "ACC1", ledger).submit("SPY", "buy", notional_usd=100.0)
    assert result["status"] == "submitted"
    (entry,) = ledger.open_orders()
    assert entry["data"]["waiting_in_app"] is True and entry["data"]["order_id"] == "order-1"


def test_dollar_orders_below_one_dollar_are_never_sent(ledger, real_orders):
    fake = SlowRobinhood({"SPY": 400.0})
    with pytest.raises(ValueError):
        RobinhoodBroker(fake, "ACC1", ledger).submit("SPY", "buy", notional_usd=0.99)
    assert fake.calls == []


def test_an_answer_without_an_order_id_is_uncertain_not_assumed_placed(ledger, real_orders):
    fake = SlowRobinhood({"SPY": 400.0})
    fake._place_equity_order = lambda args: {"status": "ok"}
    broker = RobinhoodBroker(fake, "ACC1", ledger)
    ref = str(uuid.uuid4())
    assert broker.submit("SPY", "buy", notional_usd=100.0, ref_id=ref)["status"] == "uncertain"
    assert broker.submit("SPY", "buy", notional_usd=100.0, ref_id=ref)["status"] == "uncertain"
    assert len(fake.placed()) == 1


def test_uncertain_order_is_reconciled_before_the_same_ref_is_sent_again(ledger, real_orders):
    fake = SlowRobinhood({"SPY": 400.0})
    fake.place_error = TimeoutError("no answer")
    broker = RobinhoodBroker(fake, "ACC1", ledger)
    ref = str(uuid.uuid4())
    assert broker.submit("SPY", "buy", notional_usd=100.0, ref_id=ref)["status"] == "uncertain"
    assert broker.submit("SPY", "buy", notional_usd=100.0, ref_id=ref)["status"] == "uncertain"
    assert len(fake.placed()) == 1  # no blind retry
    fake.fail.add("get_equity_orders")
    assert broker.reconcile(ref)["status"] == "uncertain"  # a failed look-up proves nothing
    assert broker.submit("SPY", "buy", notional_usd=100.0, ref_id=ref)["status"] == "uncertain"
    fake.fail.clear()
    assert broker.reconcile(ref)["status"] == "not_found"
    assert broker.submit("SPY", "buy", notional_usd=100.0, ref_id=ref)["status"] == "submitted"
    assert [args["ref_id"] for args in fake.placed()] == [ref, ref]


def test_acknowledged_order_is_followed_by_id_and_never_downgraded(ledger, real_orders):
    ledger.record_deposit(500.0, "d")
    fake = SlowRobinhood({"SPY": 400.0})
    broker = RobinhoodBroker(fake, "ACC1", ledger)
    ref = str(uuid.uuid4())
    broker.submit("SPY", "buy", notional_usd=100.0, ref_id=ref)
    events_before = len(ledger._conn.execute("SELECT * FROM order_events").fetchall())
    for _ in range(5):
        assert broker.reconcile(ref)["status"] == "submitted"
    assert fake.calls[-1] == ("get_equity_orders", {"account_number": "ACC1", "order_id": "order-1"})
    assert len(ledger._conn.execute("SELECT * FROM order_events").fetchall()) == events_before  # no growth
    fake.fail.add("get_equity_orders")
    assert broker.reconcile(ref)["status"] == "submitted"
    fake.fail.clear()
    real_orders_list, fake.orders = fake.orders, []          # the list shows nothing: still not "not found"
    assert broker.reconcile(ref)["status"] == "submitted"
    fake.orders = real_orders_list
    fake.fill()
    assert broker.reconcile(ref)["status"] == "filled"
    assert broker.reconcile(ref)["status"] == "filled"
    assert ledger.positions()["SPY"]["quantity"] == 0.25 and ledger.cash_usd() == 400.0
    assert ledger.open_orders() == []
    assert broker.submit("SPY", "buy", notional_usd=100.0, ref_id=ref)["status"] == "filled" and len(fake.placed()) == 1


def test_partial_fill_then_cancel_records_only_what_was_executed(ledger, real_orders):
    ledger.record_deposit(500.0, "d")
    fake = SlowRobinhood({"SPY": 400.0})
    broker = RobinhoodBroker(fake, "ACC1", ledger)
    ref = str(uuid.uuid4())
    broker.submit("SPY", "buy", notional_usd=100.0, ref_id=ref)
    fake.fill(fraction=0.4)
    assert broker.reconcile(ref)["status"] == "submitted" and ledger.positions() == {}
    fake.cancel(fake.orders[0])
    assert broker.reconcile(ref)["status"] == "closed"
    assert ledger.positions()["SPY"]["quantity"] == pytest.approx(0.1) and ledger.open_orders() == []


@pytest.mark.parametrize("flag", ["DRY_RUN", "TRIUMVIRATE_SANDBOX"])
def test_dry_run_flags_block_every_tool_call(ledger, monkeypatch, flag):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    monkeypatch.setenv(flag, "1")
    fake = SlowRobinhood({"SPY": 400.0})
    result = RobinhoodBroker(fake, "ACC1", ledger).submit("SPY", "buy", notional_usd=100.0)
    assert result["status"] == "dry_run" and fake.calls == []
    assert ledger.activity()[0]["data"]["dry_run"] is True and ledger.open_orders() == []


def test_only_allow_listed_tools_can_be_called(ledger):
    broker = RobinhoodBroker(SlowRobinhood({}), "ACC1", ledger)
    with pytest.raises(PermissionError):
        broker._call("place_option_order", {})
    assert "place_crypto_order" not in ALLOWED_TOOLS and len(ALLOWED_TOOLS) == 11


def test_account_buying_power_and_positions_are_read_strictly(ledger):
    fake = SlowRobinhood({"SPY": 400.0}, buying_power=123.45)
    fake.holdings = {"SPY": 0.5}
    broker = RobinhoodBroker(fake, "ACC1", ledger)
    assert broker.agentic_allowed() == (True, "")
    assert broker.buying_power_usd() == 123.45 and broker.broker_positions() == {"SPY": 0.5}
    assert RobinhoodBroker(fake, "OTHER", ledger).agentic_allowed()[0] is False
    assert RobinhoodBroker(fake, "MISSING", ledger).agentic_allowed()[0] is False
    for accounts in ({}, {"accounts": [{"agentic_allowed": True}]}, {"accounts": [{"account_number": "ACC1"}]},
                     {"wrapper": {"accounts": [{"account_number": "ACC1", "agentic_allowed": True}]}}):
        assert RobinhoodBroker(lambda name, args, a=accounts: a, "ACC1", ledger).agentic_allowed()[0] is False
    for portfolio in ({}, {"account": {"buying_power": "5"}}, {"buying_power": "lots"}, {"data": {"cash": "5"}}):
        with pytest.raises(ShapeError):
            RobinhoodBroker(lambda name, args, a=portfolio: a, "ACC1", ledger).buying_power_usd()
    for positions in ({}, {"positions": [{"symbol": "SPY"}]}, {"positions": [{"quantity": "1"}]}, {"positions": "none"}):
        with pytest.raises(ShapeError):
            RobinhoodBroker(lambda name, args, a=positions: a, "ACC1", ledger).broker_positions()


def test_order_ref_is_a_stable_uuid():
    first = order_ref("2026-03-02", "SPY", "buy")
    assert first == order_ref("2026-03-02", "SPY", "buy") and str(uuid.UUID(first)) == first
    assert first != order_ref("2026-03-03", "SPY", "buy") != order_ref("2026-03-02", "SPY", "sell")
