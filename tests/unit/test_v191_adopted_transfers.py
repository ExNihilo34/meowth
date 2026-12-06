"""1.9.1: shares the owner moves into the account are taken into the books; a young fund does not stop the rebalance."""
from datetime import datetime, timezone

import pytest

from meowth.app import HistorySource
from meowth.config import Config
from meowth.data import PriceError

DAY1 = "2026-01-05T15:00:00+00:00"
NOW = datetime(2026, 11, 25, 15, 0, tzinfo=timezone.utc)
MONTHS = [f"2025-{m:02d}" for m in range(8, 13)] + [f"2026-{m:02d}" for m in range(1, 11)]


def test_transferred_shares_of_a_listed_fund_join_the_pot(live_world):
    world = live_world(adopt_transfers=True)
    told = []
    world.engine.notify = told.append
    cash = world.ledger.cash_usd()
    world.fake.holdings["TLT"] = 2.0
    assert world.engine.check_books(DAY1) == [] and not world.engine.needs_attention()
    held = world.ledger.positions()
    assert held["TLT"]["quantity"] == 2.0
    assert abs(world.ledger.cash_usd() - cash) < 1e-6  # cash is untouched: the value came in as a deposit
    assert world.ledger.activity(kind="transfer") and told and "TLT" in told[0]
    assert world.engine.check_books(DAY1) == [] and len(world.ledger.activity(kind="transfer")) == 1  # once only


def test_it_is_off_unless_the_owner_turns_it_on(live_world):
    world = live_world()
    world.fake.holdings["TLT"] = 2.0
    assert world.engine.check_books(DAY1) and world.engine.needs_attention()


# 1.9.8: "a symbol off the list is never adopted" was replaced by tests/unit/test_v198_auto_adopt.py, which
# checks the opposite on the owner's words of 2026-12-06 ("please ensure that this does not occur again").


def test_missing_shares_are_never_papered_over(live_world):
    world = live_world(adopt_transfers=True)
    world.fake.holdings["TLT"] = 2.0
    world.engine.check_books(DAY1)
    world.fake.holdings["TLT"] = 1.0  # fewer than the books: still a difference for the owner
    assert world.engine.check_books(DAY1) and world.engine.needs_attention()


def test_nothing_is_adopted_while_an_order_is_open(live_world):
    world = live_world(adopt_transfers=True)
    world.engine.rebalance(DAY1)  # orders are now on their way
    assert world.ledger.open_orders()
    world.fake.holdings["TLT"] = 2.0
    world.engine.check_books(DAY1)
    assert "TLT" not in world.ledger.positions()


def bars(months=MONTHS):
    return [(m, 100.0 + i) for i, m in enumerate(months)]


class Reader:
    def __init__(self, table):
        self.table = table

    def monthly_closes(self, symbols, start_time):
        return {s: self.table[s] for s in symbols if s in self.table}


def test_a_young_fund_does_not_stop_the_rebalance():
    table = {"SPY": bars(), "NEWF": bars(MONTHS[-4:]), "CHEAP": [(m, 2.0) for m in MONTHS]}
    hist = HistorySource(None, Reader(table), ("SPY", "NEWF", "CHEAP"), live=True, clock=lambda: NOW,
                         optional_funds=("NEWF", "CHEAP"))
    closes = hist.closes()
    # 1.9.2: the young fund is in the table with the 4 months it has; no price floor for a fund
    assert set(closes) == {"SPY", "CHEAP", "NEWF"} and len(closes["NEWF"]) == 4 and hist.short_funds == ("NEWF",)


def test_a_fund_not_marked_optional_still_stops_it():
    hist = HistorySource(None, Reader({"SPY": bars(), "NEWF": bars(MONTHS[-4:])}), ("SPY", "NEWF"), live=True,
                         clock=lambda: NOW)
    with pytest.raises(PriceError):
        hist.closes()


def test_config_checks_the_new_settings():
    Config(allowlist=("SPY", "NEWF"), optional_funds=("NEWF",), adopt_transfers=True).validate()
    with pytest.raises(ValueError):
        Config(allowlist=("SPY",), optional_funds=("NEWF",)).validate()
    with pytest.raises(ValueError):
        Config(adopt_transfers="yes").validate()


def test_the_rule_sells_an_adopted_fund_it_does_not_rank(live_world):
    world = live_world(adopt_transfers=True)
    world.fake.holdings["TLT"] = 2.0
    results = world.engine.rebalance(DAY1)  # TLT is on the list but not among this month's winners
    sides = {(item["symbol"], item["side"]) for item in results}
    assert ("TLT", "sell") in sides and not world.engine.needs_attention()
