"""1.1.0 unit tests: AnthropicChat (offline, fake transports) and UsageMeter (Windows file behaviour)."""

from __future__ import annotations

import io
import json
import logging
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pytest

from meowth import llm, util
from meowth.llm import AnthropicChat, ChatError, UsageMeter, usage_snapshot

KEY = "sk-ant-unit-test-key-0000"
T0 = datetime(2026, 11, 11, 15, 0, tzinfo=timezone.utc)


def meter(tmp_path, name="usage.json", **kw):
    args = dict(monthly_cap_usd=5.0, price_in_per_mtok=2.0, price_out_per_mtok=10.0, max_calls_per_day=60,
                now=lambda: T0)
    args.update(kw)
    return UsageMeter(tmp_path / name, **args)


# ---------------------------------------------------------------- AnthropicChat

def test_errors_have_no_cause_no_context_and_no_key(caplog):
    caplog.set_level(logging.DEBUG)

    def echo_key(url, headers, body, timeout):
        return 401, {"error": {"type": f"bad key {headers['x-api-key']}", "message": headers["x-api-key"]}}

    chat = AnthropicChat(KEY, transport=echo_key, sleep=lambda s: None)
    with pytest.raises(ChatError) as info:
        chat.generate("s", [{"role": "user", "content": "x"}])
    err = info.value
    assert err.__cause__ is None and err.__context__ is None
    assert KEY not in str(err) and KEY not in repr(err.args)
    assert KEY not in caplog.text


def test_malformed_transport_answer_counts_as_a_failure():
    calls = []

    def odd(url, headers, body, timeout):
        calls.append(1)
        return "not a tuple"

    chat = AnthropicChat(KEY, max_retries=1, transport=odd, sleep=lambda s: None)
    with pytest.raises(ChatError) as info:
        chat.generate("s", [])
    assert len(calls) == 2 and info.value.__context__ is None


def test_body_is_utf8_json_and_bad_max_tokens_is_refused():
    seen = []

    def keep(url, headers, body, timeout):
        seen.append(body)
        return 200, {"content": [{"type": "text", "text": "ok"}]}

    chat = AnthropicChat(KEY, transport=keep, sleep=lambda s: None)
    chat.generate("Café ☕", [{"role": "user", "content": "naïve"}])
    data = json.loads(seen[0].decode("utf-8"))
    assert data["system"] == "Café ☕" and data["messages"][0]["content"] == "naïve"
    with pytest.raises(ValueError):
        chat.generate("s", [], max_tokens=0)


def test_default_transport_returns_http_error_status_with_json_body(monkeypatch):
    def http_error(request, timeout):
        assert request.get_method() == "POST" and timeout == 20.0
        raise urllib.error.HTTPError(request.full_url, 429, "busy", {}, io.BytesIO(b'{"error": {"type": "rate"}}'))

    monkeypatch.setattr(urllib.request, "urlopen", http_error)
    status, data = llm._urllib_transport(llm.API_URL, {"x-api-key": KEY}, b"{}", 20.0)
    assert status == 429 and data == {"error": {"type": "rate"}}

    def not_json(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 500, "oops", {}, io.BytesIO(b"<html>"))

    monkeypatch.setattr(urllib.request, "urlopen", not_json)
    assert llm._urllib_transport(llm.API_URL, {}, b"{}", 5.0) == (500, {})


def test_default_transport_2xx_that_is_not_json_raises(monkeypatch):
    class Answer(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda request, timeout: Answer(b"not json"))
    with pytest.raises(ValueError):
        llm._urllib_transport(llm.API_URL, {}, b"{}", 5.0)
    monkeypatch.setattr(urllib.request, "urlopen", lambda request, timeout: Answer(b'{"content": []}'))
    assert llm._urllib_transport(llm.API_URL, {}, b"{}", 5.0) == (200, {"content": []})


