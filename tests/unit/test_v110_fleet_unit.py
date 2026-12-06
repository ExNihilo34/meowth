"""1.1.0 unit tests: FleetBrain's state file, parsing of the owner's first word, and failure handling."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

import pytest

from meowth import fleet as fleet_module
from meowth.commands import CommandHandler
from meowth.fleet import FleetBrain, IncomingMessage, first_word, strip_leading_mentions
from meowth.llm import ChatResult, UsageMeter

OWNER, MY_BOT, CLAUDIA, MEOWTH_CH, AGENTS_CH = 1001, 4, 77, 500, 600
T0 = datetime(2026, 11, 11, 15, 0, tzinfo=timezone.utc)
REQUEST = ("Certification request P-1: NineS proposes for Zapp: tweak (metric: m). <@4>: please reply "
           "'certify P-1 yes' or 'certify P-1 no' within 48 h.")


def status():
    return {
        "mode": "practice", "live_paused": False, "trading_paused": "", "cash_usd": 100.0, "invested_usd": 0.0,
        "equity_usd": 100.0, "lifetime_income_usd": 0.0, "pot_cap_usd": 300.0, "stopped": False,
        "index_core": "off", "positions": [], "prices_missing": [], "pending_approvals": [], "open_orders": [],
        "prices_source": "bundled", "next_rebalance": "x", "next_trading_window": "y",
    }


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


def brain(tmp_path, model=None, clock=None, metric=None, replies=None):
    clock = clock or Clock()
    replies = list(replies or [])
    calls = []

    def default_model(system, messages):
        calls.append(messages)
        reply = replies.pop(0) if replies else "YES: fine"
        if isinstance(reply, BaseException):
            raise reply
        return reply if isinstance(reply, ChatResult) else ChatResult(reply, 10, 5)

    meter = UsageMeter(tmp_path / "usage.json", 5.0, 2.0, 10.0, 60, now=clock)
    made = FleetBrain(owner_id=OWNER, meowth_channel_id=MEOWTH_CH, agents_channel_id=AGENTS_CH, roundtable=None,
                      my_bot_id=MY_BOT, claudia_bot_id=CLAUDIA, model=model or default_model, meter=meter,
                      status=status, commands=CommandHandler(status, lambda: None, lambda: None),
                      state_dir=tmp_path / "chat", version="9.9.9", metric=metric, now=clock)
    return made, calls, meter


def claudia(text=REQUEST):
    return IncomingMessage(AGENTS_CH, CLAUDIA, "Claudia", text, True)


def owner(text):
    return IncomingMessage(MEOWTH_CH, OWNER, "Jacob", text)


@pytest.mark.parametrize("text,word", [
    ("hey hi stop", "hi"),  # at most one greeting
    ("Meowth Meowth stop", "meowth"),  # the name once
    ("<@4>stop now", "stop"),
    ("<@!4> <@&9> <#5> Meowth: hey sell", "sell"),
    ("Meowth's stop", "meowths"),
    ("   ", ""),
    ("STOP!!!", "stop"),
])
def test_first_word(text, word):
    assert first_word(text) == word


def test_strip_leading_mentions_keeps_later_mentions():
    assert strip_leading_mentions("<@4> <@!5> hi <@6>") == "hi <@6>"


def test_damaged_state_file_blocks_certification_for_the_day_also_after_restart(tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    folder = tmp_path / "chat"
    folder.mkdir()
    (folder / "fleet_state.json").write_text('{"turns": "not a list"}', encoding="utf-8")
    clock = Clock()
    first, calls, _ = brain(tmp_path, clock=clock)
    assert (folder / "fleet_state.json.bad").exists()
    assert first.on_message(claudia()) == [] and calls == []
    again, calls, _ = brain(tmp_path, clock=clock)  # a restart on the same UTC day stays closed
    assert again.on_message(claudia()) == [] and calls == []
    clock.now = T0 + timedelta(days=1)
    assert [o.text for o in again.on_message(claudia())] == ["certify P-1 yes - fine"]
    assert any("damaged" in r.getMessage() for r in caplog.records)


def test_state_write_failure_is_logged_never_raised(tmp_path, monkeypatch):
    made, _, _ = brain(tmp_path, replies=["answer one"])

    def refuse(*args, **kwargs):
        raise PermissionError("in use")

    monkeypatch.setattr(fleet_module, "replace_with_retry", refuse)
    assert [o.text for o in made.on_message(owner("question one"))] == ["answer one"]
    assert list((tmp_path / "chat").glob("*.tmp")) == []


def test_state_is_utf8_json_and_survives_restart(tmp_path):
    made, calls, _ = brain(tmp_path, replies=["Café ☕ is closed, boss.", "second"])
    made.on_message(owner("naïve question ☕"))
    raw = (tmp_path / "chat" / "fleet_state.json").read_bytes().decode("utf-8")
    assert "naïve question ☕" in raw
    again, calls, _ = brain(tmp_path, replies=["x"])
    again.on_message(owner("next"))
    assert calls[-1][0] == {"role": "user", "content": "naïve question ☕"}


def test_bad_token_counts_still_count_a_call_and_metric_errors_are_swallowed(tmp_path):
    def broken_metric(name, value):
        raise OSError("disk full")

    def model(system, messages):
        return ChatResult("Fine, boss.", -3, 2)  # a broken adapter answer

    made, _, meter = brain(tmp_path, model=model, metric=broken_metric)
    assert [o.text for o in made.on_message(owner("hello there"))] == ["Fine, boss."]
    assert meter.calls_today() == 1 and meter.spent_this_month() == 0


def test_status_failure_means_chat_paused_once_and_startup_mode_unknown(tmp_path):
    def broken():
        raise RuntimeError("busy")

    made, calls, _ = brain(tmp_path)
    made.status = broken
    out = made.on_message(owner("how is the pot?"))
    assert len(out) == 1 and "!status" in out[0].text and calls == []
    assert made.on_message(owner("again?")) == []
    assert "mode: unknown" in made.startup()[0].text.splitlines()


def test_learn_my_bot_id_only_fills_a_missing_id(tmp_path):
    made, _, _ = brain(tmp_path)
    made.my_bot_id = None
    assert made.on_message(claudia()) == []  # no id yet: requests cannot be matched
    made.learn_my_bot_id(MY_BOT)
    made.learn_my_bot_id(12345)  # a different id later is only logged
    assert made.my_bot_id == MY_BOT
    assert len(made.on_message(claudia())) == 1


def test_cert_ids_and_calls_are_stored_before_the_model_call(tmp_path):
    seen = {}

    def model(system, messages):
        seen.update(json.loads((tmp_path / "chat" / "fleet_state.json").read_text(encoding="utf-8")))
        raise RuntimeError("crash in the middle")

    made, _, _ = brain(tmp_path, model=model)
    assert made.on_message(claudia()) == []
    assert seen["cert_ids"] == ["P-1"] and seen["cert_calls"] == 1


def test_empty_owner_message_after_mentions_posts_nothing(tmp_path):
    made, calls, _ = brain(tmp_path)
    assert made.on_message(owner("<@4>")) == [] and calls == []


def test_tick_without_roundtable_or_allowance_asks_nothing(tmp_path):
    class Table:
        def start_due(self):
            raise AssertionError("not asked when the meter refuses")

    made, calls, meter = brain(tmp_path)
    assert made.tick() == []
    made.roundtable = Table()
    for _ in range(60):
        meter.record(0, 0)
    assert made.tick() == [] and calls == []


# ---------------------------------------------------------------- review round 1: F2, F3, F5

def state_file(tmp_path):
    folder = tmp_path / "chat"
    folder.mkdir(exist_ok=True)
    return folder / "fleet_state.json"


@pytest.mark.parametrize("raw", ['{"turns": []}'.encode("utf-16"), b"\xff\xfe\x00\x81", b"[" * 100_000],
                         ids=["utf16", "bad-bytes", "deep-nesting"])
def test_non_utf8_state_file_is_damaged_not_a_crash(tmp_path, raw):
    """F2: FleetBrain() never raises for a non-UTF-8 state file: .bad copy, certification closed today."""
    path = state_file(tmp_path)
    path.write_bytes(raw)
    made, calls, _ = brain(tmp_path, replies=["Fine, boss."])
    assert (path.parent / "fleet_state.json.bad").read_bytes() == raw
    assert json.loads(path.read_text(encoding="utf-8"))["cert_blocked_day"] == T0.date().isoformat()
    assert made.on_message(claudia()) == [] and calls == []
    assert [o.text for o in made.on_message(owner("how is it going?"))] == ["Fine, boss."]


def test_damaged_state_file_stays_when_the_fresh_file_cannot_be_written(tmp_path, monkeypatch):
    """F3: copy to .bad first, then replace; a failed replace leaves the damaged file, so a restart the
    same day is still closed for certification."""
    path = state_file(tmp_path)
    path.write_text('{"turns": "not a list"}', encoding="utf-8")
    real = fleet_module.replace_with_retry

    def disk_full(src, dst, *args, **kwargs):
        if str(src).endswith(".tmp"):
            raise OSError(28, "No space left on device")
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(fleet_module, "replace_with_retry", disk_full)
    clock = Clock()
    first, calls, _ = brain(tmp_path, clock=clock)
    assert path.read_text(encoding="utf-8") == '{"turns": "not a list"}'
    assert (path.parent / "fleet_state.json.bad").exists()
    assert first.on_message(claudia()) == [] and calls == []
    monkeypatch.undo()
    again, calls, _ = brain(tmp_path, clock=clock)  # restart: still damaged, still closed today
    assert again.on_message(claudia()) == [] and calls == []


def test_no_certification_call_when_the_id_cannot_be_stored(tmp_path, monkeypatch):
    """F5: _save() reports failure and the certification call is not made (fail closed), nothing counted."""
    made, calls, meter = brain(tmp_path)

    def refuse(*args, **kwargs):
        raise PermissionError("in use")

    monkeypatch.setattr(fleet_module, "replace_with_retry", refuse)
    assert made.on_message(claudia()) == [] and calls == []
    assert meter.calls_today() == 0
    assert made._state["cert_ids"] == [] and made._state["cert_calls"] == 0
    monkeypatch.undo()
    assert [o.text for o in made.on_message(claudia())] == ["certify P-1 yes - fine"]  # stored now: one call
    assert made.on_message(claudia()) == [] and len(calls) == 1


def test_unreadable_state_file_is_kept_and_read_again_later(tmp_path, monkeypatch):
    """F5: a read OSError at start keeps the healthy file (never overwritten) and the read is retried;
    the stored ids then still block a second answer."""
    path = state_file(tmp_path)
    healthy = {"turns": [{"role": "user", "content": "old question"}, {"role": "assistant", "content": "old"}],
               "paused_day": None, "cert_day": "2026-11-10", "cert_calls": 1, "cert_ids": ["P-1"],
               "cert_blocked_day": None}
    path.write_text(json.dumps(healthy), encoding="utf-8")
    original = path.read_bytes()
    real = fleet_module.read_bytes_with_retry
    blocked = {"on": True}

    def locked(target, *args, **kwargs):
        if blocked["on"] and target.name == "fleet_state.json":
            raise PermissionError("held by the virus scanner")
        return real(target, *args, **kwargs)

    monkeypatch.setattr(fleet_module, "read_bytes_with_retry", locked)
    made, calls, _ = brain(tmp_path, replies=["new answer", "YES: fine"])
    assert [o.text for o in made.on_message(owner("new question"))] == ["new answer"]
    assert path.read_bytes() == original  # not overwritten with an empty state
    assert made.on_message(claudia()) == [] and len(calls) == 1  # ids unknown: no certification call
    blocked["on"] = False
    assert made.on_message(claudia()) == [] and len(calls) == 1  # P-1 was answered before the restart
    other = REQUEST.replace("P-1", "P-2")
    assert [o.text for o in made.on_message(claudia(other))] == ["certify P-2 yes - fine"]
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["cert_ids"] == ["P-1", "P-2"]
    assert [t["content"] for t in saved["turns"]] == ["old question", "old", "new question", "new answer"]


def test_unreadable_state_file_is_not_overwritten_by_a_meowth_reply(tmp_path, monkeypatch):
    """F5: while the file cannot be read, #meowth replies go on but the file is never replaced."""
    path = state_file(tmp_path)
    path.write_text('{"turns": [], "cert_ids": ["P-9"]}', encoding="utf-8")

    def locked(target, *args, **kwargs):
        raise PermissionError("locked")

    monkeypatch.setattr(fleet_module, "read_bytes_with_retry", locked)
    monkeypatch.setattr(fleet_module, "STATE_RETRY_SECONDS", 0.0)
    made, _, _ = brain(tmp_path, replies=["one", "two"])
    made.on_message(owner("first"))
    made.on_message(owner("second"))
    assert path.read_text(encoding="utf-8") == '{"turns": [], "cert_ids": ["P-9"]}'
