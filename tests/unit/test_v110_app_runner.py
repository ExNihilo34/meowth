"""1.1.0 unit tests: fleet metrics, the chat STATUS dict, chat wiring in the runner, `open` and `doctor`."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from meowth import app as app_module
from meowth import persona, runner
from meowth.__main__ import chat_off_reason, main
from meowth.app import HomePaths, append_fleet_metric, build_runtime, fleet_metric_on_day
from meowth.config import Config

KEY = "sk-ant-unit-test-key-0000"
SECRET_ENV = ("ANTHROPIC_API_KEY", "AGENTS_CHANNEL_ID", "AGENT_PEERS", "CLAUDIA_BOT_USER_ID", "DISCORD_BOT_TOKEN",
              "MEOWTH_DISCORD_CHANNEL_ID", "MEOWTH_OWNER_USER_ID")
T0 = datetime(2026, 11, 11, 15, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _no_settings(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")
    for name in SECRET_ENV:
        monkeypatch.delenv(name, raising=False)


def rows(home):
    path = Path(home) / "logs" / "fleet_metrics.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


# ---------------------------------------------------------------- append_fleet_metric

def test_fleet_metric_lines_use_lf_utf8_and_utc(tmp_path):
    paths = HomePaths(tmp_path)
    append_fleet_metric(paths, "équité_usd", 1.5, now=datetime(2026, 11, 11, 10, 0))  # naive: taken as UTC
    raw = paths.fleet_metrics.read_bytes()
    assert raw.endswith(b"\n") and b"\r\n" not in raw
    row = json.loads(raw.decode("utf-8"))
    assert row == {"ts": "2026-11-11T10:00:00+00:00", "metric": "équité_usd", "value": 1.5}
    for metric, value in ((None, 1.0), ("x", "1"), ("  ", 1.0), ("x", float("-inf"))):
        append_fleet_metric(paths, metric, value)  # type: ignore[arg-type]
    assert len(rows(tmp_path)) == 1


def test_fleet_metric_retries_a_locked_file_and_never_raises(tmp_path, monkeypatch):
    paths = HomePaths(tmp_path)
    real_open = Path.open
    state = {"left": 2}

    def locked(self, *args, **kwargs):
        if self.name == "fleet_metrics.jsonl" and state["left"]:
            state["left"] -= 1
            raise PermissionError("in use")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", locked)
    monkeypatch.setattr(app_module.time, "sleep", lambda s: None)
    append_fleet_metric(paths, "equity_usd", 10.0)
    assert len(rows(tmp_path)) == 1
    state["left"] = 99
    append_fleet_metric(paths, "equity_usd", 11.0)  # gives up quietly after 5 retries
    assert state["left"] == 99 - 6
    monkeypatch.undo()
    assert len(rows(tmp_path)) == 1


def test_fleet_metric_on_day_reads_only_matching_lines(tmp_path):
    paths = HomePaths(tmp_path)
    assert fleet_metric_on_day(paths, "equity_usd", "2026-11-11") is False
    paths.logs.mkdir()
    paths.fleet_metrics.write_text('garbage\n{"ts": "2026-11-10T23:59:00+00:00", "metric": "equity_usd", "value": 1}\n'
                                   '{"ts": "2026-11-11T01:00:00Z", "metric": "chat_reply_seconds", "value": 1}\n',
                                   encoding="utf-8")
    assert fleet_metric_on_day(paths, "equity_usd", "2026-11-11") is False
    append_fleet_metric(paths, "equity_usd", 2.0, now=T0)
    assert fleet_metric_on_day(paths, "equity_usd", "2026-11-11") is True


# ---------------------------------------------------------------- the runtime's chat side

def test_chat_status_has_the_17_keys_and_chat_facts_accepts_it(tmp_path):
    runtime = build_runtime(tmp_path / "home")
    try:
        status = runtime.chat_status()
        assert tuple(status) == persona.STATUS_KEYS
        facts = persona.chat_facts(status, version="1.1.0", chat_spent_usd=0.0, chat_cap_usd=5.0)
        assert facts["mode"] == "practice (pretend money)"
        assert facts["cash"] == "$300.00" and facts["index_core"] == "off"
        assert facts["next_trading_window"].endswith("New York time")
        assert "bundled" in facts["prices_source"]
    finally:
        runtime.close()


def test_press_stop_and_resume_use_the_stop_file_like_the_dashboard(tmp_path):
    runtime = build_runtime(tmp_path / "home")
    try:
        runtime.press_stop()
        runtime.press_stop()  # already stopped: nothing new
        assert runtime.engine.stopped() and runtime.chat_status()["stopped"] is True
        runtime.press_resume()
        assert not runtime.engine.stopped()
        kinds = [entry["kind"] for entry in runtime.ledger.activity(limit=10)]
        assert kinds.count("stop") == 1 and kinds.count("resume") == 1
    finally:
        runtime.close()


def test_loop_writes_one_equity_line_per_utc_day_also_after_restart(tmp_path):
    runtime = build_runtime(tmp_path / "home")
    try:
        loop = runner.Loop(runtime, clock=lambda: T0)
        loop.fleet_metrics(T0)
        loop.fleet_metrics(T0 + timedelta(hours=1))
        assert [r["metric"] for r in rows(runtime.paths.home)] == ["equity_usd"]
        assert rows(runtime.paths.home)[0]["value"] == pytest.approx(300.0)
        runner.Loop(runtime, clock=lambda: T0).fleet_metrics(T0 + timedelta(hours=2))  # a restart the same day
        assert len(rows(runtime.paths.home)) == 1
        loop.fleet_metrics(T0 + timedelta(days=1))
        assert len(rows(runtime.paths.home)) == 2
    finally:
        runtime.close()


def test_carry_out_rebalance_writes_rebalance_runtime(tmp_path):
    runtime = build_runtime(tmp_path / "home", dry_run=True)
    try:
        runner.carry_out(runtime, "rebalance", now=T0)
        metrics = [r for r in rows(runtime.paths.home) if r["metric"] == "rebalance_runtime_s"]
        assert len(metrics) == 1 and metrics[0]["value"] >= 0
        runner.carry_out(runtime, "liquidate", now=T0)
        assert len([r for r in rows(runtime.paths.home) if r["metric"] == "rebalance_runtime_s"]) == 1
    finally:
        runtime.close()


def test_build_fleet_needs_owner_and_channel_and_wires_every_part(tmp_path):
    runtime = build_runtime(tmp_path / "home")
    try:
        assert runner.build_fleet(runtime, {}) is None
        settings = {"MEOWTH_OWNER_USER_ID": "1001", "MEOWTH_DISCORD_CHANNEL_ID": "500"}
        plain = runner.build_fleet(runtime, settings)
        assert plain.model is None and plain.roundtable is None and plain.agents_channel_id is None
        full = runner.build_fleet(runtime, {**settings, "AGENTS_CHANNEL_ID": "600", "CLAUDIA_BOT_USER_ID": "77",
                                            "AGENT_PEERS": "Zapp=1,Meowth=4", "ANTHROPIC_API_KEY": KEY})
        assert (full.agents_channel_id, full.my_bot_id, full.claudia_bot_id) == (600, 4, 77)
        assert full.roundtable.enabled and full.roundtable.me == "Meowth"
        assert isinstance(full.model, runner.MeteredModel) and full.model.meter is full.meter
        chat = full.model.chat
        assert (chat.timeout_s, chat.max_retries, chat.model) == (20.0, 1, "claude-sonnet-5-5")
        assert KEY not in repr(full.model)
        assert KEY not in repr(chat) and KEY not in repr(full.__dict__)
        assert full.meter.path == runtime.paths.home / "data" / "chat_usage.json"
        assert full.state_dir == runtime.paths.home / "data" / "chat"
        assert Path(full.roundtable.state_path).parent == runtime.paths.home / "data" / "roundtable"
        full.metric("chat_reply_seconds", 1.25)
        assert rows(runtime.paths.home)[-1]["metric"] == "chat_reply_seconds"
        no_meowth = runner.build_fleet(runtime, {**settings, "AGENTS_CHANNEL_ID": "600", "AGENT_PEERS": "Zapp=1"})
        assert no_meowth.roundtable is None and no_meowth.agents_channel_id == 600
    finally:
        runtime.close()


# ---------------------------------------------------------------- open and doctor

def test_open_cleans_up_when_nothing_holds_the_lock(tmp_path, capsys):
    home = tmp_path / "home"
    paths = HomePaths(home)
    paths.data.mkdir(parents=True)
    for create_lock in (False, True):
        if create_lock:
            paths.lock.write_bytes(b"")
        paths.dashboard_info.write_text('{"port": 8765}', encoding="utf-8")
        paths.dashboard_token.write_text("abc", encoding="utf-8")
        assert main(["open", "--home", str(home), "--no-browser"]) == 1
        assert "not running" in capsys.readouterr().out.lower()
        assert not paths.dashboard_info.exists() and not paths.dashboard_token.exists()


def test_open_while_the_lock_is_held_prints_the_address(tmp_path, capsys):
    home = tmp_path / "home"
    paths = HomePaths(home)
    lock = runner.HomeLock(paths.lock)
    assert lock.acquire()
    try:
        paths.dashboard_info.write_text('{"port": 8765}', encoding="utf-8")
        paths.dashboard_token.write_text("abc", encoding="utf-8")
        assert main(["open", "--home", str(home), "--no-browser"]) == 0
        assert "Dashboard: http://127.0.0.1:8765/" in capsys.readouterr().out
        assert paths.dashboard_info.exists() and paths.dashboard_token.exists()
    finally:
        lock.release()


@pytest.mark.parametrize("cfg,key,usage,expected", [
    (Config(), False, {"damaged": False, "spent_usd": 0.0, "calls_today": 0}, "ANTHROPIC_API_KEY"),
    (Config(chat_monthly_cap_usd=0.0), True, {"damaged": False, "spent_usd": 0.0, "calls_today": 0}, "chat_monthly_cap_usd"),
    (Config(chat_max_calls_per_day=0), True, {"damaged": False, "spent_usd": 0.0, "calls_today": 0}, "chat_max_calls_per_day"),
    (Config(), True, {"damaged": True, "spent_usd": 5.0, "calls_today": 0}, "damaged"),
    (Config(), True, {"damaged": False, "spent_usd": 5.0, "calls_today": 0}, "cap is reached"),
    (Config(), True, {"damaged": False, "spent_usd": 0.0, "calls_today": 60}, "call limit"),
    (Config(), True, {"damaged": False, "spent_usd": 0.0, "calls_today": 0}, ""),
])
def test_chat_off_reasons(cfg, key, usage, expected):
    why = chat_off_reason(cfg, key, usage)
    assert (expected in why) if expected else why == ""


def test_doctor_reports_a_damaged_spending_file_without_touching_it(tmp_path, capsys, monkeypatch):
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    (home / "data" / "chat_usage.json").write_text("{broken", encoding="utf-8")
    (home / "data" / "discord_intents.json").write_text('{"message_content_refused": true}', encoding="utf-8")
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    main(["doctor", "--home", str(home)])
    out = capsys.readouterr().out
    lines = [line.strip() for line in out.splitlines()]
    assert any(line.startswith("chat: off (") and "damaged" in line for line in lines)
    assert "chat spend this month: $5.00 of $5.00" in out
    assert "refused the Message Content Intent" in out
    assert KEY not in out
    assert (home / "data" / "chat_usage.json").read_text(encoding="utf-8") == "{broken"
    assert not os.path.exists(home / "data" / "chat_usage.json.bad")


# ---------------------------------------------------------------- review round 1: F2, F4, F8(c)

UTF16_USAGE = '{"month": "2026-11", "spent_usd": 0.5, "day": "2026-11-11", "calls": 1}'.encode("utf-16")
CHAT_SETTINGS = {"MEOWTH_OWNER_USER_ID": "1001", "MEOWTH_DISCORD_CHANNEL_ID": "500", "ANTHROPIC_API_KEY": KEY}


def test_doctor_reports_a_utf16_spending_file_as_damaged(tmp_path, capsys, monkeypatch):
    """F2: doctor prints 'chat: off (...damaged...)' instead of failing with a codec error."""
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    (home / "data" / "chat_usage.json").write_bytes(UTF16_USAGE)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    main(["doctor", "--home", str(home)])
    lines = [line.strip() for line in capsys.readouterr().out.splitlines()]
    assert any(line.startswith("chat: off (") and "damaged" in line for line in lines)
    assert (home / "data" / "chat_usage.json").read_bytes() == UTF16_USAGE


def test_doctor_says_a_locked_spending_file_cannot_be_read_right_now(tmp_path, capsys, monkeypatch):
    """F8(c): an OSError is not called damaged and does not promise 'next month'."""
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    (home / "data" / "chat_usage.json").write_text("{}", encoding="utf-8")
    real = Path.read_text

    def locked(self, *args, **kwargs):
        if self.name == "chat_usage.json":
            raise PermissionError("locked")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    main(["doctor", "--home", str(home)])
    chat_line = next(line.strip() for line in capsys.readouterr().out.splitlines() if "chat: off (" in line)
    assert "cannot be read right now" in chat_line
    assert "damaged" not in chat_line and "next month" not in chat_line


def test_chat_off_reason_for_an_unreadable_file():
    usage = {"damaged": False, "unreadable": True, "spent_usd": 5.0, "calls_today": 0}
    assert "cannot be read right now" in chat_off_reason(Config(), True, usage)


def test_build_fleet_still_returns_a_fleetbrain_with_utf16_files(tmp_path):
    """F2: UTF-16 spending and state files no longer make build_fleet raise (fleet None = no commands)."""
    runtime = build_runtime(tmp_path / "home")
    try:
        data = runtime.paths.home / "data"
        (data / "chat").mkdir(parents=True, exist_ok=True)
        (data / "chat_usage.json").write_bytes(UTF16_USAGE)
        (data / "chat" / "fleet_state.json").write_bytes('{"turns": []}'.encode("utf-16"))
        fleet = runner.build_fleet(runtime, CHAT_SETTINGS)
        assert fleet is not None and fleet.meter.allow() is False
        assert (data / "chat_usage.json.bad").exists() and (data / "chat" / "fleet_state.json.bad").exists()
    finally:
        runtime.close()


def test_equity_usd_is_still_written_with_a_utf16_fleet_metrics_file(tmp_path):
    """F2: a non-UTF-8 fleet_metrics.jsonl never stops the daily equity_usd line."""
    runtime = build_runtime(tmp_path / "home")
    try:
        paths = runtime.paths
        paths.logs.mkdir(parents=True, exist_ok=True)
        old = '{"ts": "2026-11-10T10:00:00+00:00", "metric": "equity_usd", "value": 1.0}\n'
        paths.fleet_metrics.write_bytes(old.encode("utf-16") + b"\xff\x81 torn\n")
        loop = runner.Loop(runtime, clock=lambda: T0)
        loop.fleet_metrics(T0)
        raw = paths.fleet_metrics.read_bytes()
        assert raw.endswith(b"\n") and b'"metric": "equity_usd"' in raw.split(b"torn\n", 1)[1]
        assert fleet_metric_on_day(paths, "equity_usd", T0.date().isoformat()) is True
        runner.Loop(runtime, clock=lambda: T0).fleet_metrics(T0 + timedelta(hours=1))  # a restart that day
        assert raw == paths.fleet_metrics.read_bytes()
    finally:
        runtime.close()


def test_fleet_metric_on_day_reads_lines_around_bad_bytes(tmp_path):
    paths = HomePaths(tmp_path)
    paths.logs.mkdir()
    good = b'{"ts": "2026-11-11T09:00:00+00:00", "metric": "equity_usd", "value": 1}\n'
    paths.fleet_metrics.write_bytes(b"\xff\xfe\x00\x81\n" + good + ("[" * 100_000).encode("ascii") + b"\n")
    assert fleet_metric_on_day(paths, "equity_usd", "2026-11-11") is True


class TimingOut:
    """An AnthropicChat transport whose every try times out after the request was handed over."""

    def __init__(self):
        self.bodies = []

    def __call__(self, url, headers, body, timeout):
        self.bodies.append(body)
        raise TimeoutError("read timed out")


def test_runner_model_adds_the_estimate_of_timed_out_tries_to_the_meter(tmp_path, monkeypatch):
    """F4: build_fleet's model callable pops the estimate after every generate() (here: raised) and adds it
    with add_cost(), so two timed-out tries move spent_this_month() by the estimate."""
    from meowth import llm

    transport = TimingOut()

    class OfflineChat(llm.AnthropicChat):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, transport=transport, sleep=lambda s: None, **kwargs)

    monkeypatch.setattr(llm, "AnthropicChat", OfflineChat)
    runtime = build_runtime(tmp_path / "home")
    try:
        fleet = runner.build_fleet(runtime, CHAT_SETTINGS)
        before = fleet.meter.spent_this_month()
        with pytest.raises(llm.ChatError):
            fleet.model("system", [{"role": "user", "content": "how is the pot?"}])
        assert len(transport.bodies) == 2
        tokens_in = 2 * -(-len(transport.bodies[0]) // 3)
        expected = (tokens_in * 2.0 + 2 * 600 * 10.0) / 1_000_000
        assert fleet.meter.spent_this_month() - before == pytest.approx(expected)
        assert fleet.meter.calls_today() == 0  # the call itself is recorded by FleetBrain
        assert fleet.model.chat.pop_unrecorded_estimate() == (0, 0)
    finally:
        runtime.close()


def test_metered_model_through_fleetbrain_counts_one_call_and_the_estimate(tmp_path):
    from meowth.commands import CommandHandler
    from meowth.fleet import FleetBrain, IncomingMessage
    from meowth.llm import AnthropicChat, UsageMeter

    transport = TimingOut()
    meter = UsageMeter(tmp_path / "usage.json", 5.0, 2.0, 10.0, 60, now=lambda: T0)
    chat = AnthropicChat(KEY, max_retries=1, transport=transport, sleep=lambda s: None)
    runtime = build_runtime(tmp_path / "home")
    status = runtime.chat_status
    brain = FleetBrain(owner_id=1, meowth_channel_id=5, agents_channel_id=None, roundtable=None, my_bot_id=None,
                       claudia_bot_id=None, model=runner.MeteredModel(chat, meter), meter=meter, status=status,
                       commands=CommandHandler(status, lambda: None, lambda: None), state_dir=tmp_path / "chat",
                       version="9.9.9", now=lambda: T0)
    try:
        brain.on_message(IncomingMessage(5, 1, "Jacob", "how is the pot?"))
    finally:
        runtime.close()
    assert len(transport.bodies) == 2 and meter.calls_today() == 1
    assert meter.spent_this_month() > 0  # the two timed-out tries, not $0


def test_metered_model_counts_the_usage_of_a_200_without_content(tmp_path):
    """N2: that answer raises ChatError and FleetBrain records (0, 0); its usage still reaches the meter."""
    from meowth.llm import AnthropicChat, ChatError, UsageMeter

    meter = UsageMeter(tmp_path / "usage.json", 5.0, 2.0, 10.0, 60, now=lambda: T0)
    answer = (200, {"type": "message", "usage": {"input_tokens": 1000, "output_tokens": 500}})
    chat = AnthropicChat(KEY, transport=lambda url, headers, body, timeout: answer, sleep=lambda s: None)
    with pytest.raises(ChatError):
        runner.MeteredModel(chat, meter)("s", [{"role": "user", "content": "x"}])
    assert meter.spent_this_month() == pytest.approx((1000 * 2.0 + 500 * 10.0) / 1_000_000)
    assert meter.calls_today() == 0


def test_metered_model_passes_the_answer_through_and_never_hides_it():
    class Chat:
        def generate(self, system, messages):
            return "answer"

        def pop_unrecorded_estimate(self):
            return (3, 4)

    class BrokenMeter:
        def add_cost(self, a, b):
            raise RuntimeError("meter trouble")

    assert runner.MeteredModel(Chat(), BrokenMeter())("s", []) == "answer"
