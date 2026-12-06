import math

import pytest

from meowth.strategy import blend_with_core, momentum_trend_targets

try:  # works with every pytest import mode
    from .conftest import falling, rising
except ImportError:
    from conftest import falling, rising


def flat(value=10.0, months=13):
    return [value] * months


def test_top_three_in_uptrend_get_equal_weights():
    closes = {"A": rising(100, step=0.05), "B": rising(50, step=0.04), "C": rising(20, step=0.03), "D": rising(5, step=0.01)}
    targets = momentum_trend_targets(closes)
    assert set(targets) == {"A", "B", "C", "CASH"}
    assert targets["CASH"] == 0.0
    assert all(targets[s] == pytest.approx(1 / 3) for s in "ABC")
    assert sum(targets.values()) == pytest.approx(1.0, abs=1e-9)


def test_score_is_mean_of_1_3_6_12_month_returns():
    series = [10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22]
    expected = (22 / 21 - 1 + 22 / 19 - 1 + 22 / 16 - 1 + 22 / 10 - 1) / 4
    from meowth.strategy import momentum_score

    assert momentum_score([float(x) for x in series]) == pytest.approx(expected)


def test_selected_symbol_below_its_average_goes_to_cash():
    spike_then_drop = [10.0] * 3 + [30.0] * 9 + [12.0]  # positive 12-month return, below its 10-month mean
    targets = momentum_trend_targets({"A": spike_then_drop}, top_n=1)
    assert targets == {"CASH": 1.0}


def test_last_close_equal_to_average_is_not_an_uptrend():
    assert momentum_trend_targets({"A": flat()}, top_n=1) == {"CASH": 1.0}


def test_fewer_rankable_than_top_n_fills_with_cash():
    targets = momentum_trend_targets({"A": rising(100)}, top_n=4)
    assert targets["A"] == pytest.approx(0.25)
    assert targets["CASH"] == pytest.approx(0.75)


def test_ties_break_by_symbol_name():
    same = rising(100)
    targets = momentum_trend_targets({"ZZZ": same, "MMM": list(same), "AAA": list(same)}, top_n=2)
    assert set(targets) == {"AAA", "MMM", "CASH"}


@pytest.mark.parametrize("bad", [math.nan, math.inf, 0.0, -1.0])
def test_unrankable_series_are_ignored(bad):
    broken = rising(100)
    broken[4] = bad
    closes = {"SHORT": rising(100, months=12), "BROKEN": broken, "TEXT": ["x"] * 13, "NONE": None}
    assert momentum_trend_targets(closes) == {"CASH": 1.0}
    assert momentum_trend_targets({}) == {"CASH": 1.0}


@pytest.mark.parametrize("kwargs", [{"top_n": 0}, {"top_n": -1}, {"sma_months": 1}, {"sma_months": 13}, {"top_n": 1.5}, {"top_n": True}])
def test_invalid_arguments_raise(kwargs):
    with pytest.raises(ValueError):
        momentum_trend_targets({"A": rising(100)}, **kwargs)


def test_falling_symbol_can_be_ranked_but_not_held():
    targets = momentum_trend_targets({"A": falling(10), "B": rising(10)}, top_n=2)
    assert targets["B"] == pytest.approx(0.5) and targets["CASH"] == pytest.approx(0.5) and "A" not in targets


# ---------------------------------------------------------------- index core


def test_blend_scales_everything_and_adds_core():
    targets = {"A": 0.5, "B": 0.25, "CASH": 0.25}
    blended = blend_with_core(targets, "SPY", 0.2)
    assert blended == pytest.approx({"A": 0.4, "B": 0.2, "SPY": 0.2, "CASH": 0.2})
    assert sum(blended.values()) == pytest.approx(1.0, abs=1e-9)
    assert targets == {"A": 0.5, "B": 0.25, "CASH": 0.25}  # argument untouched


def test_blend_merges_into_an_existing_target():
    blended = blend_with_core({"SPY": 0.5, "CASH": 0.5}, "SPY", 0.5)
    assert blended == pytest.approx({"SPY": 0.75, "CASH": 0.25})


def test_blend_zero_and_one():
    targets = {"A": 1 / 3, "B": 1 / 3, "CASH": 1 / 3}
    assert blend_with_core(targets, "SPY", 0.0) == targets
    assert blend_with_core(targets, "SPY", 1.0) == {"SPY": 1.0, "CASH": 0.0}
    assert blend_with_core({"A": 1.0}, "SPY", 0.0) == {"A": 1.0, "CASH": 0.0}


@pytest.mark.parametrize("weight", [-0.01, 1.01, math.nan, math.inf, "0.5", None, True])
def test_blend_rejects_bad_weight(weight):
    with pytest.raises(ValueError):
        blend_with_core({"CASH": 1.0}, "SPY", weight)


@pytest.mark.parametrize("symbol", ["", "CASH", None, "  "])
def test_blend_rejects_bad_core_symbol(symbol):
    with pytest.raises(ValueError):
        blend_with_core({"CASH": 1.0}, symbol, 0.5)
