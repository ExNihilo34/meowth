"""partners.py: the shared rules of the meeting room (the same tests run in every agent that holds the file)."""
import json
import os

import pytest

from meowth import partners as P


SPEC = {
    "speed": {"type": "int", "group": "strategy", "min": 1, "max": 10, "value": 5, "what": "how fast"},
    "mode": {"type": "choice", "group": "strategy", "choices": (0, 1, 2), "value": 0, "what": "which way"},
    "scale": {"type": "float", "group": "strategy", "min": 0.1, "max": 1.0, "value": 1.0, "what": "size"},
    "work_cap": {"type": "float", "group": "limits", "min": 0.0, "max": 250.0, "value": 250.0, "what": "order size"},
}


class Log:
    def __init__(self):
        self.lines = []

    def warning(self, text):
        self.lines.append(text)


class Side:
    """One agent with a scripted model."""

    def __init__(self, folder, agent, answers, clock, room=False, spec=None):
        self.values, self.posts, self.calls, self.answers = {}, [], [], list(answers)
        self.room_posts, self.log, self.spec = [], Log(), SPEC if spec is None else spec
        self.partner = P.Partner(agent, "voice", self.call, self.knobs, self.apply, lambda: {"cash": 100, "agent": agent},
                                 self.posts.append, folder=folder, clock=clock, background=False, log=self.log,
                                 room=self.room_posts.append if room else None)

    def call(self, system, user):
        self.calls.append((system, user))
        return self.answers.pop(0) if self.answers else None

    def knobs(self):
        return {k: dict(v, value=self.values.get(k, v["value"])) for k, v in self.spec.items()}

    def apply(self, values):
        self.values = dict(values)


@pytest.fixture
def now():
    import time
    return [time.mktime((2027, 1, 15, 6, 0, 0, 0, 0, -1))]      # 06:00 local: a whole day ahead


def two(tmp_path, now, zapp=(), meowth=()):
    clock = lambda: now[0]
    return Side(tmp_path, "Zapp", zapp, clock), Side(tmp_path, "Meowth", meowth, clock)


def step(now, *sides, seconds=400):
    now[0] += seconds
    for s in sides:
        s.partner.tick()
        s.partner.tick()            # the second round takes the finished answer in


def test_defaults_are_written_and_a_damaged_file_means_off(tmp_path):
    s = P.load_settings(tmp_path)
    assert s["autonomy"] == "strategy" and s["talk"] is True and (tmp_path / "settings.json").exists()
    (tmp_path / "settings.json").write_text("{broken")
    s = P.load_settings(tmp_path)
    assert s["autonomy"] == "off" and s["talk"] is False and s["damaged"]
    (tmp_path / "settings.json").write_text(json.dumps({"autonomy": "everything", "max_turns_per_day": 10 ** 9}))
    s = P.load_settings(tmp_path)
    assert s["autonomy"] == "off" and s["max_turns_per_day"] == 200
    assert P.set_autonomy(tmp_path, "limits")["autonomy"] == "limits" and P.load_settings(tmp_path)["autonomy"] == "limits"
    with pytest.raises(ValueError):
        P.set_autonomy(tmp_path, "root")


def test_no_folder_in_a_test_run_without_an_explicit_one(monkeypatch):
    monkeypatch.delenv(P.FOLDER_ENV, raising=False)
    monkeypatch.delenv(P.FLEET_ENV, raising=False)
    assert P.default_folder() is None
    monkeypatch.setenv(P.FLEET_ENV, "/x/fleet")
    assert str(P.default_folder()).replace("\\", "/") == "/x/fleet/partners"


def test_only_known_settings_inside_their_range_and_inside_the_freedom_level():
    ok, bad = P.check_changes(SPEC, {"speed": 7, "mode": 2, "scale": 0.5, "work_cap": 100, "rm -rf": 1, "speed2": 3},
                              "strategy")
    assert ok == {"speed": 7, "mode": 2, "scale": 0.5} and len(bad) == 3
    assert any("freedom" in b for b in bad)
    ok, bad = P.check_changes(SPEC, {"work_cap": 100.0}, "limits")
    assert ok == {"work_cap": 100.0} and not bad
    for wish in ({"speed": 11}, {"speed": 0}, {"speed": 2.5}, {"speed": "9"}, {"speed": True}, {"speed": float("nan")},
                 {"mode": 3}, {"mode": 1.5}, {"scale": 1.01}, {"work_cap": 250.01}, {"work_cap": -1}):
        ok, bad = P.check_changes(SPEC, wish, "limits")
        assert ok == {} and len(bad) == 1, wish
    assert P.check_changes(SPEC, {"speed": 5}, "strategy") == ({}, [])          # no change is no change
    for level in ("off", "propose"):
        assert P.check_changes(SPEC, {"speed": 7}, level)[0] == {}
    assert P.check_changes(SPEC, "speed=7", "limits") == ({}, [])


