"""Held-out tests for meowth.strategy (R1, R2, R30): other inputs, edges and a reference comparison."""
import copy
import math
import os
import random
import sys

import pytest

_ROOT = os.environ.get("MEOWTH_PROJECT_ROOT")
if _ROOT and _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from meowth.strategy import blend_with_core, momentum_trend_targets  # noqa: E402


def reference_targets(closes, top_n=3, sma_months=10):
    """The documented rule, written out independently."""
    scored = []
    for symbol, series in closes.items():
        if len(series) < 13 or any((not math.isfinite(x)) or x <= 0 for x in series):
            continue
        last = series[-1]
        score = sum(last / series[-1 - n] - 1.0 for n in (1, 3, 6, 12)) / 4.0
        scored.append((-score, symbol))
    scored.sort()
    chosen = scored[:top_n]
    share = 1.0 / top_n
    out = {"CASH": share * (top_n - len(chosen))}
    for _, symbol in chosen:
        series = closes[symbol]
        if series[-1] > sum(series[-sma_months:]) / sma_months:
            out[symbol] = share
        else:
            out["CASH"] += share
    return out


def random_universe(seed, symbols=10, months=40):
    rng = random.Random(seed)
    universe = {}
    for index in range(symbols):
        price = rng.uniform(20.0, 400.0)
        series = []
        drift = rng.uniform(-0.02, 0.03)
        for _ in range(months):
            price *= 1.0 + drift + rng.uniform(-0.08, 0.08)
            series.append(round(price, 4))
        universe["S%02d" % index] = series
    return universe


def assert_same_weights(result, expected):
    expected = {k: v for k, v in expected.items() if k == "CASH" or v > 0}
    assert set(result) == set(expected)
    for symbol, weight in expected.items():
        assert result[symbol] == pytest.approx(weight, abs=1e-9)
    assert math.isclose(sum(result.values()), 1.0, abs_tol=1e-9)


def rising(pct, n=13, base=80.0):
    return [base] * (n - 1) + [base * (1.0 + pct)]


@pytest.mark.parametrize("seed", [3, 11, 29, 47, 101, 2026])
@pytest.mark.parametrize("top_n,sma_months", [(1, 2), (2, 6), (3, 10), (4, 12), (10, 10), (13, 3)])
def test_r1_matches_the_documented_rule_on_seeded_universes(seed, top_n, sma_months):
    """R1: scoring, ranking, trend filter and CASH rules agree with the documented rule on varied data."""
    universe = random_universe(seed)
    result = momentum_trend_targets(universe, top_n=top_n, sma_months=sma_months)
    assert_same_weights(result, reference_targets(universe, top_n, sma_months))


def test_r1_default_arguments_are_top_three_and_ten_months():
    """R1: the defaults are top_n = 3 and sma_months = 10."""
    universe = random_universe(77)
    assert_same_weights(momentum_trend_targets(universe), reference_targets(universe, 3, 10))


def test_r1_only_the_last_thirteen_closes_drive_the_result():
    """R1: older history does not change the score or the trend filter."""
    recent = random_universe(5, symbols=6, months=13)
    older = random_universe(6, symbols=6, months=30)
    long_history = {symbol: older[symbol] + recent[symbol] for symbol in recent}
    for sma in (2, 7, 12):
        short_result = momentum_trend_targets(recent, top_n=2, sma_months=sma)
        long_result = momentum_trend_targets(long_history, top_n=2, sma_months=sma)
        assert_same_weights(long_result, short_result)


def test_r1_three_way_tie_at_the_cut_picks_the_first_name():
    """R1: with three equal scores and top_n = 1 the alphabetically first symbol wins."""
    same = rising(0.15)
    closes = {"ZZ": list(same), "MM": list(same), "AB": list(same)}
    result = momentum_trend_targets(closes, top_n=1)
    assert set(result) == {"AB", "CASH"}
    assert result["AB"] == pytest.approx(1.0, abs=1e-9)


def test_r1_tie_break_ignores_insertion_order():
    """R1: the tie-break depends on the symbol name, not on dictionary order."""
    same = rising(0.15)
    forward = {name: list(same) for name in ("EEM", "EFA", "IEF", "IWM")}
    backward = {name: list(same) for name in ("IWM", "IEF", "EFA", "EEM")}
    for closes in (forward, backward):
        result = momentum_trend_targets(closes, top_n=2)
        assert set(result) == {"EEM", "EFA", "CASH"}


def test_r1_tie_only_decides_between_equal_scores():
    """R1: a better score beats an earlier name."""
    closes = {"AAA": rising(0.10), "ZZZ": rising(0.11)}
    result = momentum_trend_targets(closes, top_n=1)
    assert set(result) == {"ZZZ", "CASH"}


