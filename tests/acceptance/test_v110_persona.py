"""Meowth 1.1.0 visible acceptance tests: persona (R31)."""
import random
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402

from meowth import persona  # noqa: E402

SECRET_ENV = (
    "ANTHROPIC_API_KEY", "AGENTS_CHANNEL_ID", "AGENT_PEERS", "CLAUDIA_BOT_USER_ID",
    "DISCORD_BOT_TOKEN", "MEOWTH_DISCORD_CHANNEL_ID", "MEOWTH_OWNER_USER_ID",
)
DOC_FORBIDDEN = (
    "guaranteed", "guarantee", "can't lose", "cannot lose", "risk-free", "risk free",
    "sure thing", "easy money", "free money", "get rich", "to the moon",
    "prepare for trouble", "make it double", "blasting off", "meowth, that's right",
)
KINDS = ("up", "approval", "approved", "denied", "stopped", "resumed",
         "chat_paused", "needs_attention", "help", "how_to")
ALLOWED = ("version", "mode", "cash", "invested", "equity", "lifetime_income", "pot_cap",
           "stopped", "index_core", "positions", "pending_approvals", "open_orders",
           "prices_source", "next_rebalance", "next_trading_window", "chat_spent", "chat_cap")
STATUS_KEYS = ("mode", "live_paused", "trading_paused", "cash_usd", "invested_usd", "equity_usd",
               "lifetime_income_usd", "pot_cap_usd", "stopped", "index_core", "positions", "prices_missing",
               "pending_approvals", "open_orders", "prices_source", "next_rebalance", "next_trading_window")
UP_FACTS = {"version": "9.9.9", "mode": "practice (pretend money)"}
MORE = "(more on the dashboard)"
FACTS_P = {"mode": "practice (pretend money)", "cash": "$1,234.56", "lifetime_income": "-$12.30"}


@pytest.fixture(autouse=True)
def _runner_env(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setenv("TRIUMVIRATE_SANDBOX", "1")
    for name in SECRET_ENV:
        monkeypatch.delenv(name, raising=False)


def make_status(**over):
    status = {
        "mode": "practice",
        "live_paused": False,
        "trading_paused": "",
        "cash_usd": 1234.56,
        "invested_usd": 950.5,
        "equity_usd": 2185.06,
        "lifetime_income_usd": -12.3,
        "pot_cap_usd": 300.0,
        "stopped": False,
        "index_core": "50% in SPY",
        "positions": [
            {"symbol": "SPY", "quantity": 1.23456, "value_usd": 700.5},
            {"symbol": "QQQ", "quantity": 0.5, "value_usd": 250.0},
        ],
        "prices_missing": [],
        "pending_approvals": [
            {"id": "ap-1", "side": "buy", "symbol": "SPY", "notional_usd": 150.0,
             "expires_at": "2026-11-12T10:00:00Z"},
            {"id": "ap-2", "side": "sell", "symbol": "QQQ", "notional_usd": 40.0,
             "expires_at": "2026-11-13T09:00:00Z"},
        ],
        "open_orders": [{"symbol": "IWM", "side": "sell", "notional_usd": 75.25, "status": "queued"}],
        "prices_source": "bundled month-end history",
        "next_rebalance": "Mon 01 Dec 10:00-15:30 New York time",
        "next_trading_window": "Tue 02 Dec 10:00-15:30 New York time",
    }
    status.update(over)
    return status


def facts_of(status=None, spent=0.25, cap=5.0, version="9.9.9"):
    return persona.chat_facts(status if status is not None else make_status(),
                              version=version, chat_spent_usd=spent, chat_cap_usd=cap)


def facts_for(kind):
    return dict(UP_FACTS) if kind == "up" else None


def nonblank(text):
    return [line for line in text.splitlines() if line.strip()]


def all_forbidden():
    return set(DOC_FORBIDDEN) | {p.lower() for p in persona.FORBIDDEN_PHRASES}


def assert_clean(text):
    low = text.lower()
    for phrase in all_forbidden():
        assert phrase not in low, phrase
    assert "@everyone" not in low and "@here" not in low


def big_facts(n=40, width=80):
    return {f"k{i:02d}": chr(ord("a") + i % 26) * width for i in range(n)}


# ---------------------------------------------------------------- money

def test_r31_money_formats_positive_negative_and_zero_values():
    """R31: money() writes $, thousands commas, two decimals, -$ for negatives and $0.00 for zero-like values."""
    assert persona.money(1234.56) == "$1,234.56"
    assert persona.money(1000000) == "$1,000,000.00"
    assert persona.money(5) == "$5.00"
    assert persona.money(0.1) == "$0.10"
    assert persona.money(-1234.56) == "-$1,234.56"
    assert persona.money(-0.5) == "-$0.50"
    for value in (0, 0.0, -0.0, -0.001, 0.004, -0.0049):
        assert persona.money(value) == "$0.00", value


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), True, False])
def test_r31_money_rejects_nan_infinity_and_bool(bad):
    """R31: money() raises ValueError for NaN, infinity and bool."""
    with pytest.raises(ValueError):
        persona.money(bad)