def test_the_layer_counts_only_while_the_owner_allows_it(tmp_path):
    P.store_changes(tmp_path, "Zapp", {"speed": 7, "work_cap": 100.0, "gone": 1}, {}, "test", 1.0)
    assert P.effective(tmp_path, "Zapp", SPEC, {"autonomy": "limits"}) == {"speed": 7, "work_cap": 100.0}
    assert P.effective(tmp_path, "Zapp", SPEC, {"autonomy": "strategy"}) == {"speed": 7}
    assert P.effective(tmp_path, "Zapp", SPEC, {"autonomy": "propose"}) == {}
    assert P.effective(tmp_path, "Zapp", SPEC, {"autonomy": "off"}) == {}
    assert P.effective(tmp_path, "Meowth", SPEC, {"autonomy": "limits"}) == {}
    # the owner lowers his own limit below what the agent chose: the agent's number no longer counts
    tighter = dict(SPEC, work_cap=dict(SPEC["work_cap"], max=50.0))
    assert P.effective(tmp_path, "Zapp", tighter, {"autonomy": "limits"}) == {"speed": 7}
    assert P.effective(None, "Zapp", SPEC, {"autonomy": "limits"}) == {}


def test_undo_takes_back_one_change_and_reset_all(tmp_path):
    P.store_changes(tmp_path, "Zapp", {"speed": 7}, {"speed": 5}, "a", 1.0)
    P.store_changes(tmp_path, "Zapp", {"mode": 1}, {"mode": 0}, "b", 2.0)
    assert P.undo(tmp_path, "Zapp", 3.0) == {"speed": 7}
    assert P.undo(tmp_path, "Zapp", 4.0) == {}
    assert P.undo(tmp_path, "Zapp", 5.0) is None
    P.store_changes(tmp_path, "Zapp", {"speed": 9, "mode": 2}, {}, "c", 6.0)
    assert P.undo(tmp_path, "Zapp", 7.0, everything=True) == {}
    assert P.undo(tmp_path, "Zapp", 8.0) == {"speed": 9, "mode": 2}             # ... and a reset can itself be undone
    P.drop_override(tmp_path, "Zapp", "mode")
    assert P.load_overrides(tmp_path, "Zapp")["values"] == {"speed": 9}
    assert len((tmp_path / "changes.jsonl").read_text().splitlines()) == 7


def test_answers_that_are_not_the_json_asked_for_change_nothing():
    assert P.parse_decision(None) is None and P.parse_decision("I think we should buy") is None
    assert P.parse_decision("[1, 2]") is None and P.parse_decision("{not json}") is None
    d = P.parse_decision('Sure!\n```json\n{"say": "hi\\nthere", "changes": [1], "why": 5, "proposal": "x"}\n```')
    assert d == {"say": "hi there", "changes": {}, "why": "", "proposal": None, "advice": None, "plan": None,
                 "remember": "", "about": {}}
    assert len(P.parse_decision(json.dumps({"say": "x" * 5000}))["say"]) == P.SAY_CHARS


def test_they_talk_in_turns_show_each_other_their_desks_and_stop_when_one_rests(tmp_path, now):
    z, m = two(tmp_path, now, zapp=['{"say": "BTC is weak here."}', '{"say": "Agreed, I hold back."}', '{"say": ""}'],
               meowth=['{"say": "Stocks are calm."}', '{"say": "Good."}'])
    step(now, z, m, seconds=10)                 # first round: desks go out; nobody has seen the other yet
    assert not (tmp_path / "talk.jsonl").exists() or P.talk_tail(tmp_path) == []
    step(now, z)                                # Zapp opens
    assert [r["from"] for r in P.talk_tail(tmp_path)] == ["Zapp"]
    assert "MEOWTH'S DESK" in z.calls[0][1] and '"agent": "Meowth"' in z.calls[0][1]
    step(now, z)                                # Zapp spoke last: it waits
    assert len(z.calls) == 1
    step(now, m)                                # Meowth answers
    step(now, z)                                # Zapp answers
    step(now, m)                                # Meowth answers
    step(now, z)                                # Zapp rests: says nothing
    assert [r["from"] for r in P.talk_tail(tmp_path)] == ["Zapp", "Meowth", "Zapp", "Meowth"]
    step(now, m)
    step(now, z)
    assert len(m.calls) == 2 and len(z.calls) == 3      # nobody talks into the silence
    assert z.posts[0].startswith("🤝 Zapp → Meowth: BTC is weak here.")
    assert "Stocks are calm." in z.calls[1][1]          # the talk so far is shown to the model


