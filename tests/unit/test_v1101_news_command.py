"""1.10.1: the read-only !news command, in #meowth and as "@Meowth !news" in #break_room (roundtable revision 4)."""

from __future__ import annotations

import hashlib
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from meowth import commands as commands_module
from meowth import news_side, newsdesk, roundtable
from meowth.commands import COMMAND_WORDS_MEOWTH, CommandHandler
from meowth.fleet import FleetBrain, IncomingMessage
from meowth.llm import ChatResult, UsageMeter

ROOT = Path(__file__).resolve().parents[2]
REVISION_4 = "830eec19fd5d930288733a0e83eb4c36651561c91fd23e7dd12d3f6d5666e3fb"
OWNER, MY_BOT, ZAPP_BOT, MEOWTH_CH, AGENTS_CH = 1001, 4, 5, 500, 600


def status():
    return {
        "mode": "live", "live_paused": False, "trading_paused": "", "cash_usd": 100.0, "invested_usd": 0.0,
        "equity_usd": 100.0, "lifetime_income_usd": 0.0, "pot_cap_usd": 300.0, "stopped": False,
        "index_core": "off", "positions": [], "prices_missing": [], "pending_approvals": [], "open_orders": [],
        "prices_source": "bundled", "next_rebalance": "x", "next_trading_window": "y",
    }


def write_news(home: Path, **extra) -> dict:
    now = datetime.now(timezone.utc)
    state = {
        "agent": "Meowth", "last_checked": (now - timedelta(minutes=12)).isoformat(timespec="seconds"),
        "feeds_ok": 15, "feeds_total": 15,
        "suggestion": "Nothing urgent in the news for Meowth. Event guard is OFF, so Meowth rebalances as usual.",
        "top": [
            {"title": "Fed holds rates steady; QQQ slips", "level": "high", "holdings": ["QQQ"],
             "why": ["official source +25", "names QQQ (held) +35", "Fed and rates +20"],
             "link": "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm"},
            {"title": "Odd item", "level": "low", "holdings": [], "why": [], "link": "javascript:alert(1)"},
        ],
        "upcoming": [
            {"kind": "fomc", "title": "Fed decision", "at": (now + timedelta(days=1)).isoformat()},
            {"kind": "other", "title": "Not shown", "at": (now + timedelta(days=2)).isoformat()},
            {"kind": "cpi", "title": "CPI report", "at": (now + timedelta(days=3)).isoformat()},
        ],
    }
    state.update(extra)
    newsdesk.NewsStore(str(home)).save(state)
    return state


# ------------------------------------------------------------------ the shared file


def test_roundtable_revision_4_knows_news_and_is_the_shared_file():
    data = (ROOT / "meowth" / "roundtable.py").read_bytes()
    assert hashlib.sha256(data).hexdigest() == REVISION_4
    assert roundtable.REVISION == 4 and "news" in roundtable.COMMAND_WORDS
    assert "news" in COMMAND_WORDS_MEOWTH and COMMAND_WORDS_MEOWTH <= roundtable.COMMAND_WORDS


def test_at_meowth_news_in_break_room_is_a_command_only_for_meowth(tmp_path):
    peers = {"Meowth": MY_BOT, "Zapp": ZAPP_BOT}
    me = roundtable.Roundtable("Meowth", AGENTS_CH, peers, OWNER, str(tmp_path / "me"))
    zapp = roundtable.Roundtable("Zapp", AGENTS_CH, peers, OWNER, str(tmp_path / "zapp"))
    msg = roundtable.Message(OWNER, "Jacob", f"<@{MY_BOT}> !news")
    assert me.decide(msg).kind == "command" and me.decide(msg).command == "!news"
    assert zapp.decide(msg).kind == "ignore"
    unnamed = roundtable.Message(OWNER, "Jacob", "!news")
    assert me.decide(unnamed).kind == "ignore"            # an unnamed !word: nobody was asked


# ------------------------------------------------------------------ the command


def test_news_command_returns_the_news_text_and_touches_nothing():
    events = []
    handler = CommandHandler(status, lambda: events.append("stop"), lambda: events.append("resume"),
                             halt=lambda: events.append("halt"), unhalt=lambda: events.append("unhalt"),
                             news=lambda: "📰 the news")
    assert CommandHandler.find_command("Meowth !NEWS please") == "news"
    assert handler.handle("!news") == "📰 the news"
    assert handler.handle("<@4> !news stop everything") == "📰 the news"     # the first command word wins
    assert events == []


def test_news_command_without_news_or_when_it_fails_says_so():
    rng = random.Random(0)
    assert "could not be read" in CommandHandler(status, lambda: None, lambda: None, rng=rng).handle("!news")

    def boom():
        raise OSError("disk")

    assert "could not be read" in CommandHandler(status, lambda: None, lambda: None, news=boom).handle("!news")
    assert "could not be read" in CommandHandler(status, lambda: None, lambda: None, news=lambda: " ").handle("!news")


