"""What the window says, without a window."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone

import pytest

from meowth.desk import model, prefs

NOW = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)


def shot(**state):
    return {"ok": True, "state": {"mode": "live", **state}}


def titles(snapshot, expiry=None):
    return [n.title for n in model.needs(snapshot, expiry, NOW)]


def test_a_quiet_day_says_so_and_names_the_kind_of_money():
    assert titles(shot()) == []
    assert model.headline(shot(), []) == ("All good. Meowth is running with real money", "good")
    assert "practice money" in model.headline(shot(mode="practice"), [])[0]


def test_attention_is_shown_as_sentences_not_as_a_python_list():
    need = model.needs(shot(needs_attention=True, attention=["AAA: books 1, broker 2", "BBB: books 0, broker 3"]), None, NOW)[0]
    assert need.level == "bad" and "AAA: books 1, broker 2\nBBB: books 0, broker 3" in need.detail and "[" not in need.detail


def test_the_most_urgent_comes_first():
    items = model.needs(shot(halted=True, stopped=True, notices=["a note"], pending_approvals=[{"id": "x"}]), None, NOW)
    assert [n.level for n in items] == ["bad", "warn", "warn", "info"]
    assert model.headline(shot(halted=True), items) == ("Everything is halted", "bad")


@pytest.mark.parametrize("hours, expected", [(100, None), (47, "runs out in 47 hours"), (1.5, "runs out in 90 minutes")])
def test_the_sign_in_is_announced_two_days_ahead(hours, expected):
    found = [t for t in titles(shot(), NOW + timedelta(hours=hours)) if "sign-in" in t]
    assert (not found) if expected is None else expected in found[0]


def test_practice_money_never_asks_for_a_sign_in():
    assert titles(shot(mode="practice"), NOW + timedelta(hours=1)) == []


def test_an_expired_sign_in_is_said_once_with_a_button():
    items = model.needs(shot(notices=["The Robinhood sign-in ran out on Tuesday"]), NOW - timedelta(hours=3), NOW)
    assert [(n.title, n.action) for n in items] == [("The Robinhood sign-in has run out", "signin")]


def test_times_use_one_clock():
    local = datetime(2026, 12, 9, 14, 5).astimezone()
    assert model.when_text(local, local) == "2:05 PM"
    assert model.when_text(local, local + timedelta(days=2)) == "Wed Dec 9, 2:05 PM"
    assert model.when_text("nonsense") == "" == model.when_text(None)


def test_holdings_sort_by_number_and_survive_odd_values():
    rows = model.holdings({"equity_usd": 1090, "prices": {"A": 9}, "prices_missing": ["B"], "positions": {
        "A": {"quantity": 10, "avg_cost": 10, "cost_basis_usd": 100}, "B": {"quantity": 1, "avg_cost": 1000, "cost_basis_usd": 1000},
        "C": {"quantity": None, "avg_cost": "x", "cost_basis_usd": None}}})
    assert [r[0][0] for r in rows] == ["B", "A", "C"]
    assert rows[0][3][0].endswith("no quote") and rows[1][6][0].startswith("-") and rows[1][7][0] == "-10.0%"


@pytest.mark.parametrize("low, high", [(0, 1), (5200, 6008.07), (99.99, 100.01), (100, 100), (-50, 20), (0, 1e7)])
def test_axis_marks_cover_the_values_in_even_steps(low, high):
    ticks = model.nice_ticks(low, high)
    steps = {round(b - a, 6) for a, b in zip(ticks, ticks[1:])}
    assert ticks[0] <= low and ticks[-1] >= high and len(steps) == 1 and 2 <= len(ticks) <= 7


def test_points_drop_what_is_not_a_number_and_ranges_count_back_from_the_last_day():
    series = [["2026-01-02", 5], ["bad", 1], ["2026-01-01", 4], ["2026-01-03", float("nan")], ["2026-01-04", True], None, ["2026-03-01", 6]]
    clean = model.points(series)
    assert clean == [(date(2026, 1, 1), 4.0), (date(2026, 1, 2), 5.0), (date(2026, 3, 1), 6.0)]
    assert model.in_range(clean, "1W") == clean[-1:] and model.in_range(clean, "All") == clean


def test_the_market_comparison_needs_the_same_last_day():
    assert model.market_words([["2026-01-01", 1], ["2026-01-02", 5]], [["2026-01-01", 1], ["2026-01-02", 3]]) == (
        "$2.00 ahead of the same money in the S&P 500", "good")
    assert model.market_words([["2026-01-01", 1], ["2026-01-02", 5]], [["2026-01-01", 1]]) == ("", "")


def test_csv_has_plain_numbers_and_no_live_formulas():
    text = model.as_csv(("a", "b"), [(("$1,000.00", 1000.0), ("=HYPERLINK(1)", "=HYPERLINK(1)")), (("-$5.00", -5.0), ("+x", "+x"))])
    assert list(csv.reader(io.StringIO(text))) == [["a", "b"], ["1000.0", "'=HYPERLINK(1)"], ["-5.0", "'+x"]]


def test_the_plan_in_one_sentence():
    plan = {"pot_usd": 100, "orders": [{"side": "sell", "symbol": "A", "notional_usd": 5, "target_usd": 0, "why": "not a pick"},
                                       {"side": "buy", "symbol": "B", "notional_usd": 7, "target_usd": 7, "needs_approval": True}]}
    assert model.plan_summary(plan) == "Meowth would sell $5.00 in 1 order and buy $7.00 in 1 order. The pot is $100.00."
    rows = model.plan_rows(plan)
    assert rows[0][2][0] == "all shares" and rows[0][5][0] == "Not a pick" and rows[1][6][0] == "Yes"
    assert model.plan_summary({"orders": []}).startswith("No orders")


@pytest.mark.parametrize("name, first, last", [
    ("This month", date(2026, 3, 1), date(2026, 3, 5)), ("Last month", date(2026, 2, 1), date(2026, 2, 28)),
    ("Last 7 days", date(2026, 2, 27), date(2026, 3, 5)), ("This year", date(2026, 1, 1), date(2026, 3, 5))])
def test_named_periods(name, first, last):
    assert model.period(name, date(2026, 3, 5)) == (first, last)


def test_a_report_covers_the_whole_local_day():
    start, end = (datetime.fromisoformat(t) for t in model.utc_bounds(date(2026, 3, 7), date(2026, 3, 9)))
    assert start.astimezone().strftime("%m-%d %H:%M") == "03-07 00:00"
    assert end.astimezone().strftime("%m-%d %H:%M:%S.%f") == "03-09 23:59:59.999999"


def test_window_memory_survives_damage_and_never_makes_folders(tmp_path):
    assert prefs.save(tmp_path, prefs.load(tmp_path)) is False and not (tmp_path / "data").exists()
    (tmp_path / "data").mkdir()
    assert prefs.save(tmp_path, {**prefs.DEFAULTS, "page": "Plan", "text_size": 130})
    assert (prefs.load(tmp_path)["page"], prefs.load(tmp_path)["text_size"]) == ("Plan", 130)
    for damage in ("", "{", "[1]", '{"page": 5, "text_size": 7, "holdings_sort": ["a"]}', "\x00\x00"):
        (tmp_path / "data" / prefs.FILE_NAME).write_text(damage, encoding="utf-8")
        assert prefs.load(tmp_path) == prefs.DEFAULTS


@pytest.mark.parametrize("info, mode, level, words", [
    ({"source": "broker", "stale": False, "note": "Warning: no rebalance: Robinhood's price history for EFA is not complete (November 2026 is "
      "missing). Nothing is traded until the history is whole."}, "live", "warn", "Robinhood's price history for EFA"),
    ({"source": "bundled", "stale": True, "note": "Warning: signal prices come from the bundled file (last month October 2026) because x."},
     "live", "warn", "Signal prices come from"),
    ({"source": "bundled", "stale": False, "note": "Warning: signal prices come from the bundled file (last month October 2026) because x."},
     "live", "info", "Signal prices come from"),
    ({"source": "bundled", "stale": True, "note": "Practice prices: bundled sample. Not live."}, "practice", "info", "Practice prices"),
])
def test_trouble_with_the_months_prices_is_never_called_all_good(info, mode, level, words):
    shot = {"ok": True, "state": {"mode": mode, "prices_info": info}}
    items = model.needs(shot)
    assert [(n.level, n.detail.startswith(words)) for n in items] == [(level, True)]
    assert model.headline(shot, items)[0].startswith("All good") == (level == "info")


def test_good_prices_say_nothing_and_an_offline_phone_is_told():
    shot = {"ok": True, "state": {"mode": "live", "phone_approvals": "on", "prices_info": {
        "source": "broker", "stale": False, "note": "Signal prices: Robinhood monthly closes through November 2026."}}}
    assert model.needs(shot) == []
    shot["state"]["phone_approvals"] = "offline"
    assert [n.title for n in model.needs(shot)] == ["Approvals by phone are offline"]


def test_an_approval_says_where_it_starts_and_ends():
    def detail(**order):
        return model.approvals({"pending_approvals": [{"id": "a", "order": {"side": "buy", "symbol": "AAA", "notional_usd": 10, "why": "monthly rebalance",
                                                                            **order}}]})[0].detail
    assert "You hold $20.00; this month's target is $30.00." in detail(current_usd=20.0, target_usd=30.0)
    assert "You hold none yet; this month's target is $30.00." in detail(current_usd=0, target_usd=30.0)
    assert "target is none, so all of it would go." in detail(current_usd=20.0, target_usd=0.0)
    assert "You hold" not in detail() and "You hold" not in detail(current_usd=True, target_usd="x")


def test_what_a_fall_would_cost_is_plain_arithmetic():
    state = {"equity_usd": 1000.0, "positions": {"AAA": {"quantity": 2, "cost_basis_usd": 100, "avg_cost": 50}, "BBB": {"quantity": 1, "cost_basis_usd": 300, "avg_cost": 300}},
             "prices": {"AAA": 100.0, "BBB": 600.0}}
    rows = model.falls(state)
    assert rows[0] == ("Everything held falls 10%", "-$80.00  (-8.0%)", "$920.00") and rows[1][2] == "$840.00"  # 800 held, 200 in cash
    assert rows[3] == ("Only BBB, the largest, loses half", "-$300.00  (-30.0%)", "$700.00")
    for nothing in ({}, {"equity_usd": 100.0, "positions": {}}, {"equity_usd": 0.0, "positions": state["positions"]}):
        assert model.falls(nothing) == []


def test_the_crisis_figure_is_the_one_in_the_history_that_ships():
    from meowth.desk import history, record

    drop, top, bottom = record.worst_drop(history.growth(history.replay(0.0).market))
    assert abs(-drop - model.CRISIS) < 0.005 and (top.year, bottom.year) == (2007, 2009)