def test_a_partner_who_is_not_there_is_not_talked_to(tmp_path, now):
    z, _m = two(tmp_path, now, zapp=['{"say": "hello?"}'])
    for _ in range(5):
        step(now, z)
    assert z.calls == []
    assert P.read_desk(tmp_path, "Zapp", now[0]) is not None
    assert P.read_desk(tmp_path, "Zapp", now[0] + P.DESK_FRESH_SECONDS + 1) is None    # an old desk does not count


def test_a_change_is_checked_applied_posted_logged_and_can_be_undone(tmp_path, now):
    z, m = two(tmp_path, now, zapp=[json.dumps({"say": "Cutting size.", "changes": {"scale": 0.5, "speed": 99, "work_cap": 10},
                                               "why": "BTC fell 4% while your funds went to safety"})])
    step(now, z, m, seconds=10)
    step(now, z)
    assert z.values == {"scale": 0.5}                   # out-of-range and not-allowed wishes are left out
    assert any(p.startswith("⚙️ Zapp changed its own settings: scale 1.0 → 0.5") and "BTC fell 4%" in p for p in z.posts)
    row = json.loads((tmp_path / "changes.jsonl").read_text().splitlines()[-1])
    assert row["agent"] == "Zapp" and row["changes"] == {"scale": 0.5} and row["before"] == {"scale": 1.0}
    assert m.values == {}                               # nobody can change the partner's settings
    P.undo(tmp_path, "Zapp", now[0])
    step(now, z)
    assert z.values == {}


def test_no_reason_no_change_and_the_daily_number_of_changes_holds(tmp_path, now):
    answers = [json.dumps({"say": f"n{i}", "changes": {"speed": 6 + i % 4}, "why": "" if i == 0 else f"reason {i}"})
               for i in range(8)]
    replies = [json.dumps({"say": f"r{i}"}) for i in range(8)]
    z, m = two(tmp_path, now, zapp=answers, meowth=replies)
    step(now, z, m, seconds=10)
    for _ in range(8):
        step(now, z)
        step(now, m)
    changes = [json.loads(l) for l in (tmp_path / "changes.jsonl").read_text().splitlines()]
    assert len(changes) == P.DEFAULT_SETTINGS["max_changes_per_day"] and all(c["why"] for c in changes)
    assert len(z.calls) == 8


def test_turns_per_day_and_the_pause_between_them_hold(tmp_path, now):
    z, m = two(tmp_path, now, zapp=[json.dumps({"say": f"z{i}"}) for i in range(50)],
               meowth=[json.dumps({"say": f"m{i}"}) for i in range(50)])
    step(now, z, m, seconds=10)
    step(now, z, seconds=10)
    step(now, m, seconds=10)
    step(now, z, seconds=10)                    # too soon after Zapp's own last message
    assert len(z.calls) == 1
    for _ in range(40):
        step(now, z, seconds=301)
        step(now, m, seconds=301)
    assert len(z.calls) == P.DEFAULT_SETTINGS["max_turns_per_day"] == len(m.calls)


def test_freedom_levels_off_and_propose(tmp_path, now):
    wish = json.dumps({"say": "x", "changes": {"speed": 7}, "why": "because"})
    z, m = two(tmp_path, now, zapp=[wish, wish], meowth=['{"say": "y"}'] * 3)
    P.store_changes(tmp_path, "Zapp", {"mode": 2}, {}, "earlier", now[0])
    P.set_autonomy(tmp_path, "propose")
    step(now, z, m, seconds=10)
    step(now, z)
    assert z.values == {} and any("Not applied" in p and "speed" in p for p in z.posts)
    P.set_autonomy(tmp_path, "off")
    step(now, m)
    step(now, z)
    assert len(z.calls) == 1 and len(m.calls) == 0 and z.values == {}
    P.set_autonomy(tmp_path, "strategy")
    z.partner.tick()
    assert z.values == {"mode": 2}              # what it chose earlier counts again


