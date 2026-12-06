"""Meowth 1.1.0 held-out tests: command parsing edges, one-shot stop/resume and bounded replies (R39)."""
import copy
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402

from meowth import persona  # noqa: E402
from meowth.commands import CommandHandler  # noqa: E402

SECRET_ENV = (
    "ANTHROPIC_API_KEY", "AGENTS_CHANNEL_ID", "AGENT_PEERS", "CLAUDIA_BOT_USER_ID",
    "DISCORD_BOT_TOKEN", "MEOWTH_DISCORD_CHANNEL_ID", "MEOWTH_OWNER_USER_ID",
)
WORDS = {"help", "commands", "status", "health", "positions", "pending", "orders", "stop", "resume"}
MORE = "(more on the dashboard)"
STOPPED_YES = "yes (no new buys)"


@pytest.fixture(autouse=True)
def _runner_env(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")
    for name in SECRET_ENV:
        monkeypatch.delenv(name, raising=False)


def make_status(**over):
    status = {
        "mode": "live", "live_paused": True, "trading_paused": "",
        "cash_usd": 87.5, "invested_usd": 212.5, "equity_usd": 300.0,
        "lifetime_income_usd": -1234567.891, "pot_cap_usd": 300.0, "stopped": False,
        "index_core": "25% in SPY",
        "positions": [{"symbol": "EFA", "quantity": 3, "value_usd": 212.5}],
        "prices_missing": ["EFA"],
        "pending_approvals": [],
        "open_orders": [],
        "prices_source": "Robinhood quotes",
        "next_rebalance": "Mon 01 Dec 10:00-15:30 New York time",
        "next_trading_window": "Mon 01 Dec 10:00-15:30 New York time",
    }
    status.update(over)
    return status


class Box:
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


def check_reply(text):
    assert isinstance(text, str) and text.strip()
    assert len(text) <= 1900
    low = text.lower()
    for phrase in persona.FORBIDDEN_PHRASES:
        assert phrase.lower() not in low
    assert "@everyone" not in low and "@here" not in low


def nonblank(text):
    return [line.strip() for line in text.splitlines() if line.strip()]


def has_id(item_id, text):
    return re.search(r"(?<![\w-])" + re.escape(item_id) + r"(?![\w-])", text) is not None


def check_more_line(text, total, present):
    """The reply ends with one dashboard line and keeps a whole, in-order prefix of the items."""
    check_reply(text)
    lines = nonblank(text)
    assert lines[-1] == MORE
    assert text.count(MORE) == 1
    shown = [i for i in range(total) if any(present(i, line) for line in lines)]
    assert 0 < len(shown) < total
    assert shown == list(range(len(shown)))
    return lines, shown


@pytest.mark.parametrize("text,word", [
    ("!STATUS?", "status"), ("ok !Pending.", "pending"), ("!foo !bar !orders", "orders"),
    ("please, !health", "health"), ("<@4> !commands", "commands"), ("meowth !RESUME now", "resume"),
])
def test_r39_find_command_case_and_punctuation(text, word):
    """R39: find_command returns the lower-cased word without '!' in any case with surrounding punctuation."""
    assert CommandHandler.find_command(text) == word


@pytest.mark.parametrize("text,word", [
    ("!stops then !stop", "stop"), ("!statuses or !Health", "health"), ("(!help)", "help"),
    ("line one\n!Orders", "orders"), ("!resume.", "resume"), ("!liquidate SPY, then !POSITIONS", "positions"),
])
def test_r39_find_command_skips_unknown_and_partial_words(text, word):
    """R39: find_command skips unknown or longer words and returns the first whole known word, bare and lower-case."""
    found = CommandHandler.find_command(text)
    assert isinstance(found, str)
    assert found == word


@pytest.mark.parametrize("text", ["!stopp", "! stop", "stop!", "!statusreport", "!sell SPY", "!approve 1", "!!"])
def test_r39_find_command_rejects_near_misses(text):
    """R39: only whole known command words count."""
    assert CommandHandler.find_command(text) is None


def test_r39_repeated_stop_still_calls_stop_once():
    """R39: one message with '!stop' twice calls stop() exactly once."""
    h, box = handler()
    out = h.handle("!stop now, I said !stop")
    assert box.events.count("stop") == 1
    check_reply(out)


def test_r39_first_command_wins():
    """R39: the first known command in the text is the one handled."""
    h, box = handler(make_status(stopped=True))
    h.handle("!resume and then maybe !stop")
    assert box.events.count("resume") == 1
    assert "stop" not in box.events


def test_r39_status_reads_fresh_values_each_time():
    """R39: status shows the values of a fresh status() call each time."""
    h, box = handler()
    first = h.handle("!status")
    box.state["cash_usd"] = 4321.0
    second = h.handle("!status")
    assert "$87.50" in first
    assert "$4,321.00" in second


def test_r39_live_status_and_large_negative_income():
    """R39: live mode, big negative lifetime income and the index core appear in status."""
    h, _ = handler()
    out = h.handle("!health")
    check_reply(out)
    assert "live" in out.lower()
    assert "-$1,234,567.89" in out
    assert "25% in SPY" in out
    assert "$300.00" in out and "$87.50" in out and "$212.50" in out


def test_r39_many_positions_stay_bounded():
    """R39: many positions keep whole leading item lines within 1900 chars and end with '(more on the dashboard)'."""
    positions = [{"symbol": f"S{i:03d}", "quantity": i + 0.5, "value_usd": 1000.0 + i} for i in range(300)]
    h, _ = handler(make_status(positions=positions, prices_missing=[]))
    out = h.handle("!positions")
    lines, shown = check_more_line(out, 300, lambda i, line: f"S{i:03d}" in line)
    assert "S000" in out and "0.5000" in out and "$1,000.00" in out
    for i in shown:
        assert any(f"S{i:03d}" in line and f"{i + 0.5:.4f}" in line and persona.money(1000.0 + i) in line
                   for line in lines), i


def test_r39_many_approvals_and_orders_stay_bounded():
    """R39: long pending and orders lists keep whole leading items and end with '(more on the dashboard)'."""
    approvals = [{"id": f"ap-{i}", "side": "buy", "symbol": "SPY", "notional_usd": 10.0 + i,
                  "expires_at": "2026-11-12T10:00:00Z"} for i in range(200)]
    orders = [{"symbol": "QQQ", "side": "sell", "notional_usd": 5.25 + i, "status": "queued"} for i in range(200)]
    h, _ = handler(make_status(pending_approvals=approvals, open_orders=orders))
    pending = h.handle("!pending")
    lines, shown = check_more_line(pending, 200, lambda i, line: has_id(f"ap-{i}", line))
    assert "ap-0" in pending
    for i in shown:
        assert any(has_id(f"ap-{i}", line) and persona.money(10.0 + i) in line and "2026-11-12T10:00:00Z" in line
                   for line in lines), i
    listed = h.handle("!orders")
    lines, shown = check_more_line(listed, 200, lambda i, line: persona.money(5.25 + i) in line)
    for i in shown:
        assert any(persona.money(5.25 + i) in line and "QQQ" in line and "queued" in line for line in lines), i


def test_r39_more_line_never_cuts_an_item_line():
    """R39: when long items overflow, each item line is shown whole or not at all, then the dashboard line."""
    approvals = [{"id": f"ap-{i}", "side": "sell", "symbol": "GLD", "notional_usd": 20.0 + i,
                  "expires_at": f"window-{i:02d}-" + "z" * 380} for i in range(12)]
    h, box = handler(make_status(pending_approvals=approvals))
    out = h.handle("!pending")
    lines, shown = check_more_line(out, 12, lambda i, line: f"window-{i:02d}-" in line)
    for i in shown:
        assert any(has_id(f"ap-{i}", line) and f"window-{i:02d}-" + "z" * 380 in line for line in lines), i
    for i in range(len(shown), 12):
        assert not has_id(f"ap-{i}", out) and f"window-{i:02d}-" not in out, i
    assert "stop" not in box.events and "resume" not in box.events


@pytest.mark.parametrize("cmd", ["!positions", "!pending", "!orders"])
def test_r39_empty_lists_still_answer(cmd):
    """R39: empty positions, approvals and orders still give a non-empty reply without side effects."""
    h, box = handler(make_status(positions=[], prices_missing=[], pending_approvals=[], open_orders=[]))
    check_reply(h.handle(cmd))
    assert "stop" not in box.events and "resume" not in box.events


def test_r39_every_command_reply_is_clean():
    """R39: every command word gives a clean, bounded reply."""
    for word in sorted(WORDS):
        h, _ = handler()
        check_reply(h.handle(f"!{word}"))


def test_r39_stop_then_status_reports_stopped():
    """R39: after !stop a following !status shows the stopped value line 'yes (no new buys)'; after !resume no such line."""
    h, _ = handler()
    assert STOPPED_YES not in h.handle("!status")
    h.handle("!stop")
    out = h.handle("!status")
    assert any(line.strip().endswith(STOPPED_YES) for line in out.splitlines())
    resumed = h.handle("!resume")
    assert STOPPED_YES not in resumed
    assert STOPPED_YES not in h.handle("!status")
