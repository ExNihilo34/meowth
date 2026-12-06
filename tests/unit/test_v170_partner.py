"""Meowth's seat in the meeting room (1.7.0 with Zapp, 1.9.3 all agents): partner_side.py. The shared rules are
tested in test_partners_shared.py."""
import hashlib
import json
import os
from types import SimpleNamespace

import pytest

from meowth import partner_side, partners
from meowth.config import Config

DAY1 = "2026-11-02T15:00:00+00:00"       # Monday 10:00 New York
DAY1_B = "2026-11-02T15:05:00+00:00"
DEC1 = "2026-12-01T15:00:00+00:00"


@pytest.fixture(autouse=True)
def rehearsal(monkeypatch):
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")      # the shared folder of a test is never the real one


def placed(world):
    return [(o["symbol"], float(o["dollar_amount"])) for o in world.fake.placed()]


def world_of(live_world, **overrides):
    settings = dict(deposit=600.0, pot_cap_usd=600.0, max_order_usd=250.0, split_orders=True, top_n=3)
    settings.update(overrides)
    return live_world(**settings)


# ---------------------------------------------------------------- the engine: a layer on the owner's settings
def test_without_a_layer_the_owners_settings_are_used_as_they_are(live_world):
    world = world_of(live_world)
    world.engine.rebalance(DAY1)
    assert world.engine.cfg is world.cfg and world.engine.owner_cfg() is world.cfg
    assert sorted(s for s, _ in placed(world)) == ["GLD", "QQQ", "SPY"] and all(a == 200.0 for _, a in placed(world))


def test_the_layer_sets_the_rules_numbers(live_world):
    world = world_of(live_world)
    world.engine.partner_values = {"top_n": 1, "sma_months": 6}
    world.engine.rebalance(DAY1)
    assert world.engine.cfg.top_n == 1 and world.engine.cfg.sma_months == 6
    assert world.engine.owner_cfg() is world.cfg and world.cfg.top_n == 3           # the owner's own are untouched
    assert placed(world) == [("GLD", 250.0)]                                        # one fund, in pieces of at most 250


def test_size_scale_and_working_limits_only_ever_lower(live_world):
    world = world_of(live_world)
    world.engine.partner_values = {"size_scale": 0.5, "work_max_order_usd": 60.0, "work_max_orders_per_day": 2}
    world.engine.rebalance(DAY1)
    cfg = world.engine.cfg
    assert (cfg.pot_cap_usd, cfg.max_order_usd, cfg.max_orders_per_day) == (300.0, 60.0, 2)
    assert len(placed(world)) == 2 and all(a <= 60.0 for _, a in placed(world))


@pytest.mark.parametrize("layer", [{"size_scale": 4.0}, {"work_pot_usd": 1e9}, {"work_max_order_usd": 1e9},
                                   {"work_max_orders_per_day": 999}, {"size_scale": float("nan")},
                                   {"size_scale": -1}, {"work_pot_usd": "all"}])
def test_no_value_in_the_layer_can_loosen_a_limit(live_world, layer):
    world = world_of(live_world)
    world.engine.partner_values = dict(layer)
    world.engine.rebalance(DAY1)
    cfg = world.engine.cfg
    assert cfg.pot_cap_usd <= 600.0 and cfg.max_order_usd <= 250.0 and cfg.max_orders_per_day <= world.cfg.max_orders_per_day
    assert sum(a for _, a in placed(world)) <= 600.0 and all(a <= 250.0 for _, a in placed(world))


@pytest.mark.parametrize("layer", [{"top_n": 0}, {"sma_months": 40}, {"core_weight": 7.0}, {"top_n": 99},
                                   {"top_n": "many"}])
def test_an_invalid_layer_means_the_owners_settings(live_world, layer):
    world = world_of(live_world)
    world.engine.partner_values = dict(layer)
    world.engine.rebalance(DAY1)
    assert world.engine.cfg is world.cfg
    assert sorted(s for s, _ in placed(world)) == ["GLD", "QQQ", "SPY"]


def test_with_the_whole_account_as_the_pot_the_layer_still_only_lowers(live_world):
    world = world_of(live_world, pot_source="buying_power", pot_cap_usd=300.0, top_n=1, winners=("SPY",))
    world.fake.buying_power = 600.0
    world.engine.supervised_live = False
    world.engine.partner_values = {"size_scale": 0.5}
    world.engine.rebalance(DAY1)
    assert world.engine.cfg.pot_cap_usd == 300.0 and world.engine.cfg.max_order_usd == 250.0
    assert placed(world) == [("SPY", 250.0)]
    world.fake.fill()
    world.engine.rebalance(DAY1_B)
    assert sum(a for _, a in placed(world)) <= 300.0 + 0.01


