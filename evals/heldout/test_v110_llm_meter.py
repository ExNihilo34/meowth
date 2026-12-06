"""Meowth 1.1.0 held-out tests: AnthropicChat retries, secrets and dry run; UsageMeter files and UTC (R32)."""
import email.message
import io
import json
import logging
import math
import os
import socket
import sys
import time
import traceback
import urllib.error
import urllib.request
import urllib.response
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402

from meowth.llm import AnthropicChat, ChatError, UsageMeter  # noqa: E402

SECRET_ENV = (
    "ANTHROPIC_API_KEY", "AGENTS_CHANNEL_ID", "AGENT_PEERS", "CLAUDIA_BOT_USER_ID",
    "DISCORD_BOT_TOKEN", "MEOWTH_DISCORD_CHANNEL_ID", "MEOWTH_OWNER_USER_ID",
)
KEY = "sk-ant-test-0000"
MSGS = [{"role": "user", "content": "hi"}]
OK_BODY = {"content": [{"type": "text", "text": "ok"}], "usage": {"input_tokens": 3, "output_tokens": 4}}
T0 = datetime(2026, 11, 11, 15, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _runner_env(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")
    for name in SECRET_ENV:
        monkeypatch.delenv(name, raising=False)


class FakeTransport:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers, body, timeout):
        self.calls.append((url, dict(headers), body, timeout))
        reply = self.responses.pop(0) if self.responses else (500, {})
        if isinstance(reply, BaseException):
            raise reply
        return reply


class Now:
    def __init__(self, dt=T0):
        self.dt = dt

    def __call__(self):
        return self.dt


def make_chat(*responses, **kw):
    transport = FakeTransport(*responses)
    sleeps = []
    return AnthropicChat(KEY, transport=transport, sleep=sleeps.append, **kw), transport, sleeps


def make_meter(path, now=None, **kw):
    args = dict(monthly_cap_usd=5.0, price_in_per_mtok=2.0, price_out_per_mtok=10.0,
                max_calls_per_day=60, now=now if now is not None else Now())
    args.update(kw)
    return UsageMeter(path, **args)


def block_network(monkeypatch):
    attempts = []

    def no_net(*args, **kwargs):
        attempts.append(args)
        raise OSError("network disabled in tests")

    monkeypatch.setattr(urllib.request, "urlopen", no_net)
    monkeypatch.setattr(socket, "create_connection", no_net)
    monkeypatch.setattr(socket.socket, "connect", no_net)
    return attempts


# ---------------------------------------------------------------- AnthropicChat

def test_r32_retry_bounds_three_and_zero():
    """R32: max_retries=3 makes 4 calls with sleeps 1, 2, 4; max_retries=0 makes one call and never sleeps."""
    chat, transport, sleeps = make_chat((502, {}), (502, {}), (502, {}), (502, {}), (200, OK_BODY), max_retries=3)
    with pytest.raises(ChatError):
        chat.generate("S", MSGS)
    assert len(transport.calls) == 4
    assert sleeps == [1, 2, 4]
    once, once_transport, once_sleeps = make_chat((503, {}), (200, OK_BODY), max_retries=0)
    with pytest.raises(ChatError):
        once.generate("S", MSGS)
    assert len(once_transport.calls) == 1
    assert once_sleeps == []


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504, 529])
def test_r32_every_retryable_status_is_retried(status):
    """R32: 408, 429, 500, 502, 503, 504 and 529 are retried after sleep(1)."""
    chat, transport, sleeps = make_chat((status, {}), (200, OK_BODY), max_retries=1)
    assert chat.generate("S", MSGS).text == "ok"
    assert len(transport.calls) == 2
    assert sleeps == [1]


@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 413, 422])
def test_r32_other_statuses_fail_without_retry(status):
    """R32: any other status raises ChatError at once without retrying."""
    chat, transport, sleeps = make_chat((status, {"error": {"message": "nope"}}), (200, OK_BODY), max_retries=3)
    with pytest.raises(ChatError):
        chat.generate("S", MSGS)
    assert len(transport.calls) == 1
    assert sleeps == []


