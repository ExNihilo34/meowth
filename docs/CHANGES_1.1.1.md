# Meowth 1.1.1 - what changed

Built 2026-11-17 in a Claude chat at the owner's request: "yes to the low effort distinction when using
sonnet 5.5, not just for meowth, but for all agents using sonnet 5.5 for chat responses."

## The change (chat only; trading untouched)
- When the chat model is Claude Sonnet 5.5 (`chat_model = "claude-sonnet-5-5"`, the default), every chat
  request now asks for **low effort** (`output_config: {"effort": "low"}`).
- Why: Sonnet 5.5 defaults to high effort and thinks before it answers. That thinking is counted inside the
  600-token reply limit and the 20-second timeout, so a reply could come back slow, cut short or empty.
  Low effort is the recommended setting for short chat replies: faster, cheaper, and the 600 tokens go to the answer.
- Any other chat model (set in config.toml) gets exactly the 1.1.0 request: no effort is sent.

## Files
- `meowth/__init__.py`: version 1.1.1.
- `meowth/llm.py`: `chat_effort_for(model)`, `LOW_EFFORT_CHAT_MODELS`, and an optional `effort` argument on
  `AnthropicChat` (default None = the 1.1.0 four-key request).
- `meowth/runner.py`: passes `effort=chat_effort_for(cfg.chat_model)`; the startup log line names the effort.
- `tests/unit/test_v111_effort.py`: new tests (9).
- No locked test, the contract, the engine, risk limits, strategy or broker code changed.

## Checks
- tests: 1059 passed, 1 skipped; evals/heldout: 817 passed (run separately; Windows, the release .venv).

## Before deploying
- `python -m meowth doctor --home "C:\AI Agent\Meowth" --broker` must pass again for 1.1.1 before any live run
  (its marker is per version). Practice mode does not need it.

## Fleet check (same request)
- Claudia already sends low effort (CLAUDIA_EFFORT, default low). NineS chats on Haiku 5.5 at low effort and
  uses Sonnet 5.5 only for long write-ups and reflections. Key and Zapp do not chat through Claude.
  So Meowth was the only agent that needed a change.
