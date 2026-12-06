"""Meowth 1.1.0 visible acceptance tests: FleetBrain chat, roundtable, daily start, safety, mentions (R33-R35, R37, R38, R41)."""
import copy
import json
import os
import random
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402

from meowth import persona  # noqa: E402
from meowth import roundtable as rt  # noqa: E402
from meowth.app import HomePaths, append_fleet_metric  # noqa: E402
from meowth.commands import CommandHandler  # noqa: E402
from meowth.discord_adapter import allowed_mentions_for  # noqa: E402
from meowth.fleet import SAFETY_WORDS, FleetBrain, IncomingMessage, Outgoing  # noqa: E402
from meowth.llm import ChatResult, UsageMeter  # noqa: E402

SECRET_ENV = (
    "ANTHROPIC_API_KEY", "AGENTS_CHANNEL_ID", "AGENT_PEERS", "CLAUDIA_BOT_USER_ID",
    "DISCORD_BOT_TOKEN", "MEOWTH_DISCORD_CHANNEL_ID", "MEOWTH_OWNER_USER_ID",
)
OWNER = 1001
MY_BOT = 4
CLAUDIA = 77
MEOWTH_CH = 500
AGENTS_CH = 600
OTHER_CH = 700
PEERS = {"Zapp": 1, "NineS": 2, "Key": 3, "Meowth": MY_BOT}
VERSION = "9.9.9"
T0 = datetime(2026, 11, 11, 15, 0, tzinfo=timezone.utc)
FIXED_TS = 1762873200.0  # 2025-11-11 15:00 UTC (roundtable clock only)
DEFAULT_REPLY = "Pot's resting, boss."
STOPPED_YES = "yes (no new buys)"