def test_r32_key_never_leaks_even_when_echoed_back(caplog):
    """R32: a key echoed in an error body or a transport exception never reaches ChatError text, args, cause, context, its formatted traceback or logs."""
    caplog.set_level(logging.DEBUG)
    chat, _, _ = make_chat(
        (401, {"error": {"type": "authentication_error", "message": f"invalid x-api-key: {KEY}"}}),
        OSError(f"proxy refused header x-api-key={KEY}"),
        OSError(f"proxy refused header x-api-key={KEY}"),
        max_retries=1,
    )
    errors = []
    for _ in range(2):
        with pytest.raises(ChatError) as info:
            chat.generate("S", MSGS)
        errors.append(info.value)
    for err in errors:
        assert KEY not in str(err)
        assert KEY not in repr(err)
        assert all(KEY not in str(arg) for arg in err.args)
        assert err.__cause__ is None
        for linked in (err.__cause__, err.__context__):
            if linked is not None:
                assert KEY not in str(linked) and KEY not in repr(linked)
                assert all(KEY not in str(arg) for arg in linked.args)
        assert KEY not in "".join(traceback.format_exception(err))
    assert KEY not in caplog.text
    assert KEY not in repr(chat) and KEY not in str(chat)


@pytest.mark.parametrize("body", [
    {"content": "hello", "usage": {"input_tokens": 1, "output_tokens": 1}},
    {"content": None},
    {},
])
def test_r32_200_without_content_list_is_chat_error(body):
    """R32: a 200 body whose content is missing or not a list raises ChatError."""
    chat, _, _ = make_chat((200, body), (200, body), max_retries=1)
    with pytest.raises(ChatError):
        chat.generate("S", MSGS)


def test_r32_only_text_blocks_are_joined():
    """R32: thinking, tool_use and other non-text blocks are ignored when joining the reply."""
    body = {"content": [{"type": "thinking", "thinking": "IGNORE-ME"}, {"type": "text", "text": "A"},
                        {"type": "tool_use", "id": "x", "name": "place_equity_order", "input": {"symbol": "SPY"}},
                        {"type": "text", "text": "B"}],
            "usage": {"input_tokens": 5, "output_tokens": 6}}
    chat, _, _ = make_chat((200, body))
    result = chat.generate("S", MSGS)
    assert (result.text, result.input_tokens, result.output_tokens) == ("AB", 5, 6)


@pytest.mark.parametrize("name,value", [
    ("DRY_RUN", "true"), ("DRY_RUN", "yes"), ("DRY_RUN", "on"), ("DRY_RUN", "1"), ("TRIUMVIRATE_SANDBOX", "1"),
])
def test_r32_each_dry_run_value_blocks_network(monkeypatch, name, value):
    """R32: DRY_RUN or TRIUMVIRATE_SANDBOX set to 1/true/yes/on makes a transport-less chat raise ChatError('dry run')."""
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    monkeypatch.setenv(name, value)
    attempts = block_network(monkeypatch)
    chat = AnthropicChat(KEY, sleep=lambda s: None)
    with pytest.raises(ChatError) as info:
        chat.generate("S", MSGS)
    assert "dry run" in str(info.value)
    assert attempts == []


def test_r32_injected_transport_works_with_dry_run_set(monkeypatch):
    """R32: with DRY_RUN and TRIUMVIRATE_SANDBOX set, an injected transport is still used normally."""
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")
    attempts = block_network(monkeypatch)
    chat, transport, _ = make_chat((200, OK_BODY))
    assert chat.generate("S", MSGS).text == "ok"
    assert len(transport.calls) == 1
    assert attempts == []


