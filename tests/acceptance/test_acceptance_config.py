"""Acceptance tests for meowth.config.Config and load_config (R3, R30)."""
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meowth.config import Config, load_config  # noqa: E402

DEFAULT_ALLOWLIST = ("SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "GLD", "DBC", "VNQ")
MONEY_FIELDS = ("pot_cap_usd", "max_order_usd", "approval_threshold_usd", "min_trade_usd")


def write_toml(tmp_path, text):
    path = tmp_path / "meowth.toml"
    path.write_text(text, encoding="utf-8")
    return path


def assert_defaults(cfg):
    assert cfg.mode == "practice"
    assert cfg.pot_cap_usd == 300.0
    assert cfg.max_order_usd == 150.0
    assert cfg.max_orders_per_day == 10
    assert cfg.approval_threshold_usd == 0.0
    assert tuple(cfg.allowlist) == DEFAULT_ALLOWLIST
    assert cfg.top_n == 3
    assert cfg.sma_months == 10
    assert cfg.min_trade_usd == 5.0
    assert cfg.core_symbol == "SPY"
    assert cfg.core_weight == 0.0


def test_r3_config_defaults_are_the_documented_ones():
    """R3: Config() carries the documented defaults and validates."""
    cfg = Config()
    assert_defaults(cfg)
    cfg.validate()


def test_r3_zero_caps_are_valid():
    """R3: zero is a valid value for every cap."""
    cfg = Config(
        pot_cap_usd=0.0,
        max_order_usd=0.0,
        max_orders_per_day=0,
        approval_threshold_usd=0.0,
        min_trade_usd=0.0,
    )
    cfg.validate()
    assert cfg.pot_cap_usd == 0.0
    assert cfg.max_order_usd == 0.0
    assert cfg.max_orders_per_day == 0


@pytest.mark.parametrize("field", MONEY_FIELDS)
@pytest.mark.parametrize("bad", [-0.01, -100.0, float("nan"), float("inf"), float("-inf")])
def test_r3_rejects_negative_nan_and_infinite_money_values(field, bad):
    """R3: negative, NaN and infinite money values raise ValueError."""
    with pytest.raises(ValueError):
        Config(**{field: bad}).validate()


@pytest.mark.parametrize("mode", ["paper", "demo", "", "real"])
def test_r3_rejects_unknown_modes(mode):
    """R3: a mode other than 'practice' or 'live' raises ValueError."""
    with pytest.raises(ValueError):
        Config(mode=mode).validate()


def test_r3_accepts_both_documented_modes():
    """R3: 'practice' and 'live' are the two valid modes."""
    Config(mode="practice").validate()
    Config(mode="live").validate()


def test_r3_rejects_negative_max_orders_per_day():
    """R3: max_orders_per_day below zero raises ValueError."""
    with pytest.raises(ValueError):
        Config(max_orders_per_day=-1).validate()


@pytest.mark.parametrize("allowlist", [(), ("spy",), ("SPY", "qqq")])
def test_r3_rejects_empty_or_lower_case_allowlist(allowlist):
    """R3: the allow-list must be non-empty upper-case symbols."""
    with pytest.raises(ValueError):
        Config(allowlist=allowlist).validate()


def test_r3_load_config_applies_defaults_for_missing_keys(tmp_path):
    """R3: load_config fills every missing key with the documented default."""
    cfg = load_config(write_toml(tmp_path, ""))
    assert_defaults(cfg)


def test_r3_load_config_reads_every_field(tmp_path):
    """R3: load_config reads the Config field names as top-level TOML keys."""
    text = "\n".join(
        [
            'mode = "live"',
            "pot_cap_usd = 500.5",
            "max_order_usd = 75.25",
            "max_orders_per_day = 4",
            "approval_threshold_usd = 20.0",
            'allowlist = ["SPY", "TLT", "GLD"]',
            "top_n = 2",
            "sma_months = 8",
            "min_trade_usd = 1.5",
            "",
        ]
    )
    cfg = load_config(write_toml(tmp_path, text))
    assert cfg.mode == "live"
    assert cfg.pot_cap_usd == pytest.approx(500.5)
    assert cfg.max_order_usd == pytest.approx(75.25)
    assert cfg.max_orders_per_day == 4
    assert cfg.approval_threshold_usd == pytest.approx(20.0)
    assert tuple(cfg.allowlist) == ("SPY", "TLT", "GLD")
    assert cfg.top_n == 2
    assert cfg.sma_months == 8
    assert cfg.min_trade_usd == pytest.approx(1.5)


def test_r3_load_config_accepts_zero_caps(tmp_path):
    """R3: zero caps in the TOML file are accepted."""
    cfg = load_config(write_toml(tmp_path, "pot_cap_usd = 0.0\nmax_order_usd = 0.0\nmax_orders_per_day = 0\n"))
    assert cfg.pot_cap_usd == 0.0
    assert cfg.max_order_usd == 0.0
    assert cfg.max_orders_per_day == 0


def test_r3_load_config_rejects_unknown_keys(tmp_path):
    """R3: an unknown top-level key raises ValueError."""
    with pytest.raises(ValueError):
        load_config(write_toml(tmp_path, "pot_cap_usd = 100.0\nleverage = 2\n"))


@pytest.mark.parametrize(
    "text",
    [
        'mode = "turbo"\n',
        "pot_cap_usd = -1.0\n",
        "max_order_usd = nan\n",
        "pot_cap_usd = inf\n",
        "max_orders_per_day = -3\n",
        "allowlist = []\n",
    ],
)
def test_r3_load_config_validates_the_result(tmp_path, text):
    """R3: load_config validates what it read and raises ValueError for invalid values."""
    with pytest.raises(ValueError):
        load_config(write_toml(tmp_path, text))


def test_r30_core_fields_are_the_last_two_config_fields():
    """R30: core_symbol and core_weight come after min_trade_usd, so positional construction still works."""
    cfg = Config("practice", 300.0, 150.0, 10, 0.0, DEFAULT_ALLOWLIST, 3, 10, 5.0, "TLT", 0.25)
    cfg.validate()
    assert cfg.min_trade_usd == 5.0
    assert cfg.core_symbol == "TLT"
    assert cfg.core_weight == 0.25


def test_r30_core_weight_between_zero_and_one_is_valid_when_core_is_allow_listed():
    """R30: core_weight within 0.0..1.0 validates when core_symbol is in the allow-list."""
    for weight in (0.0, 0.25, 1.0):
        cfg = Config(core_symbol="SPY", core_weight=weight)
        cfg.validate()
        assert cfg.core_weight == weight


@pytest.mark.parametrize("weight", [-0.01, 1.01, float("nan"), float("inf"), float("-inf")])
def test_r30_rejects_core_weight_not_finite_or_outside_zero_to_one(weight):
    """R30: a core_weight that is not finite or outside 0.0..1.0 raises ValueError."""
    with pytest.raises(ValueError):
        Config(core_weight=weight).validate()


def test_r30_positive_core_weight_needs_core_symbol_in_allowlist():
    """R30: with core_weight > 0 the core_symbol must be in the allow-list."""
    with pytest.raises(ValueError):
        Config(allowlist=("QQQ", "TLT"), core_symbol="SPY", core_weight=0.3).validate()


def test_r30_zero_core_weight_does_not_need_core_symbol_in_allowlist():
    """R30: the default core_weight 0.0 means no core holding, so core_symbol need not be allow-listed."""
    Config(allowlist=("QQQ", "TLT"), core_symbol="SPY", core_weight=0.0).validate()


def test_r30_load_config_accepts_core_keys(tmp_path):
    """R30: load_config accepts core_symbol and core_weight and validates them."""
    cfg = load_config(write_toml(tmp_path, 'core_symbol = "QQQ"\ncore_weight = 0.4\n'))
    assert cfg.core_symbol == "QQQ"
    assert cfg.core_weight == pytest.approx(0.4)
    with pytest.raises(ValueError):
        load_config(write_toml(tmp_path, "core_weight = 1.5\n"))
    with pytest.raises(ValueError):
        load_config(write_toml(tmp_path, 'allowlist = ["QQQ"]\ncore_symbol = "SPY"\ncore_weight = 0.5\n'))
