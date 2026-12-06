"""Acceptance tests for meowth.strategy: momentum_trend_targets (R1, R2) and blend_with_core (R30)."""
import math
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meowth.strategy import blend_with_core, momentum_trend_targets  # noqa: E402


def rising(pct, n=13, base=100.0):
    """n closes: flat at `base`, then one final close `pct` above it.

    Every look-back return (1, 3, 6, 12 months) equals `pct`, so the score is `pct`.
    A positive pct puts the last close above any moving average of the series.
    """
    return [base] * (n - 1) + [base * (1.0 + pct)]


def only_horizon(months, ret, last=100.0):
    """13 closes whose return is `ret` on exactly one look-back horizon and 0 on the others.

    Score is therefore ret / 4. One non-anchor close is lowered so the last close sits
    strictly above the 10-month average (the symbol is in an uptrend).
    """
    closes = [last] * 13
    closes[10] = last * 0.9  # index 10 is not used by any of the four returns
    closes[12 - months] = last / (1.0 + ret)
    return closes


def test_r1_top_three_in_uptrend_get_equal_weights():
    """R1: the three best-scoring symbols in an uptrend each get weight 1/3."""
    closes = {
        "AAA": rising(0.10),
        "BBB": rising(0.50),
        "CCC": rising(0.30),
        "DDD": rising(0.40),
        "EEE": rising(0.20),
    }
    result = momentum_trend_targets(closes)
    assert set(result) == {"BBB", "DDD", "CCC", "CASH"}
    for sym in ("BBB", "DDD", "CCC"):
        assert result[sym] == pytest.approx(1.0 / 3.0, abs=1e-9)
    assert result["CASH"] == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize("months", [1, 3, 6, 12])
def test_r1_score_is_mean_of_four_returns_not_a_single_horizon(months):
    """R1: a big return on one horizon only (score 0.2) loses to 0.3 on all four horizons."""
    closes = {"ONLY": only_horizon(months, 0.8), "EVEN": rising(0.3)}
    result = momentum_trend_targets(closes, top_n=1)
    assert set(result) == {"EVEN", "CASH"}
    assert result["EVEN"] == pytest.approx(1.0, abs=1e-9)


@pytest.mark.parametrize("months", [1, 3, 6, 12])
def test_r1_score_counts_every_horizon(months):
    """R1: each of the 1, 3, 6 and 12-month returns contributes a quarter of the score."""
    closes = {"ONLY": only_horizon(months, 0.8), "EVEN": rising(0.1)}
    result = momentum_trend_targets(closes, top_n=1)
    assert set(result) == {"ONLY", "CASH"}
    assert result["ONLY"] == pytest.approx(1.0, abs=1e-9)


def test_r1_selected_symbol_below_its_average_sends_its_share_to_cash():
    """R1: a selected symbol that fails the trend filter gives its 1/top_n to CASH, not to the next symbol."""
    # TOP has the highest score (huge 12-month return) but its last close is below its 10-month mean.
    top = [10.0] + [200.0] * 11 + [150.0]
    closes = {
        "TOP": top,
        "AAA": rising(0.50),
        "BBB": rising(0.40),
        "CCC": rising(0.30),
    }
    result = momentum_trend_targets(closes, top_n=3, sma_months=10)
    assert set(result) == {"AAA", "BBB", "CASH"}
    assert result["AAA"] == pytest.approx(1.0 / 3.0, abs=1e-9)
    assert result["BBB"] == pytest.approx(1.0 / 3.0, abs=1e-9)
    assert result["CASH"] == pytest.approx(1.0 / 3.0, abs=1e-9)


def test_r1_last_close_equal_to_average_is_not_an_uptrend():
    """R1: the trend filter is strict; a last close equal to the moving average goes to CASH."""
    closes = {"FLAT": [100.0] * 13, "DOWN": rising(-0.10)}
    result = momentum_trend_targets(closes, top_n=1)
    assert set(result) == {"CASH"}
    assert result["CASH"] == pytest.approx(1.0, abs=1e-9)


def test_r1_ties_are_broken_by_symbol_name_ascending():
    """R1: equal scores are ranked by symbol name, ascending."""
    same = rising(0.25)
    closes = {"DDD": list(same), "BBB": list(same), "AAA": list(same), "CCC": list(same)}
    result = momentum_trend_targets(closes, top_n=2)
    assert set(result) == {"AAA", "BBB", "CASH"}
    assert result["AAA"] == pytest.approx(0.5, abs=1e-9)
    assert result["BBB"] == pytest.approx(0.5, abs=1e-9)
    assert result["CASH"] == pytest.approx(0.0, abs=1e-9)