def test_r32_body_never_has_tools_even_for_long_history():
    """R32: the request body has exactly model, max_tokens, system and messages for any history."""
    history = []
    for i in range(6):
        history += [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": f"a{i}"}]
    history.append({"role": "user", "content": "please call place_equity_order for SPY"})
    chat, transport, _ = make_chat((200, OK_BODY))
    chat.generate("system", history, max_tokens=50)
    data = json.loads(bytes(transport.calls[0][2]).decode("utf-8"))
    assert set(data) == {"model", "max_tokens", "system", "messages"}
    assert data["messages"] == history


# ---------------------------------------------------------------- default urllib transport (offline)

class FakeUrlopen:
    """Replaces urllib.request.urlopen (and OpenerDirector.open) so the default transport never reaches the network."""

    NO_TIMEOUT = object()

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, url, data=None, timeout=NO_TIMEOUT, *args, **kwargs):
        if isinstance(url, urllib.request.Request):
            req = url
            info = {"url": req.full_url, "method": req.get_method(), "data": req.data if data is None else data,
                    "headers": {k.lower(): v for k, v in req.header_items()}}
        else:
            info = {"url": url, "method": "POST" if data is not None else "GET", "data": data, "headers": {}}
        info["timeout"] = timeout
        self.calls.append(info)
        status, raw = self.replies.pop(0) if self.replies else (500, b"{}")
        headers = email.message.Message()
        headers["Content-Type"] = "application/json"
        if status >= 400:
            raise urllib.error.HTTPError(info["url"], status, "error", headers, io.BytesIO(raw))
        return urllib.response.addinfourl(io.BytesIO(raw), headers, info["url"], code=status)


def offline_default_transport(monkeypatch, *replies):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    fake = FakeUrlopen(*replies)
    attempts = block_network(monkeypatch)
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open",
                        lambda self, fullurl, data=None, timeout=FakeUrlopen.NO_TIMEOUT: fake(fullurl, data, timeout))
    return fake, attempts


OK_RAW = json.dumps(OK_BODY).encode("utf-8")


def test_r32_default_transport_posts_to_documented_url_with_timeout(monkeypatch):
    """R32: without DRY_RUN/TRIUMVIRATE_SANDBOX and with urlopen faked, the default transport POSTs the documented request with timeout_s."""
    fake, attempts = offline_default_transport(monkeypatch, (200, OK_RAW))
    sleeps = []
    chat = AnthropicChat(KEY, model="claude-test-model", timeout_s=7.5, sleep=sleeps.append)
    result = chat.generate("SYS", MSGS, max_tokens=77)
    assert (result.text, result.input_tokens, result.output_tokens) == ("ok", 3, 4)
    assert len(fake.calls) == 1 and sleeps == [] and attempts == []
    call = fake.calls[0]
    assert call["url"] == "https://api.anthropic.com/v1/messages"
    assert call["method"] == "POST"
    assert call["timeout"] == 7.5
    assert call["headers"].get("x-api-key") == KEY
    assert call["headers"].get("anthropic-version") == "2023-06-01"
    assert call["headers"].get("content-type") == "application/json"
    body = json.loads(bytes(call["data"]).decode("utf-8"))
    assert body == {"model": "claude-test-model", "max_tokens": 77, "system": "SYS", "messages": MSGS}


@pytest.mark.parametrize("status,raw,retried", [
    (429, b'{"error": {"type": "rate_limit_error"}}', True),
    (503, b"<html>upstream down</html>", True),
    (529, b"", True),
    (400, b'{"error": {"type": "invalid_request_error"}}', False),
    (401, b"not json at all", False),
])
def test_r32_default_transport_http_error_follows_status_rules(monkeypatch, status, raw, retried):
    """R32: an HTTPError gives its status with the JSON body or {}; retryable statuses are retried once, others fail at once."""
    fake, attempts = offline_default_transport(monkeypatch, (status, raw), (200, OK_RAW))
    sleeps = []
    chat = AnthropicChat(KEY, max_retries=1, sleep=sleeps.append)
    if retried:
        assert chat.generate("S", MSGS).text == "ok"
        assert len(fake.calls) == 2 and sleeps == [1]
    else:
        with pytest.raises(ChatError) as info:
            chat.generate("S", MSGS)
        assert KEY not in str(info.value)
        assert len(fake.calls) == 1 and sleeps == []
    assert attempts == []