def test_a_proposal_is_written_up_and_changes_nothing(tmp_path, now):
    body = "Add a volume filter to breakout_signal: " + "detail " * 30
    z, m = two(tmp_path, now, zapp=[json.dumps({"say": "", "proposal": {"title": "Volume filter!", "kind": "code", "body": body}})])
    step(now, z, m, seconds=10)
    step(now, z)
    files = list((tmp_path / "proposals").glob("*.md"))
    assert len(files) == 1 and "zapp-code-volume-filter" in files[0].name
    text = files[0].read_text()
    assert "Nothing here has been applied" in text and "volume filter" in text
    assert z.values == {} and any(p.startswith("📝 Zapp wrote up an idea") for p in z.posts)
    assert P.write_proposal(tmp_path, "Zapp", {"title": "x", "body": "short"}, now[0]) is None


def test_a_failing_model_or_a_failing_agent_never_raises_and_cannot_loop(tmp_path, now):
    z, m = two(tmp_path, now)
    z.partner._call = lambda s, u: (_ for _ in ()).throw(RuntimeError("boom"))
    step(now, z, m, seconds=10)
    for _ in range(30):                                                         # 3 hours 20 minutes
        step(now, z, m)
    state = json.loads((tmp_path / "state_Zapp.json").read_text())
    # every try was counted, and the pause doubles (15, 30, 60 minutes ...): 4 tries, not 10 in the first hour
    assert state["turns"] == state["fails"] == 4 and state["retry_after"] > now[0]
    assert sum("turn was lost: no answer came back" in line for line in z.log.lines) == 4
    z.partner._desk = lambda: 1 / 0
    z.partner.tick()                                                            # swallowed


def test_zapp_opens_and_meowth_only_when_zapp_has_not(tmp_path, now):
    z, m = two(tmp_path, now, meowth=['{"say": "Anyone home?"}'])
    step(now, z, m, seconds=10)
    step(now, m, seconds=300)
    assert m.calls == []                        # Meowth leaves the opening to Zapp for ten minutes
    z.partner.tick()                            # (Zapp's desk stays fresh; its model says nothing)
    step(now, m, seconds=400)
    assert len(m.calls) == 1 and [r["from"] for r in P.talk_tail(tmp_path)] == ["Meowth"]


def test_the_prompt_names_what_may_be_changed_and_the_owner_status_reads_plainly(tmp_path, now):
    system, user = P.build_prompt("Meowth", "voice", {"a": 1}, None, [], SPEC, {"autonomy": "strategy"}, 3, 2, now[0])
    assert "You are Meowth" in system and "are your friends and trusted partners" in system and "stock funds" in system
    assert "Meowth (YOU)" in system and "most profit that Jacob's risk limits allow" in system
    assert "- speed = 5 (1 to 10, whole number; you may change it)" in user
    assert "work_cap = 250.0 (0.0 to 250.0; the owner's (propose a change instead))" in user
    assert "NOT THERE RIGHT NOW (nothing shared): Zapp, " in user and "(nothing yet: you open)" in user
    P.store_changes(tmp_path, "Zapp", {"speed": 7}, {}, "x", now[0])
    text = P.status_text(tmp_path, now[0])
    assert "freedom: strategy" in text and "Zapp: not sharing right now; has chosen: speed=7" in text
    assert "!partner undo zapp|meowth" in text and "no #meeting_room channel is set" in text


# ---------------------------------------------------------------- revision 2: the meeting room
def test_the_room_has_seven_seats_and_every_seat_has_a_role():
    assert P.REVISION == 3 and P.AGENTS == ("Zapp", "Meowth", "Morpheus", "NineS", "Key", "Claudia", "Smith")
    assert set(P.ROLES) == set(P.AGENTS) and set(P.TRADERS) <= set(P.AGENTS)
    assert "PRETEND money" in P.ROLES["Morpheus"] and all("does not trade" in P.ROLES[a] for a in ("NineS", "Key", "Claudia"))
    assert P.others("Key") == ("Zapp", "Meowth", "Morpheus", "NineS", "Claudia", "Smith") and P.other("Zapp") == "Meowth"
    assert P.names(["A"]) == "A" and P.names(["A", "B"]) == "A & B" and P.names(("A", "B", "C")) == "A, B & C"
    with pytest.raises(ValueError):
        P.Partner("Somebody", "v", None, dict, dict, dict, print, folder="x")