# ---------------------------------------------------------------- chat_facts

def test_r31_chat_facts_keys_order_and_practice_values():
    """R31: chat_facts returns string facts in the documented order and formats."""
    f = facts_of()
    assert list(f.keys()) == list(ALLOWED)
    assert all(isinstance(v, str) for v in f.values())
    assert f["version"] == "9.9.9"
    assert f["mode"] == "practice (pretend money)"
    assert f["cash"] == "$1,234.56"
    assert f["invested"] == "$950.50"
    assert f["equity"] == "$2,185.06"
    assert f["lifetime_income"] == "-$12.30"
    assert f["pot_cap"] == "$300.00"
    assert f["stopped"] == "no"
    assert f["index_core"] == "50% in SPY"
    assert f["prices_source"] == "bundled month-end history"
    assert f["next_rebalance"] == "Mon 01 Dec 10:00-15:30 New York time"
    assert f["next_trading_window"] == "Tue 02 Dec 10:00-15:30 New York time"
    assert f["chat_spent"] == "$0.25"
    assert f["chat_cap"] == "$5.00"


def test_r31_chat_facts_live_paused_and_stopped_values():
    """R31: chat_facts mode covers live, the pause reason, 'paused' default, and stopped yes."""
    assert facts_of(make_status(mode="live"))["mode"] == "live (real money)"
    assert facts_of(make_status(mode="live", trading_paused="outside the trading window"))["mode"] == (
        "live (real money), trading paused: outside the trading window")
    assert facts_of(make_status(mode="live", live_paused=True))["mode"] == (
        "live (real money), trading paused: paused")
    assert facts_of(make_status(stopped=True))["stopped"] == "yes (no new buys)"


def test_r31_chat_facts_position_approval_and_order_lines():
    """R31: chat_facts joins positions, approvals and open orders in the documented formats."""
    f = facts_of()
    assert f["positions"] == "SPY 1.2346 shares, $700.50; QQQ 0.5000 shares, $250.00"
    assert f["pending_approvals"] == (
        "buy $150.00 of SPY (expires 2026-11-12T10:00:00Z); "
        "sell $40.00 of QQQ (expires 2026-11-13T09:00:00Z)")
    assert f["open_orders"] == "sell $75.25 of IWM (queued)"


def test_r31_chat_facts_missing_quote_empty_lists_and_missing_keys():
    """R31: chat_facts marks missing quotes, says 'none' for empty lists and raises KeyError for each of the 17 missing keys."""
    f = facts_of(make_status(prices_missing=["QQQ"]))
    assert f["positions"] == (
        "SPY 1.2346 shares, $700.50; QQQ 0.5000 shares, $250.00 (no live quote: valued at cost)")
    g = facts_of(make_status(positions=[], pending_approvals=[], open_orders=[]))
    assert g["positions"] == "none"
    assert g["pending_approvals"] == "none"
    assert g["open_orders"] == "none"
    assert len(STATUS_KEYS) == 17 and set(STATUS_KEYS) == set(make_status())
    for key in STATUS_KEYS:
        broken = make_status()
        del broken[key]
        with pytest.raises(KeyError):
            facts_of(broken)


# ---------------------------------------------------------------- say

def test_r31_say_rejects_unknown_kind_and_up_without_version():
    """R31: say() raises ValueError for an unknown kind and for 'up' without a version fact."""
    with pytest.raises(ValueError):
        persona.say("party")
    with pytest.raises(ValueError):
        persona.say("up", {"mode": "practice (pretend money)"})
    with pytest.raises(ValueError):
        persona.say("up")


def test_r31_say_up_first_line_and_fact_lines():
    """R31: say('up') starts with 'Meowth v<version> up' and ends with the fact lines."""
    for seed in range(10):
        text = persona.say("up", dict(UP_FACTS), rng=random.Random(seed))
        assert text.splitlines()[0].startswith("Meowth v9.9.9 up")
        assert nonblank(text)[-2:] == ["version: 9.9.9", "mode: practice (pretend money)"]


def test_r31_say_flavour_then_fact_lines_verbatim_in_order():
    """R31: say() writes one or two flavour lines, then '<key>: <value>' lines verbatim in order."""
    facts = {"symbol": "SPY", "amount": "$1,234.56", "deadline": "Mon 01 Dec 10:00-15:30 New York time"}
    expected = ["symbol: SPY", "amount: $1,234.56", "deadline: Mon 01 Dec 10:00-15:30 New York time"]
    for kind in KINDS:
        if kind == "up":
            continue
        lines = nonblank(persona.say(kind, facts, rng=random.Random(3)))
        assert lines[-3:] == expected, kind
        assert 1 <= len(lines) - 3 <= 2, kind