def test_r32_default_transport_non_json_2xx_is_retried_as_transport_error(monkeypatch):
    """R32: a 2xx reply whose body is not JSON counts as a transport exception: retried, then ChatError."""
    fake, attempts = offline_default_transport(monkeypatch, (200, b"<html>captive portal</html>"), (200, OK_RAW))
    sleeps = []
    chat = AnthropicChat(KEY, max_retries=1, sleep=sleeps.append)
    assert chat.generate("S", MSGS).text == "ok"
    assert len(fake.calls) == 2 and sleeps == [1]
    fake2, _ = offline_default_transport(monkeypatch, (200, b"oops"), (200, b"still not json"), (200, OK_RAW))
    sleeps2 = []
    chat2 = AnthropicChat(KEY, max_retries=1, sleep=sleeps2.append)
    with pytest.raises(ChatError):
        chat2.generate("S", MSGS)
    assert len(fake2.calls) == 2 and sleeps2 == [1]
    assert attempts == []


# ---------------------------------------------------------------- UsageMeter

def test_r32_meter_file_created_on_first_record(tmp_path):
    """R32: the meter file is created on the first record, not before."""
    path = tmp_path / "chat_usage.json"
    meter = make_meter(path)
    assert meter.spent_this_month() == 0 and meter.calls_today() == 0 and meter.allow() is True
    assert not path.exists()
    meter.record(0, 0)
    assert path.exists()
    json.loads(path.read_text(encoding="utf-8"))


def test_r32_meter_writes_with_os_replace(tmp_path, monkeypatch):
    """R32: each write goes to a temp file and is moved into place with os.replace."""
    path = tmp_path / "chat_usage.json"
    targets = []
    real_replace = os.replace

    def spy(src, dst, *args, **kwargs):
        targets.append(Path(dst))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", spy)
    meter = make_meter(path)
    meter.record(10, 10)
    assert any(t.resolve() == path.resolve() for t in targets)
    json.loads(path.read_text(encoding="utf-8"))


def test_r32_meter_month_follows_utc_for_offset_datetimes(tmp_path):
    """R32: months are UTC months even when now() returns an aware non-UTC datetime."""
    pst = timezone(timedelta(hours=-8))
    now = Now(datetime(2026, 11, 30, 23, 0, tzinfo=timezone.utc))
    meter = make_meter(tmp_path / "u.json", now=now)
    meter.record(1000, 500)
    now.dt = datetime(2026, 11, 30, 18, 0, tzinfo=pst)  # 2026-12-01 02:00 UTC
    assert meter.spent_this_month() == 0
    assert meter.calls_today() == 0


def test_r32_meter_naive_now_is_taken_as_utc(tmp_path):
    """R32: a naive datetime from now() is taken as UTC."""
    now = Now(datetime(2026, 11, 30, 23, 30))
    meter = make_meter(tmp_path / "u.json", now=now)
    meter.record(1000, 500)
    now.dt = datetime(2026, 11, 30, 23, 45, tzinfo=timezone.utc)
    assert meter.spent_this_month() == pytest.approx(0.007)
    assert meter.calls_today() == 1
    now.dt = datetime(2026, 12, 1, 0, 5, tzinfo=timezone.utc)
    assert meter.spent_this_month() == 0