def test_an_agent_without_settings_is_told_so_and_is_not_asked_for_profit(now):
    system, user = P.build_prompt("Key", "voice", {"a": 1}, {"Zapp": {"cash": 5}}, [], {}, {"autonomy": "limits"}, 3, 2, now[0])
    assert "Aim to do your own job for Jacob better" in system and "most profit" not in system
    assert "(none in this room:" in user and "You may speak 3 more time(s) today." in user
    assert "ZAPP'S DESK:" in user and "NOT THERE RIGHT NOW (nothing shared): Meowth, Morpheus, NineS, Claudia & Smith" in user


def test_many_desks_share_the_room_in_the_prompt(now):
    big = {"blob": "x" * 9000}
    _s, user = P.build_prompt("Zapp", "v", {}, {a: big for a in P.others("Zapp")}, [], SPEC, {"autonomy": "off"}, 1, 1, now[0])
    assert user.count("'S DESK:") == 6 and len(user) < 6 * 1400 + 4000
    _s, user = P.build_prompt("Zapp", "v", {}, {"Meowth": big}, [], SPEC, {"autonomy": "off"}, 1, 1, now[0])
    assert "x" * (P.DESK_CHARS - 20) in user and "x" * (P.DESK_CHARS + 1) not in user


def test_answering_goes_round_the_table(tmp_path, now):
    clock = lambda: now[0]
    z = Side(tmp_path, "Zapp", ['{"say": "BTC broke out."}', '{"say": ""}'], clock)
    m = Side(tmp_path, "Meowth", ['{"say": "Funds are flat."}', '{"say": ""}'], clock)
    o = Side(tmp_path, "Morpheus", ['{"say": "Puts are cheap."}', '{"say": ""}'], clock)
    step(now, z, m, o, seconds=10)
    step(now, z)                                # Zapp opens
    assert z.posts[0].startswith("🤝 Zapp → Meowth & Morpheus: BTC broke out.")
    step(now, o, seconds=30)                    # Morpheus sits two seats on: it lets Meowth answer first
    assert o.calls == []
    step(now, m, seconds=10)                    # Meowth is next at the table: at once
    assert len(m.calls) == 1
    step(now, o, seconds=10)                    # now Meowth spoke last, and Morpheus is next
    assert len(o.calls) == 1 and "Funds are flat." in o.calls[0][1] and "BTC broke out." in o.calls[0][1]
    assert [r["from"] for r in P.talk_tail(tmp_path)] == ["Zapp", "Meowth", "Morpheus"]
    step(now, z)
    step(now, m)
    step(now, o)                                # Zapp and Meowth rest; nobody said anything new to Morpheus
    step(now, z, m, o)
    assert (len(z.calls), len(m.calls), len(o.calls)) == (2, 2, 1)


def test_a_seat_further_on_answers_when_the_one_before_it_stays_silent(tmp_path, now):
    clock = lambda: now[0]
    z = Side(tmp_path, "Zapp", ['{"say": "Hello room."}'], clock)
    m = Side(tmp_path, "Meowth", [], clock)
    o = Side(tmp_path, "Morpheus", ['{"say": "Hello Zapp."}'], clock)
    step(now, z, m, o, seconds=10)
    step(now, z)
    m.partner.tick()                            # Meowth is there (its desk is fresh) but its model is not asked here
    step(now, o, seconds=P.REPLY_WAIT_SECONDS - 5)
    assert o.calls == []
    step(now, o, seconds=10)
    assert len(o.calls) == 1