def test_dry_run_only_blocks_the_default_transport(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    injected = AnthropicChat(KEY, transport=lambda *a: (200, {"content": [{"type": "text", "text": "hi"}]}))
    assert injected.generate("s", []).text == "hi"
    with pytest.raises(ChatError, match="dry run"):
        AnthropicChat(KEY).generate("s", [])


def test_negative_or_odd_usage_counts_are_read_as_zero():
    chat = AnthropicChat(KEY, transport=lambda *a: (200, {"content": [], "usage": {"input_tokens": -5,
                                                                                    "output_tokens": "7"}}))
    result = chat.generate("s", [])
    assert (result.input_tokens, result.output_tokens) == (0, 0)


# ---------------------------------------------------------------- replace_with_retry and reading

def test_replace_with_retry_retries_permission_errors(tmp_path, monkeypatch):
    real = util.os.replace
    failures = {"left": 2}
    sleeps = []

    def flaky(src, dst):
        if failures["left"]:
            failures["left"] -= 1
            raise PermissionError("in use")
        real(src, dst)

    monkeypatch.setattr(util.os, "replace", flaky)
    monkeypatch.setattr(util.time, "sleep", sleeps.append)
    src = tmp_path / "a.tmp"
    src.write_text("x", encoding="utf-8")
    util.replace_with_retry(src, tmp_path / "a")
    assert (tmp_path / "a").read_text(encoding="utf-8") == "x" and sleeps == [0.05, 0.05]
    failures["left"] = 99
    src.write_text("y", encoding="utf-8")
    with pytest.raises(PermissionError):
        util.replace_with_retry(src, tmp_path / "a")
    assert len(sleeps) == 2 + 5


# ---------------------------------------------------------------- UsageMeter on Windows-like file trouble

def test_meter_retries_a_locked_read(tmp_path, monkeypatch):
    first = meter(tmp_path)
    first.record(1000, 500)
    real = Path.read_text
    state = {"left": 3}

    def locked(self, *args, **kwargs):
        if self.name == "usage.json" and state["left"]:
            state["left"] -= 1
            raise PermissionError("locked by the virus scanner")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    again = meter(tmp_path)
    assert again.spent_this_month() == pytest.approx(0.007) and again.allow() is True


def test_meter_that_cannot_read_its_file_fails_closed_until_it_can(tmp_path, monkeypatch):
    meter(tmp_path).record(1000, 500)
    real = Path.read_text
    blocked = {"on": True}

    def locked(self, *args, **kwargs):
        if self.name == "usage.json" and blocked["on"]:
            raise PermissionError("locked")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    monkeypatch.setattr(llm, "UNREADABLE_RETRY_SECONDS", 0.0)
    stuck = meter(tmp_path)
    assert stuck.allow() is False and stuck.spent_this_month() == pytest.approx(5.0)
    stuck.record(100, 0)  # counted in memory, merged when the file can be read
    assert (tmp_path / "usage.json.bad").exists() is False
    blocked["on"] = False
    assert stuck.allow() is True
    assert stuck.spent_this_month() == pytest.approx(0.007 + 0.0002)
    assert stuck.calls_today() == 2
    assert meter(tmp_path).calls_today() == 2


def test_meter_write_failure_keeps_counting_in_memory(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    m = meter(tmp_path)

    def refuse(src, dst, *args, **kwargs):
        raise PermissionError("in use")

    monkeypatch.setattr(llm, "replace_with_retry", refuse)
    assert m.record(1000, 500) == pytest.approx(0.007)  # never raises for a file error
    assert m.calls_today() == 1 and not (tmp_path / "usage.json").exists()
    assert list(tmp_path.glob("*.tmp")) == []
    assert any("could not be written" in r.getMessage() for r in caplog.records)
    monkeypatch.undo()
    m.record(0, 0)
    saved = json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))
    assert saved["calls"] == 2 and saved["spent_usd"] == pytest.approx(0.007)


