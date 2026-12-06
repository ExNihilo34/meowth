"""1.1.1: chat on Claude Sonnet 5.5 runs at low effort; every other model keeps the 1.1.0 request unchanged."""

import json

import pytest

from meowth.llm import AnthropicChat, chat_effort_for

KEY = "sk-ant-test-0000"
OK = (200, {"content": [{"type": "text", "text": "hi"}], "usage": {"input_tokens": 1, "output_tokens": 2}})


class FakeTransport:
    def __init__(self):
        self.bodies = []

    def __call__(self, url, headers, body, timeout):
        self.bodies.append(json.loads(bytes(body).decode("utf-8")))
        return OK


@pytest.fixture(autouse=True)
def _sandbox(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")


def test_sonnet_5_5_gets_low_effort_and_others_get_none():
    assert chat_effort_for("claude-sonnet-5-5") == "low"
    assert chat_effort_for("  claude-sonnet-5-5 ") == "low"
    for other in ("claude-opus-5-5", "claude-haiku-5-5", "claude-sonnet-5", "claude-test-model", "", None):
        assert chat_effort_for(other) is None


def test_effort_is_sent_as_output_config_when_set():
    fake = FakeTransport()
    chat = AnthropicChat(KEY, transport=fake, sleep=lambda s: None, effort="low")
    assert chat.generate("S", [{"role": "user", "content": "hey"}], max_tokens=50).text == "hi"
    assert fake.bodies[0]["output_config"] == {"effort": "low"}
    assert set(fake.bodies[0]) == {"model", "max_tokens", "system", "messages", "output_config"}


def test_no_effort_keeps_the_four_key_request():
    fake = FakeTransport()
    chat = AnthropicChat(KEY, transport=fake, sleep=lambda s: None)
    chat.generate("S", [{"role": "user", "content": "hey"}], max_tokens=50)
    assert set(fake.bodies[0]) == {"model", "max_tokens", "system", "messages"}
    assert chat.effort is None


@pytest.mark.parametrize("bad", ["", "LOW", "max", "xhigh", 1, True])
def test_invalid_effort_is_refused(bad):
    with pytest.raises(ValueError):
        AnthropicChat(KEY, transport=FakeTransport(), sleep=lambda s: None, effort=bad)


def test_repr_shows_effort_and_hides_the_key():
    text = repr(AnthropicChat(KEY, transport=FakeTransport(), effort="low"))
    assert "effort='low'" in text and KEY not in text
