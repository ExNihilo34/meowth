"""The long history: the page must show exactly what the backtest says, and say what it is not."""

from __future__ import annotations

from datetime import date

import pytest

from meowth.backtest import run_backtest
from meowth.desk import history


@pytest.mark.parametrize("core", history.CORES)
def test_the_replay_is_the_backtest(core):
    done, report = history.replay(core), run_backtest(core_weight=core)
    assert done.rule[-1][1] == pytest.approx(100 * report["final_value"])
    assert done.market[-1][1] == pytest.approx(100 * report["benchmark_final_value"])
    assert len(done.rule) == report["months"] + 1 and done.rule[0][1] == 100
    assert history.record.worst_drop(history.growth(done.rule))[0] == pytest.approx(report["max_drawdown"])


def test_the_years_multiply_to_the_whole():
    done = history.replay(0.0)
    rows = history.years(done)
    rule = market = 1.0
    for _year, a, b, _whole in rows:
        rule, market = rule * (1 + a), market * (1 + b)
    assert (100 * rule, 100 * market) == (pytest.approx(done.rule[-1][1]), pytest.approx(done.market[-1][1]))
    assert [r[0] for r in rows] == sorted((r[0] for r in rows), reverse=True)
    assert [r[0] for r in rows if not r[3]] == [2026, 2004]


def test_five_year_stretches_are_counted_by_hand():
    days = [date(2000 + n // 12, n % 12 + 1, 28) for n in range(63)]
    done = history.Long(0.0, [(d, 100.0 + n) for n, d in enumerate(days)], [(d, 100.0 + (2 * n if n != 61 else 0)) for n, d in enumerate(days)])
    assert history.five_year_wins(done) == (1, 3)


def test_the_words_say_it_is_not_the_account():
    text = history.words(history.replay(0.25), 0.1)
    for part in ("replay, not your account", "taxes not", "does not promise", "25% always in the S&P 500", "Your setting (core_weight) is 10%"):
        assert part in text
    assert "Your setting" not in history.words(history.replay(0.0), None)


def test_the_other_settings_are_real_replays_and_the_words_count_them():
    found = history.others()
    plain = run_backtest()
    mine = next(row for row in found.rows if (row.funds, row.months) == (3, 10))
    assert len(found.rows) == len(history.FUNDS) * len(history.AVERAGES) == len({(r.funds, r.months) for r in found.rows})
    assert mine.per_year == plain["cagr"] and mine.fall == plain["max_drawdown"] and found.market == plain["benchmark_cagr"]
    path = []
    run_backtest(path=path)
    half, end = len(path) // 2, len(path) - 1
    late = (path[end][1] / path[half][1]) ** (12 / (end - half)) - (path[end][2] / path[half][2]) ** (12 / (end - half))
    assert abs(mine.late - late) < 1e-12 and found.middle.isoformat() == path[half][0]
    words = history.other_words(found)
    assert "Do not pick the best line" in words
    # the honest part: with the history that ships, every version led in the first half and trailed in the second
    assert "ahead" in words and all(r.early > 0 for r in found.rows) and all(r.late < 0 for r in found.rows) and "all of them were behind" in words
    mixed = history.Others(tuple(history.Other(n, 10, 0.1, -0.2, 0.01, 0.01 if n < 3 else -0.01) for n in range(1, 6)), 0.1, -0.5, found.middle)
    assert "all of them were ahead" in history.other_words(mixed) and "2 of 5 were ahead" in history.other_words(mixed)


def test_the_page_works_them_out_once_and_survives_a_failure(opened, pump, monkeypatch):
    desk, _demo = opened()
    page = desk.pages["Performance"]
    desk.show_page("Performance")
    assert not page.others.isVisible() and not page.asked_others  # no work before anybody asks for it
    calls = []

    def broken():
        calls.append(1)
        raise ValueError("no history")

    monkeypatch.setattr(history, "others", broken)
    page.view(True)
    assert pump(lambda: "could not be worked out" in page.other_words.text())
    page.view(False)
    page.view(True)
    assert len(calls) == 1 and page.years.isVisible()
    monkeypatch.undo()
    page.asked_others = False
    page.view(True)
    assert pump(lambda: len(page.others.source.rows) == 20, 60) and "Do not pick" in page.other_words.text()
