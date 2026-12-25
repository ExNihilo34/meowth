"""2.11.0: 'Since you last looked' tells what really happened, and never calls a deposit a gain."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from meowth.desk import prefs, record, visit

NOW = datetime(2026, 12, 24, 18, 0, tzinfo=timezone.utc)
THEN = NOW - timedelta(days=3)


def row(kind, amount, hours, **more):
    return {"ts": (THEN + timedelta(hours=hours)).isoformat(), "kind": kind, "id": f"{kind}{hours}", "amount_usd": amount, **more}


def seen(value, entries, at=THEN, mode="live"):
    put_in = sum(amount for _when, amount in record._flows(entries))
    earned = value - put_in if isinstance(value, float) else value
    return visit.look({"equity_usd": value, "lifetime_income_usd": earned, "unrealized_pnl_usd": 0.0, "mode": mode}, entries, at)


OLD = [row("deposit", 1000.0, -50), row("fill", 500.0, -49, side="buy", symbol="OLD")]


def test_deposits_and_withdrawals_are_not_gains():
    later = OLD + [row("deposit", 5000.0, 1), row("withdrawal", 200.0, 2)]
    told = dict((a, b) for a, b, _c in visit.story(seen(1050.0, OLD), seen(5880.0, later, NOW), later))
    assert told["Investments"] == "+$30.00" and told["Added"] == "$4,800.00" and told["Trades"] == "none"
    down = visit.story(seen(1050.0, OLD), seen(1029.0, OLD, NOW), OLD)
    assert down[0] == ("Investments", "-$21.00  (-2.0%)", "bad") and len(down) == 2


def test_trades_since_then_are_named_once_and_moved_in_shares_are_not_bought():
    later = OLD + [row("fill", 10.0, n, side="buy", symbol=s) for n, s in enumerate(["AAA", "BBB", "AAA", "CCC", "DDD", "EEE", "FFF", "GGG"], 1)]
    later += [row("fill", 90.0, 20, side="sell", symbol="OLD", realized_usd=12.5),
              {**row("fill", 90.0, 21, side="buy", symbol="NEW"), "id": "transfer-NEW"}]
    told = dict((a, b) for a, b, _c in visit.story(seen(1050.0, OLD), seen(1060.0, later, NOW), later))
    assert told["Bought"] == "GGG, FFF, EEE, DDD, CCC, AAA and 1 more" and told["Sold"] == "OLD (+$12.50)" and "Trades" not in told


def test_nothing_is_told_when_it_cannot_be_compared():
    assert visit.story(None, seen(1.0, OLD), OLD) == [] and visit.story(seen(1.0, OLD), None, OLD) == []
    assert visit.story(seen(1.0, OLD, mode="practice"), seen(1.0, OLD), OLD) == []
    assert seen(None, OLD) is None and seen(float("nan"), OLD) is None and seen(1.0, None) is None
    no_quote = {"equity_usd": 1.0, "lifetime_income_usd": 0.0, "unrealized_pnl_usd": 0.0, "mode": "live", "prices_missing": ["AAA"]}
    assert visit.look(no_quote, OLD, NOW) is None and visit.look({**no_quote, "prices_missing": []}, OLD, NOW)  # counted at its cost: no gain
    assert not visit.away(None, NOW) and not visit.away(seen(1.0, OLD, NOW - timedelta(hours=1)), NOW) and visit.away(seen(1.0, OLD), NOW)


@pytest.mark.parametrize("raw", [None, 5, {}, {"at": "x", "mode": "live", "value": 1, "earned": 1}, {"at": NOW.isoformat(), "mode": "live", "value": True, "earned": 1},
                                 {"at": NOW.isoformat(), "mode": "live", "value": 1e400, "earned": 1}, {"at": NOW.isoformat(), "mode": 3, "value": 1, "earned": 1}])
def test_a_damaged_note_is_no_note(tmp_path, raw):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / prefs.FILE_NAME).write_text(json.dumps({"page": "Plan", "looked": raw}), encoding="utf-8")
    kept = prefs.load(tmp_path)
    assert kept["looked"] is None and kept["page"] == "Plan"


def test_the_card_shows_after_hours_away_only_and_the_look_is_kept(opened):
    desk, demo = opened()
    card = desk.pages["Overview"].since_card
    assert card.isHidden()
    desk.isActiveWindow = lambda: False
    old = {"at": (datetime.now(timezone.utc) - timedelta(hours=9)).isoformat(timespec="seconds"), "mode": "live", "value": 5000.0, "earned": -400.0}
    desk.prefs["looked"] = dict(old)
    desk.render_snapshot(desk.read())
    assert card.isHidden() and desk.prefs["looked"] == old  # nobody looks: nothing is told and nothing is used up
    desk.isActiveWindow = lambda: True
    desk.render_snapshot(desk.read())
    assert not card.isHidden() and desk.since == old and desk.prefs["looked"]["at"] > old["at"]
    assert prefs.load(demo.home)["looked"] == desk.prefs["looked"]  # on disk already: a crash does not lose it
    desk.render_snapshot(desk.read())
    assert desk.since == old and not card.isHidden()  # it stays for the whole visit


def test_the_card_names_the_last_look_even_when_the_story_is_the_same(opened):
    desk, _demo = opened()
    desk.isActiveWindow = lambda: True
    desk.render_snapshot(desk.read())
    now, page = datetime.now(timezone.utc), desk.pages["Overview"]
    shown = []
    for days in (3, 2):
        desk.prefs["looked"] = {**desk.latest, "at": (now - timedelta(days=days)).isoformat(timespec="seconds")}
        desk.render_snapshot(desk.read())
        shown.append(page.since_when.text())
    assert shown[0] != shown[1]


def test_what_meowth_counts_as_earned_is_the_value_without_the_money_put_in(tmp_path):
    from meowth.ledger import Ledger

    ledger = Ledger(tmp_path / "l.db")
    ledger.record_deposit(1000.0, "d", ts=THEN.isoformat())
    ledger.record_fill("AAA", "buy", 3.0, 100.0, 0.25, "a", ts=THEN.isoformat())
    ledger.record_fill("AAA", "sell", 1.0, 130.0, 0.15, "b", ts=THEN.isoformat())
    ledger.record_withdrawal(50.0, "w", ts=THEN.isoformat())
    held = ledger.positions()["AAA"]
    value = ledger.equity_usd({"AAA": 90.0})
    earned = ledger.lifetime_income_usd() + held["quantity"] * 90.0 - held["cost_basis_usd"]
    assert abs(earned - (value - ledger.net_deposits_usd())) < 0.001


def test_the_first_visit_ever_tells_nothing(opened):
    desk, _demo = opened()
    desk.prefs["looked"] = None
    desk.isActiveWindow = lambda: True
    desk.render_snapshot(desk.read())
    assert desk.pages["Overview"].since_card.isHidden() and desk.prefs["looked"]