@pytest.mark.parametrize("content", [
    "", "[]", '{"month": "2026-11"}',
    '{"month": "2026-11", "spent_usd": -1, "day": "2026-11-11", "calls": 0}',
    '{"month": "2026-11", "spent_usd": "1", "day": "2026-11-11", "calls": 0}',
    '{"month": "2026-11", "spent_usd": 1, "day": "2026-11-11", "calls": 1.5}',
    '{"month": "2026-11", "spent_usd": NaN, "day": "2026-11-11", "calls": 0}',
])
def test_meter_damaged_shapes_fail_closed(tmp_path, content):
    (tmp_path / "usage.json").write_text(content, encoding="utf-8")
    m = meter(tmp_path)
    assert m.allow() is False and m.spent_this_month() == pytest.approx(5.0) and m.damaged_this_month()
    assert (tmp_path / "usage.json.bad").read_text(encoding="utf-8") == content


def test_damaged_file_that_cannot_be_copied_aside_is_replaced_by_a_capped_one(tmp_path, monkeypatch):
    (tmp_path / "usage.json").write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(llm, "copy_aside", lambda src, dst: False)  # e.g. the folder refuses a new file
    m = meter(tmp_path)
    assert m.allow() is False and not (tmp_path / "usage.json.bad").exists()
    assert json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))["damaged_month"] == "2026-11"
    assert meter(tmp_path).allow() is False


def test_raising_the_cap_does_not_reopen_a_damaged_month(tmp_path):
    (tmp_path / "usage.json").write_text("{broken", encoding="utf-8")
    meter(tmp_path)
    bigger = meter(tmp_path, monthly_cap_usd=50.0)
    assert bigger.allow() is False and bigger.spent_this_month() == pytest.approx(50.0)


def test_meter_naive_clock_is_utc_and_zero_call_limit_blocks(tmp_path):
    naive = meter(tmp_path, now=lambda: datetime(2026, 11, 30, 23, 59))
    naive.record(0, 0)
    assert json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))["day"] == "2026-11-30"
    assert meter(tmp_path, name="z.json", max_calls_per_day=0).allow() is False


def test_usage_snapshot_is_read_only(tmp_path):
    path = tmp_path / "usage.json"
    assert usage_snapshot(path, 5.0, 60, now=T0) == {"spent_usd": 0.0, "calls_today": 0, "damaged": False,
                                                     "unreadable": False}
    path.write_text("{broken", encoding="utf-8")
    assert usage_snapshot(path, 5.0, 60, now=T0)["damaged"] is True
    assert path.read_text(encoding="utf-8") == "{broken" and not (tmp_path / "usage.json.bad").exists()
    path.unlink()
    meter(tmp_path).record(1000, 500)
    snap = usage_snapshot(path, 5.0, 60, now=T0)
    assert snap["spent_usd"] == pytest.approx(0.007) and snap["calls_today"] == 1
    later = usage_snapshot(path, 5.0, 60, now=datetime(2026, 12, 1, tzinfo=timezone.utc))
    assert later["spent_usd"] == 0.0 and later["calls_today"] == 0


# ---------------------------------------------------------------- review round 1: F2, F3, F4

UTF16 = '{"month": "2026-11", "spent_usd": 0.5, "day": "2026-11-11", "calls": 1}'.encode("utf-16")


@pytest.mark.parametrize("raw", [UTF16, b"\xff\xfe\x00\x81 not utf-8", ("[" * 100_000).encode("ascii")],
                         ids=["utf16", "bad-bytes", "deep-nesting"])
def test_meter_non_utf8_or_unparseable_file_is_damaged_not_a_crash(tmp_path, raw):
    """F2: UTF-16 / bad bytes / absurd nesting fail closed (.bad copy, month at the cap) instead of raising."""
    (tmp_path / "usage.json").write_bytes(raw)
    m = meter(tmp_path)
    assert m.allow() is False and m.spent_this_month() == pytest.approx(5.0) and m.damaged_this_month()
    assert (tmp_path / "usage.json.bad").read_bytes() == raw
    assert json.loads((tmp_path / "usage.json").read_text(encoding="utf-8"))["damaged_month"] == "2026-11"
    assert meter(tmp_path).allow() is False  # also after a restart


