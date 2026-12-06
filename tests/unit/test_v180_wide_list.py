"""1.8.0 (owner's words of 2026-11-25: "all of them, as well as the capability to trade individual stocks"):
the momentum-and-trend rule on a wide list (sector, international, Bitcoin, inverse and leveraged funds, single
stocks) with a cap per group. With no group set, everything is exactly as in 1.7."""
import dataclasses

import pytest

from meowth.config import Config, load_config
from meowth.strategy import momentum_trend_targets, wide_targets

try:  # works with every pytest import mode
    from .conftest import default_closes, falling, rising
except ImportError:
    from conftest import default_closes, falling, rising


def closes():
    # strongest first: L3 (a 3x fund), L2 (its 2x), IDX (the index), STK1, STK2, BTC, PLAIN1, PLAIN2
    return {
        "L3": rising(50, step=0.09), "L2": rising(60, step=0.08), "IDX": rising(100, step=0.07),
        "STK1": rising(30, step=0.06), "STK2": rising(40, step=0.05), "BTC": rising(70, step=0.04),
        "PLAIN1": rising(20, step=0.03), "PLAIN2": rising(10, step=0.02), "WEAK": falling(10),
    }


GROUPS = {"L3": ["leveraged"], "L2": ["leveraged"], "STK1": ["stocks"], "STK2": ["stocks"], "BTC": ["crypto"]}
FAMILIES = {"IDX": "IDX", "L2": "IDX", "L3": "IDX"}


def test_without_groups_it_is_the_old_rule():
    table = default_closes()
    for top_n in (1, 2, 3, 5):
        for sma in (2, 6, 10, 12):
            assert wide_targets(table, top_n, sma) == pytest.approx(momentum_trend_targets(table, top_n, sma))
    assert wide_targets(closes(), 3, 10) == pytest.approx(momentum_trend_targets(closes(), 3, 10))


def test_weights_always_sum_to_one_and_are_never_negative():
    for caps in ({}, {"leveraged": 0.0}, {"leveraged": 0.2, "stocks": 0.3, "crypto": 0.1}, {"leveraged": 1.0}):
        targets = wide_targets(closes(), 3, 10, groups=GROUPS, group_caps=caps, families=FAMILIES)
        assert sum(targets.values()) == pytest.approx(1.0, abs=1e-9)
        assert all(weight >= 0 for weight in targets.values())


def test_a_cap_of_zero_keeps_the_group_out():
    targets = wide_targets(closes(), 3, 10, groups=GROUPS, group_caps={"leveraged": 0.0, "stocks": 0.0, "crypto": 0.0})
    assert not {"L3", "L2", "STK1", "STK2", "BTC"} & set(targets)
    assert targets["IDX"] == pytest.approx(1 / 3)


def test_group_cap_limits_the_whole_group_and_the_rest_goes_down_the_ranking():
    targets = wide_targets(closes(), 3, 10, groups=GROUPS, group_caps={"leveraged": 0.2, "stocks": 1.0, "crypto": 1.0})
    assert targets["L3"] == pytest.approx(0.2)           # capped below a full slot of 1/3
    assert targets["L3"] + targets.get("L2", 0.0) <= 0.2 + 1e-9
    assert sum(targets.values()) == pytest.approx(1.0)


def test_only_the_strongest_of_a_family_is_held():
    targets = wide_targets(closes(), 3, 10, groups=GROUPS, group_caps={"leveraged": 1.0, "stocks": 1.0, "crypto": 1.0},
                           families=FAMILIES)
    assert "L3" in targets and "L2" not in targets and "IDX" not in targets


def test_family_falls_back_to_the_plain_fund_when_leverage_is_off():
    targets = wide_targets(closes(), 3, 10, groups=GROUPS, group_caps={"leveraged": 0.0, "stocks": 1.0, "crypto": 1.0},
                           families=FAMILIES)
    assert "IDX" in targets and "L3" not in targets and "L2" not in targets


def test_one_stock_never_gets_more_than_its_own_cap():
    targets = wide_targets(closes(), 3, 10, groups=GROUPS, group_caps={"leveraged": 0.0, "stocks": 0.25, "crypto": 0.0},
                           symbol_caps={"stocks": 0.10})
    assert targets["STK1"] == pytest.approx(0.10) and targets["STK2"] == pytest.approx(0.10)
    assert targets["STK1"] + targets["STK2"] <= 0.25 + 1e-9


def test_a_leader_below_its_average_sends_its_piece_to_cash():
    table = {"A": [10.0] * 3 + [30.0] * 9 + [12.0], "B": rising(10, step=0.01)}
    targets = wide_targets(table, 2, 10, groups={"A": ["leveraged"]}, group_caps={"leveraged": 0.5})
    assert "A" not in targets and targets["CASH"] == pytest.approx(0.5) and targets["B"] == pytest.approx(0.5)


