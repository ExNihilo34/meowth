"""1.5.1: each bot uses all of its own account (basis "own_account", the default); the mix is the owner's second option.

Jacob, 2026-11-20: "if meowth's and zapp's buying power are divided by separate accounts, then the 70/30 split is
redundant. give zapp access to all buying power in the individual account and meowth all buying power in the MCP
account."
"""

from __future__ import annotations

import json
import time as real_time

import pytest

from meowth import fleet_allocation as fa
from meowth import window

NOW = 1_800_000_000.0
DAY1 = "2026-11-02T15:00:00+00:00"  # a Monday inside the trading window


def amounts(results):
    return sorted(round(float(item["notional_usd"])) for item in results if item.get("notional_usd"))


# --------------------------------------------------------------------------- the shared file, revision 2


def test_the_default_basis_is_own_account_with_no_file_and_no_ceiling(tmp_path):
    assert (fa.REVISION, fa.DEFAULT_BASIS, fa.BASES) == (2, "own_account", ("own_account", "shared_pool"))
    settings = fa.read_settings(tmp_path)
    assert settings == {"basis": "own_account", "shares": {"Meowth": 0.70, "Zapp": 0.30},
                        "ceilings_usd": {"Meowth": None, "Zapp": None}, "exists": False, "readable": True}
    for agent in fa.AGENTS:
        limit, why = fa.limit_for(agent, 1234.56, NOW, tmp_path)
        assert limit == 1234.56 and why == "$1,234.56: all of this account's own money"


def test_a_settings_file_saved_before_revision_2_means_own_account(tmp_path):
    old = {"revision": 1, "shares": {"Meowth": 0.7, "Zapp": 0.3}, "ceilings_usd": {"Meowth": None, "Zapp": 400.0}}
    (tmp_path / fa.SETTINGS_FILE).write_text(json.dumps(old), encoding="utf-8")
    settings = fa.read_settings(tmp_path)
    assert settings["readable"] is True and settings["basis"] == "own_account"
    assert fa.limit_for("Meowth", 1000.0, NOW, tmp_path)[0] == 1000.0     # not 70% of it
    assert fa.limit_for("Zapp", 1000.0, NOW, tmp_path)[0] == 400.0        # its ceiling still holds


def test_the_other_bots_report_and_the_shares_are_ignored_in_own_account(tmp_path):
    fa.write_settings({"Meowth": 0.1, "Zapp": 0.9}, {}, tmp_path)         # basis left at the default
    assert fa.publish("Zapp", 50000.0, 50000.0, "live", tmp_path, NOW - 60) is True
    limit, why = fa.limit_for("Meowth", 1000.0, NOW, tmp_path)
    assert limit == 1000.0 and "Zapp" not in why and "%" not in why
    assert fa.limit_for("Zapp", 800.0, NOW, tmp_path)[0] == 800.0
    fa.write_settings({"Meowth": 0.0, "Zapp": 0.0}, {}, tmp_path)         # even a share of zero changes nothing
    assert fa.limit_for("Meowth", 1000.0, NOW, tmp_path)[0] == 1000.0


def test_a_ceiling_applies_in_own_account(tmp_path):
    fa.write_settings({}, {"Meowth": 450.0, "Zapp": None}, tmp_path)
    limit, why = fa.limit_for("Meowth", 1000.0, NOW, tmp_path)
    assert limit == 450.0 and why == "$450.00: all of this account's own money, held to your ceiling of $450.00"
    assert fa.limit_for("Meowth", 300.0, NOW, tmp_path)[0] == 300.0       # under the ceiling: the account decides
    assert fa.limit_for("Zapp", 99999.99, NOW, tmp_path)[0] == 99999.99
    fa.write_settings({}, {"Meowth": 0, "Zapp": None}, tmp_path)
    assert fa.limit_for("Meowth", 1000.0, NOW, tmp_path)[0] == 0.0


def test_shared_pool_still_gives_the_1_5_0_numbers(tmp_path):
    fa.write_settings({"Meowth": 0.7, "Zapp": 0.3}, {}, tmp_path, basis="shared_pool")
    assert fa.read_settings(tmp_path)["basis"] == "shared_pool"
    assert fa.limit_for("Meowth", 1000.0, NOW, tmp_path) == (700.0, "$700.00: 70% of $1,000.00 (own account only)")
    assert fa.limit_for("Zapp", 1000.0, NOW, tmp_path)[0] == 300.0
    fa.publish("Zapp", 3000.0, 2500.0, "live", tmp_path, NOW - 3600)
    limit, why = fa.limit_for("Meowth", 1000.0, NOW, tmp_path)
    assert limit == 1000.0 and "with Zapp" in why and "held to this account's own $1,000.00" in why
    assert fa.limit_for("Meowth", 9000.0, NOW, tmp_path)[0] == 8400.0     # 70% of 12000