def test_r1_selection_is_by_rank_even_when_the_score_is_negative():
    """R1: a selected symbol above its average gets its share whatever the sign of its score."""
    closes = {"NEG": [300.0] + [100.0] * 11 + [110.0]}  # score < 0, last close above the 10-month mean
    result = momentum_trend_targets(closes, top_n=1)
    assert set(result) == {"NEG", "CASH"}
    assert result["NEG"] == pytest.approx(1.0, abs=1e-9)


def test_r1_fewer_rankable_symbols_than_top_n_leaves_the_rest_in_cash():
    """R1: when fewer than top_n symbols can be ranked the missing shares go to CASH."""
    result = momentum_trend_targets({"ONE": rising(0.2)}, top_n=3)
    assert set(result) == {"ONE", "CASH"}
    assert result["ONE"] == pytest.approx(1.0 / 3.0, abs=1e-9)
    assert result["CASH"] == pytest.approx(2.0 / 3.0, abs=1e-9)


def test_r1_sma_months_controls_the_trend_filter():
    """R1: the trend filter uses the mean of the last sma_months closes."""
    closes = {"SYM": [200.0, 190.0, 180.0, 170.0, 160.0, 150.0, 140.0, 130.0, 120.0, 110.0, 100.0, 90.0, 95.0]}
    short = momentum_trend_targets(closes, top_n=1, sma_months=2)
    assert set(short) == {"SYM", "CASH"}
    assert short["SYM"] == pytest.approx(1.0, abs=1e-9)
    long = momentum_trend_targets(closes, top_n=1, sma_months=12)
    assert set(long) == {"CASH"}
    assert long["CASH"] == pytest.approx(1.0, abs=1e-9)


def test_r1_weights_are_non_negative_sum_to_one_and_include_cash():
    """R1: weights are >= 0, sum to 1.0 within 1e-9 and always include CASH."""
    closes = {
        "AAA": rising(0.50),
        "BBB": rising(-0.20),
        "CCC": rising(0.05),
        "DDD": [100.0] * 13,
    }
    for top_n in (1, 2, 3, 4, 7):
        result = momentum_trend_targets(closes, top_n=top_n)
        assert "CASH" in result
        assert all(w >= 0.0 for w in result.values())
        assert math.isclose(sum(result.values()), 1.0, abs_tol=1e-9)
        assert all(w > 0.0 for sym, w in result.items() if sym != "CASH")


@pytest.mark.parametrize(
    "kwargs",
    [{"top_n": 0}, {"top_n": -1}, {"sma_months": 1}, {"sma_months": 0}, {"sma_months": 13}],
)
def test_r1_rejects_invalid_arguments(kwargs):
    """R1: top_n < 1, sma_months < 2 and sma_months > 12 raise ValueError."""
    with pytest.raises(ValueError):
        momentum_trend_targets({"AAA": rising(0.2)}, **kwargs)


def test_r1_accepts_boundary_arguments():
    """R1: top_n = 1 and sma_months of 2 and 12 are valid."""
    closes = {"AAA": rising(0.2)}
    for sma in (2, 12):
        result = momentum_trend_targets(closes, top_n=1, sma_months=sma)
        assert result["AAA"] == pytest.approx(1.0, abs=1e-9)


def test_r2_symbol_with_twelve_closes_is_ignored():
    """R2: a symbol with fewer than 13 closes is not ranked."""
    closes = {"SHORT": rising(0.9, n=12), "OK": rising(0.1, n=13)}
    result = momentum_trend_targets(closes, top_n=1)
    assert set(result) == {"OK", "CASH"}
    assert result["OK"] == pytest.approx(1.0, abs=1e-9)


def test_r2_exactly_thirteen_closes_is_enough():
    """R2: 13 closes are enough to rank a symbol."""
    result = momentum_trend_targets({"OK": rising(0.1, n=13)}, top_n=1)
    assert result["OK"] == pytest.approx(1.0, abs=1e-9)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), 0.0, -5.0])
@pytest.mark.parametrize("position", [0, 6, 12])
def test_r2_symbol_with_bad_close_is_ignored(bad, position):
    """R2: a symbol with any non-finite or non-positive close is ignored."""
    broken = rising(0.9)
    broken[position] = bad
    closes = {"BROKEN": broken, "OK": rising(0.1)}
    result = momentum_trend_targets(closes, top_n=1)
    assert set(result) == {"OK", "CASH"}
    assert result["OK"] == pytest.approx(1.0, abs=1e-9)


def test_r2_bad_close_older_than_thirteen_months_also_disqualifies():
    """R2: 'any' bad close counts, also one in history older than the 13 closes used for scoring."""
    for bad in (float("nan"), 0.0, -3.0):
        broken = [100.0] * 10 + rising(0.9)
        broken[4] = bad
        result = momentum_trend_targets({"BROKEN": broken, "OK": rising(0.1)}, top_n=1)
        assert set(result) == {"OK", "CASH"}
        assert result["OK"] == pytest.approx(1.0, abs=1e-9)