def test_a_months_rebalance_is_finished_under_the_layer_it_began_with(live_world):
    world = world_of(live_world, top_n=1, winners=("SPY",))
    world.engine.rebalance(DAY1)                        # no layer when the month began
    world.engine.partner_values = {"size_scale": 0.25}  # chosen mid-month
    world.fake.fill()
    world.engine.rebalance(DAY1_B)
    assert world.engine.cfg is world.cfg and placed(world) == [("SPY", 250.0), ("SPY", 250.0)]
    world.fake.fill()
    world.engine.rebalance(DEC1)                        # the next month takes it up
    assert world.engine.cfg.pot_cap_usd == 150.0


# ---------------------------------------------------------------- knobs, desk, the talk
def engine_of(cfg):
    e = SimpleNamespace(partner_values={}, _cfg=cfg)
    e.owner_cfg = lambda: e._cfg
    e.is_dry_run = lambda: False
    return e


def test_knobs_never_reach_above_the_owners_limits():
    cfg = Config(pot_cap_usd=1200.0, max_order_usd=250.0, max_orders_per_day=7, core_weight=0.5, split_orders=True)
    e = engine_of(cfg)
    k = partner_side.knobs(e)
    assert (k["work_pot_usd"]["max"], k["work_max_order_usd"]["max"], k["work_max_orders_per_day"]["max"]) == (1200.0, 250.0, 7)
    assert all(k[n]["group"] == "limits" for n in partner_side.LIMITS)
    assert all(k[n]["group"] == "strategy" for n in partner_side.STRATEGY)
    assert (k["top_n"]["value"], k["sma_months"]["value"], k["core_weight"]["value"], k["size_scale"]["value"]) == (3, 10, 0.5, 1.0)
    e.partner_values = {"top_n": 2, "size_scale": 0.5}
    k = partner_side.knobs(e)
    assert k["top_n"]["value"] == 2 and k["size_scale"]["value"] == 0.5
    assert set(k) == set(partner_side.STRATEGY) | set(partner_side.LIMITS)
    for name in ("allowlist", "mode", "approval_threshold_usd", "hands_free_month_cap_usd", "core_symbol"):
        assert name not in k                            # never the allow-list, the mode or the approval rules
    no_core = partner_side.knobs(engine_of(Config(allowlist=("QQQ", "IWM"), core_symbol="SPY")))
    assert "core_weight" not in no_core and no_core["top_n"]["max"] == 2


class Meter:
    def __init__(self, allow=True):
        self.ok, self.recorded = allow, []

    def allow_peer(self):
        return self.ok

    def record(self, i, o):
        self.recorded.append((i, o))


def runtime_of(tmp_path, cfg=None):
    engine = engine_of(cfg or Config(pot_cap_usd=1200.0, max_order_usd=250.0, core_weight=0.5, split_orders=True))
    status = {"mode": "live", "live_paused": False, "trading_paused": "", "cash_usd": 1199.84, "invested_usd": 0.0,
              "equity_usd": 1199.84, "lifetime_income_usd": 0.0, "positions": [{"symbol": "SPY", "quantity": 1.0, "value_usd": 600.0}],
              "open_orders": [], "pending_approvals": [], "next_rebalance": "Dec 1", "next_trading_window": "Mon 9:30",
              "index_core": "50% in SPY"}
    return SimpleNamespace(engine=engine, chat_status=lambda: status, paths=SimpleNamespace(data=tmp_path))


def test_the_desk_shows_trading_facts_and_nothing_else(tmp_path):
    desk = partner_side.desk(runtime_of(tmp_path))
    text = json.dumps(desk)
    assert desk["cash_usd"] == 1199.84 and desk["jacobs_limits"]["max_order_usd"] == 250.0
    assert desk["jacobs_limits"]["pot_usd_now"] == 1200.0 and desk["buying_power_usd"] is None
    assert desk["positions"] == [{"fund": "SPY", "usd": 600.0}] and desk["next_rebalance"] == "Dec 1"
    assert "account" not in text.lower() and "key" not in text.lower() and "token" not in text.lower()


def test_a_talk_round_goes_through_the_peer_budget_and_sets_meowths_own_layer(tmp_path):
    runtime = runtime_of(tmp_path)
    answers = [json.dumps({"say": "Dat's right, I'm trimmin' da pot.", "changes": {"size_scale": 0.5, "top_n": 2,
                                                                                 "work_pot_usd": 5.0, "mode": 1},
                           "why": "Zapp's coins are all below their highs and bonds lead my ranking"})]
    seen = []

    def model(system, messages):
        seen.append((system, messages))
        return SimpleNamespace(text=answers.pop(0), input_tokens=900, output_tokens=120)

    meter, posts = Meter(), []
    side = partner_side.build(runtime, SimpleNamespace(model=model, meter=meter), posts.append)
    side.background = False
    assert str(side.folder).endswith(os.path.join("fleet_rehearsal", "partners"))       # never the real folder in a test
    partners.publish_desk(side.folder, "Zapp", {"mode": "live", "in_positions_usd": 0}, side.clock())
    side._born -= 3600                                  # Zapp has not opened for an hour: Meowth may
    side.tick()
    side.tick()
    assert runtime.engine.partner_values == {"size_scale": 0.5, "top_n": 2}
    assert meter.recorded == [(900, 120)] and len(seen) == 1 and "You are Meowth" in seen[0][0]
    assert any(p.startswith("🤝 Meowth → Zapp:") for p in posts)
    assert any(p.startswith("⚙️ Meowth changed its own settings") and "top_n 3 → 2" in p for p in posts)
    partners.set_autonomy(side.folder, "off")
    side.tick()
    assert runtime.engine.partner_values == {}


