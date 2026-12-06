"""1.1.0 unit tests: the Discord adapter's async paths with fake discord clients (no discord.py, no network).

A small fake `discord` module stands in for discord.py (the same names and keyword arguments the
adapter uses). The tests that post remove the dry-run flags, because the adapter refuses to send
anything while they are set; the fake channels only record what would have been sent.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import threading
import types
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from meowth import discord_adapter as d
from meowth.fleet import IncomingMessage, Outgoing

OWNER, OTHER, BOT_ID, MEOWTH_CH, AGENTS_CH = 1001, 2002, 4, 500, 600
APPROVAL = {"id": "a1", "status": "pending", "order": {"side": "buy", "symbol": "SPY", "notional_usd": 100.0},
            "expires_at": "2026-11-12T10:00:00+00:00"}


def fake_discord(refuse_message_content: bool = False) -> types.ModuleType:
    """A stand-in for discord.py: Client, Intents, AllowedMentions, Object, ui, PrivilegedIntentsRequired."""
    mod = types.ModuleType("discord")
    mod.built = []

    class PrivilegedIntentsRequired(Exception):
        def __init__(self, shard_id):
            super().__init__("privileged intents are required")
            self.shard_id = shard_id

    class Intents:
        def __init__(self):
            self.guilds = self.guild_messages = self.message_content = False

        @classmethod
        def none(cls):
            return cls()

    class AllowedMentions:
        def __init__(self, *, everyone=True, users=True, roles=True, replied_user=True):
            self.everyone, self.users, self.roles, self.replied_user = everyone, users, roles, replied_user

    class Object:
        def __init__(self, id):
            self.id = id

    class Channel:
        def __init__(self, sent, channel_id):
            self.sent, self.channel_id = sent, channel_id

        async def send(self, content=None, **kwargs):
            self.sent.append((self.channel_id, content, kwargs))

    class Client:
        def __init__(self, *, intents):
            self.intents = intents
            self.user = SimpleNamespace(id=BOT_ID)
            self.sent = []
            self.started = False
            self._closed = False
            mod.built.append(self)

        async def start(self, token):
            if refuse_message_content and self.intents.message_content:
                raise PrivilegedIntentsRequired(None)
            self.started = True  # a connection that ends at once

        async def close(self):
            self._closed = True

        def is_closed(self):
            return self._closed

        async def wait_until_ready(self):
            return None

        def get_partial_messageable(self, channel_id):
            return Channel(self.sent, channel_id)

    mod.PrivilegedIntentsRequired = PrivilegedIntentsRequired
    mod.Intents = Intents
    mod.AllowedMentions = AllowedMentions
    mod.Object = Object
    mod.Client = Client
    mod.ButtonStyle = SimpleNamespace(success="success", danger="danger")
    mod.ui = SimpleNamespace(View=lambda timeout=None: SimpleNamespace(add_item=lambda item: None),
                             Button=lambda **kwargs: kwargs)
    return mod


class FakeFleet:
    """Records every call with the thread it ran on; on_message can be held on a gate."""

    def __init__(self, gate: threading.Event | None = None):
        self.gate = gate
        self.calls: list[tuple[str, object, str]] = []
        self.started = threading.Event()

    def _note(self, name, value):
        self.calls.append((name, value, threading.current_thread().name))

    def learn_my_bot_id(self, user_id):
        self._note("learn", user_id)

    def startup(self):
        self._note("startup", None)
        return [Outgoing(MEOWTH_CH, "Meowth v9.9.9 up")]

    def tick(self):
        self._note("tick", None)
        return []

    def on_message(self, msg: IncomingMessage):
        self._note("message", msg.content)
        self.started.set()
        if self.gate is not None and msg.content == "slow question":
            assert self.gate.wait(5)
        return [Outgoing(msg.channel_id, f"re: {msg.content}", reply_to_incoming=True)]

    def messages(self):
        return [value for name, value, _ in self.calls if name == "message"]


class FakeApprovals:
    def __init__(self):
        self.decided = []

    def pending(self):
        return []

    def approve(self, approval_id, by):
        self.decided.append(("approve", approval_id, by))
        return True

    deny = approve

    def get(self, approval_id):
        return dict(APPROVAL, status="approved")


class FakeLedger:
    def __init__(self):
        self.entries = []

    def log(self, kind, message, data=None):
        self.entries.append((kind, message, data))


@pytest.fixture
def discord_module(monkeypatch):
    module = fake_discord()
    monkeypatch.setitem(sys.modules, "discord", module)
    return module


def make_adapter(tmp_path, fleet=None):
    return d.DiscordAdapter(tmp_path, "test-token-not-real", MEOWTH_CH, OWNER, FakeApprovals(), FakeLedger(),
                            fleet=fleet, agents_channel_id=AGENTS_CH)


def message(text, author=OWNER, channel=MEOWTH_CH, bot=False):
    return SimpleNamespace(
        author=SimpleNamespace(id=author, display_name="Jacob", name="jacob", bot=bot),
        channel=SimpleNamespace(id=channel), content=text, created_at=datetime(2026, 11, 11, tzinfo=timezone.utc),
        to_reference=lambda fail_if_not_exists=True: ("reference", fail_if_not_exists),
    )


def assert_no_pings(allowed):
    assert (allowed.everyone, allowed.roles, allowed.users, allowed.replied_user) == (False, False, [], False)


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, timeout=10))


# ---------------------------------------------------------------- PrivilegedIntentsRequired fallback

def test_refused_message_content_intent_reconnects_with_the_1_0_intents(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.ERROR)
    module = fake_discord(refuse_message_content=True)
    monkeypatch.setitem(sys.modules, "discord", module)
    adapter = make_adapter(tmp_path, FakeFleet())
    run(adapter._main())
    first, second = module.built
    assert (first.intents.guilds, first.intents.guild_messages, first.intents.message_content) == (True, True, True)
    assert (second.intents.guilds, second.intents.guild_messages, second.intents.message_content) == (False,) * 3
    assert second.started and first.is_closed() and second.is_closed()
    assert adapter.intents_refused is True
    note = json.loads((tmp_path / "data" / d.INTENTS_FILE).read_text(encoding="utf-8"))
    assert note["message_content_refused"] is True
    assert "Message Content Intent" in caplog.text and "Developer Portal" in caplog.text
    assert "test-token-not-real" not in caplog.text


# ---------------------------------------------------------------- on_ready, replies and button edits

def test_on_ready_posts_startup_after_each_connect_on_the_worker(tmp_path, discord_module, real_orders):
    fleet = FakeFleet()
    adapter = make_adapter(tmp_path, fleet)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / d.INTENTS_FILE).write_text('{"message_content_refused": true}', encoding="utf-8")
    try:
        client = adapter.build_client(discord_module, True)

        async def two_connects():
            await client.on_ready()
            await client.on_ready()  # a reconnect: startup() is asked again and its list posted again

        run(two_connects())
    finally:
        adapter._worker.stop()
    assert [name for name, _, _ in fleet.calls] == ["learn", "startup", "learn", "startup"]
    assert {thread for _, _, thread in fleet.calls} == {"meowth-chat"}
    assert [(channel, text) for channel, text, _ in client.sent] == [(MEOWTH_CH, "Meowth v9.9.9 up")] * 2
    for _, _, kwargs in client.sent:
        assert_no_pings(kwargs["allowed_mentions"])
    assert not (tmp_path / "data" / d.INTENTS_FILE).exists()  # a connection with the intent clears the note


def test_owner_reply_references_his_message_without_pinging_him(tmp_path, discord_module, real_orders):
    adapter = make_adapter(tmp_path, FakeFleet())
    try:
        client = adapter.build_client(discord_module, True)
        run(client.on_message(message("how is the pot?")))
    finally:
        adapter._worker.stop()
    [(channel, text, kwargs)] = client.sent
    assert (channel, text) == (MEOWTH_CH, "re: how is the pot?")
    assert kwargs["reference"] == ("reference", False) and kwargs["mention_author"] is False
    assert_no_pings(kwargs["allowed_mentions"])


def test_peer_post_may_ping_only_the_listed_peer(tmp_path, discord_module, real_orders):
    adapter = make_adapter(tmp_path)
    client = adapter.build_client(discord_module, True)
    run(adapter.post(client, discord_module, [Outgoing(AGENTS_CH, "hey Zapp", mention_user_ids=(77,))]))
    [(_, _, kwargs)] = client.sent
    allowed = kwargs["allowed_mentions"]
    assert (allowed.everyone, allowed.roles, allowed.replied_user) == (False, False, False)
    assert [user.id for user in allowed.users] == [77] and "reference" not in kwargs


def test_button_edits_and_refusals_carry_allowed_mentions(tmp_path, discord_module, real_orders):
    adapter = make_adapter(tmp_path)
    client = adapter.build_client(discord_module, True)
    responses = []

    class Response:
        async def edit_message(self, **kwargs):
            responses.append(("edit", kwargs))

        async def send_message(self, content=None, **kwargs):
            responses.append(("send", dict(kwargs, content=content)))

    def press(user_id):
        return SimpleNamespace(data={"custom_id": "meowth:approve:a1"}, user=SimpleNamespace(id=user_id),
                               response=Response())

    run(client.on_interaction(press(OTHER)))
    run(client.on_interaction(press(OWNER)))
    (refused_kind, refused), (edit_kind, edit) = responses
    assert refused_kind == "send" and refused["ephemeral"] is True
    assert_no_pings(refused["allowed_mentions"])
    assert edit_kind == "edit" and edit["view"] is None and "APPROVED by the owner." in edit["content"]
    assert_no_pings(edit["allowed_mentions"])
    assert adapter.approvals.decided == [("approve", "a1", "discord:owner")]


# ---------------------------------------------------------------- the worker stays off the event loop

def test_a_slow_fleet_call_never_blocks_the_event_loop(tmp_path, discord_module, real_orders):
    gate = threading.Event()
    fleet = FakeFleet(gate)
    adapter = make_adapter(tmp_path, fleet)
    loop_thread = {}
    try:
        client = adapter.build_client(discord_module, True)

        async def scenario():
            loop_thread["name"] = threading.current_thread().name
            slow = asyncio.create_task(client.on_message(message("slow question")))
            while not fleet.started.is_set():
                await asyncio.sleep(0.005)
            beats = 0
            for _ in range(5):  # the loop keeps turning (heartbeat, buttons) while the model call runs
                await asyncio.sleep(0.01)
                beats += 1
            assert not slow.done()
            gate.set()
            await slow
            return beats

        assert run(scenario()) == 5
    finally:
        adapter._worker.stop()
    [(_, _, thread)] = fleet.calls
    assert thread == "meowth-chat" and thread != loop_thread["name"]


# ---------------------------------------------------------------- F6: command priority and stale messages

class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def queue_behind_a_slow_call(adapter, client, fleet, gate, later, before_release=None):
    """Hold 'slow question' on the worker, queue the `later` messages in order, then release it."""
    async def scenario():
        first = asyncio.create_task(client.on_message(message("slow question")))
        while not fleet.started.is_set():
            await asyncio.sleep(0.005)
        tasks = []
        for item in later:
            tasks.append(asyncio.create_task(client.on_message(item)))
            await asyncio.sleep(0.02)  # each one is queued before the next
        if before_release is not None:
            before_release()
        gate.set()
        await asyncio.gather(first, *tasks)

    run(scenario())


def test_owner_stop_goes_ahead_of_queued_model_work(tmp_path, discord_module, real_orders):
    gate = threading.Event()
    fleet = FakeFleet(gate)
    adapter = make_adapter(tmp_path, fleet)
    try:
        client = adapter.build_client(discord_module, True)
        queue_behind_a_slow_call(adapter, client, fleet, gate, [
            message("second question"), message("Zapp, what do you think?", author=OTHER, channel=AGENTS_CH),
            message("!stop now"),
        ])
    finally:
        adapter._worker.stop()
    assert fleet.messages() == ["slow question", "!stop now", "second question", "Zapp, what do you think?"]


def test_queued_message_older_than_120_seconds_is_dropped_without_a_call(tmp_path, discord_module, real_orders):
    gate = threading.Event()
    fleet = FakeFleet(gate)
    adapter = make_adapter(tmp_path, fleet)
    clock = Clock()
    adapter._worker = d._Worker(clock=clock)
    try:
        client = adapter.build_client(discord_module, True)

        def two_minutes_pass():
            clock.now += d.STALE_SECONDS + 1

        queue_behind_a_slow_call(adapter, client, fleet, gate, [message("stale question"), message("!status")],
                                 before_release=two_minutes_pass)
    finally:
        adapter._worker.stop()
    assert fleet.messages() == ["slow question", "!status"]  # the stale one never reached FleetBrain
    assert [text for _, text, _ in client.sent] == ["re: slow question", "re: !status"]


def test_a_message_queued_120_seconds_or_less_is_still_answered(tmp_path, discord_module, real_orders):
    gate = threading.Event()
    fleet = FakeFleet(gate)
    adapter = make_adapter(tmp_path, fleet)
    clock = Clock()
    adapter._worker = d._Worker(clock=clock)
    try:
        client = adapter.build_client(discord_module, True)

        def almost_two_minutes():
            clock.now += d.STALE_SECONDS

        queue_behind_a_slow_call(adapter, client, fleet, gate, [message("patient question")],
                                 before_release=almost_two_minutes)
    finally:
        adapter._worker.stop()
    assert fleet.messages() == ["slow question", "patient question"]


@pytest.mark.parametrize("incoming,urgent", [
    (IncomingMessage(MEOWTH_CH, OWNER, "Jacob", "!stop"), True),
    (IncomingMessage(AGENTS_CH, OWNER, "Jacob", "Meowth !STATUS please"), True),
    (IncomingMessage(MEOWTH_CH, OWNER, "Jacob", "stop buying"), False),       # plain words: how_to, not a command
    (IncomingMessage(MEOWTH_CH, OWNER, "Jacob", "!liquidate"), False),        # not one of Meowth's commands
    (IncomingMessage(AGENTS_CH, OTHER, "Zapp", "!stop"), False),              # not the owner
    (IncomingMessage(AGENTS_CH, OWNER, "Jacob", "!stop", is_bot=True), False),
])
def test_only_the_owners_typed_commands_are_urgent(tmp_path, incoming, urgent):
    assert make_adapter(tmp_path).is_owner_command(incoming) is urgent


# ---------------------------------------------------------------- N1: safety words go first, Claudia never dropped

CLAUDIA = 7007


def test_owner_safety_word_goes_ahead_and_is_never_dropped(tmp_path, discord_module, real_orders):
    gate = threading.Event()
    fleet = FakeFleet(gate)
    adapter = make_adapter(tmp_path, fleet)
    clock = Clock()
    adapter._worker = d._Worker(clock=clock)
    try:
        client = adapter.build_client(discord_module, True)

        def two_minutes_pass():
            clock.now += d.STALE_SECONDS + 1

        queue_behind_a_slow_call(adapter, client, fleet, gate, [
            message("second question"), message("<@4> Meowth, hey SELL everything"),
        ], before_release=two_minutes_pass)
    finally:
        adapter._worker.stop()
    # the safety word ran first (so the owner gets his how_to pointer); the stale question was dropped
    assert fleet.messages() == ["slow question", "<@4> Meowth, hey SELL everything"]
    assert [text for _, text, _ in client.sent] == ["re: slow question", "re: <@4> Meowth, hey SELL everything"]


def test_claudias_messages_are_never_dropped_as_stale(tmp_path, discord_module, real_orders):
    gate = threading.Event()
    fleet = FakeFleet(gate)
    fleet.claudia_bot_id = CLAUDIA
    adapter = make_adapter(tmp_path, fleet)
    clock = Clock()
    adapter._worker = d._Worker(clock=clock)
    try:
        client = adapter.build_client(discord_module, True)

        def an_hour_passes():
            clock.now += d.STALE_SECONDS * 30

        queue_behind_a_slow_call(adapter, client, fleet, gate, [
            message("certify proposal p1", author=CLAUDIA, channel=AGENTS_CH, bot=True),
            message("peer chatter", author=OTHER, channel=AGENTS_CH, bot=True),
        ], before_release=an_hour_passes)
    finally:
        adapter._worker.stop()
    assert fleet.messages() == ["slow question", "certify proposal p1"]  # the peer's old message was dropped


@pytest.mark.parametrize("incoming,first", [
    (IncomingMessage(MEOWTH_CH, OWNER, "Jacob", "stop buying"), True),
    (IncomingMessage(MEOWTH_CH, OWNER, "Jacob", "Meowth: hi, Approve."), True),
    (IncomingMessage(AGENTS_CH, OWNER, "Jacob", "<@4> pause please"), True),
    (IncomingMessage(MEOWTH_CH, OWNER, "Jacob", "should I stop?"), False),     # not the first word
    (IncomingMessage(MEOWTH_CH, OTHER, "Zapp", "stop"), False),               # not the owner
    (IncomingMessage(MEOWTH_CH, OWNER, "Jacob", "sell", is_bot=True), False),
])
def test_only_the_owners_safety_words_are_urgent(tmp_path, incoming, first):
    assert make_adapter(tmp_path).is_owner_safety_word(incoming) is first


def test_claudia_is_recognised_only_by_the_fleets_claudia_bot_id(tmp_path):
    fleet = FakeFleet()
    adapter = make_adapter(tmp_path, fleet)
    from_claudia = IncomingMessage(AGENTS_CH, CLAUDIA, "Claudia", "certify", is_bot=True)
    assert adapter.is_from_claudia(from_claudia) is False  # no claudia_bot_id configured
    fleet.claudia_bot_id = CLAUDIA
    assert adapter.is_from_claudia(from_claudia) is True
    assert adapter.is_from_claudia(IncomingMessage(AGENTS_CH, OTHER, "Zapp", "certify", is_bot=True)) is False


def test_worker_order_staleness_and_stop():
    clock = Clock()
    worker = d._Worker(clock=clock)
    gate, running = threading.Event(), threading.Event()
    ran = []
    try:
        held = worker.submit(lambda: (running.set(), gate.wait(5), ran.append("held")))
        assert running.wait(5)  # a call already running is never interrupted
        normal = worker.submit(ran.append, "normal")              # a tick: never dropped, even when old
        stale = worker.submit(ran.append, "stale message", stale_result=[])
        urgent = worker.submit(ran.append, "command", urgent=True)
        clock.now += d.STALE_SECONDS + 5
        gate.set()
        for future in (held, normal, stale, urgent):
            future.result(timeout=5)
        assert ran == ["held", "command", "normal"]
        assert stale.result() == []
    finally:
        worker.stop()
    late = worker.submit(ran.append, "after stop")
    assert late.cancelled() and "after stop" not in ran