def test_r2_ignored_symbols_do_not_take_a_top_n_slot():
    """R2: ignored symbols are left out of the ranking, so the next rankable symbols are chosen."""
    closes = {
        "BAD1": rising(0.9, n=5),
        "BAD2": [float("nan")] * 13,
        "AAA": rising(0.3),
        "BBB": rising(0.2),
        "CCC": rising(0.1),
    }
    result = momentum_trend_targets(closes, top_n=3)
    assert set(result) == {"AAA", "BBB", "CCC", "CASH"}
    assert result["CASH"] == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize(
    "closes",
    [
        {},
        {"SHORT": [100.0, 110.0, 120.0]},
        {"NAN": [float("nan")] * 13, "ZERO": [0.0] * 13, "TINY": rising(0.5, n=12)},
    ],
)
def test_r2_nothing_rankable_returns_all_cash(closes):
    """R2: when nothing is rankable the result is exactly {'CASH': 1.0}."""
    result = momentum_trend_targets(closes)
    assert set(result) == {"CASH"}
    assert result["CASH"] == pytest.approx(1.0, abs=1e-9)


def test_r30_blend_scales_every_weight_and_adds_the_core():
    """R30: every weight (CASH included) is multiplied by 1 - core_weight, then core_weight goes to core_symbol."""
    result = blend_with_core({"AAA": 0.5, "BBB": 0.25, "CASH": 0.25}, "SPY", 0.2)
    assert set(result) == {"AAA", "BBB", "SPY", "CASH"}
    assert result["AAA"] == pytest.approx(0.4, abs=1e-9)
    assert result["BBB"] == pytest.approx(0.2, abs=1e-9)
    assert result["CASH"] == pytest.approx(0.2, abs=1e-9)
    assert result["SPY"] == pytest.approx(0.2, abs=1e-9)
    assert math.isclose(sum(result.values()), 1.0, abs_tol=1e-9)


def test_r30_blend_merges_core_weight_into_an_existing_target():
    """R30: when core_symbol is already a target its scaled weight and core_weight are added together."""
    third = 1.0 / 3.0
    result = blend_with_core({"SPY": third, "QQQ": third, "CASH": third}, "SPY", 0.4)
    assert set(result) == {"SPY", "QQQ", "CASH"}
    assert result["SPY"] == pytest.approx(0.6, abs=1e-9)
    assert result["QQQ"] == pytest.approx(0.2, abs=1e-9)
    assert result["CASH"] == pytest.approx(0.2, abs=1e-9)


def test_r30_blend_with_zero_core_weight_equals_the_targets():
    """R30: core_weight 0.0 returns weights equal to targets (the core symbol is not added)."""
    targets = {"AAA": 0.5, "BBB": 0.5, "CASH": 0.0}
    result = blend_with_core(targets, "SPY", 0.0)
    assert set(result) == set(targets)
    for sym, weight in targets.items():
        assert result[sym] == pytest.approx(weight, abs=1e-9)


def test_r30_blend_with_full_core_weight_is_only_the_core():
    """R30: core_weight 1.0 returns {core_symbol: 1.0, 'CASH': 0.0}."""
    result = blend_with_core({"AAA": 0.5, "BBB": 0.25, "CASH": 0.25}, "SPY", 1.0)
    assert set(result) == {"SPY", "CASH"}
    assert result["SPY"] == pytest.approx(1.0, abs=1e-9)
    assert result["CASH"] == pytest.approx(0.0, abs=1e-9)


def test_r30_blend_does_not_modify_its_argument():
    """R30: blend_with_core is pure and returns a new mapping."""
    targets = {"AAA": 0.5, "BBB": 0.25, "CASH": 0.25}
    before = dict(targets)
    result = blend_with_core(targets, "SPY", 0.3)
    assert targets == before
    assert result is not targets


@pytest.mark.parametrize("core_weight", [-0.01, 1.01, float("nan"), float("inf"), float("-inf")])
def test_r30_blend_rejects_core_weight_outside_zero_to_one(core_weight):
    """R30: a core_weight that is not finite or outside 0.0..1.0 raises ValueError."""
    with pytest.raises(ValueError):
        blend_with_core({"AAA": 1.0, "CASH": 0.0}, "SPY", core_weight)


@pytest.mark.parametrize("core_weight", [0.0, 0.5, 1.0])
@pytest.mark.parametrize("core_symbol", ["", "CASH"])
def test_r30_blend_rejects_empty_or_cash_core_symbol(core_symbol, core_weight):
    """R30: an empty core_symbol or 'CASH' raises ValueError, whatever the core_weight."""
    with pytest.raises(ValueError):
        blend_with_core({"AAA": 1.0, "CASH": 0.0}, core_symbol, core_weight)