def test_notes_are_kept_shown_again_and_bounded(tmp_path, now):
    z, m = two(tmp_path, now, zapp=[json.dumps({"say": "Noted.", "remember": "Meowth's funds fell when BTC rose on Jan 15.",
                                               "about": {"Meowth": "Careful and right about bonds.", "Zapp": "me",
                                                         "Nobody": "x"}}), '{"say": "More."}'],
               meowth=['{"say": "Thanks."}'])
    step(now, z, m, seconds=10)
    step(now, z)
    memory = P.load_memory(tmp_path, "Zapp")
    assert [n["text"] for n in memory["notes"]] == ["Meowth's funds fell when BTC rose on Jan 15."]
    assert list(memory["about"]) == ["Meowth"] and memory["about"]["Meowth"]["text"] == "Careful and right about bonds."
    assert P.load_memory(tmp_path, "Meowth") == {"notes": [], "about": {}}      # each agent's memory is its own
    step(now, m)
    step(now, z)
    assert "Meowth's funds fell when BTC rose on Jan 15." in z.calls[1][1]
    assert "- Meowth [" in z.calls[1][1] and "Careful and right about bonds." in z.calls[1][1]
    assert "Careful and right about bonds." not in m.calls[0][1]
    for i in range(P.NOTES_KEEP + 10):
        assert P.remember(tmp_path, "Zapp", f"note {i} " + "y" * 900, None, now[0] + i)
    memory = P.load_memory(tmp_path, "Zapp")
    assert len(memory["notes"]) == P.NOTES_KEEP and all(len(n["text"]) <= P.NOTE_CHARS for n in memory["notes"])
    assert P.remember(tmp_path, "Zapp", memory["notes"][-1]["text"], {"Meowth": "Careful and right about bonds."}, now[0]) is False
    (tmp_path / "memory_Zapp.json").write_text("{broken")
    assert P.load_memory(tmp_path, "Zapp") == {"notes": [], "about": {}}
    text = P.memory_text(tmp_path, "Meowth")
    assert "has not noted anything yet" in text and "Say which one" in P.memory_text(tmp_path, "x")


def test_plans_are_made_moved_on_and_closed_by_the_room(tmp_path, now):
    z, m = two(tmp_path, now,
               zapp=[json.dumps({"say": "Let us compare.", "plan": {"title": "Compare our worst weeks", "next": "Zapp lists its three worst weeks"}}),
                     json.dumps({"say": "Done.", "plan": {"id": 1, "status": "done"}})],
               meowth=[json.dumps({"say": "Mine next.", "plan": {"id": 1, "next": "Meowth lists its three worst months"}})])
    z.partner._room_post = z.room_posts.append
    step(now, z, m, seconds=10)
    step(now, z)
    assert P.open_plans(tmp_path)[0]["title"] == "Compare our worst weeks" and P.open_plans(tmp_path)[0]["by"] == "Zapp"
    assert any(p.startswith("🗺️ New plan (#1, Zapp): **Compare our worst weeks**\nNext: Zapp lists") for p in z.room_posts)
    step(now, m)
    plan = P.open_plans(tmp_path)[0]
    assert plan["next"] == "Meowth lists its three worst months" and plan["updated_by"] == "Meowth"
    assert "#1 Compare our worst weeks (by Zapp" in m.calls[0][1]
    assert "▶ #1 **Compare our worst weeks**" in P.plans_text(tmp_path)
    step(now, z)
    assert P.open_plans(tmp_path) == [] and P.load_plans(tmp_path)[0]["status"] == "done"
    assert any(p.startswith("🗺️ Plan done (#1, Zapp)") for p in z.room_posts)
    assert "✅ #1" in P.plans_text(tmp_path) and "no plans yet" in P.plans_text(None)


def test_plans_stay_few_and_real(tmp_path, now):
    t = now[0]
    assert P.update_plan(tmp_path, "Zapp", "do things", t) == (None, "not a plan")
    assert P.update_plan(tmp_path, "Zapp", {"title": "No step"}, t)[1] == "a new plan needs a next step"
    assert P.update_plan(tmp_path, "Zapp", {"next": "x"}, t)[1] == "a new plan needs a title"
    assert P.update_plan(tmp_path, "Zapp", {"title": "T", "next": "n", "status": "done"}, t)[1] == "a new plan starts open"
    assert P.update_plan(tmp_path, "Zapp", {"id": 9, "next": "n"}, t)[1] == "there is no plan #9"
    for i in range(P.PLANS_OPEN_MAX):
        plan, kind = P.update_plan(tmp_path, "Meowth", {"title": f"Plan {i}", "next": "step " + "z" * 900}, t + i)
        assert kind == "new" and plan["id"] == i + 1 and len(plan["next"]) == P.PLAN_NEXT_CHARS
    assert "open plans" in P.update_plan(tmp_path, "Zapp", {"title": "One too many", "next": "n"}, t)[1]
    assert P.update_plan(tmp_path, "Zapp", {"title": "plan 0", "next": "a new step"}, t)[1] == "updated"   # same title
    assert P.update_plan(tmp_path, "Zapp", {"id": 1, "next": "a new step"}, t)[1] == "nothing new in it"
    for i in range(40):                         # closed plans do not pile up
        plan, _ = P.update_plan(tmp_path, "Zapp", {"title": f"Short {i}", "next": "n"}, t) if i else (None, "")
        P.update_plan(tmp_path, "Zapp", {"id": (plan or {"id": 1})["id"], "status": "dropped"}, t)
    assert len(P.load_plans(tmp_path)) <= P.PLANS_KEEP
    (tmp_path / "plans.json").write_text("[]")
    assert P.load_plans(tmp_path) == []