@pytest.mark.parametrize("text", ['{"basis": "everything"}', '{"basis": 1}', '{"basis": ""}', '{"basis": ["own_account"]}',
                                  '{"basis": "Own_Account"}', "not json", '{"basis": "own_account", "ceilings_usd": {"Zapp": -1}}'])
def test_an_unknown_basis_or_unreadable_file_never_raises_a_limit(tmp_path, text):
    (tmp_path / fa.SETTINGS_FILE).write_text(text, encoding="utf-8")
    assert fa.read_settings(tmp_path)["readable"] is False
    limit, why = fa.limit_for("Meowth", 1000.0, NOW, tmp_path)
    assert limit is None and "cannot be read" in why                       # the caller keeps its fixed limit


@pytest.mark.parametrize("capital", [None, "1000", float("nan"), float("inf"), -1.0, True])
def test_an_unknown_capital_still_gives_no_answer(tmp_path, capital):
    assert fa.limit_for("Meowth", capital, NOW, tmp_path)[0] is None


def test_write_settings_stores_the_basis_and_refuses_an_unknown_one(tmp_path):
    stored = fa.write_settings({}, {}, tmp_path)
    assert stored["basis"] == "own_account" and stored["revision"] == 2
    assert json.loads((tmp_path / fa.SETTINGS_FILE).read_text(encoding="utf-8"))["basis"] == "own_account"
    assert fa.write_settings({}, {}, tmp_path, basis="shared_pool")["basis"] == "shared_pool"
    for bad in ("both", "", None, 2):
        with pytest.raises(ValueError, match="basis"):
            fa.write_settings({}, {}, tmp_path, basis=bad)
    assert fa.read_settings(tmp_path)["basis"] == "shared_pool"           # a refused save changed nothing


def test_view_shows_the_basis_and_the_limit_it_gives(tmp_path):
    fa.publish("Meowth", 1000.0, 400.0, "live", tmp_path, NOW - 120)
    view = fa.view(tmp_path, NOW)
    assert view["basis"] == "own_account" and view["agents"]["Meowth"]["limit_usd"] == 1000.0
    assert view["agents"]["Zapp"]["limit_usd"] is None
    fa.write_settings({"Meowth": 0.7, "Zapp": 0.3}, {}, tmp_path, basis="shared_pool")
    view = fa.view(tmp_path, NOW)
    assert view["basis"] == "shared_pool" and view["agents"]["Meowth"]["limit_usd"] == 700.0


def test_publishing_is_unchanged(tmp_path):
    assert fa.publish("Meowth", 1000.0, 400.0, "live", tmp_path, NOW) is True
    assert fa.publish("Meowth", 1000.0, 400.0, "paper", tmp_path, NOW) is False
    state = json.loads((tmp_path / fa.STATE_FILE).read_text(encoding="utf-8"))
    assert state["agents"]["Meowth"] == {"capital_usd": 1000.0, "buying_power_usd": 400.0, "mode": "live", "ts": NOW}


# --------------------------------------------------------------------------- through the engine (stand-in broker)


def test_the_pot_is_all_of_meowths_own_account(live_world, tmp_path):
    folder = tmp_path / "fleet"
    fa.publish("Zapp", 5000.0, 5000.0, "live", folder, real_time.time())   # Zapp's money changes nothing
    world = live_world(deposit=900.0, pot_cap_usd=300.0, max_order_usd=150.0, pot_source="buying_power")
    world.engine.allocation_folder = folder
    results = world.engine.rebalance(DAY1)
    assert amounts(results) == [300, 300, 300]                              # a third of the whole 900 each
    assert all(item["status"] not in ("refused", "error") for item in results)
    status = world.engine.status()
    assert status["pot_cap_usd"] == 900.0 and status["money_limit"]["source"] == "buying_power"
    assert status["money_limit"]["explanation"] == "$900.00: all of this account's own money"
    assert status["money_limit"]["fixed_usd"] == 300.0 and world.engine.owner_cfg().pot_cap_usd == 300.0
    assert world.engine.cfg.max_order_usd == 300.0                          # as large as the largest planned holding


def test_the_owners_ceiling_binds_the_orders_in_own_account(live_world, tmp_path):
    folder = tmp_path / "fleet"
    fa.write_settings({}, {"Meowth": 450.0, "Zapp": None}, folder)
    world = live_world(deposit=900.0, pot_cap_usd=300.0, max_order_usd=150.0, pot_source="buying_power")
    world.engine.allocation_folder = folder
    assert amounts(world.engine.rebalance(DAY1)) == [150, 150, 150]
    assert world.engine.status()["pot_cap_usd"] == 450.0