def test_r31_say_how_to_names_typed_commands_and_buttons():
    """R31: say('how_to') always names !stop, !resume, the buttons and the dashboard."""
    for seed in list(range(20)) + [None]:
        rng = None if seed is None else random.Random(seed)
        text = persona.say("how_to", rng=rng)
        assert "!stop" in text and "!resume" in text
        assert "dashboard" in text.lower() and "button" in text.lower()


def test_r31_say_approval_flavour_avoids_banned_words():
    """R31: approval, approved and denied flavour never says approve, profit, win, safe or sure."""
    banned = ("approve", "profit", "win", "safe", "sure")
    for kind in ("approval", "approved", "denied"):
        for seed in range(40):
            low = persona.say(kind, rng=random.Random(seed)).lower()
            for word in banned:
                assert word not in low, (kind, seed, word)


def test_r31_say_output_clean_and_bounded_for_every_kind():
    """R31: every say() kind is non-empty, at most 1900 chars, without forbidden phrases or mass mentions."""
    for kind in KINDS:
        for seed in range(25):
            text = persona.say(kind, facts_for(kind), rng=random.Random(seed))
            assert isinstance(text, str) and text.strip()
            assert len(text) <= 1900
            assert_clean(text)
        assert persona.say(kind, facts_for(kind)).strip()


@pytest.mark.parametrize("value", ["two\nlines", "This is Guaranteed", "a sure thing", "ping @everyone", "hello @here"])
def test_r31_say_rejects_unsafe_fact_values(value):
    """R31: say() raises ValueError for a fact value with a newline, forbidden phrase or mass mention."""
    with pytest.raises(ValueError):
        persona.say("stopped", {"note": value})


def test_r31_say_rejects_single_fact_line_over_1900():
    """R31: say() raises ValueError when one fact line alone is longer than 1900 characters."""
    with pytest.raises(ValueError):
        persona.say("stopped", {"note": "v" * 1900})


def test_r31_say_overflow_drops_flavour_then_trailing_fact_lines():
    """R31: over 1900 chars, say() drops flavour, then replaces whole trailing facts with one dashboard line."""
    facts = big_facts()
    fact_lines = [f"{k}: {v}" for k, v in facts.items()]
    text = persona.say("stopped", facts, rng=random.Random(1))
    lines = nonblank(text)
    assert len(text) <= 1900
    assert lines[-1] == MORE
    kept = lines[:-1]
    assert 0 < len(kept) < len(fact_lines)
    assert kept == fact_lines[:len(kept)]


def test_r31_say_up_overflow_keeps_up_line():
    """R31: on overflow say('up') keeps the 'Meowth v<version> up' first line and whole fact lines."""
    facts = {"version": "9.9.9", **big_facts()}
    fact_lines = [f"{k}: {v}" for k, v in facts.items()]
    text = persona.say("up", facts, rng=random.Random(1))
    lines = nonblank(text)
    assert text.splitlines()[0].startswith("Meowth v9.9.9 up")
    assert len(text) <= 1900
    assert lines[-1] == MORE
    body = lines[1:-1]
    assert body == fact_lines[:len(body)]


def test_r31_say_seeded_rng_is_deterministic_with_variants():
    """R31: say() is identical for the same seed and has at least two variants per kind."""
    for kind in KINDS:
        f = facts_for(kind)
        assert persona.say(kind, f, rng=random.Random(42)) == persona.say(kind, f, rng=random.Random(42))
        variants = {persona.say(kind, f, rng=random.Random(s)) for s in range(200)}
        assert len(variants) >= 2, kind


def test_r31_forbidden_phrases_cover_documented_list():
    """R31: FORBIDDEN_PHRASES is a lower-case tuple containing every documented phrase."""
    phrases = persona.FORBIDDEN_PHRASES
    assert isinstance(phrases, tuple)
    assert set(DOC_FORBIDDEN) <= set(phrases)
    assert all(p == p.lower() for p in phrases)


# ---------------------------------------------------------------- guard_reply

def test_r31_guard_reply_strips_and_drops_blank():
    """R31: guard_reply returns stripped text and None for empty or blank text."""
    assert persona.guard_reply("  Holding steady, boss.  \n") == "Holding steady, boss."
    assert persona.guard_reply("") is None
    assert persona.guard_reply("   \n\t ") is None