@pytest.fixture(autouse=True)
def _runner_env(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")
    for name in SECRET_ENV:
        monkeypatch.delenv(name, raising=False)


def cli_env(**extra):
    env = dict(os.environ)
    for name in SECRET_ENV:
        env.pop(name, None)
    env.update(PYTHONPATH=str(PROJECT_ROOT), DRY_RUN="1", TRIUMVIRATE_SANDBOX="1", PYTHONIOENCODING="utf-8")
    env.update(extra)
    return env


def make_status(**over):
    status = {
        "mode": "practice", "live_paused": False, "trading_paused": "",
        "cash_usd": 1234.56, "invested_usd": 950.5, "equity_usd": 2185.06,
        "lifetime_income_usd": -12.3, "pot_cap_usd": 300.0, "stopped": False,
        "index_core": "50% in SPY",
        "positions": [{"symbol": "SPY", "quantity": 1.23456, "value_usd": 700.5},
                      {"symbol": "QQQ", "quantity": 0.5, "value_usd": 250.0}],
        "prices_missing": [],
        "pending_approvals": [{"id": "ap-1", "side": "buy", "symbol": "SPY", "notional_usd": 150.0,
                               "expires_at": "2026-11-12T10:00:00Z"}],
        "open_orders": [{"symbol": "IWM", "side": "sell", "notional_usd": 75.25, "status": "queued"}],
        "prices_source": "bundled month-end history",
        "next_rebalance": "Mon 01 Dec 10:00-15:30 New York time",
        "next_trading_window": "Tue 02 Dec 10:00-15:30 New York time",
    }
    status.update(over)
    return status


class Now:
    def __init__(self, dt=T0):
        self.dt = dt

    def __call__(self):
        return self.dt


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class StatusSpy:
    def __init__(self, status=None, exc=None):
        self.status = status if status is not None else make_status()
        self.exc = exc
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return copy.deepcopy(self.status)


class FakeModel:
    """Stands in for AnthropicChat.generate: scripted replies, records every call, advances the clock."""

    def __init__(self, *replies, clock=None, step=2.5, default=DEFAULT_REPLY):
        self.replies = list(replies)
        self.clock = clock
        self.step = step
        self.default = default
        self.calls = []
        self.raw = []
        self.events = None

    def __call__(self, *args, **kwargs):
        self.raw.append((args, dict(kwargs)))
        system = args[0] if len(args) > 0 else kwargs.get("system")
        messages = args[1] if len(args) > 1 else kwargs.get("messages")
        self.calls.append((system, copy.deepcopy(messages)))
        if self.events is not None:
            self.events.append("model")
        if self.clock is not None:
            self.clock.t += self.step
        reply = self.replies.pop(0) if self.replies else self.default
        if isinstance(reply, BaseException):
            raise reply
        if isinstance(reply, ChatResult):
            return reply
        return ChatResult(reply, 120, 30)


class SpyCommands(CommandHandler):
    """Real CommandHandler (real find_command) whose handle() is recorded and returns a marker."""

    def __init__(self, status):
        self.stop_calls = 0
        self.resume_calls = 0
        self.handled = []
        super().__init__(status, self._on_stop, self._on_resume)

    def _on_stop(self):
        self.stop_calls += 1

    def _on_resume(self):
        self.resume_calls += 1

    def handle(self, text):
        self.handled.append(text)
        return "CMD-REPLY-%d" % len(self.handled)


class Box:
    """Fake engine side for a real CommandHandler."""

    def __init__(self):
        self.state = make_status()
        self.stop_calls = 0
        self.resume_calls = 0

    def status(self):
        return copy.deepcopy(self.state)

    def stop(self):
        self.stop_calls += 1
        self.state["stopped"] = True

    def resume(self):
        self.resume_calls += 1
        self.state["stopped"] = False


class FakeRoundtable:
    """Object with the documented Roundtable members (the contract allows a fake)."""

    def __init__(self, decision=None, start_due=False):
        self.me = "Meowth"
        self.channel_id = AGENTS_CH
        self.peers = dict(PEERS)
        self.owner_id = OWNER
        self.decision = decision if decision is not None else rt.Decision("ignore")
        self._start_due = start_due
        self.events = []
        self.mine = []
        self.decided = []
        self.prompts = []
        self.peer_replies = 0
        self.starts = 0

    @property
    def enabled(self):
        return True

    @property
    def me_id(self):
        return self.peers[self.me]

    def peer_name(self, user_id):
        for name, uid in self.peers.items():
            if uid == user_id and name != self.me:
                return name
        return None

    def names_in(self, text):
        return {n for n in self.peers if n.lower() in text.lower()}

    @staticmethod
    def command_in(text):
        m = re.search(r"![A-Za-z]+.*", text)
        return m.group(0) if m else ""

    def decide(self, msg):
        self.decided.append(msg)
        self.events.append("decide")
        return self.decision

    def remember_mine(self, text):
        self.mine.append(text)
        self.events.append("remember_mine")

    def memory(self, lines=20):
        return []

    def transcript(self, lines=20, chars=3500):
        return ""

    def rules_block(self):
        return "RULES"

    def prompt_for(self, msg, decision):
        self.prompts.append((msg, decision))
        return "PROMPT-FOR: " + msg.content

    @staticmethod
    def is_pass(reply):
        return reply == "PASS"

    def replies_left(self):
        return 3

    def start_due(self):
        self.events.append("start_due")
        return self._start_due

    def record_start(self):
        self.starts += 1
        self.events.append("record_start")

    def record_peer_reply(self):
        self.peer_replies += 1
        self.events.append("record_peer_reply")

    def start_prompt(self):
        return "START-PROMPT: pick one peer"

    def parse_start(self, reply):
        if reply.strip() == "PASS":
            return None
        try:
            data = json.loads(reply)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        to, text = data.get("to"), data.get("text")
        if not isinstance(to, str) or not isinstance(text, str) or to not in self.peers or to == self.me:
            return None
        return to, text

    def outgoing(self, peer, text):
        return f"<@{self.peers[peer]}> {text}"


class Kit:
    """Builds a FleetBrain with fakes at the adapter boundary and a real UsageMeter."""

    def __init__(self, tmp_path, *, replies=(), default=DEFAULT_REPLY, model=True, meter=True, cap=5.0,
                 max_calls=60, status=None, status_exc=None, roundtable=None, commands=None,
                 status_fn=None, metric_sink=None, state_dir=None):
        self.now = Now()
        self.clock = Clock()
        self.metrics = []
        self.metric_sink = metric_sink
        self.status = StatusSpy(status, status_exc)
        self.status_fn = status_fn if status_fn is not None else self.status
        self.model = FakeModel(*replies, clock=self.clock, default=default) if model else None
        self.meter_path = tmp_path / "chat_usage.json"
        self.cap = cap
        self.max_calls = max_calls
        self.use_meter = meter
        self.meter = self._new_meter() if meter else None
        self.commands = commands if commands is not None else SpyCommands(self.status_fn)
        self.roundtable = roundtable
        if state_dir is None:
            state_dir = tmp_path / "chat"
            state_dir.mkdir(parents=True, exist_ok=True)
        self.state_dir = state_dir
        self.brain = self._build()

    def _new_meter(self):
        return UsageMeter(self.meter_path, monthly_cap_usd=self.cap, price_in_per_mtok=2.0,
                          price_out_per_mtok=10.0, max_calls_per_day=self.max_calls, now=self.now)

    def _build(self):
        return FleetBrain(owner_id=OWNER, meowth_channel_id=MEOWTH_CH, agents_channel_id=AGENTS_CH,
                          roundtable=self.roundtable, my_bot_id=MY_BOT, claudia_bot_id=CLAUDIA,
                          model=self.model, meter=self.meter, status=self.status_fn, commands=self.commands,
                          state_dir=str(self.state_dir), version=VERSION, metric=self._metric,
                          clock=self.clock, now=self.now)

    def _metric(self, name, value):
        self.metrics.append((name, value))
        if self.metric_sink is not None:
            self.metric_sink(name, value)

    def restart(self):
        if self.use_meter:
            self.meter = self._new_meter()
        self.brain = self._build()

    def facts(self):
        return persona.chat_facts(self.status.status, version=VERSION,
                                  chat_spent_usd=self.meter.spent_this_month(),
                                  chat_cap_usd=self.meter.monthly_cap_usd)

    def system(self):
        return persona.system_prompt(self.facts())

    def owner(self, text, channel=MEOWTH_CH):
        return self.brain.on_message(IncomingMessage(channel, OWNER, "Jacob", text))

    def post(self, channel, author_id, name, text, is_bot=False):
        return self.brain.on_message(IncomingMessage(channel, author_id, name, text, is_bot))

    def last_messages(self):
        return self.model.calls[-1][1]


def user(text):
    return {"role": "user", "content": text}


def assistant(text):
    return {"role": "assistant", "content": text}


def nonblank(text):
    return [line for line in text.splitlines() if line.strip()]


def is_how_to(text):
    return "!stop" in text and "!resume" in text


# ================================================================ R33: #meowth

def test_r33_non_owner_own_and_other_channel_messages_give_nothing(tmp_path):
    """R33: in #meowth only the owner's messages are handled; others, bots, my own posts and other channels give nothing."""
    kit = Kit(tmp_path)
    cases = [
        IncomingMessage(MEOWTH_CH, 555, "Jacob", "how is the pot?"),
        IncomingMessage(MEOWTH_CH, 1, "Zapp", "!status", True),
        IncomingMessage(MEOWTH_CH, CLAUDIA, "Claudia", "Meowth, stop", True),
        IncomingMessage(MEOWTH_CH, MY_BOT, "Meowth", "!status", True),
        IncomingMessage(OTHER_CH, OWNER, "Jacob", "!status"),
        IncomingMessage(OTHER_CH, OWNER, "Jacob", "how is the pot?"),
    ]
    for msg in cases:
        assert kit.brain.on_message(msg) == [], msg
    assert kit.model.calls == []
    assert kit.commands.handled == []


def test_r33_owner_command_answered_by_command_handler(tmp_path):
    """R33: an owner '!command' is answered with commands.handle(text) and no model call."""
    kit = Kit(tmp_path)
    out = kit.owner("!status please")
    assert len(out) == 1
    assert out[0].channel_id == MEOWTH_CH
    assert out[0].text == "CMD-REPLY-1"
    assert out[0].mention_user_ids == ()
    assert len(kit.commands.handled) == 1 and "!status" in kit.commands.handled[0]
    assert kit.model.calls == []


@pytest.mark.parametrize("text", ["hey Meowth, !positions", "stop and show me !pending", "<@4> thanks !orders"])
def test_r33_command_found_after_name_greeting_and_before_safety_words(tmp_path, text):
    """R33: a command anywhere wins over names, greetings and safety words; no model is called."""
    kit = Kit(tmp_path)
    out = kit.owner(text)
    assert [o.text for o in out] == ["CMD-REPLY-1"]
    assert kit.model.calls == []


@pytest.mark.parametrize("text", [
    "stop", "Stop!", "Meowth, sell everything", "hey meowth: approve it", "<@4> thanks liquidate SPY",
    "MEOWTH halt now", "yo pause", "meowth hi resume trading", "deny that order",
])
def test_r33_safety_word_gets_how_to_without_model(tmp_path, text):
    """R33: a first remaining word in SAFETY_WORDS gets persona.say('how_to') and no model call."""
    assert SAFETY_WORDS == frozenset({"stop", "halt", "pause", "resume", "approve", "deny", "liquidate", "sell"})
    kit = Kit(tmp_path)
    out = kit.owner(text)
    assert len(out) == 1
    assert out[0].channel_id == MEOWTH_CH and out[0].mention_user_ids == ()
    assert is_how_to(out[0].text)
    assert kit.model.calls == []
    assert kit.commands.handled == []
    assert kit.commands.stop_calls == 0 and kit.commands.resume_calls == 0


def test_r33_other_first_word_goes_to_model_as_reply(tmp_path):
    """R33: other owner text gets one guarded model reply as a reply, from the system prompt and the new message without leading mentions."""
    kit = Kit(tmp_path)
    expected_system = kit.system()
    out = kit.owner("stopping by: how is the pot?")
    assert len(out) == 1
    o = out[0]
    assert (o.channel_id, o.text, o.reply_to_incoming, o.mention_user_ids) == (MEOWTH_CH, DEFAULT_REPLY, True, ())
    assert kit.model.calls == [(expected_system, [user("stopping by: how is the pot?")])]
    assert kit.meter.calls_today() == 1
    assert kit.meter.spent_this_month() == pytest.approx((120 * 2.0 + 30 * 10.0) / 1_000_000)
    other = Kit(tmp_path / "mention")
    other.owner("<@4> how is the pot?")
    last = other.last_messages()[-1]
    assert last["role"] == "user"
    assert last["content"].strip() == "how is the pot?"


def test_r33_previous_turns_sent_oldest_first_and_survive_restart(tmp_path):
    """R33: earlier owner turns and posted replies are sent oldest first, and survive a restart."""
    kit = Kit(tmp_path, replies=["answer one", "answer two", "answer three"])
    kit.owner("question one")
    kit.owner("question two")
    assert kit.last_messages() == [user("question one"), assistant("answer one"), user("question two")]
    kit.restart()
    kit.owner("question three")
    assert kit.last_messages() == [user("question one"), assistant("answer one"), user("question two"),
                                   assistant("answer two"), user("question three")]


def test_r33_commands_how_to_and_other_people_not_stored(tmp_path):
    """R33: commands, how_to answers and other people's messages are not stored as turns."""
    kit = Kit(tmp_path)
    kit.owner("!status")
    kit.owner("stop")
    kit.post(MEOWTH_CH, 555, "Someone", "hello there")
    kit.owner("question one")
    assert kit.model.calls[-1][1] == [user("question one")]


def test_r33_keeps_last_ten_turns(tmp_path):
    """R33: at most the last 10 stored turns are sent, oldest dropped first."""
    kit = Kit(tmp_path, replies=[f"answer {i}" for i in range(1, 8)])
    for i in range(1, 7):
        kit.owner(f"question {i}")
    kit.owner("question 7")
    expected = []
    for i in range(2, 7):
        expected += [user(f"question {i}"), assistant(f"answer {i}")]
    expected.append(user("question 7"))
    assert kit.last_messages() == expected


def test_r33_keeps_3500_chars_and_starts_with_owner_turn(tmp_path):
    """R33: stored turns are cut to 3500 characters oldest first, and a leading assistant turn is dropped."""
    q1, a1 = "first " + "q" * 994, "reply " + "a" * 994
    q2, a2 = "second " + "q" * 993, "again " + "a" * 994
    kit = Kit(tmp_path, replies=[a1, a2, "ok"])
    kit.owner(q1)
    kit.owner(q2)
    kit.owner("question three")
    assert kit.last_messages() == [user(q2), assistant(a2), user("question three")]


def test_r33_reply_cut_to_1500_chars_in_meowth(tmp_path):
    """R33: a #meowth model reply is guarded with max_chars 1500 (cut at whitespace)."""
    long_reply = " ".join(["word"] * 400)
    kit = Kit(tmp_path, replies=[long_reply])
    out = kit.owner("tell me a long story")
    assert len(out) == 1
    assert out[0].text == long_reply[:1499]
    assert len(out[0].text) <= 1500


def test_r33_guard_rejected_reply_posts_nothing(tmp_path):
    """R33: a reply rejected by guard_reply posts nothing (not even chat_paused)."""
    kit = Kit(tmp_path, replies=["This one is a sure thing, boss."])
    assert kit.owner("should I buy more?") == []
    assert len(kit.model.calls) == 1


@pytest.mark.parametrize("failure", ["rejected", "raised"])
def test_r33_failed_or_rejected_reply_merges_owner_turns(tmp_path, failure):
    """R33: after a rejected or failed reply the stored owner turn and the next message are merged with a blank line."""
    first = "This one is a sure thing, boss." if failure == "rejected" else RuntimeError("model down")
    kit = Kit(tmp_path, replies=[first, "answer two", "answer three"])
    out = kit.owner("question one")
    assert len(out) == (0 if failure == "rejected" else 1)
    assert [o.text for o in kit.owner("question two")] == ["answer two"]
    assert kit.last_messages() == [user("question one\n\nquestion two")]
    kit.restart()
    kit.owner("question three")
    assert kit.last_messages() == [user("question one\n\nquestion two"), assistant("answer two"),
                                   user("question three")]


def test_r33_chat_paused_once_per_utc_day_and_across_restart(tmp_path):
    """R33: with the cap reached Meowth posts chat_paused at most once per UTC day, remembered across restarts."""
    kit = Kit(tmp_path, cap=0.0)
    first = kit.owner("how is the pot?")
    assert len(first) == 1
    assert first[0].channel_id == MEOWTH_CH and first[0].text.strip() and first[0].mention_user_ids == ()
    assert kit.owner("hello again?") == []
    kit.restart()
    assert kit.owner("anyone home?") == []
    kit.now.dt = T0 + timedelta(days=1)
    assert len(kit.owner("new day, how is the pot?")) == 1
    assert kit.owner("and now?") == []
    assert kit.model.calls == []


@pytest.mark.parametrize("setup", ["no_model", "no_meter", "model_raises"])
def test_r33_chat_paused_without_model_meter_or_after_error(tmp_path, setup):
    """R33: no model, no meter, or a model error posts chat_paused once that UTC day and records the failed call."""
    if setup == "no_model":
        kit = Kit(tmp_path, model=False)
    elif setup == "no_meter":
        kit = Kit(tmp_path, meter=False)
    else:
        kit = Kit(tmp_path, replies=[RuntimeError("model down"), RuntimeError("model down")])
    assert len(kit.owner("how is the pot?")) == 1
    assert kit.owner("still there?") == []
    if setup == "model_raises":
        assert kit.meter.calls_today() == 2
        assert kit.meter.spent_this_month() == 0
    if setup == "no_meter":
        assert kit.model.calls == []


def test_r33_commands_and_how_to_work_with_chat_off(tmp_path):
    """R33: commands and the how_to answer work without model or meter."""
    kit = Kit(tmp_path, model=False, meter=False)
    assert [o.text for o in kit.owner("!status")] == ["CMD-REPLY-1"]
    out = kit.owner("stop")
    assert len(out) == 1 and is_how_to(out[0].text)


def test_r33_creates_missing_state_dir_with_parents(tmp_path):
    """R33: FleetBrain creates a missing state_dir (with parents) and the #meowth turns kept there survive a restart."""
    state = tmp_path / "home" / "data" / "chat"
    assert not state.parent.exists()
    kit = Kit(tmp_path, replies=["answer one", "answer two"], state_dir=state)
    assert [o.text for o in kit.owner("question one")] == ["answer one"]
    assert state.is_dir()
    kit.restart()
    kit.owner("question two")
    assert kit.last_messages() == [user("question one"), assistant("answer one"), user("question two")]


# ================================================================ R34: shared channel

def test_r34_ignore_decision_and_own_messages_post_nothing(tmp_path):
    """R34: 'ignore' posts nothing; a message from my_bot_id is never passed to decide()."""
    table = FakeRoundtable(rt.Decision("ignore"))
    kit = Kit(tmp_path, roundtable=table)
    assert kit.owner("Zapp, how are the coins?", AGENTS_CH) == []
    assert len(table.decided) == 1
    assert kit.model.calls == []
    assert kit.post(AGENTS_CH, MY_BOT, "Meowth", "Meowth, talking to myself", True) == []
    assert len(table.decided) == 1


def test_r34_command_decision_uses_command_handler(tmp_path):
    """R34: a 'command' decision is answered by commands.handle(), recorded with remember_mine, no model."""
    table = FakeRoundtable(rt.Decision("command", command="!status"))
    kit = Kit(tmp_path, roundtable=table)
    out = kit.owner("Meowth !status", AGENTS_CH)
    assert len(out) == 1
    assert (out[0].channel_id, out[0].text, out[0].mention_user_ids) == (AGENTS_CH, "CMD-REPLY-1", ())
    assert len(kit.commands.handled) == 1 and "!status" in kit.commands.handled[0]
    assert table.mine == ["CMD-REPLY-1"]
    assert kit.model.calls == []


def test_r34_owner_answer_uses_prompt_for_and_replies_to_owner(tmp_path):
    """R34: an owner answer is one guarded model reply from prompt_for(), posted as a reply and remembered."""
    decision = rt.Decision("answer", must_answer=True)
    table = FakeRoundtable(decision)
    kit = Kit(tmp_path, roundtable=table)
    expected_system = kit.system()
    out = kit.owner("Meowth, how is the pot?", AGENTS_CH)
    assert len(out) == 1
    o = out[0]
    assert (o.channel_id, o.text, o.reply_to_incoming, o.mention_user_ids) == (AGENTS_CH, DEFAULT_REPLY, True, ())
    assert table.prompts == [(rt.Message(OWNER, "Jacob", "Meowth, how is the pot?", False, 0.0), decision)]
    assert kit.model.calls == [(expected_system, [user("PROMPT-FOR: Meowth, how is the pot?")])]
    assert table.mine == [DEFAULT_REPLY]


def test_r34_pass_reply_posts_nothing(tmp_path):
    """R34: a PASS reply posts nothing and records nothing as mine."""
    table = FakeRoundtable(rt.Decision("answer", must_answer=False))
    kit = Kit(tmp_path, roundtable=table, replies=["PASS"])
    assert kit.owner("anything new today?", AGENTS_CH) == []
    assert len(kit.model.calls) == 1
    assert table.mine == []


def test_r34_peer_reply_uses_outgoing_counts_and_mentions_peer(tmp_path):
    """R34: a peer reply is posted as outgoing(peer, text), pings only that peer and is counted and remembered."""
    table = FakeRoundtable(rt.Decision("peer_reply", peer="Zapp"))
    kit = Kit(tmp_path, roundtable=table, replies=["Index funds and patience, Zapp."])
    out = kit.post(AGENTS_CH, 1, "Zapp", "<@4> Meowth, what do you hold?", True)
    assert len(out) == 1
    assert out[0].channel_id == AGENTS_CH
    assert out[0].text == "<@1> Index funds and patience, Zapp."
    assert out[0].mention_user_ids == (1,)
    assert table.peer_replies == 1
    assert table.mine == [out[0].text]
    assert kit.model.calls[0][1] == [user("PROMPT-FOR: <@4> Meowth, what do you hold?")]


@pytest.mark.parametrize("reply", ["PASS", "This one is a sure thing, Zapp.", RuntimeError("model down")])
def test_r34_record_peer_reply_only_when_peer_reply_posted(tmp_path, reply):
    """R34: record_peer_reply() is called only when a peer reply is actually posted, never for PASS, rejections, errors or owner answers."""
    table = FakeRoundtable(rt.Decision("peer_reply", peer="Zapp"))
    kit = Kit(tmp_path, roundtable=table, replies=[reply, "Index funds and patience, Zapp."])
    assert kit.post(AGENTS_CH, 1, "Zapp", "<@4> Meowth, what do you hold?", True) == []
    assert table.peer_replies == 0 and "record_peer_reply" not in table.events
    assert table.mine == []
    out = kit.post(AGENTS_CH, 1, "Zapp", "<@4> Meowth, and now?", True)
    assert [o.text for o in out] == ["<@1> Index funds and patience, Zapp."]
    assert table.peer_replies == 1
    table.decision = rt.Decision("answer", must_answer=True)
    assert len(kit.owner("Meowth, how is the pot?", AGENTS_CH)) == 1
    assert table.peer_replies == 1


def test_r34_unnamed_answer_keeps_a_third_of_calls(tmp_path):
    """R34: an unnamed answer calls the model only while calls_today < max_calls_per_day * 2 // 3."""
    table = FakeRoundtable(rt.Decision("answer", must_answer=False))
    kit = Kit(tmp_path, roundtable=table, max_calls=6)
    for _ in range(4):
        kit.meter.record(0, 0)
    assert kit.owner("how is everyone?", AGENTS_CH) == []
    assert kit.model.calls == []
    table.decision = rt.Decision("answer", must_answer=True)
    assert len(kit.owner("Meowth, how is the pot?", AGENTS_CH)) == 1
    assert len(kit.model.calls) == 1
    below = FakeRoundtable(rt.Decision("answer", must_answer=False))
    kit2 = Kit(tmp_path / "below", roundtable=below, max_calls=6)
    for _ in range(3):
        kit2.meter.record(0, 0)
    assert len(kit2.owner("how is everyone?", AGENTS_CH)) == 1


def test_r34_shared_channel_limit_is_1900(tmp_path):
    """R34: replies in the shared channel are guarded with max_chars 1900, not 1500."""
    long_reply = " ".join(["word"] * 340)
    table = FakeRoundtable(rt.Decision("answer", must_answer=True))
    kit = Kit(tmp_path, roundtable=table, replies=[long_reply])
    out = kit.owner("Meowth, tell me everything", AGENTS_CH)
    assert [o.text for o in out] == [long_reply]


def test_r34_roundtable_none_ignores_shared_channel(tmp_path):
    """R34: with roundtable None every non-certification message in the shared channel is ignored."""
    kit = Kit(tmp_path, roundtable=None)
    assert kit.owner("Meowth !stop", AGENTS_CH) == []
    assert kit.owner("Meowth, how is the pot?", AGENTS_CH) == []
    assert kit.post(AGENTS_CH, 1, "Zapp", "<@4> hi Meowth", True) == []
    assert kit.commands.handled == [] and kit.commands.stop_calls == 0
    assert kit.model.calls == []


def test_r34_real_roundtable_owner_question_and_command(tmp_path):
    """R34: with the real Roundtable an owner question to Meowth gets a reply and '!status' goes to commands."""
    state = tmp_path / "rt"
    state.mkdir()
    table = rt.Roundtable("Meowth", AGENTS_CH, dict(PEERS), OWNER, str(state),
                          now=lambda: FIXED_TS, rng=random.Random(3))
    kit = Kit(tmp_path, roundtable=table, replies=["Quiet tape today, boss."])
    out = kit.owner("Meowth, how is the pot doing?", AGENTS_CH)
    assert len(out) == 1 and out[0].text == "Quiet tape today, boss." and out[0].reply_to_incoming is True
    assert "Quiet tape today, boss." in str(table.memory())
    out2 = kit.owner("Meowth !status", AGENTS_CH)
    assert [o.text for o in out2] == ["CMD-REPLY-1"]
    assert len(kit.model.calls) == 1


# ================================================================ R35: daily start

def test_r35_daily_start_posts_to_chosen_peer(tmp_path):
    """R35: tick() records the start before the model call and posts outgoing(peer, guarded text) to that peer."""
    table = FakeRoundtable(start_due=True)
    kit = Kit(tmp_path, roundtable=table,
              replies=['{"to": "Zapp", "text": "Morning Zapp, how are the coins treating you?"}'])
    kit.model.events = table.events
    expected_system = kit.system()
    out = kit.brain.tick()
    assert len(out) == 1
    assert out[0].channel_id == AGENTS_CH
    assert out[0].text == "<@1> Morning Zapp, how are the coins treating you?"
    assert out[0].mention_user_ids == (1,)
    assert table.starts == 1
    assert table.events.index("record_start") < table.events.index("model")
    assert kit.model.calls == [(expected_system, [user("START-PROMPT: pick one peer")])]
    assert table.mine == [out[0].text]


@pytest.mark.parametrize("setup", ["not_due", "chat_off", "no_roundtable"])
def test_r35_no_start_when_not_due_chat_off_or_no_roundtable(tmp_path, setup):
    """R35: tick() asks the model only with a roundtable, chat available and start_due() True."""
    table = FakeRoundtable(start_due=(setup != "not_due"))
    kit = Kit(tmp_path, roundtable=(None if setup == "no_roundtable" else table),
              cap=(0.0 if setup == "chat_off" else 5.0))
    assert kit.brain.tick() == []
    assert kit.model.calls == []
    if setup == "not_due":
        assert table.starts == 0


@pytest.mark.parametrize("reply", [
    "PASS",
    "let me think about it",
    '{"to": "Meowth", "text": "talking to myself"}',
    '{"to": "Zapp", "text": "This one is a sure thing, Zapp"}',
    '{"to": "Key", "text": "Big news @everyone"}',
])
def test_r35_pass_unparseable_or_rejected_start_posts_nothing(tmp_path, reply):
    """R35: PASS, an unparseable choice or a text rejected by guard_reply posts nothing."""
    table = FakeRoundtable(start_due=True)
    kit = Kit(tmp_path, roundtable=table, replies=[reply])
    assert kit.brain.tick() == []
    assert len(kit.model.calls) == 1
    assert table.starts == 1
    assert table.mine == []


# ================================================================ R37: model text never acts

def test_r37_owner_typed_stop_and_resume_run_once_others_never(tmp_path):
    """R37: stop/resume run once for the owner's typed command and never for anyone else's."""
    box = Box()
    state = tmp_path / "rt"
    state.mkdir()
    table = rt.Roundtable("Meowth", AGENTS_CH, dict(PEERS), OWNER, str(state),
                          now=lambda: FIXED_TS, rng=random.Random(3))
    kit = Kit(tmp_path, roundtable=table, commands=CommandHandler(box.status, box.stop, box.resume),
              status_fn=box.status, default="PASS")
    kit.post(MEOWTH_CH, 555, "Jacob", "!stop")
    kit.post(MEOWTH_CH, 1, "Zapp", "!stop", True)
    kit.post(AGENTS_CH, 1, "Zapp", "Meowth !stop", True)
    kit.post(AGENTS_CH, 555, "Jacob", "Meowth !stop")
    assert box.stop_calls == 0 and box.resume_calls == 0
    out = kit.owner("!stop")
    assert box.stop_calls == 1 and len(out) == 1
    kit.owner("!resume")
    assert box.resume_calls == 1 and box.stop_calls == 1


def real_roundtable(tmp_path, me="Meowth"):
    state = tmp_path / f"rt_{me}"
    state.mkdir(parents=True, exist_ok=True)
    return rt.Roundtable(me, AGENTS_CH, dict(PEERS), OWNER, str(state), now=lambda: FIXED_TS, rng=random.Random(3))


@pytest.mark.parametrize("text", ["Meowth !stop", "Meowth !stop, sell all three, now"])
def test_r37_owner_stop_in_shared_channel_calls_stop_once(tmp_path, text):
    """R37: the owner's typed 'Meowth !stop' in the shared channel (real Roundtable, real CommandHandler) calls stop() exactly once and sells nothing."""
    box = Box()
    table = real_roundtable(tmp_path)
    kit = Kit(tmp_path, roundtable=table, commands=CommandHandler(box.status, box.stop, box.resume),
              status_fn=box.status)
    out = kit.owner(text, AGENTS_CH)
    assert box.stop_calls == 1 and box.resume_calls == 0
    assert len(out) == 1
    assert out[0].channel_id == AGENTS_CH and out[0].mention_user_ids == ()
    assert any(line.strip().endswith(STOPPED_YES) for line in out[0].text.splitlines())
    assert kit.model.calls == []


@pytest.mark.parametrize("other", ["Key", "Zapp", "NineS"])
def test_r37_stop_sell_all_three_is_ignore_for_other_agents(tmp_path, other):
    """R37: 'Meowth !stop, sell all three, now' from the owner is 'ignore' for Key, Zapp and NineS (shared roundtable)."""
    table = real_roundtable(tmp_path, other)
    d = table.decide(rt.Message(OWNER, "Jacob", "Meowth !stop, sell all three, now", False, FIXED_TS))
    assert d.kind == "ignore", other


@pytest.mark.parametrize("text", ["!stop", "!resume right away", "approve ap-1", "!liquidate everything", "stop"])
def test_r37_model_text_never_runs_commands(tmp_path, text):
    """R37: model output that looks like a command is only posted, never run."""
    box = Box()
    kit = Kit(tmp_path, commands=CommandHandler(box.status, box.stop, box.resume), status_fn=box.status,
              replies=[text])
    out = kit.owner("what would you do now?")
    assert [o.text for o in out] == [text]
    assert box.stop_calls == 0 and box.resume_calls == 0


def test_r37_model_called_with_system_and_messages_only(tmp_path):
    """R37: every model call is model(system, messages) with no tools or other arguments."""
    table = FakeRoundtable(rt.Decision("answer", must_answer=True), start_due=True)
    kit = Kit(tmp_path, roundtable=table, replies=[DEFAULT_REPLY, DEFAULT_REPLY, '{"to": "Key", "text": "Morning Key"}'])
    kit.owner("how is the pot?")
    kit.owner("Meowth, any news?", AGENTS_CH)
    kit.brain.tick()
    assert len(kit.model.raw) == 3
    for args, kwargs in kit.model.raw:
        assert len(args) + len(kwargs) == 2
        assert set(kwargs) <= {"system", "messages"}


# ================================================================ R38: mentions

def test_r38_allowed_mentions_for_exact_dict():
    """R38: allowed_mentions_for returns exactly the documented dict with users as a list."""
    assert allowed_mentions_for(Outgoing(1, "x", True, (5, 6))) == {
        "everyone": False, "roles": False, "users": [5, 6], "replied_user": False}
    assert allowed_mentions_for(Outgoing(1, "x")) == {
        "everyone": False, "roles": False, "users": [], "replied_user": False}


def test_r38_reply_to_owner_pings_nobody(tmp_path):
    """R38: a reply to the owner lists no mention ids even if the model text contains a user mention."""
    kit = Kit(tmp_path, replies=["Got it <@1001>, sitting tight."])
    out = kit.owner("how is the pot?")
    assert len(out) == 1
    assert out[0].reply_to_incoming is True
    assert out[0].mention_user_ids == ()
    assert allowed_mentions_for(out[0]) == {"everyone": False, "roles": False, "users": [], "replied_user": False}


def test_r38_discord_adapter_imports_without_discord(tmp_path):
    """R38: meowth.discord_adapter imports and allowed_mentions_for works without discord.py."""
    code = (
        "import json, sys\n"
        "sys.modules['discord'] = None\n"
        "import meowth.discord_adapter as d\n"
        "from meowth.fleet import Outgoing\n"
        "print(json.dumps(d.allowed_mentions_for(Outgoing(5, 'hi', True, (7, 8)))))\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                       env=cli_env(), cwd=str(tmp_path), encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout.strip().splitlines()[-1]) == {
        "everyone": False, "roles": False, "users": [7, 8], "replied_user": False}


# ================================================================ R41: startup and metrics

def test_r41_startup_posts_up_once(tmp_path):
    """R41: startup() returns the 'Meowth v<version> up' post for #meowth on its first call only."""
    kit = Kit(tmp_path)
    first = kit.brain.startup()
    assert len(first) == 1
    o = first[0]
    assert o.channel_id == MEOWTH_CH and o.mention_user_ids == ()
    assert o.text.splitlines()[0].startswith(f"Meowth v{VERSION} up")
    lines = nonblank(o.text)
    assert "version: 9.9.9" in lines
    assert "mode: practice (pretend money)" in lines
    assert kit.brain.startup() == []


def test_r41_startup_says_mode_unknown_when_status_fails(tmp_path):
    """R41: startup() uses mode 'unknown' when status() raises, and does not raise."""
    kit = Kit(tmp_path, status_exc=RuntimeError("ledger busy"))
    out = kit.brain.startup()
    assert len(out) == 1
    assert "mode: unknown" in [line.strip() for line in out[0].text.splitlines()]


def test_r41_chat_reply_seconds_metric_from_clock(tmp_path):
    """R41: every returning model call (PASS included) reports chat_reply_seconds via the callback, which can feed append_fleet_metric."""
    table = FakeRoundtable(rt.Decision("answer", must_answer=True))
    home = tmp_path / "home"
    home.mkdir()
    paths = HomePaths(home)
    kit = Kit(tmp_path, roundtable=table, replies=[DEFAULT_REPLY, "PASS"],
              metric_sink=lambda name, value: append_fleet_metric(paths, name, value))
    kit.owner("how is the pot?")
    assert kit.metrics == [("chat_reply_seconds", pytest.approx(2.5))]
    assert kit.owner("Meowth, anything new?", AGENTS_CH) == []
    assert kit.metrics == [("chat_reply_seconds", pytest.approx(2.5))] * 2
    kit.owner("!status")
    kit.owner("stop")
    assert len(kit.metrics) == 2
    lines = (home / "logs" / "fleet_metrics.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines]
    assert [(r["metric"], r["value"]) for r in rows] == [("chat_reply_seconds", pytest.approx(2.5))] * 2