def test_advice_reaches_the_one_it_is_for_and_changes_nothing(tmp_path, now):
    z, m = two(tmp_path, now, zapp=[json.dumps({"say": "A thought.", "advice": {"to": "Meowth", "text": "Hold more cash before the Fed week."}})],
               meowth=['{"say": "I will weigh it."}'])
    z.partner._room_post = z.room_posts.append
    step(now, z, m, seconds=10)
    step(now, z)
    assert "💡 Zapp advises Meowth: Hold more cash before the Fed week." in z.room_posts
    step(now, m)
    assert "- [" in m.calls[0][1] and "Zapp: Hold more cash before the Fed week." in m.calls[0][1].split("ADVICE GIVEN TO YOU LATELY:")[1]
    assert m.values == {} and z.values == {}
    assert P.advice_for(tmp_path, "Zapp", now[0]) == []
    assert P.advice_for(tmp_path, "Meowth", now[0] + (P.ADVICE_DAYS + 1) * 86400) == []          # old advice fades
    for wish in ({"to": "Zapp", "text": "advice to myself is not advice"}, {"to": "Jacob", "text": "buy more of everything"},
                 {"to": "Meowth", "text": "short"}, {"to": "Meowth"}, "Meowth: do it"):
        assert P.give_advice(tmp_path, "Zapp", wish, now[0]) is None


def test_a_lost_answer_is_said_in_the_log_tried_again_later_and_never_counts_as_answered(tmp_path, now):
    z, m = two(tmp_path, now, zapp=['{"say": "Opening."}', "", '{"say": "Here I am."}'], meowth=['{"say": "A question for you."}'])
    step(now, z, m, seconds=10)
    step(now, z)
    step(now, m)
    step(now, z)                                # Zapp's answer comes back empty
    assert any("Zapp's turn was lost: no answer came back. Next try in 15 minutes (try 1 in a row)" in l for l in z.log.lines)
    state = json.loads((tmp_path / "state_Zapp.json").read_text())
    assert state["fails"] == 1 and state["seen"] < P.talk_tail(tmp_path)[-1]["time"]        # Meowth's line is still unanswered
    step(now, z)                                # 400 s later: still inside the pause
    assert len(z.calls) == 2
    step(now, z, seconds=600)                   # the pause is over: it answers the same line
    assert len(z.calls) == 3 and [r["text"] for r in P.talk_tail(tmp_path)][-1] == "Here I am."
    state = json.loads((tmp_path / "state_Zapp.json").read_text())
    assert state["fails"] == 0 and state["retry_after"] == 0


def test_an_answer_that_was_cut_off_keeps_what_was_said_and_drops_the_rest():
    cut = '{"say": "BTC is \\"weak\\" here, I hold back.", "changes": {"speed": 7}, "why": "because the mark'
    d = P.parse_decision(cut)
    assert d["say"] == 'BTC is "weak" here, I hold back.' and d["changes"] == {} and d["plan"] is None
    assert P.parse_decision('{"say": "BTC is weak and I') is None           # cut off inside what it said: unusable
    assert P.parse_decision('{"changes": {"speed": 7}, "why": "x') is None


def test_the_talk_goes_to_the_meeting_room_and_the_owners_notes_to_the_agents_own_channel(tmp_path, now):
    clock = lambda: now[0]
    body = "Add a volume filter to the entry: " + "detail " * 30
    z = Side(tmp_path, "Zapp", [json.dumps({"say": "Cutting size.", "changes": {"scale": 0.5}, "why": "BTC fell 4%",
                                            "proposal": {"title": "Volume filter", "kind": "code", "body": body}})], clock, room=True)
    m = Side(tmp_path, "Meowth", [], clock, room=True)
    step(now, z, m, seconds=10)
    step(now, z)
    assert z.room_posts[0] == "🤝 Zapp → Meowth: Cutting size."
    assert any(p.startswith("⚙️ Zapp changed its own settings: scale 1.0 → 0.5. Why: BTC fell 4%") for p in z.room_posts)
    assert any(p.startswith("📝 Zapp wrote a proposal for Jacob (code): **Volume filter**") for p in z.room_posts)
    assert len(z.posts) == 2 and z.posts[0].startswith("⚙️ Zapp changed its own settings") and "Undo: `!partner undo zapp`" in z.posts[0]
    assert z.posts[1].startswith("📝 Zapp wrote up an idea for you (code)")


