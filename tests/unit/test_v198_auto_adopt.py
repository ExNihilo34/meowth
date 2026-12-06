"""1.9.8: shares moved into the account are adopted even when the symbol is not on the owner's list.

Owner, 2026-12-06, after NIO, LCID, VOO, VTI, ASML and BND moved in and paused buying: "please ensure that
this does not occur again in the future". The safety check for real differences stays.
"""
from datetime import datetime, timedelta

from meowth import adopted
from meowth.config import Config

DAY1 = "2026-01-05T15:00:00+00:00"
LATER = (datetime.fromisoformat(DAY1) + timedelta(days=adopted.GRACE_DAYS, hours=1)).isoformat()


def test_an_off_list_transfer_is_adopted_and_remembered(live_world):
    world = live_world(adopt_transfers=True)
    told = []
    world.engine.notify = told.append
    world.fake.prices["ZZZZ"] = 25.0
    world.fake.holdings["ZZZZ"] = 3.0
    cash = world.ledger.cash_usd()
    assert world.engine.check_books(DAY1) == [] and not world.engine.needs_attention()
    assert world.ledger.positions()["ZZZZ"]["quantity"] == 3.0
    assert abs(world.ledger.cash_usd() - cash) < 1e-6
    entry = world.ledger.activity(kind="transfer")[0]
    assert entry["data"]["symbol"] == "ZZZZ" and entry["data"]["off_list"] is True
    assert adopted.symbols(world.home) == ("ZZZZ",) and told and "ZZZZ" in told[0]
    assert world.engine.check_books(DAY1) == [] and len(world.ledger.activity(kind="transfer")) == 1  # once only


def test_an_adopted_off_list_holding_is_held_as_it_is_until_it_can_be_judged(live_world):
    world = live_world(adopt_transfers=True)
    world.fake.prices["ZZZZ"] = 25.0
    world.fake.holdings["ZZZZ"] = 3.0
    world.engine.check_books(DAY1)
    results = world.engine.rebalance(DAY1)  # ZZZZ has no month-end closes in this process: not sold, not added to
    assert results and all(item["symbol"] != "ZZZZ" for item in results)


def test_from_the_next_start_it_is_on_the_list_as_a_young_fund(tmp_path):
    adopted.record_adopted(tmp_path, "ZZZZ", 3.0, 25.0, DAY1)
    owner = Config(allowlist=("SPY", "NIO"), stocks=("NIO",), adopt_transfers=True)
    merged = adopted.merge_into(owner, adopted.symbols(tmp_path) + ("NIO",))
    merged.validate()
    assert merged.allowlist == ("SPY", "NIO", "ZZZZ") and merged.optional_funds == ("ZZZZ",)
    assert merged.stocks == ("NIO",)  # a symbol the owner listed keeps the owner's setting
    assert adopted.merge_into(owner, ()) is owner


def test_fewer_shares_than_the_books_still_raise_attention(live_world):
    world = live_world(adopt_transfers=True)
    world.fake.prices["ZZZZ"] = 25.0
    world.fake.holdings["ZZZZ"] = 3.0
    world.engine.check_books(DAY1)
    world.fake.holdings["ZZZZ"] = 1.0
    issues = world.engine.check_books(DAY1)
    assert issues and "ZZZZ" in issues[0] and world.engine.needs_attention()


def test_a_transfer_without_a_price_is_retried_without_raising_attention(live_world):
    world = live_world(adopt_transfers=True)
    world.fake.holdings["QQQQ"] = 2.0  # no quote for it yet
    assert world.engine.check_books(DAY1) == [] and not world.engine.needs_attention()
    assert "QQQQ" not in world.ledger.positions() and "QQQQ" in adopted.load(world.home)["pending"]
    world.fake.prices["QQQQ"] = 10.0  # a price appears: taken in at the next check
    assert world.engine.check_books(DAY1) == []
    assert world.ledger.positions()["QQQQ"]["quantity"] == 2.0
    assert "QQQQ" not in adopted.load(world.home)["pending"]


def test_a_transfer_that_never_gets_a_price_is_raised_after_the_grace_days(live_world):
    world = live_world(adopt_transfers=True)
    world.fake.holdings["QQQQ"] = 2.0
    assert world.engine.check_books(DAY1) == []
    issues = world.engine.check_books(LATER)
    assert issues and "QQQQ" in issues[0] and world.engine.needs_attention()


def test_with_adopt_transfers_off_an_off_list_symbol_still_raises_attention(live_world):
    world = live_world()
    world.fake.prices["ZZZZ"] = 25.0
    world.fake.holdings["ZZZZ"] = 3.0
    issues = world.engine.check_books(DAY1)
    assert issues and "ZZZZ" in issues[0] and "ZZZZ" not in world.ledger.positions()
    assert adopted.symbols(world.home) == ()


def test_a_damaged_file_is_read_as_empty(tmp_path):
    adopted.path(tmp_path).parent.mkdir(parents=True)
    adopted.path(tmp_path).write_text("{not json", encoding="utf-8")
    assert adopted.symbols(tmp_path) == () and adopted.load(tmp_path)["pending"] == {}