def test_no_budget_no_call_and_a_failing_model_is_counted(tmp_path):
    runtime = runtime_of(tmp_path)
    meter = Meter(allow=False)
    calls = []
    side = partner_side.build(runtime, SimpleNamespace(model=lambda s, m: calls.append(1), meter=meter), None)
    assert side._call("s", "u") is None and calls == [] and meter.recorded == []
    meter.ok = True

    def boom(system, messages):
        raise RuntimeError("x")

    side = partner_side.build(runtime, SimpleNamespace(model=boom, meter=meter), None)
    assert side._call("s", "u") is None and meter.recorded == [(0, 0)]
    assert partner_side.build(runtime, None, None)._call("s", "u") is None             # chat off: desk only


# ---------------------------------------------------------------- 1.9.3: the talk goes to #meeting_room
ROOM = "222222222222222222"


def room_side(tmp_path, answers, room_post):
    runtime = runtime_of(tmp_path)

    def model(system, messages):
        return SimpleNamespace(text=answers.pop(0), input_tokens=900, output_tokens=120)

    posts = []
    side = partner_side.build(runtime, SimpleNamespace(model=model, meter=Meter()), posts.append, room_post=room_post)
    side.background = False
    partners.publish_desk(side.folder, "Zapp", {"mode": "live"}, side.clock())
    side._born -= 3600
    return side, posts


def test_the_talk_goes_to_the_meeting_room_once_its_channel_is_known(tmp_path):
    sent = []
    side, posts = room_side(tmp_path, [json.dumps({"say": "Bonds lead my rankin', pal.", "plan": {
        "title": "Compare our worst months", "next": "Meowth lists three"}})], lambda text, channel: sent.append((channel, text)) or True)
    partners.set_room_channel(side.folder, ROOM)
    side.tick()
    side.tick()
    assert sent[0] == (ROOM, "🤝 Meowth → Zapp: Bonds lead my rankin', pal.") and sent[1][1].startswith("🗺️ New plan (#1, Meowth)")
    assert posts == []


def test_without_a_room_channel_or_when_discord_refuses_the_talk_stays_in_meowths_channel(tmp_path):
    sent = []
    side, posts = room_side(tmp_path, ['{"say": "Anyone dere?"}'], lambda text, channel: sent.append(channel) or True)
    side.tick()
    side.tick()
    assert sent == [] and posts == ["🤝 Meowth → Zapp: Anyone dere?"]            # no #meeting_room yet
    side, posts = room_side(tmp_path / "b", ['{"say": "Hello?"}'], lambda text, channel: False)
    partners.set_room_channel(side.folder, ROOM)
    side.tick()
    side.tick()
    assert posts == ["🤝 Meowth → Zapp: Hello?"]                                 # Discord is off or a dry run


def test_the_adapter_queues_room_lines_only_when_it_can_really_post(tmp_path, ledger, approvals, monkeypatch):
    from meowth.discord_adapter import DiscordAdapter, room_text

    off = DiscordAdapter(tmp_path, None, 1, 2, approvals, ledger)
    assert off.room_notify("x", ROOM) is False
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    monkeypatch.delenv("DRY_RUN", raising=False)
    on = DiscordAdapter(tmp_path, "token-value", 1, 2, approvals, ledger)
    if on.enabled:                                      # discord.py is installed here
        assert on.room_notify("🤝 Meowth → Zapp: hi @everyone\nNext: step", ROOM) is True
        channel, text = on._room_outbox.get_nowait()
        assert channel == int(ROOM) and "@everyone" not in text and text.count("\n") == 1
        for bad in ("", "general", None, True, 12.5):
            assert on.room_notify("x", bad) is False
        monkeypatch.setenv("DRY_RUN", "1")
        assert on.room_notify("x", ROOM) is False and on._room_outbox.empty()
    assert room_text("a\n\nb") == "a\nb" and room_text("") == "(nothing)"


def test_the_answer_has_room_for_advice_plans_and_notes():
    assert partner_side.ANSWER_TOKENS >= 2000


def test_the_shared_file_is_the_one_zapp_has():
    here = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "meowth", "partners.py")
    digest = hashlib.sha256(open(here, "rb").read()).hexdigest()
    assert partners.REVISION == 3 and digest == SHARED_SHA256


SHARED_SHA256 = "40dfc1c98c55d7d65bee0d7f4361c997a912a0cbf4c5125657fb83073fca0f5e"   # revision 3 (2026-11-28: Smith joined)
