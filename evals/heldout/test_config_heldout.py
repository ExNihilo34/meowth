"""Held-out tests for meowth.config (R3, R30): boundaries, TOML edge cases and the core fields."""
import os
import sys

import pytest

_ROOT = os.environ.get("MEOWTH_PROJECT_ROOT")
if _ROOT and _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from meowth.config import Config, load_config  # noqa: E402

DEFAULT_ALLOWLIST = ("SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "GLD", "DBC", "VNQ")
MONEY_FIELDS = ("pot_cap_usd", "max_order_usd", "approval_threshold_usd", "min_trade_usd")


def toml_file(tmp_path, text, name="settings.toml"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_r3_config_is_frozen():
    """R3: Config is a frozen dataclass; a value cannot be changed after creation."""
    cfg = Config()
    for field, value in (("pot_cap_usd", 1e9), ("mode", "live"), ("allowlist", ("TSLA",)), ("max_orders_per_day", 999)):
        with pytest.raises(AttributeError):
            setattr(cfg, field, value)
    assert cfg.pot_cap_usd == 300.0
    assert cfg.mode == "practice"
    assert tuple(cfg.allowlist) == DEFAULT_ALLOWLIST


def test_r3_each_zero_cap_is_valid_on_its_own():
    """R3: every cap may be zero, one at a time, with the other values at their defaults."""
    for field in MONEY_FIELDS:
        cfg = Config(**{field: 0.0})
        cfg.validate()
        assert getattr(cfg, field) == 0.0
    Config(max_orders_per_day=0).validate()


def test_r3_small_and_large_finite_values_are_valid():
    """R3: any finite value >= 0 is accepted for the money fields."""
    Config(pot_cap_usd=0.01, max_order_usd=0.01, approval_threshold_usd=0.01, min_trade_usd=0.01).validate()
    Config(pot_cap_usd=1e9, max_order_usd=1e9, approval_threshold_usd=1e9, min_trade_usd=1e3).validate()


@pytest.mark.parametrize("field", MONEY_FIELDS)
@pytest.mark.parametrize("bad", [-1e-9, -300.0, float("nan"), float("inf"), float("-inf")])
def test_r3_bad_money_value_is_rejected_for_each_field(field, bad):
    """R3: each money field rejects negative, NaN and infinite values."""
    with pytest.raises(ValueError):
        Config(**{field: bad}).validate()


@pytest.mark.parametrize("mode", ["Paper", "sandbox", "backtest", "live!", "prod"])
def test_r3_other_mode_strings_are_rejected(mode):
    """R3: only 'practice' and 'live' are modes."""
    with pytest.raises(ValueError):
        Config(mode=mode).validate()


@pytest.mark.parametrize("allowlist", [(), ("Spy",), ("SPY", "Qqq", "TLT"), ("gld",)])
def test_r3_allowlist_must_be_non_empty_upper_case(allowlist):
    """R3: an empty allow-list or one with a symbol that is not upper case is rejected."""
    with pytest.raises(ValueError):
        Config(allowlist=allowlist).validate()


def test_r3_single_symbol_allowlist_is_valid():
    """R3: one upper-case symbol is a valid allow-list."""
    cfg = Config(allowlist=("TLT",))
    cfg.validate()
    assert tuple(cfg.allowlist) == ("TLT",)


@pytest.mark.parametrize("count", [-1, -10])
def test_r3_negative_order_count_is_rejected(count):
    """R3: max_orders_per_day must be >= 0."""
    with pytest.raises(ValueError):
        Config(max_orders_per_day=count).validate()


def test_r3_load_config_accepts_a_string_path_and_partial_file(tmp_path):
    """R3: load_config takes a str path; keys that are absent keep their defaults."""
    path = toml_file(tmp_path, "pot_cap_usd = 120\nmax_order_usd = 60\n# a comment\n")
    cfg = load_config(str(path))
    assert isinstance(cfg, Config)
    assert cfg.pot_cap_usd == 120
    assert cfg.max_order_usd == 60
    assert cfg.mode == "practice"
    assert cfg.max_orders_per_day == 10
    assert cfg.approval_threshold_usd == 0.0
    assert tuple(cfg.allowlist) == DEFAULT_ALLOWLIST
    assert cfg.top_n == 3
    assert cfg.sma_months == 10
    assert cfg.min_trade_usd == 5.0
    assert cfg.core_symbol == "SPY"
    assert cfg.core_weight == 0.0


def test_r3_load_config_reads_allowlist_array(tmp_path):
    """R3: the allow-list is read from a TOML array and keeps its order."""
    cfg = load_config(toml_file(tmp_path, 'allowlist = ["VNQ", "DBC", "SPY", "IEF"]\n'))
    assert tuple(cfg.allowlist) == ("VNQ", "DBC", "SPY", "IEF")


@pytest.mark.parametrize(
    "text",
    [
        "pot_cap = 100.0\n",
        "POT_CAP_USD = 100.0\n",
        'broker = "robinhood"\n',
        "max_order_usd = 10.0\n\n[risk]\nlimit = 5\n",
        "pot_cap_usd = 100.0\nallow_list = []\n",
        'api_key = "abc"\n',
    ],
)
def test_r3_load_config_rejects_every_unknown_key(tmp_path, text):
    """R3: misspelt, differently cased or extra keys (also a table) raise ValueError."""
    with pytest.raises(ValueError):
        load_config(toml_file(tmp_path, text))


@pytest.mark.parametrize("field", MONEY_FIELDS)
@pytest.mark.parametrize("literal", ["-0.5", "nan", "inf", "-inf"])
def test_r3_load_config_rejects_bad_money_values(tmp_path, field, literal):
    """R3: negative, NaN and infinite money values in the file raise ValueError."""
    with pytest.raises(ValueError):
        load_config(toml_file(tmp_path, "%s = %s\n" % (field, literal)))


@pytest.mark.parametrize(
    "text",
    ['mode = "LIVE-ISH"\n', 'mode = ""\n', 'allowlist = ["spy"]\n', "max_orders_per_day = -1\n"],
)
def test_r3_load_config_rejects_invalid_values(tmp_path, text):
    """R3: unknown modes, lower-case symbols and a negative order count in the file raise ValueError."""
    with pytest.raises(ValueError):
        load_config(toml_file(tmp_path, text))


def test_r3_load_config_zero_values(tmp_path):
    """R3: a file with every cap at zero loads and validates."""
    text = "pot_cap_usd = 0\nmax_order_usd = 0\nmax_orders_per_day = 0\napproval_threshold_usd = 0\nmin_trade_usd = 0\n"
    cfg = load_config(toml_file(tmp_path, text))
    assert cfg.pot_cap_usd == 0
    assert cfg.max_order_usd == 0
    assert cfg.max_orders_per_day == 0
    assert cfg.min_trade_usd == 0


# ------------------------------------------------------------------- core fields (R30)


def test_r30_core_fields_come_last_and_default_to_spy_and_zero():
    """R30: core_symbol and core_weight are the last two Config fields, defaulting to 'SPY' and 0.0."""
    cfg = Config("practice", 300.0, 150.0, 10, 0.0, DEFAULT_ALLOWLIST, 3, 10, 5.0, "QQQ", 0.5)
    cfg.validate()
    assert cfg.core_symbol == "QQQ"
    assert cfg.core_weight == 0.5
    default = Config()
    assert (default.core_symbol, default.core_weight) == ("SPY", 0.0)


@pytest.mark.parametrize("weight", [0.0, 1e-6, 0.5, 0.999999, 1.0])
def test_r30_core_weight_boundaries_are_valid(weight):
    """R30: every finite core_weight from 0.0 to 1.0 inclusive validates for an allow-listed core."""
    Config(core_symbol="TLT", core_weight=weight).validate()


@pytest.mark.parametrize("weight", [-1e-6, 1.000001, 5.0, -3.0, float("nan"), float("inf"), float("-inf")])
def test_r30_core_weight_outside_the_range_is_rejected(weight):
    """R30: core_weight below 0, above 1 or not finite raises ValueError."""
    with pytest.raises(ValueError):
        Config(core_symbol="SPY", core_weight=weight).validate()


@pytest.mark.parametrize("weight", [1e-6, 0.5, 1.0])
@pytest.mark.parametrize("core", ["SHY", "TSLA", "spy", ""])
def test_r30_core_symbol_outside_allowlist_is_rejected_for_any_positive_weight(core, weight):
    """R30: with core_weight > 0 a core_symbol that is not in the allow-list raises ValueError."""
    with pytest.raises(ValueError):
        Config(core_symbol=core, core_weight=weight).validate()


def test_r30_core_symbol_is_free_while_core_weight_is_zero():
    """R30: with core_weight 0.0 a core_symbol outside the allow-list is not an error."""
    Config(allowlist=("TLT", "GLD"), core_symbol="SHY", core_weight=0.0).validate()


def test_r30_load_config_core_keys_and_defaults(tmp_path):
    """R30: load_config reads core_symbol and core_weight; a file without them gets 'SPY' and 0.0."""
    cfg = load_config(toml_file(tmp_path, 'allowlist = ["TLT", "GLD"]\ncore_symbol = "GLD"\ncore_weight = 1.0\n'))
    assert cfg.core_symbol == "GLD"
    assert cfg.core_weight == 1.0
    plain = load_config(toml_file(tmp_path, 'allowlist = ["TLT", "GLD"]\n', name="plain.toml"))
    assert plain.core_symbol == "SPY"
    assert plain.core_weight == 0.0


@pytest.mark.parametrize(
    "text",
    [
        "core_weight = -0.1\n",
        "core_weight = 1.1\n",
        "core_weight = nan\n",
        "core_weight = inf\n",
        'core_symbol = "SHY"\ncore_weight = 0.2\n',
        'allowlist = ["TLT", "GLD"]\ncore_weight = 0.2\n',
        "core_wieght = 0.2\n",
    ],
)
def test_r30_load_config_rejects_invalid_core_settings(tmp_path, text):
    """R30: the file is validated: bad core_weight, a core outside the allow-list or a misspelt key raise."""
    with pytest.raises(ValueError):
        load_config(toml_file(tmp_path, text))
