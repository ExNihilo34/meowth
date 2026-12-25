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
