"""Acceptance coverage for Meowth 1.2.0 reply-style behavior."""

import json

from meowth.cli import append_fleet_metric
from meowth.persona import say, system_prompt
from meowth.strategy import blend_with_core


def test_r1_system_prompt_states_disclaimers_once_per_conversation():
    """R1."""
    prompt = system_prompt({}).lower()

    assert "once per conversation" in prompt
    assert "practice" in prompt
    assert "rebalance" in prompt
    assert "price" in prompt
    assert "later" in prompt
    assert "sentence" in prompt


def test_r2_existing_core_blending_behavior_is_unchanged():
    """R2."""
    targets = {"AAA": 0.50, "CASH": 0.50}

    blended = blend_with_core(targets, "BBB", 0.0)

    assert blended == targets
    assert blended is not targets


def test_r3_startup_message_uses_the_documented_agent_and_version():
    """R3."""
    message = say("up", {"version": "1.2.0"})

    assert message.splitlines()[0] == "Meowth v1.2.0 up"


def test_r5_reply_word_metric_can_be_written_to_agent_logs(tmp_path):
    """R5."""
    append_fleet_metric(tmp_path, "meowth_reply_words_after_first", 4.5)

    metric_file = tmp_path / "logs" / "fleet_metrics.jsonl"
    rows = [json.loads(line) for line in metric_file.read_text(encoding="utf-8").splitlines()]

    assert len(rows) == 1
    assert rows[0]["metric"] == "meowth_reply_words_after_first"
    assert rows[0]["value"] == 4.5
    assert isinstance(rows[0]["ts"], str)
