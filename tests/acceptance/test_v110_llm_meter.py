"""Meowth 1.1.0 visible acceptance tests: model adapter and spending meter (R32)."""
import json
import logging
import socket
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402

from meowth.llm import AnthropicChat, ChatError, ChatResult, UsageMeter  # noqa: E402

SECRET_ENV = (
    "ANTHROPIC_API_KEY", "AGENTS_CHANNEL_ID", "AGENT_PEERS", "CLAUDIA_BOT_USER_ID",
    "DISCORD_BOT_TOKEN", "MEOWTH_DISCORD_CHANNEL_ID", "MEOWTH_OWNER_USER_ID",
)
KEY = "sk-ant-test-0000"
URL = "https://api.anthropic.com/v1/messages"
MSGS = [{"role": "user", "content": "how is the pot?"}]
OK_BODY = {
    "content": [
        {"type": "text", "text": "Hello "},
        {"type": "tool_use", "id": "t1", "name": "nope", "input": {}},
        {"type": "text", "text": "boss"},
    ],
    "usage": {"input_tokens": 12, "output_tokens": 34},
}
T0 = datetime(2026, 11, 11, 15, 0, tzinfo=timezone.utc)
NAN = float("nan")
INF = float("inf")


@pytest.fixture(autouse=True)
def _runner_env(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")
    for name in SECRET_ENV:
        monkeypatch.delenv(name, raising=False)


class FakeTransport:
    """Stands in for the HTTP transport: returns scripted (status, json) or raises."""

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
    chat = AnthropicChat(KEY, transport=transport, sleep=sleeps.append, **kw)
    return chat, transport, sleeps


def make_meter(tmp_path, name="usage.json", now=None, **kw):
    args = dict(monthly_cap_usd=5.0, price_in_per_mtok=2.0, price_out_per_mtok=10.0,
                max_calls_per_day=60, now=now if now is not None else Now())
    args.update(kw)
    return UsageMeter(tmp_path / name, **args)


# ---------------------------------------------------------------- AnthropicChat

@pytest.mark.parametrize("kw", [
    {"api_key": ""}, {"model": ""}, {"timeout_s": 0}, {"timeout_s": -1.0}, {"timeout_s": NAN},
    {"timeout_s": INF}, {"max_retries": -1}, {"max_retries": 4},
])
def test_r32_chat_rejects_invalid_arguments(kw):
    """R32: AnthropicChat raises ValueError for empty key/model, bad timeout and max_retries outside 0..3."""
    args = dict(api_key=KEY, transport=FakeTransport(), sleep=lambda s: None)
    args.update(kw)
    with pytest.raises(ValueError):
        AnthropicChat(**args)
    AnthropicChat(KEY, max_retries=0, transport=FakeTransport(), sleep=lambda s: None)
    AnthropicChat(KEY, max_retries=3, transport=FakeTransport(), sleep=lambda s: None)


def test_r32_generate_sends_documented_request_and_defaults():
    """R32: generate sends one POST with the documented URL, headers, timeout, four body keys and defaults."""
    chat, transport, _ = make_chat((200, OK_BODY), model="claude-test-model", timeout_s=7.5)
    chat.generate("SYSTEM TEXT", MSGS, max_tokens=123)
    assert len(transport.calls) == 1
    url, headers, body, timeout = transport.calls[0]
    assert url == URL
    low = {k.lower(): v for k, v in headers.items()}
    assert low["x-api-key"] == KEY
    assert low["anthropic-version"] == "2023-06-01"
    assert low["content-type"] == "application/json"
    assert isinstance(body, (bytes, bytearray))
    data = json.loads(bytes(body).decode("utf-8"))
    assert set(data) == {"model", "max_tokens", "system", "messages"}
    assert data["model"] == "claude-test-model"
    assert data["max_tokens"] == 123
    assert data["system"] == "SYSTEM TEXT"
    assert data["messages"] == MSGS
    assert timeout == 7.5
    plain, plain_transport, _ = make_chat((200, OK_BODY))
    plain.generate("S", MSGS)
    _, _, body2, timeout2 = plain_transport.calls[0]
    defaults = json.loads(bytes(body2).decode("utf-8"))
    assert defaults["model"] == "claude-sonnet-5-5"
    assert defaults["max_tokens"] == 600
    assert timeout2 == 20.0


def test_r32_generate_reads_text_blocks_usage_and_requires_content_list():
    """R32: a 200 reply joins only 'text' blocks, reads usage (missing counts 0); no content list is a ChatError."""
    chat, _, _ = make_chat((200, OK_BODY), (200, {"content": [{"type": "text", "text": "hi"}]}))
    first = chat.generate("S", MSGS)
    assert isinstance(first, ChatResult)
    assert (first.text, first.input_tokens, first.output_tokens) == ("Hello boss", 12, 34)
    second = chat.generate("S", MSGS)
    assert (second.text, second.input_tokens, second.output_tokens) == ("hi", 0, 0)
    bad, _, _ = make_chat((200, {"usage": {"input_tokens": 1, "output_tokens": 1}}), max_retries=0)
    with pytest.raises(ChatError):
        bad.generate("S", MSGS)


def test_r32_retryable_status_is_retried_after_sleep_1():
    """R32: a 429 is retried once after sleep(1) and the second answer is returned."""
    chat, transport, sleeps = make_chat((429, {}), (200, OK_BODY), max_retries=1)
    assert chat.generate("S", MSGS).text == "Hello boss"
    assert len(transport.calls) == 2
    assert sleeps == [1]


def test_r32_retries_exhausted_raise_chat_error_after_1_then_2():
    """R32: retryable failures call transport 1 + max_retries times, sleeping 1 then 2, then raise ChatError."""
    chat, transport, sleeps = make_chat((500, {}), (503, {}), (529, {}), max_retries=2)
    with pytest.raises(ChatError):
        chat.generate("S", MSGS)
    assert len(transport.calls) == 3
    assert sleeps == [1, 2]


def test_r32_other_status_fails_at_once():
    """R32: a non-retryable status such as 400 raises ChatError without a retry or sleep."""
    chat, transport, sleeps = make_chat((400, {"error": {"message": "bad request"}}), (200, OK_BODY), max_retries=2)
    with pytest.raises(ChatError):
        chat.generate("S", MSGS)
    assert len(transport.calls) == 1
    assert sleeps == []


def test_r32_transport_exception_is_retried_then_chat_error():
    """R32: a transport exception is retried like a 5xx and ends in ChatError when retries run out."""
    chat, transport, sleeps = make_chat(OSError("reset"), (200, OK_BODY), max_retries=1)
    assert chat.generate("S", MSGS).text == "Hello boss"
    assert sleeps == [1]
    chat2, transport2, sleeps2 = make_chat(OSError("reset"), OSError("reset"), max_retries=1)
    with pytest.raises(ChatError):
        chat2.generate("S", MSGS)
    assert len(transport2.calls) == 2
    assert sleeps2 == [1]


def test_r32_dry_run_without_transport_raises_without_network(monkeypatch):
    """R32: with DRY_RUN/TRIUMVIRATE_SANDBOX set and no transport, generate raises ChatError('dry run') offline."""
    attempts = []

    def no_net(*args, **kwargs):
        attempts.append(args)
        raise OSError("network disabled in tests")

    monkeypatch.setattr(urllib.request, "urlopen", no_net)
    monkeypatch.setattr(socket, "create_connection", no_net)
    monkeypatch.setattr(socket.socket, "connect", no_net)
    sleeps = []
    chat = AnthropicChat(KEY, sleep=sleeps.append)
    with pytest.raises(ChatError) as info:
        chat.generate("S", MSGS)
    assert "dry run" in str(info.value)
    assert attempts == []
    assert KEY not in str(info.value)


def test_r32_api_key_hidden_from_repr_str_errors_and_logs(caplog):
    """R32: the API key never appears in repr, str, ChatError messages or log output."""
    caplog.set_level(logging.DEBUG)
    chat, _, _ = make_chat(
        (200, OK_BODY),
        (401, {"error": {"type": "authentication_error", "message": "invalid x-api-key"}}),
        OSError("connection reset"), OSError("connection reset"),
    )
    assert KEY not in repr(chat) and KEY not in str(chat)
    chat.generate("S", MSGS)
    errors = []
    for _ in range(2):
        with pytest.raises(ChatError) as info:
            chat.generate("S", MSGS)
        errors.append(info.value)
    for err in errors:
        assert KEY not in str(err) and KEY not in repr(err)
    assert KEY not in caplog.text
    assert KEY not in repr(chat) and KEY not in str(chat)


# ---------------------------------------------------------------- UsageMeter

@pytest.mark.parametrize("kw", [
    {"monthly_cap_usd": -1.0}, {"monthly_cap_usd": NAN}, {"monthly_cap_usd": INF},
    {"price_in_per_mtok": 0.0}, {"price_in_per_mtok": -2.0}, {"price_in_per_mtok": NAN},
    {"price_out_per_mtok": 0.0}, {"price_out_per_mtok": INF},
    {"max_calls_per_day": -1}, {"max_calls_per_day": True},
])
def test_r32_meter_rejects_invalid_arguments(tmp_path, kw):
    """R32: UsageMeter raises ValueError for a bad cap, a non-positive or non-finite price, or a bad call limit."""
    with pytest.raises(ValueError):
        make_meter(tmp_path, **kw)


def test_r32_meter_records_cost_and_counts(tmp_path):
    """R32: record() returns the documented per-call cost and adds to month spend and day calls."""
    meter = make_meter(tmp_path)
    assert meter.record(1000, 500) == pytest.approx(0.007)
    assert meter.spent_this_month() == pytest.approx(0.007)
    assert meter.calls_today() == 1
    assert meter.record(2000, 0) == pytest.approx(0.004)
    assert meter.spent_this_month() == pytest.approx(0.011)
    assert meter.calls_today() == 2


def test_r32_meter_failed_call_and_bad_token_counts(tmp_path):
    """R32: record(0, 0) counts a failed call at no cost; negative or bool token counts raise ValueError."""
    meter = make_meter(tmp_path)
    assert meter.record(0, 0) == 0
    assert meter.calls_today() == 1
    assert meter.spent_this_month() == 0
    for args in ((-1, 0), (0, -5), (True, 0), (0, False)):
        with pytest.raises(ValueError):
            meter.record(*args)
    assert meter.calls_today() == 1


def test_r32_meter_allow_rules(tmp_path):
    """R32: allow() is False with a 0 cap, once spend reaches the cap, or once the day's call limit is used."""
    assert make_meter(tmp_path, name="zero.json", monthly_cap_usd=0.0).allow() is False
    capped = make_meter(tmp_path, name="cap.json", monthly_cap_usd=1.0, price_in_per_mtok=1.0, price_out_per_mtok=1.0)
    assert capped.allow() is True
    capped.record(400_000, 0)
    assert capped.allow() is True
    capped.record(1_000_000, 0)
    assert capped.allow() is False
    calls = make_meter(tmp_path, name="calls.json", max_calls_per_day=2)
    calls.record(0, 0)
    assert calls.allow() is True
    calls.record(0, 0)
    assert calls.allow() is False


def test_r32_meter_persists_to_json_file(tmp_path):
    """R32: a new UsageMeter on the same path sees earlier records from the JSON file."""
    first = make_meter(tmp_path)
    first.record(1000, 500)
    first.record(0, 0)
    path = tmp_path / "usage.json"
    assert path.exists()
    json.loads(path.read_text(encoding="utf-8"))
    second = make_meter(tmp_path)
    assert second.spent_this_month() == pytest.approx(0.007)
    assert second.calls_today() == 2


def test_r32_meter_new_utc_month_restarts_spend(tmp_path):
    """R32: spend starts again at 0 in a new UTC calendar month."""
    now = Now(datetime(2026, 11, 30, 23, 30, tzinfo=timezone.utc))
    meter = make_meter(tmp_path, now=now, monthly_cap_usd=0.005)
    meter.record(1000, 500)
    assert meter.allow() is False
    now.dt = datetime(2026, 12, 1, 0, 10, tzinfo=timezone.utc)
    assert meter.spent_this_month() == 0
    assert meter.allow() is True
    assert make_meter(tmp_path, now=now, monthly_cap_usd=0.005).spent_this_month() == 0


def test_r32_meter_new_utc_day_resets_calls_only(tmp_path):
    """R32: a new UTC day resets the call count but keeps the month's spend."""
    now = Now(datetime(2026, 11, 11, 23, 50, tzinfo=timezone.utc))
    meter = make_meter(tmp_path, now=now)
    meter.record(1000, 500)
    meter.record(1000, 500)
    assert meter.calls_today() == 2
    now.dt = datetime(2026, 11, 12, 0, 5, tzinfo=timezone.utc)
    assert meter.calls_today() == 0
    assert meter.spent_this_month() == pytest.approx(0.014)


def test_r32_meter_damaged_file_renamed_and_month_capped(tmp_path, caplog):
    """R32: an unparseable file is renamed to .bad, a warning is logged and the month counts as at the cap."""
    caplog.set_level(logging.WARNING)
    path = tmp_path / "usage.json"
    path.write_text("{this is not json", encoding="utf-8")
    now = Now()
    meter = make_meter(tmp_path, now=now)
    assert Path(str(path) + ".bad").exists()
    assert any(r.levelno >= logging.WARNING for r in caplog.records)
    assert meter.spent_this_month() == pytest.approx(5.0)
    assert meter.allow() is False
    again = make_meter(tmp_path, now=now)
    assert again.spent_this_month() == pytest.approx(5.0)
    assert again.allow() is False
    now.dt = datetime(2026, 12, 1, 0, 1, tzinfo=timezone.utc)
    later = make_meter(tmp_path, now=now)
    assert later.allow() is True
    assert later.spent_this_month() == 0


def test_r32_meter_limits_are_read_only(tmp_path):
    """R32: monthly_cap_usd and max_calls_per_day are read-only attributes."""
    meter = make_meter(tmp_path, monthly_cap_usd=3.0, max_calls_per_day=7)
    assert meter.monthly_cap_usd == 3.0
    assert meter.max_calls_per_day == 7
    with pytest.raises(AttributeError):
        meter.monthly_cap_usd = 99.0
    with pytest.raises(AttributeError):
        meter.max_calls_per_day = 99
