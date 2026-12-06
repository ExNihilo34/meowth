"""1.5.0: the pot as a share of the money really in the accounts (fleet_allocation.py), Meowth's glue, the Money page.

1.5.1: the mix tested here is no longer the default; these tests choose it (basis "shared_pool") through `pool`.
The new default, each bot using all of its own account, is tested in test_v151_own_account.py.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from meowth import fleet_allocation as fa
from meowth import fleet_budget, window
from meowth.config import Config, load_config

ROOT = Path(__file__).resolve().parents[2]
FILE_SHA256 = "96f6a47be624f9bd479d709c01af9b798795ee3f738998bd4a7c5b451b3efd78"
NOW = 1_800_000_000.0
DAY1 = "2026-11-02T15:00:00+00:00"  # a Monday inside the trading window


def pool(folder, shares=None, ceilings=None):
    """Choose the 1.5.0 mix (the owner's second option since 1.5.1) in `folder`."""
    fa.write_settings(shares or {"Meowth": 0.7, "Zapp": 0.3}, ceilings or {}, folder, basis="shared_pool")
    return folder


# --------------------------------------------------------------------------- the shared file


def test_the_file_is_the_fleets_pinned_copy():
    data = (ROOT / "meowth" / "fleet_allocation.py").read_bytes()
    assert hashlib.sha256(data).hexdigest() == FILE_SHA256
    assert b"\r\n" not in data


def test_the_mix_defaults_are_seventy_thirty_with_no_ceiling(tmp_path):
    assert fa.DEFAULT_SHARES == {"Meowth": 0.70, "Zapp": 0.30}
    settings = fa.read_settings(pool(tmp_path))
    assert settings == {"basis": "shared_pool", "shares": {"Meowth": 0.70, "Zapp": 0.30},
                        "ceilings_usd": {"Meowth": None, "Zapp": None}, "exists": True, "readable": True}
    assert fa.limit_for("Meowth", 1000.0, NOW, tmp_path)[0] == 700.0     # alone: 70% of its own account
    assert fa.limit_for("Zapp", 1000.0, NOW, tmp_path)[0] == 300.0
    assert "own account only" in fa.limit_for("Meowth", 1000.0, NOW, tmp_path)[1]


def test_a_fresh_live_report_from_the_other_bot_joins_the_pool(tmp_path):
    pool(tmp_path)
    assert fa.publish("Zapp", 3000.0, 2500.0, "live", tmp_path, NOW - 3600) is True
    limit, why = fa.limit_for("Meowth", 1000.0, NOW, tmp_path)
    assert limit == 1000.0 and "with Zapp" in why and "held to this account's own $1,000.00" in why  # 70% of 4000 = 2800
    assert fa.limit_for("Meowth", 5000.0, NOW, tmp_path)[0] == 5000.0   # 70% of 8000 = 5600, above its own 5000
    assert fa.limit_for("Meowth", 9000.0, NOW, tmp_path)[0] == 8400.0   # 70% of 12000


def test_a_stale_missing_or_non_live_report_is_left_out(tmp_path):
    pool(tmp_path)
    fa.publish("Zapp", 3000.0, 2500.0, "live", tmp_path, NOW - fa.STALE_SECONDS - 1)
    assert fa.limit_for("Meowth", 1000.0, NOW, tmp_path)[0] == 700.0
    assert fa.publish("Zapp", 3000.0, 2500.0, "paper", tmp_path, NOW) is False   # only live money is reported
    assert fa.limit_for("Meowth", 1000.0, NOW, tmp_path)[0] == 700.0
    fa.publish("Zapp", 3000.0, 2500.0, "live", tmp_path, NOW + 600)              # a report from the future
    assert fa.limit_for("Meowth", 1000.0, NOW, tmp_path)[0] == 700.0
    assert fa.publish("NineS", 1.0, 1.0, "live", tmp_path, NOW) is False
    assert fa.publish("Zapp", float("nan"), 1.0, "live", tmp_path, NOW) is False


def test_shares_over_one_are_scaled_and_out_of_range_ones_clamped(tmp_path):
    pool(tmp_path, {"Meowth": 0.9, "Zapp": 0.9})
    assert fa.read_settings(tmp_path)["shares"] == {"Meowth": 0.5, "Zapp": 0.5}
    pool(tmp_path, {"Meowth": 7, "Zapp": -3})
    assert fa.read_settings(tmp_path)["shares"] == {"Meowth": 1.0, "Zapp": 0.0}
    assert fa.limit_for("Zapp", 1000.0, NOW, tmp_path)[0] == 0.0


def test_a_ceiling_holds_the_limit_and_none_means_no_ceiling(tmp_path):
    pool(tmp_path, ceilings={"Meowth": 450.0, "Zapp": None})
    limit, why = fa.limit_for("Meowth", 1000.0, NOW, tmp_path)
    assert limit == 450.0 and "your ceiling of $450.00" in why
    assert fa.limit_for("Meowth", 500.0, NOW, tmp_path)[0] == 350.0     # under the ceiling: the share decides
    assert fa.limit_for("Zapp", 100000.0, NOW, tmp_path)[0] == 30000.0
    pool(tmp_path, ceilings={"Meowth": 0, "Zapp": None})
    assert fa.limit_for("Meowth", 1000.0, NOW, tmp_path)[0] == 0.0      # a ceiling of 0 = nothing


@pytest.mark.parametrize("text", ["not json", "[]", '{"shares": "x"}', '{"shares": {"Meowth": "0.7"}}',
                                  '{"shares": {"Meowth": true}}', '{"ceilings_usd": {"Zapp": -1}}',
                                  '{"ceilings_usd": {"Zapp": "lots"}}', '{"shares": {"Meowth": 1e999}}'])
def test_unreadable_settings_give_no_answer_so_the_fixed_limit_stays(tmp_path, text):
    (tmp_path / fa.SETTINGS_FILE).write_text(text, encoding="utf-8")
    assert fa.read_settings(tmp_path)["readable"] is False
    limit, why = fa.limit_for("Meowth", 1000.0, NOW, tmp_path)
    assert limit is None and "cannot be read" in why


@pytest.mark.parametrize("capital", [None, "1000", float("nan"), float("inf"), -1.0, True])
def test_an_unknown_capital_gives_no_answer(tmp_path, capital):
    assert fa.limit_for("Meowth", capital, NOW, tmp_path)[0] is None


def test_wrong_shapes_are_refused_when_saving(tmp_path):
    with pytest.raises(ValueError):
        fa.write_settings({"Meowth": "much"}, {}, tmp_path)
    with pytest.raises(ValueError):
        fa.write_settings({}, {"Zapp": -5}, tmp_path)
    assert not (tmp_path / fa.SETTINGS_FILE).exists()


def test_a_test_run_can_never_write_the_real_folder(monkeypatch):
    assert (fa.DEFAULT_FOLDER, fa.FOLDER_ENV) == (fleet_budget.DEFAULT_FOLDER, fleet_budget.FOLDER_ENV)  # one folder
    monkeypatch.delenv(fleet_budget.FOLDER_ENV, raising=False)
    real = Path(fleet_budget.DEFAULT_FOLDER)
    before = real.exists()
    assert fa.rehearsing() is True
    assert fa.publish("Meowth", 100.0, 100.0, "live") is False
    with pytest.raises(OSError):
        fa.write_settings({"Meowth": 0.7, "Zapp": 0.3}, {})
    with pytest.raises(OSError):
        window.save_allocation(70, None, None)
    assert real.exists() == before


def test_view_lists_both_bots_with_age_and_limit(tmp_path):
    pool(tmp_path)
    fa.publish("Meowth", 1000.0, 400.0, "live", tmp_path, NOW - 120)
    view = fa.view(tmp_path, NOW)
    assert view["readable"] is True and set(view["agents"]) == {"Meowth", "Zapp"}
    assert view["agents"]["Meowth"]["limit_usd"] == 700.0 and view["agents"]["Meowth"]["age_seconds"] == 120.0
    assert view["agents"]["Zapp"]["capital_usd"] is None and view["agents"]["Zapp"]["limit_usd"] is None


# --------------------------------------------------------------------------- Meowth's settings


def test_pot_source_is_fixed_unless_the_owner_says_otherwise(tmp_path):
    assert Config().pot_source == "fixed"
    Config(pot_source="buying_power").validate()
    with pytest.raises(ValueError, match="pot_source"):
        Config(pot_source="everything").validate()
    path = tmp_path / "config.toml"
    path.write_text('pot_source = "buying_power"\n', encoding="utf-8")
    assert load_config(path).pot_source == "buying_power"


# --------------------------------------------------------------------------- through the engine (stand-in broker)


def amounts(results):
    return sorted(round(float(item["notional_usd"])) for item in results if item.get("notional_usd"))


def test_fixed_source_is_exactly_the_old_behaviour(live_world, tmp_path):
    world = live_world(deposit=900.0, pot_cap_usd=300.0, max_order_usd=150.0)
    world.engine.allocation_folder = tmp_path / "fleet"
    results = world.engine.rebalance(DAY1)
    assert amounts(results) == [100, 100, 100]                       # a third of the fixed 300 each
    status = world.engine.status()
    assert status["pot_cap_usd"] == 300.0 and status["money_limit"]["source"] == "fixed"
    assert not (tmp_path / "fleet").exists()                         # nothing is reported or read


def test_buying_power_source_sizes_the_pot_from_the_account(live_world, tmp_path):
    world = live_world(deposit=900.0, pot_cap_usd=300.0, max_order_usd=150.0, pot_source="buying_power")
    world.engine.allocation_folder = pool(tmp_path / "fleet")
    results = world.engine.rebalance(DAY1)
    assert amounts(results) == [210, 210, 210]                       # 70% of 900 = 630, a third each
    assert all(item["status"] not in ("refused", "error") for item in results)
    status = world.engine.status()
    assert status["pot_cap_usd"] == 630.0
    assert status["money_limit"]["source"] == "buying_power" and status["money_limit"]["fixed_usd"] == 300.0
    assert "70% of $900.00" in status["money_limit"]["explanation"]
    assert world.engine.owner_cfg().pot_cap_usd == 300.0 and world.engine.owner_cfg().max_order_usd == 150.0
    assert world.engine.cfg.max_order_usd == 210.0                   # only as large as the largest planned holding
    assert fa.read_state(tmp_path / "fleet")["Meowth"]["capital_usd"] == 900.0


def test_the_owners_ceiling_binds_the_orders(live_world, tmp_path):
    folder = tmp_path / "fleet"
    pool(folder, ceilings={"Meowth": 450.0, "Zapp": None})
    world = live_world(deposit=900.0, pot_cap_usd=300.0, max_order_usd=150.0, pot_source="buying_power")
    world.engine.allocation_folder = folder
    assert amounts(world.engine.rebalance(DAY1)) == [150, 150, 150]
    assert world.engine.status()["pot_cap_usd"] == 450.0


def test_the_pot_never_exceeds_what_this_account_holds(live_world, tmp_path):
    folder = tmp_path / "fleet"
    import time as real_time

    pool(folder)
    fa.publish("Zapp", 5000.0, 5000.0, "live", folder, real_time.time())
    world = live_world(deposit=600.0, pot_cap_usd=300.0, max_order_usd=150.0, pot_source="buying_power")
    world.engine.allocation_folder = folder
    assert amounts(world.engine.rebalance(DAY1)) == [200, 200, 200]  # 70% of 5600 is 3920, but the account has 600
    assert world.engine.status()["pot_cap_usd"] == 600.0


def test_unreadable_settings_place_no_order(live_world, tmp_path):
    # 1.7.3 (owner's choice): no fallback to the fixed pot in live mode; nothing is bought or sold this time.
    folder = tmp_path / "fleet"
    folder.mkdir()
    (folder / fa.SETTINGS_FILE).write_text("garbage", encoding="utf-8")
    world = live_world(deposit=900.0, pot_cap_usd=300.0, max_order_usd=150.0, pot_source="buying_power")
    world.engine.allocation_folder = folder
    assert world.engine.rebalance(DAY1) == []
    assert "nothing is bought or sold" in world.engine.last_skip


def test_practice_mode_ignores_buying_power_source(make_engine, real_orders, tmp_path):
    cfg = Config(allowlist=("AAA", "BBB", "CCC", "DDD"), core_symbol="AAA", approval_threshold_usd=1e9,
                 pot_source="buying_power")
    engine = make_engine(cfg, deposit=900.0)
    engine.allocation_folder = tmp_path / "fleet"
    results = engine.rebalance("2026-03-02T15:30:00+00:00")
    assert amounts(results) == [100, 100, 100] and engine.status()["money_limit"]["source"] == "fixed"
    assert not (tmp_path / "fleet").exists()


def test_a_dry_run_ignores_buying_power_source(live_world, tmp_path, monkeypatch):
    world = live_world(deposit=900.0, pot_cap_usd=300.0, max_order_usd=150.0, pot_source="buying_power")
    world.engine.allocation_folder = tmp_path / "fleet"
    monkeypatch.setenv("DRY_RUN", "1")
    world.engine.rebalance(DAY1)
    assert world.engine.cfg.pot_cap_usd == 300.0 and not (tmp_path / "fleet").exists()


# --------------------------------------------------------------------------- the Money page


def test_ceiling_slider_and_box():
    assert window.ceiling_from_slider(window.NO_CEILING) is None and window.ceiling_from_slider(0) == 100.0
    assert window.slider_from_ceiling(None) == window.NO_CEILING
    assert window.ceiling_from_slider(window.slider_from_ceiling(1000.0)) == 1000.0
    assert window.ceiling_from_slider(window.slider_from_ceiling(1200.0)) == 1500.0   # the next stop up
    assert window.slider_from_ceiling(9e9) == window.NO_CEILING - 1
    assert window.parse_ceiling_box("") is None and window.parse_ceiling_box(" None ") is None
    assert window.parse_ceiling_box("$1,250.50") == 1250.5 and window.parse_ceiling_box("0") == 0.0
    for bad in ("abc", "-5", "nan", "inf"):
        with pytest.raises(ValueError):
            window.parse_ceiling_box(bad)


def test_the_confirm_text_states_the_numbers_in_plain_words():
    text = window.money_summary(70, None, 500.0, "shared_pool")
    assert "Meowth may use 70%" in text and "(no ceiling)" in text
    assert "Zapp may use 30% (at most $500.00)" in text and "OWN account" in text


def test_saving_writes_only_the_allocation_settings(tmp_path):
    window.save_allocation(65, 2000.0, None, tmp_path, "shared_pool")
    assert sorted(item.name for item in tmp_path.iterdir()) == [fa.LOCK_FILE, fa.SETTINGS_FILE]
    stored = json.loads((tmp_path / fa.SETTINGS_FILE).read_text(encoding="utf-8"))
    assert stored["shares"] == {"Meowth": 0.65, "Zapp": 0.35} and stored["ceilings_usd"] == {"Meowth": 2000.0, "Zapp": None}
    rows = window.money_rows(window.allocation_view(tmp_path))
    assert rows[0][:3] == ("Meowth", "65%", "at most $2,000.00") and rows[1][:3] == ("Zapp", "35%", "no ceiling")
    assert rows[0][3] == "no live report" and rows[0][5] == "never"


def test_the_window_still_cannot_sell_or_touch_meowths_own_settings():
    source = (ROOT / "meowth" / "window.py").read_text(encoding="utf-8")
    assert "/api/liquidate" not in source and "config.toml" not in source and "LIVE_OK" not in source
    writers = [line.strip() for line in source.splitlines()
               if any(word in line for word in (".write_text(", ".write_bytes(", " open(", "os.replace(", "atomic_write", ".unlink(", "shutil."))]
    assert writers == []                                              # the window itself writes no file ...
    assert source.count("fleet_allocation.write_settings(") == 1      # ... except through this one call


def test_age_words():
    assert [window.age_words(s) for s in (None, 10, 600, 7200, 400000)] == ["never", "just now", "10 min ago", "2 h ago", "4 days ago"]


def test_the_money_page_builds_loads_saves_and_refuses_a_bad_number(tmp_path):
    tkinter = pytest.importorskip("tkinter")
    try:
        root = tkinter.Tk()
    except tkinter.TclError:
        pytest.skip("this machine has no screen to draw on")
    try:
        root.withdraw()
        home = tmp_path / "home"
        (home / "data").mkdir(parents=True)
        folder = tmp_path / "fleet"
        pool(folder, {"Meowth": 0.6, "Zapp": 0.4}, {"Meowth": 1000.0, "Zapp": None})
        win = window.Window(home, root=root, poll=False, fleet_folder=folder)
        win.render(window.gather(win.api, budget_folder=folder))
        assert win.mix.get() == 60 and win.mix_text.cget("text").startswith("Meowth 60%")
        assert win.ceiling_boxes["Meowth"].get() == "1000" and win.ceiling_boxes["Zapp"].get() == ""
        assert win.chosen_money() == (60, 1000.0, None)
        win.show("Money")
        win.mix.set(75)
        win.ceiling_boxes["Zapp"].insert(0, "oops")
        assert win._save_money(confirm=lambda _text: True) is False       # a bad number is not saved
        assert fa.read_settings(folder)["shares"]["Meowth"] == 0.6
        win.ceiling_boxes["Zapp"].delete(0, "end")
        win.ceiling_boxes["Zapp"].insert(0, "250")
        asked = []
        assert win._save_money(confirm=lambda text: asked.append(text) or False) is False   # "no" saves nothing
        assert fa.read_settings(folder)["shares"]["Meowth"] == 0.6 and "Meowth may use 75%" in asked[0]
        assert win._save_money(confirm=lambda _text: True) is True
        saved = fa.read_settings(folder)
        assert saved["shares"] == {"Meowth": 0.75, "Zapp": 0.25} and saved["ceilings_usd"] == {"Meowth": 1000.0, "Zapp": 250.0}
    finally:
        root.destroy()
