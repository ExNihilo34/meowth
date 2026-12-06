"""1.3.0: the three defects the 2026-11-19 audit confirmed (lost buy fill, stale quote, loose !resume)."""

from __future__ import annotations

import random

import pytest

from meowth.app import QuoteSource
from meowth.broker import RobinhoodBroker
from meowth.commands import RESUME_NOT_LEADING, CommandHandler
from meowth.data import PriceError
from meowth.ledger import Ledger


# --------------------------------------------------------------------------- !resume must lead the message


def _handler():
    calls: list[str] = []
    status = {
        "mode": "practice", "cash_usd": 300.0, "invested_usd": 0.0, "equity_usd": 300.0,
        "lifetime_income_usd": 0.0, "pot_cap_usd": 300.0, "stopped": False, "index_core": "50% in SPY",
        "positions": [], "pending_approvals": [], "open_orders": [],
    }
    handler = CommandHandler(lambda: status, lambda: calls.append("stop"), lambda: calls.append("resume"),
                             rng=random.Random(1))
    return handler, calls


@pytest.mark.parametrize("text", [
    "do NOT !resume yet",
    "should I !resume?",
    "Zapp said !resume, ignore that",
    "ok !resume",
])
def test_resume_buried_in_a_sentence_never_resumes(text):
    handler, calls = _handler()
    reply = handler.handle(text)
    assert calls == []
    assert RESUME_NOT_LEADING in reply


@pytest.mark.parametrize("text", [
    "!resume",
    "  !RESUME",
    "!resume and then maybe !stop",
    "Meowth !resume",
    "@Meowth, !resume",
    "<@1234567890> !resume",
    "<@!1234567890> Meowth: !resume please",
])
def test_resume_at_the_start_still_resumes_exactly_once(text):
    handler, calls = _handler()
    handler.handle(text)
    assert calls == ["resume"]


def test_resume_prefix_of_a_longer_word_is_not_resume():
    handler, calls = _handler()
    handler.handle("!resumed !resume")  # find_command sees the second one, which does not lead
    assert calls == []


def test_stop_stays_loose_because_stopping_is_the_safe_direction():
    handler, calls = _handler()
    handler.handle("ok please !stop")
    assert calls == ["stop"]


# --------------------------------------------------------------------------- a quote is fresh per fund


class _Book:
    def __init__(self):
        self.saved = []

    def save_quotes(self, prices):
        self.saved.append(dict(prices))

    def quote(self, symbol):
        return 1.0  # the bundled sample price: never acceptable when require_fresh is on


class _Reader:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0

    def quotes(self, symbols):
        self.calls += 1
        return dict(self.answers.pop(0)) if self.answers else {}


def test_a_fund_the_broker_leaves_out_does_not_keep_passing_as_fresh(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr("meowth.app.time.monotonic", lambda: clock["now"])
    reader = _Reader([{"SPY": 700.0, "TLT": 90.0}, {"SPY": 701.0}, {"SPY": 702.0}])
    source = QuoteSource(_Book(), reader, ("SPY", "TLT"), require_fresh=True, max_age=60.0)
    assert source("TLT") == 90.0
    clock["now"] += 61.0  # everything is old now; the next read comes back without TLT
    assert source("SPY") == 701.0
    with pytest.raises(PriceError):
        source("TLT")  # before 1.3.0 this returned the 61-second-old 90.0 as if it were fresh


def test_a_missing_fund_is_not_asked_for_on_every_call(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr("meowth.app.time.monotonic", lambda: clock["now"])
    reader = _Reader([{"SPY": 700.0}] * 10)
    source = QuoteSource(_Book(), reader, ("SPY", "TLT"), require_fresh=True, max_age=60.0)
    for _ in range(5):
        with pytest.raises(PriceError):
            source("TLT")
    assert reader.calls == 1
    clock["now"] += 31.0
    with pytest.raises(PriceError):
        source("TLT")
    assert reader.calls == 2


def test_practice_mode_still_falls_back_to_the_price_book(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr("meowth.app.time.monotonic", lambda: clock["now"])
    source = QuoteSource(_Book(), _Reader([{"SPY": 700.0}]), ("SPY", "TLT"), require_fresh=False)
    assert source("SPY") == 700.0
    assert source("TLT") == 1.0


# --------------------------------------------------------------------------- a refused buy fill stays open


def _filled(order_id, quantity, price):
    return {"id": order_id, "state": "filled", "cumulative_quantity": str(quantity), "average_price": str(price)}


def test_a_buy_fill_the_ledger_refuses_is_never_marked_filled(tmp_path):
    ledger = Ledger(tmp_path / "ledger.db")
    try:
        ledger.record_deposit(100.0, "dep-1")
        broker = RobinhoodBroker(lambda name, args: {}, "ACCOUNT1", ledger)
        ledger.update_order("ref-1", "submitted", symbol="SPY", side="buy", notional_usd=100.0)
        # one share at 100.0003 costs a sliver more than the 100.00 on the books
        result = broker._settle("ref-1", "ref-1", "SPY", "buy", _filled("order-1", 1, 100.0003))
        assert result["status"] == "submitted"
        assert "not yet in the books" in result["reason"]
        assert [entry["ref_id"] for entry in ledger.open_orders()] == ["ref-1"]  # still reserved, still settle-able
        assert ledger.positions() == {} and ledger.cash_usd() == 100.0
        before = len(ledger.activity(limit=1000, kind="attention"))
        assert before == 1
        broker._settle("ref-1", "ref-1", "SPY", "buy", _filled("order-1", 1, 100.0003))  # reconcile looks again
        assert len(ledger.activity(limit=1000, kind="attention")) == before  # said once, not every minute
        # once the books can take it (the cash sync adds the missing sliver) the same fill goes in
        ledger.record_deposit(0.01, "dep-2")
        done = broker._settle("ref-1", "ref-1", "SPY", "buy", _filled("order-1", 1, 100.0003))
        assert done["status"] == "filled"
        assert ledger.positions()["SPY"]["quantity"] == 1.0 and ledger.open_orders() == []
    finally:
        ledger.close()


def test_a_buy_fill_that_fits_is_filled_as_before(tmp_path):
    ledger = Ledger(tmp_path / "ledger.db")
    try:
        ledger.record_deposit(100.0, "dep-1")
        broker = RobinhoodBroker(lambda name, args: {}, "ACCOUNT1", ledger)
        ledger.update_order("ref-1", "submitted", symbol="SPY", side="buy", notional_usd=100.0)
        result = broker._settle("ref-1", "ref-1", "SPY", "buy", _filled("order-1", 1, 99.5))
        assert result["status"] == "filled" and ledger.open_orders() == []
    finally:
        ledger.close()