def test_r32_meter_permission_error_on_replace_is_retried(tmp_path, monkeypatch):
    """R32: a PermissionError from os.replace is retried and the record still reaches the file."""
    monkeypatch.setattr(time, "sleep", lambda s: None)
    path = tmp_path / "u.json"
    real_replace = os.replace
    failures = {"left": 3, "calls": 0}

    def flaky(src, dst, *args, **kwargs):
        failures["calls"] += 1
        if failures["left"] > 0:
            failures["left"] -= 1
            raise PermissionError("file in use")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", flaky)
    meter = make_meter(path)
    meter.record(1000, 500)
    assert failures["calls"] >= 4
    monkeypatch.setattr(os, "replace", real_replace)
    again = make_meter(path)
    assert again.spent_this_month() == pytest.approx(0.007)
    assert again.calls_today() == 1


def test_r32_meter_write_failure_keeps_counting_in_memory(tmp_path, monkeypatch, caplog):
    """R32: if writes keep failing, record() never raises, counts in memory and retries on the next record."""
    monkeypatch.setattr(time, "sleep", lambda s: None)
    caplog.set_level(logging.DEBUG)
    path = tmp_path / "u.json"
    real_replace = os.replace

    def always_fail(src, dst, *args, **kwargs):
        raise PermissionError("locked by another program")

    meter = make_meter(path, monthly_cap_usd=1.0, price_in_per_mtok=1.0, price_out_per_mtok=1.0)
    monkeypatch.setattr(os, "replace", always_fail)
    meter.record(1_000_000, 0)
    assert meter.spent_this_month() == pytest.approx(1.0)
    assert meter.calls_today() == 1
    assert meter.allow() is False
    assert caplog.records, "a failed write must be logged"
    monkeypatch.setattr(os, "replace", real_replace)
    meter.record(0, 0)
    fresh = make_meter(path, monthly_cap_usd=1.0, price_in_per_mtok=1.0, price_out_per_mtok=1.0)
    assert fresh.spent_this_month() == pytest.approx(1.0)
    assert fresh.calls_today() == 2


def test_r32_meter_damaged_file_writes_fresh_file_and_recovers_next_month(tmp_path):
    """R32: after a damaged file a fresh parseable file is written; the cap holds until the next UTC month."""
    path = tmp_path / "u.json"
    path.write_bytes(b"\x00\xffnot json at all")
    now = Now(datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc))
    meter = make_meter(path, now=now)
    assert meter.allow() is False
    assert Path(str(path) + ".bad").read_bytes() == b"\x00\xffnot json at all"
    assert path.exists()
    json.loads(path.read_text(encoding="utf-8"))
    now.dt = datetime(2026, 11, 30, 23, 59, tzinfo=timezone.utc)
    assert make_meter(path, now=now).allow() is False
    now.dt = datetime(2026, 12, 1, 0, 0, 1, tzinfo=timezone.utc)
    assert make_meter(path, now=now).allow() is True


def test_r32_meter_cost_uses_both_prices_and_cap_or_zero_limit_blocks(tmp_path):
    """R32: cost uses both prices per million tokens; spend equal to the cap or a 0 call limit blocks."""
    meter = make_meter(tmp_path / "c.json", price_in_per_mtok=3.0, price_out_per_mtok=15.0)
    assert meter.record(2_000, 1_000) == pytest.approx((2_000 * 3.0 + 1_000 * 15.0) / 1_000_000)
    assert meter.record(0, 1_000_000) == pytest.approx(15.0)
    assert meter.spent_this_month() == pytest.approx(15.021)
    assert meter.allow() is False
    exact = make_meter(tmp_path / "a.json", monthly_cap_usd=1.0, price_in_per_mtok=1.0, price_out_per_mtok=1.0)
    assert exact.record(1_000_000, 0) == pytest.approx(1.0)
    assert exact.allow() is False
    assert make_meter(tmp_path / "b.json", max_calls_per_day=0).allow() is False