def test_news_reply_fits_one_discord_message():
    long_text = "\n".join(f"line {i} " + "x" * 80 for i in range(60))
    reply = CommandHandler(status, lambda: None, lambda: None, news=lambda: long_text).handle("!news")
    assert len(reply) <= commands_module.MAX_REPLY_CHARS and reply.endswith("…")


def test_help_lists_news():
    assert "!news" in CommandHandler(status, lambda: None, lambda: None).help_text()


def test_the_command_code_cannot_reach_the_guard_or_settings():
    src = (ROOT / "meowth" / "commands.py").read_text(encoding="utf-8")
    side = (ROOT / "meowth" / "news_side.py").read_text(encoding="utf-8")
    for text in (src, side):
        assert "set_event_guard" not in text and "config.toml" not in text
    assert "newsdesk" not in src                                   # commands.py only calls the function it is given


# ------------------------------------------------------------------ the text


def test_news_text_has_why_link_and_events_in_order(tmp_path):
    write_news(tmp_path)
    guard = tmp_path / "data" / "owner" / "event_guard.json"
    text = news_side.text_for_command(str(tmp_path))
    assert text.startswith("📰 Nothing urgent")
    assert "Checked 12 min ago (15/15 sources)." in text
    assert "• (high) Fed holds rates steady; QQQ slips [QQQ]" in text
    assert "why: official source +25; names QQQ (held) +35; Fed and rates +20" in text
    assert "<https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm>" in text
    assert "javascript:" not in text                               # only http(s) links are shown
    assert "Coming up (your time): Fed decision " in text and "CPI report" in text and "Not shown" not in text
    assert not guard.exists()                                      # reading the news never writes the guard


def test_news_text_before_the_first_check(tmp_path):
    assert news_side.text_for_command(str(tmp_path)).startswith("📰 No news yet")


def test_runner_news_text_reads_the_home(tmp_path):
    from meowth import runner

    write_news(tmp_path)
    assert runner.news_text(str(tmp_path)) == news_side.text_for_command(str(tmp_path))


# ------------------------------------------------------------------ through the chat brain


def _brain(tmp_path, table=None):
    calls = []

    def model(system, messages):
        calls.append(messages)
        return ChatResult("chat", 10, 5)

    write_news(tmp_path)
    meter = UsageMeter(tmp_path / "usage.json", 5.0, 2.0, 10.0, 60)
    handler = CommandHandler(status, lambda: None, lambda: None,
                             news=lambda: news_side.text_for_command(str(tmp_path)))
    brain = FleetBrain(owner_id=OWNER, meowth_channel_id=MEOWTH_CH, agents_channel_id=AGENTS_CH, roundtable=table,
                       my_bot_id=MY_BOT, claudia_bot_id=None, model=model, meter=meter, status=status,
                       commands=handler, state_dir=tmp_path / "chat", version="1.10.1")
    return brain, calls


def test_news_in_meowth_channel_answers_without_the_model(tmp_path):
    brain, calls = _brain(tmp_path)
    out = brain.on_message(IncomingMessage(MEOWTH_CH, OWNER, "Jacob", "!news"))
    assert len(out) == 1 and "Fed holds rates steady" in out[0].text and calls == []


def test_at_meowth_news_in_break_room_answers_there(tmp_path):
    table = roundtable.Roundtable("Meowth", AGENTS_CH, {"Meowth": MY_BOT, "Zapp": ZAPP_BOT}, OWNER,
                                  str(tmp_path / "rt"))
    brain, calls = _brain(tmp_path, table)
    out = brain.on_message(IncomingMessage(AGENTS_CH, OWNER, "Jacob", f"<@{MY_BOT}> !news"))
    assert len(out) == 1 and out[0].channel_id == AGENTS_CH and "Fed holds rates steady" in out[0].text
    assert calls == []
    # Another agent's message with !news is never a command (peers stay read-only and get no commands).
    peer = brain.on_message(IncomingMessage(AGENTS_CH, ZAPP_BOT, "Zapp", f"<@{MY_BOT}> !news", True))
    assert all("Fed holds rates steady" not in o.text for o in peer)


def test_news_state_file_is_unchanged_by_the_command(tmp_path):
    brain, _ = _brain(tmp_path)                                    # writes the news file
    path = tmp_path / "data" / "news" / "news.json"
    before = path.read_bytes()
    state = json.loads(before)
    brain.on_message(IncomingMessage(MEOWTH_CH, OWNER, "Jacob", "!news"))
    assert path.read_bytes() == before and json.loads(before)["top"][0]["title"] == state["top"][0]["title"]