def test_bad_arguments_are_refused():
    with pytest.raises(ValueError):
        wide_targets(closes(), 0, 10)
    with pytest.raises(ValueError):
        wide_targets(closes(), 3, 13)
    with pytest.raises(ValueError):
        wide_targets(closes(), 3, 10, groups=GROUPS, group_caps={"leveraged": 1.5})


# ---------------------------------------------------------------- settings

def wide_cfg(**changes):
    base = dict(
        allowlist=("SPY", "QQQ", "TQQQ", "QLD", "IBIT", "BITI", "AAPL", "MSFT"),
        leveraged=("TQQQ", "QLD"), inverse=("BITI",), crypto=("IBIT", "BITI"), stocks=("AAPL", "MSFT"),
        max_leveraged_weight=0.34, max_inverse_weight=0.1, max_crypto_weight=0.2, max_stocks_weight=0.34,
        max_weight_per_stock=0.1, families=(("QQQ", "QLD", "TQQQ"),),
    )
    base.update(changes)
    return Config(**base)


def test_default_settings_have_no_wide_rule():
    cfg = Config()
    cfg.validate()
    assert cfg.wide_rule() is None


def test_wide_settings_validate_and_describe_the_rule():
    cfg = wide_cfg()
    cfg.validate()
    rule = cfg.wide_rule()
    assert rule["groups"]["BITI"] == ["inverse", "crypto"]
    assert rule["group_caps"] == {"leveraged": 0.34, "inverse": 0.1, "crypto": 0.2, "stocks": 0.34}
    assert rule["symbol_caps"] == {"stocks": 0.1}
    assert rule["families"]["TQQQ"] == rule["families"]["QQQ"] == "QQQ"


@pytest.mark.parametrize("changes", [
    {"leveraged": ("TQQQ", "SOXL")},                      # not on the allow-list
    {"stocks": ("AAPL", "AAPL")},                         # repeated
    {"max_leveraged_weight": 1.2}, {"max_weight_per_stock": -0.1},
    {"families": (("QQQ",),)},                            # a family of one
    {"families": (("QQQ", "QLD"), ("QLD", "TQQQ"))},      # a symbol in two families
    {"families": (("QQQ", "NOPE"),)},
])
def test_wrong_wide_settings_are_refused(changes):
    with pytest.raises(ValueError):
        wide_cfg(**changes).validate()


def test_wide_settings_load_from_toml(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        'allowlist = ["SPY", "QQQ", "TQQQ", "AAPL"]\nleveraged = ["TQQQ"]\nstocks = ["AAPL"]\n'
        'max_leveraged_weight = 0.34\nmax_stocks_weight = 0.34\nmax_weight_per_stock = 0.1\n'
        'families = [["QQQ", "TQQQ"]]\n', encoding="utf-8")
    cfg = load_config(path)
    assert cfg.leveraged == ("TQQQ",) and cfg.families == (("QQQ", "TQQQ"),)
    assert cfg.wide_rule()["group_caps"]["leveraged"] == 0.34
    assert dataclasses.replace(cfg, top_n=2).wide_rule() == cfg.wide_rule()  # the month's own layer keeps the caps


# ---------------------------------------------------------------- the engine uses it

def test_engine_targets_respect_the_caps(make_engine):
    table = closes()
    cfg = Config(
        allowlist=tuple(table), leveraged=("L3", "L2"), stocks=("STK1", "STK2"), crypto=("BTC",),
        max_leveraged_weight=0.2, max_stocks_weight=0.3, max_crypto_weight=0.0, max_weight_per_stock=0.1,
        families=(("IDX", "L2", "L3"),), top_n=3,
    )
    cfg.validate()
    engine = make_engine(cfg=cfg, closes=table, prices={symbol: series[-1] for symbol, series in table.items()})
    targets = engine.target_weights()
    assert targets["L3"] == pytest.approx(0.2)
    assert "L2" not in targets and "IDX" not in targets and "BTC" not in targets
    assert targets["STK1"] == pytest.approx(0.1) and targets["STK2"] == pytest.approx(0.1)
    assert sum(targets.values()) == pytest.approx(1.0)


def test_engine_without_groups_plans_as_before(make_engine):
    engine = make_engine()
    assert engine.cfg.wide_rule() is None
    table = engine.month_end_closes()
    ranked = {symbol: table[symbol] for symbol in engine.cfg.allowlist if symbol in table}
    assert engine.target_weights() == pytest.approx(
        momentum_trend_targets(ranked, engine.cfg.top_n, engine.cfg.sma_months))