def test_r1_negative_score_in_an_uptrend_still_gets_its_share():
    """R1: selection is by rank only; a selected symbol above its average is held even with a negative score."""
    closes = {"NEG": [400.0] + [100.0] * 11 + [120.0]}
    result = momentum_trend_targets(closes, top_n=1)
    assert set(result) == {"NEG", "CASH"}
    assert result["NEG"] == pytest.approx(1.0, abs=1e-9)


def test_r1_top_n_larger_than_the_universe():
    """R1: with top_n = 10 and two rankable symbols each gets 0.1 and CASH gets 0.8."""
    closes = {"AAA": rising(0.2), "BBB": rising(0.1)}
    result = momentum_trend_targets(closes, top_n=10)
    assert set(result) == {"AAA", "BBB", "CASH"}
    assert result["AAA"] == pytest.approx(0.1, abs=1e-9)
    assert result["BBB"] == pytest.approx(0.1, abs=1e-9)
    assert result["CASH"] == pytest.approx(0.8, abs=1e-9)


def test_r1_sma_two_and_twelve_can_disagree():
    """R1: a symbol below its 2-month mean but above its 12-month mean passes only the 12-month filter."""
    closes = {"SYM": [50.0] * 11 + [130.0, 120.0]}
    assert set(momentum_trend_targets(closes, top_n=1, sma_months=2)) == {"CASH"}
    assert set(momentum_trend_targets(closes, top_n=1, sma_months=12)) == {"SYM", "CASH"}


def test_r1_integer_closes_are_accepted():
    """R1: closes given as whole numbers are handled like floats."""
    closes = {"INT": [100] * 12 + [125], "FLT": [100.0] * 12 + [110.0]}
    result = momentum_trend_targets(closes, top_n=1)
    assert set(result) == {"INT", "CASH"}
    assert result["INT"] == pytest.approx(1.0, abs=1e-9)


def test_r1_is_pure_and_repeatable():
    """R1: the function does not modify its input and returns the same answer every time."""
    universe = random_universe(13)
    snapshot = copy.deepcopy(universe)
    first = momentum_trend_targets(universe, top_n=3, sma_months=10)
    second = momentum_trend_targets(universe, top_n=3, sma_months=10)
    assert universe == snapshot
    assert first == second


@pytest.mark.parametrize(
    "kwargs",
    [{"top_n": 0}, {"top_n": -5}, {"sma_months": 1}, {"sma_months": -1}, {"sma_months": 13}, {"sma_months": 120}],
)
@pytest.mark.parametrize("closes", [{}, {"AAA": [100.0] * 20}])
def test_r1_invalid_arguments_raise_whatever_the_data(kwargs, closes):
    """R1: the documented invalid arguments raise ValueError even when there is nothing to rank."""
    with pytest.raises(ValueError):
        momentum_trend_targets(closes, **kwargs)


def test_r2_bad_close_in_older_history_also_disqualifies():
    """R2: 'any' non-finite or non-positive close disqualifies a symbol, also one older than 13 months."""
    for bad in (float("nan"), 0.0, -1.0, float("inf")):
        broken = [100.0] * 20 + rising(0.9)
        broken[2] = bad
        closes = {"BROKEN": broken, "FINE": rising(0.05)}
        result = momentum_trend_targets(closes, top_n=1)
        assert set(result) == {"FINE", "CASH"}, bad


@pytest.mark.parametrize("length", [0, 1, 7, 12])
def test_r2_short_histories_are_ignored(length):
    """R2: fewer than 13 closes (including an empty list) means the symbol is not ranked."""
    closes = {"SHORT": [50.0 + i for i in range(length)], "FINE": rising(0.05)}
    result = momentum_trend_targets(closes, top_n=2)
    assert set(result) == {"FINE", "CASH"}
    assert result["FINE"] == pytest.approx(0.5, abs=1e-9)
    assert result["CASH"] == pytest.approx(0.5, abs=1e-9)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), 0.0, -0.01])
def test_r2_bad_last_close_is_ignored(bad):
    """R2: a non-finite or non-positive most recent close disqualifies the symbol."""
    broken = [100.0] * 12 + [bad]
    result = momentum_trend_targets({"BROKEN": broken, "FINE": rising(0.05)}, top_n=1)
    assert set(result) == {"FINE", "CASH"}
    assert result["FINE"] == pytest.approx(1.0, abs=1e-9)


@pytest.mark.parametrize("top_n", [1, 3, 5])
def test_r2_all_cash_whatever_top_n_is(top_n):
    """R2: with nothing rankable the answer is {'CASH': 1.0} for every top_n."""
    closes = {"A": [1.0] * 12, "B": [float("nan")] * 30, "C": [], "D": [10.0] * 12 + [-10.0]}
    result = momentum_trend_targets(closes, top_n=top_n)
    assert set(result) == {"CASH"}
    assert result["CASH"] == pytest.approx(1.0, abs=1e-9)


