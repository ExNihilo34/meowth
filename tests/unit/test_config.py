import math

import pytest

from meowth.config import DEFAULT_CONFIG_TOML, Config, ensure_config, load_config


def write(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_are_valid_and_safe():
    cfg = Config()
    cfg.validate()
    assert cfg.mode == "practice" and cfg.pot_cap_usd == 300.0 and cfg.max_order_usd == 150.0
    assert cfg.approval_threshold_usd == 0.0 and cfg.core_weight == 0.0 and cfg.core_symbol == "SPY"
    with pytest.raises(Exception):
        cfg.mode = "live"  # frozen


def test_zero_caps_are_valid():
    Config(pot_cap_usd=0, max_order_usd=0.0, max_orders_per_day=0, approval_threshold_usd=0, min_trade_usd=0).validate()


@pytest.mark.parametrize("field", ["pot_cap_usd", "max_order_usd", "approval_threshold_usd", "min_trade_usd"])
@pytest.mark.parametrize("bad", [-1.0, math.nan, math.inf, -math.inf, "5", None, True])
def test_bad_money_values_are_rejected(field, bad):
    with pytest.raises(ValueError):
        Config(**{field: bad}).validate()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "paper"}, {"mode": "LIVE"}, {"max_orders_per_day": -1}, {"max_orders_per_day": 1.5},
        {"allowlist": ()}, {"allowlist": ("spy",)}, {"allowlist": ("SPY", "")}, {"allowlist": "SPY"},
        {"allowlist": ("SPY", "SPY")}, {"top_n": 0}, {"sma_months": 1}, {"sma_months": 13},
        {"core_weight": -0.1}, {"core_weight": 1.1}, {"core_weight": math.nan}, {"core_weight": math.inf},
        {"core_weight": 0.5, "core_symbol": "XYZ"}, {"core_symbol": ""}, {"core_symbol": "CASH"},
    ],
)
def test_out_of_domain_values_are_rejected(kwargs):
    with pytest.raises(ValueError):
        Config(**kwargs).validate()


def test_core_symbol_outside_allowlist_is_fine_at_zero_weight():
    Config(core_symbol="XYZ", core_weight=0.0).validate()
    Config(core_symbol="SPY", core_weight=1.0).validate()


def test_load_config_defaults_and_overrides(tmp_path):
    cfg = load_config(write(tmp_path, 'pot_cap_usd = 0\nallowlist = ["SPY", "TLT"]\ncore_weight = 0.25\n'))
    assert cfg.pot_cap_usd == 0.0 and cfg.allowlist == ("SPY", "TLT") and cfg.core_weight == 0.25
    assert cfg.max_order_usd == 150.0 and cfg.mode == "practice"
    assert load_config(write(tmp_path, "")) == Config()


@pytest.mark.parametrize(
    "text",
    ['surprise = 1\n', 'mode = "turbo"\n', "pot_cap_usd = -5\n", "pot_cap_usd = nan\n", "max_order_usd = inf\n",
     'pot_cap_usd = "300"\n', "allowlist = \"SPY\"\n", "[mode]\nx = 1\n", "core_weight = 2\n", "not toml ==="],
)
def test_load_config_rejects(tmp_path, text):
    with pytest.raises(ValueError):
        load_config(write(tmp_path, text))


def test_shipped_config_matches_defaults_and_is_created_once(tmp_path):
    path = tmp_path / "home" / "config.toml"
    assert ensure_config(path) is True
    assert load_config(path) == Config()
    path.write_text("pot_cap_usd = 10\n", encoding="utf-8")
    assert ensure_config(path) is False and load_config(path).pot_cap_usd == 10
    assert "core_weight = 0.0" in DEFAULT_CONFIG_TOML and "0.0 = none" in DEFAULT_CONFIG_TOML
