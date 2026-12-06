"""1.9.4: the owner's own number of picks (top_n) is always inside the range Meowth may choose from in the
agents' meeting room. Before, the range stopped at 5 whatever the owner had set: with the owner's 8 the model was
shown "value 8, allowed 1 to 5" and "corrected" it to 5 (2026-11-26, overrides_Meowth.json)."""
from types import SimpleNamespace

import pytest

from meowth import partner_side, partners
from meowth.config import Config

WIDE = ("SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "GLD", "DBC", "VNQ", "XLE", "XLK")


@pytest.fixture(autouse=True)
def rehearsal(monkeypatch):
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")      # the shared folder of a test is never the real one


def engine_of(cfg, chosen=None):
    e = SimpleNamespace(partner_values=dict(chosen or {}), _cfg=cfg)
    e.owner_cfg = lambda: e._cfg
    e.is_dry_run = lambda: False
    return e


def top_n_knob(top_n, allowlist=WIDE, chosen=None):
    return partner_side.knobs(engine_of(Config(allowlist=allowlist, top_n=top_n), chosen))["top_n"]


@pytest.mark.parametrize("own", [1, 2, 3, 4, 5])
def test_up_to_five_the_range_is_what_it_was(own):
    knob = top_n_knob(own)
    assert (knob["min"], knob["max"], knob["value"]) == (1, 5, own)


@pytest.mark.parametrize("own", [6, 8, 12])
def test_an_owners_number_above_five_is_inside_the_range_and_is_its_top(own):
    knob = top_n_knob(own)
    assert (knob["min"], knob["max"], knob["value"]) == (1, own, own)
    assert partners.check_value(knob, own) == (own, None)             # the owner's own number is a valid choice
    assert partners.check_value(knob, own + 1)[0] is None             # nothing above the owner's number


def test_never_more_picks_than_there_are_symbols():
    assert top_n_knob(3, allowlist=("QQQ", "IWM"))["max"] == 2        # as before 1.9.4
    assert top_n_knob(8, allowlist=WIDE[:6])["max"] == 6


def test_a_choice_made_before_is_still_shown_and_still_valid():
    knob = top_n_knob(8, chosen={"top_n": 5})                           # what the room chose on 2026-11-26
    assert (knob["max"], knob["value"]) == (8, 5)
    assert partners.check_value(knob, 5) == (5, None) and partners.check_value(knob, 8) == (8, None)


def test_top_n_max_is_the_only_thing_that_changed_in_the_ranges():
    k = partner_side.knobs(engine_of(Config(allowlist=WIDE, top_n=8)))
    assert (k["sma_months"]["min"], k["sma_months"]["max"]) == (2, 12)
    assert (k["size_scale"]["min"], k["size_scale"]["max"]) == (0.25, 1.0)
    assert partner_side.TOP_N_ROOM_MAX == 5


def test_the_stored_five_counts_until_the_owner_takes_it_back_and_then_the_eight_stands(tmp_path):
    """The shared room code with the new range: the choice stored on 2026-11-26 is still in force (1.9.4 does not
    undo it by itself); taking it back empties the layer, so the owner's 8 applies (the owner types
    `!partner reset meowth`, which takes back every change; with the one change stored here a single undo does
    the same); and the owner's own 8 is a valid value instead of "outside 1 to 5"."""
    spec = partner_side.knobs(engine_of(Config(allowlist=WIDE, top_n=8)))
    settings = {"autonomy": "strategy"}
    partners.store_changes(tmp_path, "Meowth", {"top_n": 5}, {"top_n": 8}, "as stored on 2026-11-26", 1.0)
    assert partners.effective(tmp_path, "Meowth", spec, settings) == {"top_n": 5}
    assert partners.undo(tmp_path, "Meowth", 2.0) == {}
    assert partners.effective(tmp_path, "Meowth", spec, settings) == {}             # the owner's own 8 applies
    assert partners.check_changes(spec, {"top_n": 8}, "strategy") == ({}, [])     # the same number: nothing to do
    assert partners.check_changes(spec, {"top_n": 7}, "strategy") == ({"top_n": 7}, [])
    accepted, refused = partners.check_changes(spec, {"top_n": 9}, "strategy")
    assert accepted == {} and refused == ["top_n: outside 1 to 8"]
    # with the choice of 5 still stored, a wish for the owner's 8 is a valid change (before 1.9.4: "outside 1 to 5")
    chosen = partner_side.knobs(engine_of(Config(allowlist=WIDE, top_n=8), chosen={"top_n": 5}))
    assert partners.check_changes(chosen, {"top_n": 8}, "strategy") == ({"top_n": 8}, [])


@pytest.mark.parametrize("odd", [True, 8.0, "8", None, 0, -3])
def test_an_owners_number_that_is_not_a_whole_number_above_five_leaves_the_top_at_five(odd):
    """Only a real whole number above 5 widens the range; anything else leaves it as it was before 1.9.4."""
    assert partner_side.top_n_max(SimpleNamespace(top_n=odd, allowlist=WIDE)) == 5


@pytest.mark.parametrize("chosen", [6, 7, 8])
def test_a_choice_between_five_and_the_owners_eight_is_what_the_month_runs_with(chosen):
    """The engine's own step (unchanged in 1.9.4) accepts the numbers the wider range now lets through."""
    from meowth.engine import Engine

    owner = Config(allowlist=WIDE, top_n=8)
    me = SimpleNamespace(_partner_frozen={"top_n": chosen})
    me._partner_pot = lambda pot: Engine._partner_pot(me, pot)
    month = Engine._partnered(me, owner, float(owner.pot_cap_usd))
    assert month.top_n == chosen
    assert (month.sma_months, month.core_weight, month.pot_cap_usd) == (owner.sma_months, owner.core_weight, owner.pot_cap_usd)


def test_a_choice_above_the_fund_list_is_not_used_and_the_owners_settings_apply():
    from meowth.engine import Engine

    owner = Config(allowlist=WIDE[:6], top_n=3)
    me = SimpleNamespace(_partner_frozen={"top_n": 7})
    me._partner_pot = lambda pot: Engine._partner_pot(me, pot)
    assert Engine._partnered(me, owner, float(owner.pot_cap_usd)) is owner