def _meter_file_numbers(value, replace):
    """Returns (new JSON value, count) with every number (not bool) replaced by replace()."""
    if isinstance(value, bool):
        return value, 0
    if isinstance(value, (int, float)):
        return replace(), 1
    if isinstance(value, dict):
        out, n = {}, 0
        for k, v in value.items():
            out[k], m = _meter_file_numbers(v, replace)
            n += m
        return out, n
    if isinstance(value, list):
        out, n = [], 0
        for v in value:
            item, m = _meter_file_numbers(v, replace)
            out.append(item)
            n += m
        return out, n
    return value, 0


@pytest.mark.parametrize("damage", ["empty", "list", "negative", "nan"])
def test_r32_meter_damaged_shapes_and_values_cap_the_month(tmp_path, damage):
    """R32: a 0-byte file, a JSON list, or the meter's own file holding negative or NaN amounts is damaged: the month is capped, also after a restart."""
    path = tmp_path / "chat_usage.json"
    now = Now(datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc))
    if damage == "empty":
        path.write_bytes(b"")
    elif damage == "list":
        path.write_text("[1.5, 2]", encoding="utf-8")
    else:
        good = make_meter(path, now=now)
        good.record(1000, 500)
        data = json.loads(path.read_text(encoding="utf-8"))
        bad, changed = _meter_file_numbers(data, (lambda: -3.5) if damage == "negative" else (lambda: math.nan))
        assert changed > 0, "the meter file should hold numeric amounts"
        path.write_text(json.dumps(bad), encoding="utf-8")
    meter = make_meter(path, now=now)
    assert meter.allow() is False
    assert meter.spent_this_month() == pytest.approx(5.0)
    again = make_meter(path, now=now)
    assert again.allow() is False
    assert again.spent_this_month() == pytest.approx(5.0)


def test_r32_meter_damaged_file_when_bad_copy_already_exists(tmp_path):
    """R32: a damaged file is handled even when <path>.bad already exists: no exception, month capped, fresh file written, capped after a restart."""
    path = tmp_path / "chat_usage.json"
    old_bad = Path(str(path) + ".bad")
    old_bad.write_text("older damaged copy", encoding="utf-8")
    path.write_text("{definitely not json", encoding="utf-8")
    now = Now(datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc))
    meter = make_meter(path, now=now)
    assert meter.allow() is False
    assert meter.spent_this_month() == pytest.approx(5.0)
    assert isinstance(json.loads(path.read_text(encoding="utf-8")), dict)
    again = make_meter(path, now=now)
    assert again.allow() is False and again.spent_this_month() == pytest.approx(5.0)


def test_r32_meter_damaged_file_when_rename_fails(tmp_path, monkeypatch):
    """R32: if renaming the damaged file to .bad raises, the constructor still works, the month is capped and a fresh at-cap file is written."""
    monkeypatch.setattr(time, "sleep", lambda s: None)
    path = tmp_path / "chat_usage.json"
    path.write_text("[[[ damaged", encoding="utf-8")
    real_rename, real_replace = os.rename, os.replace

    def guarded(real):
        def move(src, dst, *args, **kwargs):
            if os.fspath(dst).endswith(".bad"):
                raise PermissionError("damaged file is locked by another program")
            return real(src, dst, *args, **kwargs)
        return move

    monkeypatch.setattr(os, "rename", guarded(real_rename))
    monkeypatch.setattr(os, "replace", guarded(real_replace))
    now = Now(datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc))
    meter = make_meter(path, now=now)
    assert meter.allow() is False
    assert meter.spent_this_month() == pytest.approx(5.0)
    assert isinstance(json.loads(path.read_text(encoding="utf-8")), dict)
    monkeypatch.setattr(os, "rename", real_rename)
    monkeypatch.setattr(os, "replace", real_replace)
    again = make_meter(path, now=now)
    assert again.allow() is False and again.spent_this_month() == pytest.approx(5.0)
    now.dt = datetime(2026, 12, 1, 0, 0, 1, tzinfo=timezone.utc)
    assert make_meter(path, now=now).allow() is True
