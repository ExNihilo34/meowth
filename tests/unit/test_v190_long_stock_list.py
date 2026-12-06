"""1.9.0: a long list of single companies must not stop the rebalance, and must not be quoted as a whole."""
from datetime import datetime, timezone

import pytest

from meowth.app import HistorySource, QuoteSource
from meowth.broker import HISTORY_BATCH, MarketData
from meowth.config import Config
from meowth.data import PriceError

NOW = datetime(2026, 11, 25, 15, 0, tzinfo=timezone.utc)
MONTHS = [f"2025-{m:02d}" for m in range(8, 13)] + [f"2026-{m:02d}" for m in range(1, 11)]  # 15 months to 2026-10


class Reader:
    def __init__(self, table):
        self.table = table
        self.asked = []

    def monthly_closes(self, symbols, start_time):
        self.asked.append(list(symbols))
        return {s: self.table[s] for s in symbols if s in self.table}


def bars(price=100.0, months=MONTHS):
    return [(m, price + i) for i, m in enumerate(months)]


def source(table, symbols, optional, floor=5.0):
    return HistorySource(None, Reader(table), symbols, live=True, clock=lambda: NOW,
                         optional=optional, min_optional_price=floor)


def test_a_new_listing_is_left_out_and_the_rest_is_ranked():
    table = {"SPY": bars(), "AAA": bars(), "NEW": bars(months=MONTHS[-6:])}
    hist = source(table, ("SPY", "AAA", "NEW"), ("AAA", "NEW"))
    closes = hist.closes()
    assert set(closes) == {"SPY", "AAA"}
    assert hist.left_out == ("NEW",)
    assert len(closes["AAA"]) == 13


def test_a_company_with_no_bars_at_all_is_left_out():
    hist = source({"SPY": bars(), "AAA": bars()}, ("SPY", "AAA", "GONE"), ("AAA", "GONE"))
    assert set(hist.closes()) == {"SPY", "AAA"}


def test_a_company_under_the_price_floor_is_left_out():
    table = {"SPY": bars(), "AAA": bars(), "PENNY": bars(price=1.0, months=MONTHS)}
    table["PENNY"] = [(m, 2.0) for m in MONTHS]
    hist = source(table, ("SPY", "AAA", "PENNY"), ("AAA", "PENNY"))
    assert "PENNY" not in hist.closes()


def test_the_floor_does_not_apply_to_funds():
    table = {"CHEAP": [(m, 2.0) for m in MONTHS], "AAA": bars()}
    hist = source(table, ("CHEAP", "AAA"), ("AAA",))
    assert "CHEAP" in hist.closes()


def test_a_fund_with_a_gap_still_stops_the_rebalance():
    table = {"SPY": bars(months=MONTHS[-6:]), "AAA": bars()}
    hist = source(table, ("SPY", "AAA"), ("AAA",))
    with pytest.raises(PriceError):
        hist.closes()


def test_without_optional_symbols_a_gap_stops_the_rebalance_as_before():
    table = {"SPY": bars(), "AAA": bars(months=MONTHS[-6:])}
    hist = source(table, ("SPY", "AAA"), ())
    with pytest.raises(PriceError):
        hist.closes()


def test_too_many_companies_missing_is_a_data_problem():
    names = tuple(f"S{i:02d}" for i in range(40))
    table = {"SPY": bars()}
    table.update({n: bars() for n in names[:30]})  # 10 of 40 missing = 25%
    hist = source(table, ("SPY",) + names, names)
    with pytest.raises(PriceError, match="10 of 40"):
        hist.closes()


def test_a_few_missing_of_many_is_fine():
    names = tuple(f"S{i:02d}" for i in range(40))
    table = {"SPY": bars()}
    table.update({n: bars() for n in names[:37]})
    hist = source(table, ("SPY",) + names, names)
    assert len(hist.closes()) == 38


def test_history_is_asked_in_batches_of_fifty():
    calls = []

    def call_tool(name, args):
        calls.append(args["symbols"])
        return {"results": []}

    MarketData(call_tool).monthly_closes([f"S{i}" for i in range(120)], "2025-07-01T00:00:00Z")
    assert HISTORY_BATCH == 50
    assert [len(c) for c in calls] == [50, 50, 20]


def test_fund_symbols_leaves_the_companies_out():
    cfg = Config(allowlist=("SPY", "QQQ", "AAPL", "MSFT"), stocks=("AAPL", "MSFT"), max_stocks_weight=0.3)
    cfg.validate()
    assert cfg.fund_symbols() == ("SPY", "QQQ")
    assert cfg.min_stock_price == 5.0


def test_min_stock_price_must_not_be_negative():
    with pytest.raises(ValueError, match="min_stock_price"):
        Config(min_stock_price=-1.0).validate()


def test_a_dotted_symbol_is_accepted():
    Config(allowlist=("SPY", "BRK.B"), stocks=("BRK.B",), max_stocks_weight=0.3).validate()


class Quotes:
    def __init__(self):
        self.asked = []

    def quotes(self, symbols):
        self.asked.append(list(symbols))
        return {s: 10.0 for s in symbols}


def test_a_company_asked_by_name_joins_the_standing_quotes():
    reader = Quotes()
    quote = QuoteSource(None_book(), reader, ("SPY", "QQQ"), require_fresh=True)
    assert quote("AAPL") == 10.0
    assert reader.asked[-1] == ["SPY", "QQQ", "AAPL"]
    assert quote("MSFT") == 10.0
    assert reader.asked[-1] == ["SPY", "QQQ", "AAPL", "MSFT"]
    assert quote("AAPL") == 10.0  # still fresh: no new request
    assert len(reader.asked) == 2


class None_book:
    def save_quotes(self, prices):
        pass

    def quote(self, symbol):
        raise PriceError("no book")