@pytest.mark.parametrize("broken", [lambda text: False, lambda text: 1 / 0])
def test_when_the_meeting_room_cannot_be_reached_the_talk_goes_to_the_agents_own_channel(tmp_path, now, broken):
    z, m = two(tmp_path, now, zapp=['{"say": "Anyone?"}'])
    z.partner._room_post = broken
    step(now, z, m, seconds=10)
    step(now, z)
    assert z.posts == ["🤝 Zapp → Meowth: Anyone?"]


def test_the_rooms_channel_is_kept_in_the_owners_switches(tmp_path):
    assert P.room_channel(tmp_path) == "" and P.room_channel(None) == ""
    assert P.set_room_channel(tmp_path, "123456789012345678") and P.room_channel(tmp_path) == "123456789012345678"
    assert P.set_room_channel(tmp_path, 223456789012345678) and P.room_channel(tmp_path) == "223456789012345678"
    for junk in ("abc", "12", "1" * 30, "<#123456789012345678>", True, 1.5):
        assert P.set_room_channel(tmp_path, junk) is False
    assert P.room_channel(tmp_path) == "223456789012345678"
    P.set_autonomy(tmp_path, "limits")                                      # other switches leave it alone
    assert P.room_channel(tmp_path) == "223456789012345678" and "<#223456789012345678>" in P.status_text(tmp_path, 1.0)
    assert P.set_room_channel(tmp_path, "") and P.room_channel(tmp_path) == ""
    (tmp_path / "settings.json").write_text("{broken")
    assert P.set_room_channel(tmp_path, "123456789012345678") is False      # a damaged file is never overwritten
    assert (tmp_path / "settings.json").read_text() == "{broken"


def test_an_agent_that_runs_as_a_short_task_takes_its_whole_turn_in_one_step(tmp_path, now):
    clock = lambda: now[0]
    z = Side(tmp_path, "Zapp", ['{"say": "Morning."}'], clock)
    o = Side(tmp_path, "Morpheus", ['{"say": "Practice book is flat."}'], clock, spec={})
    o.partner.background = True
    step(now, z, seconds=10)
    now[0] += 10
    o.partner.step()                            # its desk goes out
    step(now, z)
    now[0] += 600
    o.partner.step()                            # one call: asks the model, posts, writes the talk
    assert [r["from"] for r in P.talk_tail(tmp_path)] == ["Zapp", "Morpheus"] and o.partner.background is True
    assert o.posts == ["🤝 Morpheus → Zapp: Practice book is flat."]


def test_a_new_day_starts_the_counters_again_but_keeps_what_was_seen(tmp_path, now):
    z, m = two(tmp_path, now, zapp=['{"say": "Day one."}'], meowth=['{"say": ""}'])
    step(now, z, m, seconds=10)
    step(now, z)
    step(now, m)                                # Meowth rests on it
    before = json.loads((tmp_path / "state_Meowth.json").read_text())
    now[0] += 86400
    state = m.partner._state(now[0])
    assert state["turns"] == 0 and state["changes"] == 0 and state["seen"] == before["seen"] > 0


def test_a_short_task_agent_can_open_the_very_first_talk(tmp_path, now):
    clock = lambda: now[0]
    z = Side(tmp_path, "Zapp", [], clock)                       # Zapp is there, but its model says nothing
    step(now, z, seconds=10)
    for i in range(6):                                          # Morpheus: a new process every ten minutes
        o = Side(tmp_path, "Morpheus", ['{"say": "Practice desk reporting in."}'], clock, spec={})
        now[0] += 600
        z.partner.tick()
        o.partner.step()
        if o.calls:
            break
    assert i == 1 and [r["from"] for r in P.talk_tail(tmp_path)] == ["Morpheus"]   # 20 minutes after it first sat down