def test_an_unknown_basis_places_no_order(live_world, tmp_path):
    # 1.7.3 (owner's choice): no fallback to the fixed pot in live mode; nothing is bought or sold this time.
    folder = tmp_path / "fleet"
    folder.mkdir()
    (folder / fa.SETTINGS_FILE).write_text('{"basis": "the lot"}', encoding="utf-8")
    world = live_world(deposit=900.0, pot_cap_usd=300.0, max_order_usd=150.0, pot_source="buying_power")
    world.engine.allocation_folder = folder
    assert world.engine.rebalance(DAY1) == []
    assert "nothing is bought or sold" in world.engine.last_skip


def test_fixed_source_and_practice_are_untouched(live_world, make_engine, real_orders, tmp_path):
    world = live_world(deposit=900.0, pot_cap_usd=300.0, max_order_usd=150.0)       # pot_source left at "fixed"
    world.engine.allocation_folder = tmp_path / "fleet"
    assert amounts(world.engine.rebalance(DAY1)) == [100, 100, 100]
    assert not (tmp_path / "fleet").exists()


# --------------------------------------------------------------------------- the Money page


def test_the_confirm_text_says_which_of_the_two_was_chosen():
    own = window.money_summary(70, None, 500.0)
    assert "Meowth may use ALL the money in its own account (no ceiling)" in own
    assert "Zapp may use ALL the money in its own account (at most $500.00)" in own
    assert "No mix is applied" in own and "%" not in own
    mix = window.money_summary(70, None, 500.0, window.SHARED_POOL)
    assert "Meowth may use 70%" in mix and "Zapp may use 30% (at most $500.00)" in mix and "ALL" not in mix


def test_saving_writes_the_basis_and_the_table_says_all(tmp_path):
    window.save_allocation(70, 2000.0, None, tmp_path)                      # the default choice
    stored = json.loads((tmp_path / fa.SETTINGS_FILE).read_text(encoding="utf-8"))
    assert stored["basis"] == "own_account" and stored["ceilings_usd"] == {"Meowth": 2000.0, "Zapp": None}
    assert sorted(item.name for item in tmp_path.iterdir()) == [fa.LOCK_FILE, fa.SETTINGS_FILE]
    rows = window.money_rows(window.allocation_view(tmp_path))
    assert rows[0][:3] == ("Meowth", "all", "at most $2,000.00") and rows[1][:3] == ("Zapp", "all", "no ceiling")
    window.save_allocation(65, 2000.0, None, tmp_path, window.SHARED_POOL)
    rows = window.money_rows(window.allocation_view(tmp_path))
    assert rows[0][1] == "65%" and rows[1][1] == "35%"
    assert window.money_rows(None) == []


def test_the_money_page_offers_the_two_choices_and_greys_the_mix(tmp_path):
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
        win = window.Window(home, root=root, poll=False, fleet_folder=folder)
        win.render(window.gather(win.api, budget_folder=folder))
        assert [win.basis_buttons[key].cget("text") for key in (window.OWN_ACCOUNT, window.SHARED_POOL)] == [
            "Each bot uses all of its own account", "Split one pool by a mix"]
        assert win.chosen_basis() == "own_account"                              # no file: the default
        assert str(win.mix_scale.cget("state")) == "disabled" and "No mix" in win.mix_text.cget("text")
        win.show("Money")
        asked = []
        win.ceiling_boxes["Meowth"].insert(0, "500")
        assert win._save_money(confirm=lambda text: asked.append(text) or True) is True
        assert "ALL the money in its own account (at most $500.00)" in asked[0]
        saved = fa.read_settings(folder)
        assert saved["basis"] == "own_account" and saved["ceilings_usd"] == {"Meowth": 500.0, "Zapp": None}
        win.basis.set(window.SHARED_POOL)                                       # the owner picks the mix
        win._money_texts()
        assert str(win.mix_scale.cget("state")) == "normal" and win.mix_text.cget("text").startswith("Meowth 70%")
        win.mix.set(60)
        assert win._save_money(confirm=lambda text: asked.append(text) or True) is True
        assert "Meowth may use 60%" in asked[1]
        saved = fa.read_settings(folder)
        assert saved["basis"] == "shared_pool" and saved["shares"] == {"Meowth": 0.6, "Zapp": 0.4}
        win.render(window.gather(win.api, budget_folder=folder))                # reloads what the file holds
        assert win.chosen_basis() == "shared_pool" and str(win.mix_scale.cget("state")) == "normal"
    finally:
        root.destroy()
