"""1.1.0 unit tests: the Discord adapter's pure helpers and its chat worker thread (no discord.py needed)."""

from __future__ import annotations

import threading

import pytest

from meowth import discord_adapter as d
from meowth import persona
from meowth.fleet import Outgoing

APPROVAL = {"id": "a1", "status": "pending", "order": {"side": "buy", "symbol": "SPY", "notional_usd": 100.0},
            "expires_at": "2026-11-12T10:00:00+00:00"}


def test_approval_post_is_a_persona_line_then_the_unchanged_description():
    text = d.approval_post(APPROVAL)
    description = d.describe(APPROVAL)
    assert text.endswith("\n" + description)
    flavour = text[: -len(description) - 1]
    assert flavour.strip() and "BUY" not in flavour and "$" not in flavour
    assert not any(word in flavour.lower() for word in ("approve", "profit", "win", "safe", "sure"))


@pytest.mark.parametrize("status,changed,outcome", [
    ("approved", True, "APPROVED by the owner."),
    ("denied", True, "DENIED by the owner."),
    ("approved", False, "No change: this request is already approved."),
    ("expired", False, "No change: this request is already expired."),
])
def test_decided_post_keeps_the_1_0_text_and_adds_the_matching_line(status, changed, outcome):
    current = dict(APPROVAL, status=status)
    text = d.decided_post(current, changed)
    assert text.startswith(d.describe(current) + "\n" + outcome)
    tail = text[len(d.describe(current) + "\n" + outcome):]
    if status == "expired":
        assert tail == ""
    else:
        assert tail.startswith("\n") and tail.strip()


def test_notice_text_wraps_attention_and_plain_notices():
    attention = d.notice_text("Meowth Needs attention, no new buys: SPY differs")
    assert attention.splitlines()[-1] == "details: Meowth Needs attention, no new buys: SPY differs"
    plain = d.notice_text("Meowth: 2 order(s) are waiting for your approval.")
    assert plain.splitlines()[-1] == "Meowth: 2 order(s) are waiting for your approval."
    assert "@everyone" not in d.notice_text("ping @everyone")


def test_allowed_mentions_for_gives_a_fresh_list():
    out = Outgoing(1, "x", False, (3,))
    first = d.allowed_mentions_for(out)
    first["users"].append(9)
    assert d.allowed_mentions_for(out)["users"] == [3]


def test_worker_runs_calls_in_order_on_one_thread_and_passes_errors_on():
    worker = d._Worker()
    try:
        seen = []
        futures = [worker.submit(lambda i=i: seen.append((i, threading.current_thread().name)) or i) for i in range(5)]
        assert [f.result(timeout=5) for f in futures] == list(range(5))
        assert [i for i, _ in seen] == list(range(5))
        assert {name for _, name in seen} == {"meowth-chat"}

        def boom():
            raise ValueError("bad")

        with pytest.raises(ValueError):
            worker.submit(boom).result(timeout=5)
    finally:
        worker.stop()


def test_from_settings_reads_the_agents_channel(tmp_path, ledger, approvals):
    settings = {"DISCORD_BOT_TOKEN": "x", "MEOWTH_DISCORD_CHANNEL_ID": "500", "MEOWTH_OWNER_USER_ID": "1",
                "AGENTS_CHANNEL_ID": "600"}
    adapter = d.DiscordAdapter.from_settings(tmp_path, settings, approvals, ledger)
    assert adapter.agents_channel_id == 600 and adapter.chat_channels() == {500, 600}
    assert adapter.enabled is False  # the sandbox flags block Discord in tests
    assert "x" not in adapter.disabled_reason.split()


def test_say_lines_used_by_the_adapter_are_short():
    for kind in ("approval", "approved", "denied"):
        assert len(persona.say(kind)) < 300