@pytest.mark.parametrize("raw,damaged,unreadable", [(UTF16, True, False), (b"\xff\x00bad", True, False)])
def test_usage_snapshot_reports_non_utf8_as_damaged(tmp_path, raw, damaged, unreadable):
    """F2: doctor's read-only view treats a non-UTF-8 file as damaged and leaves it alone."""
    path = tmp_path / "usage.json"
    path.write_bytes(raw)
    snap = usage_snapshot(path, 5.0, 60, now=T0)
    assert (snap["damaged"], snap["unreadable"], snap["spent_usd"]) == (damaged, unreadable, 5.0)
    assert path.read_bytes() == raw and not (tmp_path / "usage.json.bad").exists()


def test_usage_snapshot_reports_a_locked_file_as_unreadable_not_damaged(tmp_path, monkeypatch):
    """F8(c): a file that only cannot be read right now is not called damaged."""
    path = tmp_path / "usage.json"
    path.write_text("{}", encoding="utf-8")
    real = Path.read_text

    def locked(self, *args, **kwargs):
        if self.name == "usage.json":
            raise PermissionError("locked")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked)
    snap = usage_snapshot(path, 5.0, 60, now=T0)
    assert snap == {"spent_usd": 5.0, "calls_today": 0, "damaged": False, "unreadable": True}


def test_damaged_file_stays_when_the_capped_file_cannot_be_written(tmp_path, monkeypatch):
    """F3: the damaged bytes are copied to .bad first; if writing the at-cap file then fails (disk full,
    a lock, a crash), the damaged file is still in place, so a restart still counts the month at the cap."""
    (tmp_path / "usage.json").write_text("{broken", encoding="utf-8")
    real = llm.replace_with_retry

    def disk_full_on_write(src, dst, *args, **kwargs):
        if str(src).endswith(".tmp"):
            raise OSError(28, "No space left on device")
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(llm, "replace_with_retry", disk_full_on_write)
    first = meter(tmp_path)
    assert first.allow() is False
    assert (tmp_path / "usage.json.bad").read_text(encoding="utf-8") == "{broken"
    assert (tmp_path / "usage.json").read_text(encoding="utf-8") == "{broken"  # never no file at all
    assert list(tmp_path.glob("*.tmp")) == []
    monkeypatch.undo()
    restarted = meter(tmp_path)  # the process died before any later write succeeded
    assert restarted.allow() is False and restarted.spent_this_month() == pytest.approx(5.0)