@pytest.mark.parametrize("phrase", DOC_FORBIDDEN)
def test_r31_guard_reply_blocks_forbidden_phrases_any_case(phrase):
    """R31: guard_reply drops text containing a forbidden phrase in any case."""
    assert persona.guard_reply(f"Listen boss, {phrase} here.") is None
    assert persona.guard_reply(f"Listen boss, {phrase.upper()} here.") is None


@pytest.mark.parametrize("text", [
    "Heads up @everyone",
    "yo @here",
    "calling <@&123456789> now",
    "my key is sk-ant-abc123",
    "tok " + "A" * 24 + "." + "b" * 6 + "." + "C" * 27,
])
def test_r31_guard_reply_blocks_mentions_keys_and_tokens(text):
    """R31: guard_reply drops mass mentions, role mentions, sk-ant- keys and token-like strings."""
    assert persona.guard_reply(text) is None


@pytest.mark.parametrize("text", [
    "certify P-17 yes", "I certify abc: no", "certification X1 - y", "certified job.42, n",
    "CERTIFY P-17 YES", "Certification X1 - Y", "cErTiFiEd job.42, N", "I Certify abc: No",
])
def test_r31_guard_reply_blocks_certification_pattern(text):
    """R31: guard_reply drops text matching Claudia's certification pattern in any case."""
    assert persona.guard_reply(text) is None


def test_r31_guard_reply_dollar_amounts_must_appear_in_facts():
    """R31: with facts, every dollar amount must equal one in the facts (sign not compared)."""
    ok = "You hold $1,234.56 of practice cash, boss."
    assert persona.guard_reply(ok, facts=FACTS_P) == ok
    assert persona.guard_reply("You hold $1,234.57 of practice cash, boss.", facts=FACTS_P) is None
    signless = "Down $12.30 in pretend money, boss."
    assert persona.guard_reply(signless, facts=FACTS_P) == signless
    free = "Imagine $999,999.99 someday."
    assert persona.guard_reply(free) == free


def test_r31_guard_reply_practice_mode_needs_practice_or_pretend():
    """R31: in practice mode a dollar amount needs the whole word practice or pretend."""
    assert persona.guard_reply("You hold $1,234.56 in cash, boss.", facts=FACTS_P) is None
    assert persona.guard_reply("PRACTICE pot: $1,234.56, boss.", facts=FACTS_P) == "PRACTICE pot: $1,234.56, boss."
    assert persona.guard_reply("Pretend pot: $1,234.56, boss.", facts=FACTS_P) == "Pretend pot: $1,234.56, boss."
    assert persona.guard_reply("No figures today, boss.", facts=FACTS_P) == "No figures today, boss."
    live = dict(FACTS_P, mode="live (real money)")
    assert persona.guard_reply("You hold $1,234.56 in cash, boss.", facts=live) == "You hold $1,234.56 in cash, boss."


def test_r31_guard_reply_cuts_at_last_whitespace_and_checks_max_chars():
    """R31: guard_reply cuts long text at the last whitespace (hard cut without one) and rejects max_chars < 1."""
    text = " ".join(["abcd"] * 500)
    assert persona.guard_reply(text) == text[:1899]
    assert persona.guard_reply(text, max_chars=1500) == text[:1499]
    assert persona.guard_reply("x" * 2000) == "x" * 1900
    assert persona.guard_reply("x" * 50, max_chars=10) == "x" * 10
    for bad in (0, -1):
        with pytest.raises(ValueError):
            persona.guard_reply("hello", max_chars=bad)


# ---------------------------------------------------------------- system_prompt

def test_r31_system_prompt_writes_allowed_fact_lines_only():
    """R31: system_prompt writes '<key>: <value>' for ALLOWED_FACTS only and is deterministic."""
    assert persona.ALLOWED_FACTS == ALLOWED
    facts = facts_of()
    extra = dict(facts, api_key="sk-ant-test-0000", owner_note="ZQX-PRIVATE-NOTE-123",
                 trading_paused="ZQX-PAUSE-REASON-77")
    prompt = persona.system_prompt(extra)
    lines = [line.strip() for line in prompt.splitlines()]
    for key in ALLOWED:
        assert f"{key}: {facts[key]}" in lines, key
    for secret in ("sk-ant-test-0000", "ZQX-PRIVATE-NOTE-123", "ZQX-PAUSE-REASON-77"):
        assert secret not in prompt
    assert persona.system_prompt(extra) == prompt


def test_r31_system_prompt_lists_forbidden_phrases_and_typed_commands():
    """R31: system_prompt lists every forbidden phrase, the !stop / !resume commands and 'boss'."""
    prompt = persona.system_prompt(facts_of())
    low = prompt.lower()
    for phrase in all_forbidden():
        assert phrase in low, phrase
    assert "!stop" in prompt and "!resume" in prompt
    assert "boss" in low
