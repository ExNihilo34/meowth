"""Meowth 1.1.0 visible acceptance tests: owner chat commands (R39)."""
import copy
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402

from meowth import persona  # noqa: E402
from meowth import roundtable as rt  # noqa: E402
from meowth.commands import COMMAND_WORDS_MEOWTH, CommandHandler  # noqa: E402

SECRET_ENV = (
    "ANTHROPIC_API_KEY", "AGENTS_CHANNEL_ID", "AGENT_PEERS", "CLAUDIA_BOT_USER_ID",
    "DISCORD_BOT_TOKEN", "MEOWTH_DISCORD_CHANNEL_ID", "MEOWTH_OWNER_USER_ID",
)
WORDS = {"help", "commands", "status", "health", "positions", "pending", "orders", "stop", "resume", "news"}   # news: 1.10.1
MORE = "(more on the dashboard)"
STOPPED_YES = "yes (no new buys)"
DOC_FORBIDDEN = (
    "guaranteed", "guarantee", "can't lose", "cannot lose", "risk-free", "risk free",
    "sure thing", "easy money", "free money", "get rich", "to the moon",
    "prepare for trouble", "make it double", "blasting off", "meowth, that's right",
)


@pytest.fixture(autouse=True)
def _runner_env(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")
    for name in SECRET_ENV:
        monkeypatch.delenv(name, raising=False)


def make_status(**over):
    status = {
        "mode": "practice", "live_paused": False, "trading_paused": "",
        "cash_usd": 1234.56, "invested_usd": 950.5, "equity_usd": 2185.06,
        "lifetime_income_usd": -12.3, "pot_cap_usd": 300.0, "stopped": False,
        "index_core": "50% in SPY",
        "positions": [{"symbol": "SPY", "quantity": 1.23456, "value_usd": 700.5},
                      {"symbol": "QQQ", "quantity": 0.5, "value_usd": 250.0}],
        "prices_missing": [],
        "pending_approvals": [
            {"id": "ap-1", "side": "buy", "symbol": "SPY", "notional_usd": 150.0,
             "expires_at": "2026-11-12T10:00:00Z"},
            {"id": "ap-2", "side": "sell", "symbol": "QQQ", "notional_usd": 40.0,
             "expires_at": "2026-11-13T09:00:00Z"},
        ],
        "open_orders": [
            {"symbol": "IWM", "side": "sell", "notional_usd": 75.25, "status": "queued"},
            {"symbol": "TLT", "side": "buy", "notional_usd": 20.0, "status": "submitted"},
        ],
        "prices_source": "bundled month-end history",
        "next_rebalance": "Mon 01 Dec 10:00-15:30 New York time",
        "next_trading_window": "Tue 02 Dec 10:00-15:30 New York time",
    }
    status.update(over)
    return status


class Box:
    """Fake engine side: status(), stop() and resume() with an event log."""

    def __init__(self, status=None):
        self.state = status if status is not None else make_status()
        self.events = []

    def status(self):
        self.events.append("status")
        return copy.deepcopy(self.state)

    def stop(self):
        self.events.append("stop")
        self.state["stopped"] = True

    def resume(self):
        self.events.append("resume")
        self.state["stopped"] = False


def handler(status=None):
    box = Box(status)
    return CommandHandler(box.status, box.stop, box.resume), box


def has_stopped_yes_line(text):
    """True when a line ends with the chat_facts stopped value 'yes (no new buys)'."""
    return any(line.strip().endswith(STOPPED_YES) for line in text.splitlines())


def assert_reply_ok(text):
    assert isinstance(text, str) and text.strip()
    assert len(text) <= 1900
    low = text.lower()
    for phrase in set(DOC_FORBIDDEN) | {p.lower() for p in persona.FORBIDDEN_PHRASES}:
        assert phrase not in low, phrase


def test_r39_command_words_exact_and_shared_with_roundtable():
    """R39: COMMAND_WORDS_MEOWTH is the documented set and every word is a roundtable command word."""
    assert isinstance(COMMAND_WORDS_MEOWTH, frozenset)
    assert set(COMMAND_WORDS_MEOWTH) == WORDS
    assert COMMAND_WORDS_MEOWTH <= rt.COMMAND_WORDS


def test_r39_find_command_finds_first_known_word_anywhere():
    """R39: find_command returns the lower-cased word, without '!', of the first known '!word' anywhere."""
    assert CommandHandler.find_command("Meowth !STATUS please") == "status"
    assert CommandHandler.find_command("hey boss, please run !STATUS now") == "status"
    assert CommandHandler.find_command("!foo then !orders and !stop") == "orders"
    for word in sorted(WORDS):
        assert CommandHandler.find_command(f"ok !{word}") == word, word
        assert CommandHandler.find_command(f"!{word.upper()}") == word, word


def test_r39_find_command_none_without_known_command():
    """R39: find_command returns None when no known '!word' is present."""
    for text in ("stop everything", "!stopp", "!liquidate SPY", "status please", "", "!approve ap-1"):
        assert CommandHandler.find_command(text) is None, text


@pytest.mark.parametrize("word", ["status", "health"])
def test_r39_status_and_health_show_documented_fields(word):
    """R39: status/health show mode, cash, invested, equity, lifetime income, pot cap, stopped (value line 'yes (no new buys)') and index core."""
    h, _ = handler(make_status(stopped=True))
    out = h.handle(f"!{word}")
    assert_reply_ok(out)
    for value in ("$1,234.56", "$950.50", "$2,185.06", "-$12.30", "$300.00", "50% in SPY"):
        assert value in out, value
    assert "practice" in out.lower()
    assert has_stopped_yes_line(out)


def test_r39_positions_show_symbol_quantity_and_value():
    """R39: positions shows each symbol, its quantity with 4 decimals and its value with money()."""
    h, _ = handler()
    out = h.handle("!positions")
    assert_reply_ok(out)
    for value in ("SPY", "1.2346", "$700.50", "QQQ", "0.5000", "$250.00"):
        assert value in out, value


def test_r39_pending_shows_each_approval():
    """R39: pending shows id, side, symbol, amount and expires_at for each approval."""
    h, _ = handler()
    out = h.handle("!pending")
    assert_reply_ok(out)
    for value in ("ap-1", "buy", "SPY", "$150.00", "2026-11-12T10:00:00Z",
                  "ap-2", "sell", "QQQ", "$40.00", "2026-11-13T09:00:00Z"):
        assert value in out, value


def test_r39_orders_shows_each_open_order():
    """R39: orders shows each open order's symbol, side, amount and status."""
    h, _ = handler()
    out = h.handle("!orders")
    assert_reply_ok(out)
    for value in ("IWM", "sell", "$75.25", "queued", "TLT", "buy", "$20.00", "submitted"):
        assert value in out, value


def test_r39_stop_calls_stop_once_then_shows_fresh_status():
    """R39: !stop calls stop() exactly once and then shows the stopped value line 'yes (no new buys)' from a fresh status()."""
    h, box = handler(make_status(stopped=False))
    out = h.handle("!stop")
    assert box.events.count("stop") == 1
    assert "resume" not in box.events
    assert "status" in box.events[box.events.index("stop") + 1:]
    assert_reply_ok(out)
    assert has_stopped_yes_line(out)


def test_r39_resume_calls_resume_once_then_shows_fresh_status():
    """R39: !resume calls resume() exactly once and then a fresh status() shows no 'yes (no new buys)' line."""
    h, box = handler(make_status(stopped=True))
    out = h.handle("!resume")
    assert box.events.count("resume") == 1
    assert "stop" not in box.events
    assert "status" in box.events[box.events.index("resume") + 1:]
    assert_reply_ok(out)
    assert STOPPED_YES not in out


@pytest.mark.parametrize("text", ["!help", "!commands", "what can you do?", "!liquidate everything"])
def test_r39_help_and_unknown_text_list_the_commands(text):
    """R39: help/commands, and text without a known command, list every command word."""
    h, box = handler()
    out = h.handle(text)
    assert_reply_ok(out)
    for word in WORDS:
        assert word in out.lower(), word
    assert "stop" not in box.events and "resume" not in box.events


def test_r39_negative_money_and_big_numbers_use_money_format():
    """R39: numbers use persona.money formats, including -$1,234.56 for negatives."""
    h, _ = handler(make_status(lifetime_income_usd=-1234.56, cash_usd=1234567.891))
    out = h.handle("!status")
    assert "-$1,234.56" in out
    assert "$1,234,567.89" in out


def test_r39_long_list_ends_with_more_on_the_dashboard_line():
    """R39: a list that does not fit in 1900 chars keeps whole leading item lines and ends with '(more on the dashboard)'."""
    short, _ = handler()
    assert MORE not in short.handle("!positions")
    positions = [{"symbol": f"S{i:03d}", "quantity": i + 0.5, "value_usd": 1000.0 + i} for i in range(200)]
    h, _ = handler(make_status(positions=positions))
    out = h.handle("!positions")
    assert_reply_ok(out)
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    assert lines[-1] == MORE
    assert out.count(MORE) == 1
    shown = [i for i in range(200) if f"S{i:03d}" in out]
    assert 0 < len(shown) < 200
    assert shown == list(range(len(shown)))
    for i in shown:
        assert any(f"S{i:03d}" in line and f"{i + 0.5:.4f}" in line and persona.money(1000.0 + i) in line
                   for line in lines), i