class Transport:
    """A fake transport: each answer is (status, data) or an exception to raise; the bodies are kept."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.bodies = []

    def __call__(self, url, headers, body, timeout):
        self.bodies.append(body)
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


OK = (200, {"content": [{"type": "text", "text": "hi"}], "usage": {"input_tokens": 7, "output_tokens": 3}})


def estimate(body, tries, max_tokens=600):
    return (-(-len(body) // 3) * tries, max_tokens * tries)


def test_pop_unrecorded_estimate_counts_timed_out_tries_and_resets():
    """F4: a transport exception after the request was handed over may have been billed."""
    transport = Transport(TimeoutError("read timed out"), TimeoutError("read timed out"))
    chat = AnthropicChat(KEY, max_retries=1, transport=transport, sleep=lambda s: None)
    with pytest.raises(ChatError):
        chat.generate("system", [{"role": "user", "content": "how is the pot?"}])
    assert len(transport.bodies) == 2
    assert chat.pop_unrecorded_estimate() == estimate(transport.bodies[0], 2)
    assert chat.pop_unrecorded_estimate() == (0, 0)


@pytest.mark.parametrize("first,billed", [(500, True), (502, True), (503, True), (504, True),
                                          (408, False), (429, False), (529, False)])
def test_pop_unrecorded_estimate_counts_server_errors_but_not_refusals(first, billed):
    """F4: 500/502/503/504 may have been billed; 408, 429 and 529 are refusals and count 0."""
    transport = Transport((first, {"error": {"type": "x"}}), OK)
    chat = AnthropicChat(KEY, max_retries=1, transport=transport, sleep=lambda s: None)
    assert chat.generate("s", [{"role": "user", "content": "x"}], max_tokens=50).text == "hi"
    assert chat.pop_unrecorded_estimate() == (estimate(transport.bodies[0], 1, 50) if billed else (0, 0))


def test_pop_unrecorded_estimate_is_zero_for_answers_refusals_and_dry_run(monkeypatch):
    """F4: a 200 brings its own usage, other statuses fail at once unbilled, dry run never reaches a transport."""
    chat = AnthropicChat(KEY, transport=Transport(OK), sleep=lambda s: None)
    chat.generate("s", [])
    assert chat.pop_unrecorded_estimate() == (0, 0)
    refused = AnthropicChat(KEY, transport=Transport((400, {})), sleep=lambda s: None)
    with pytest.raises(ChatError):
        refused.generate("s", [])
    assert refused.pop_unrecorded_estimate() == (0, 0)
    monkeypatch.setenv("DRY_RUN", "1")
    dry = AnthropicChat(KEY, sleep=lambda s: None)
    with pytest.raises(ChatError):
        dry.generate("s", [])
    assert dry.pop_unrecorded_estimate() == (0, 0)


@pytest.mark.parametrize("body,counted", [
    ({"usage": {"input_tokens": 120, "output_tokens": 40}}, (120, 40)),
    ({"content": "not a list", "usage": {"input_tokens": 9, "output_tokens": 2}}, (9, 2)),
    ({"usage": {"input_tokens": -5, "output_tokens": "x"}}, (0, 0)),
    ({}, (0, 0)),
    ("not json object", (0, 0)),
])
def test_a_200_without_a_content_list_counts_its_usage_in_the_estimate(body, counted):
    """N2: that answer raises ChatError (FleetBrain records (0, 0)), so its reported usage goes to the
    estimate the runner adds to the meter; it is not retried."""
    transport = Transport((200, body))
    chat = AnthropicChat(KEY, max_retries=2, transport=transport, sleep=lambda s: None)
    with pytest.raises(ChatError, match="no content list"):
        chat.generate("s", [{"role": "user", "content": "x"}])
    assert len(transport.bodies) == 1
    assert chat.pop_unrecorded_estimate() == counted
    assert chat.pop_unrecorded_estimate() == (0, 0)


def test_a_200_with_content_is_not_counted_twice():
    """N2: a normal answer's usage is FleetBrain's record(); the estimate stays (0, 0)."""
    chat = AnthropicChat(KEY, transport=Transport(OK), sleep=lambda s: None)
    result = chat.generate("s", [])
    assert (result.input_tokens, result.output_tokens) == (7, 3)
    assert chat.pop_unrecorded_estimate() == (0, 0)


def test_add_cost_adds_spend_without_counting_a_call_and_persists(tmp_path):
    """F4: UsageMeter.add_cost(input, output) adds the cost to the month only."""
    m = meter(tmp_path)
    m.record(1000, 500)
    assert m.add_cost(1000, 600) == pytest.approx(0.008)
    assert m.spent_this_month() == pytest.approx(0.015) and m.calls_today() == 1
    again = meter(tmp_path)
    assert again.spent_this_month() == pytest.approx(0.015) and again.calls_today() == 1
    for bad in ((-1, 0), (0, True), (1.5, 0)):
        with pytest.raises(ValueError):
            m.add_cost(*bad)


def test_add_cost_can_reach_the_cap(tmp_path):
    m = meter(tmp_path, monthly_cap_usd=0.01)
    assert m.allow() is True
    m.add_cost(0, 1000)
    assert m.allow() is False and m.calls_today() == 0


def test_add_cost_while_the_file_is_unreadable_is_kept_without_a_call(tmp_path, monkeypatch):
    meter(tmp_path).record(1000, 500)
    real = Path.read_text
    blocked = {"on": True}

    def locked(self, *args, **kwargs):
        if self.name == "usage.json" and blocked["on"]:
            raise PermissionError("locked")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    monkeypatch.setattr(llm, "UNREADABLE_RETRY_SECONDS", 0.0)
    stuck = meter(tmp_path)
    stuck.add_cost(1000, 0)
    assert stuck.calls_today() == 0
    blocked["on"] = False
    assert stuck.spent_this_month() == pytest.approx(0.007 + 0.002) and stuck.calls_today() == 1