# ------------------------------------------------------------------ blend_with_core (R30)


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
@pytest.mark.parametrize("core_weight", [0.1, 0.25, 0.5, 0.9])
def test_r30_blend_of_momentum_targets_scales_and_adds(seed, core_weight):
    """R30: blending real momentum targets scales each weight by 1 - core_weight and adds the core."""
    targets = momentum_trend_targets(random_universe(seed), top_n=3)
    core = "S00"
    result = blend_with_core(targets, core, core_weight)
    expected = {symbol: weight * (1.0 - core_weight) for symbol, weight in targets.items()}
    expected[core] = expected.get(core, 0.0) + core_weight
    expected.setdefault("CASH", 0.0)
    assert_same_weights(result, expected)


def test_r30_blend_adds_a_core_that_is_not_yet_a_target():
    """R30: a core symbol that momentum did not pick appears with exactly core_weight."""
    result = blend_with_core({"QQQ": 0.5, "GLD": 0.5, "CASH": 0.0}, "SPY", 0.3)
    assert set(result) == {"QQQ", "GLD", "SPY", "CASH"}
    assert result["SPY"] == pytest.approx(0.3, abs=1e-9)
    assert result["QQQ"] == pytest.approx(0.35, abs=1e-9)
    assert result["GLD"] == pytest.approx(0.35, abs=1e-9)
    assert result["CASH"] == pytest.approx(0.0, abs=1e-9)


def test_r30_blend_scales_the_cash_share_too():
    """R30: the CASH weight is multiplied by 1 - core_weight like every other weight."""
    result = blend_with_core({"CASH": 1.0}, "SPY", 0.3)
    assert set(result) == {"SPY", "CASH"}
    assert result["SPY"] == pytest.approx(0.3, abs=1e-9)
    assert result["CASH"] == pytest.approx(0.7, abs=1e-9)


def test_r30_blend_always_includes_cash():
    """R30: the result carries a CASH entry even when it is zero or was missing from the input."""
    result = blend_with_core({"QQQ": 1.0}, "SPY", 0.5)
    assert set(result) == {"QQQ", "SPY", "CASH"}
    assert result["CASH"] == pytest.approx(0.0, abs=1e-9)


def test_r30_blend_drops_symbols_left_with_zero_weight():
    """R30: besides CASH only symbols with weight > 0 are returned."""
    result = blend_with_core({"QQQ": 0.0, "GLD": 1.0, "CASH": 0.0}, "SPY", 0.5)
    assert set(result) == {"GLD", "SPY", "CASH"}
    full = blend_with_core({"QQQ": 0.4, "GLD": 0.6, "CASH": 0.0}, "GLD", 1.0)
    assert set(full) == {"GLD", "CASH"}
    assert full["GLD"] == pytest.approx(1.0, abs=1e-9)
    assert full["CASH"] == pytest.approx(0.0, abs=1e-9)


def test_r30_blend_boundaries_zero_and_one_are_valid():
    """R30: 0.0 and 1.0 are accepted; 0.0 returns the targets unchanged for an all-cash input too."""
    assert_same_weights(blend_with_core({"CASH": 1.0}, "SPY", 0.0), {"CASH": 1.0})
    assert_same_weights(blend_with_core({"CASH": 1.0}, "SPY", 1.0), {"SPY": 1.0, "CASH": 0.0})


def test_r30_blend_leaves_its_argument_alone():
    """R30: the input mapping is not modified, for every core_weight."""
    targets = {"QQQ": 0.25, "SPY": 0.25, "CASH": 0.5}
    before = dict(targets)
    for core_weight in (0.0, 0.4, 1.0):
        result = blend_with_core(targets, "SPY", core_weight)
        assert targets == before
        assert result is not targets


@pytest.mark.parametrize("core_weight", [-1.0, -1e-9, 1.0000001, 2.0, float("nan"), float("inf"), float("-inf")])
def test_r30_blend_rejects_invalid_core_weight(core_weight):
    """R30: core_weight outside 0.0..1.0 or not finite raises ValueError."""
    with pytest.raises(ValueError):
        blend_with_core({"QQQ": 0.5, "CASH": 0.5}, "SPY", core_weight)


@pytest.mark.parametrize("core_weight", [0.0, 0.5, 1.0])
@pytest.mark.parametrize("core_symbol", ["", "CASH"])
def test_r30_blend_rejects_empty_or_cash_core_symbol_for_every_weight(core_symbol, core_weight):
    """R30: an empty core_symbol or 'CASH' raises ValueError, also with core_weight 0.0."""
    with pytest.raises(ValueError):
        blend_with_core({"QQQ": 0.5, "CASH": 0.5}, core_symbol, core_weight)
