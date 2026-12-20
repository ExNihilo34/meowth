"""The owner's typed chat commands (!status, !stop, ...): the only way chat can stop or resume buying.

CommandHandler only reads the status and calls the stop/resume functions it is given. It never
sees model text: FleetBrain calls it for the owner's own typed messages only.
"""

from __future__ import annotations

import logging
import random
import re
from typing import Any, Callable

from . import persona

log = logging.getLogger(__name__)

COMMAND_WORDS_MEOWTH: frozenset[str] = frozenset(
    {"help", "commands", "status", "health", "positions", "pending", "orders", "stop", "resume",
     "news"}   # 1.10.1: !news (read-only; in roundtable.COMMAND_WORDS since revision 4)
)

HELP_LINES: tuple[tuple[str, str], ...] = (
    ("!status", "mode, cash, invested, equity, lifetime income, pot cap, stopped and index core (!health is the same)"),
    ("!positions", "each fund held: shares and value"),
    ("!pending", "orders waiting for your Approve or Deny button"),
    ("!orders", "orders sent to the broker that are not finished yet"),
    ("!news", "the top market news for your funds, why each ranks, and the Fed/CPI/jobs dates coming up (read-only)"),
    ("!stop", "no new buys until !resume (selling still works)"),
    ("!resume", "allow new buys again"),
    ("!halt", "send NOTHING to the broker, not even sells, until !unhalt (both must start the message)"),
    ("!help", "this list (!commands is the same)"),
)

_BANG_RE = re.compile(r"!([A-Za-z][A-Za-z0-9_-]*)")
# From 1.3.0: !resume (the one command that re-opens buying) only counts when it leads the message,
# after nothing but a mention or Meowth's name. "do NOT !resume yet" must never resume. !stop stays
# loose on purpose: stopping by mistake is the safe direction.
_LEADING_RESUME_RE = re.compile(r"^\s*(?:(?:<@!?\d+>|@?meowth)[\s,:]*)*!resume(?![A-Za-z0-9_-])", re.IGNORECASE)
RESUME_NOT_LEADING = "Nothing changed. To allow new buys again, start your message with !resume."
# 1.4.0: !halt and !unhalt. Both only count when they lead the message (a quoted or mid-sentence word never
# halts or, worse, lifts a halt). They are not in COMMAND_WORDS_MEOWTH (that set is the fleet's fixed list).
_LEADING_HALT_RE = re.compile(
    r"^\s*(?:(?:<@!?\d+>|@?meowth)[\s,:]*)*!(halt|unhalt)(?![A-Za-z0-9_-])", re.IGNORECASE
)
HALTED_TEXT = (
    "HALTED, boss. Nothing goes to the broker now: no buys, no sells, no liquidation. Orders already at the "
    "broker are not cancelled. Start a message with !unhalt to lift it."
)
UNHALTED_TEXT = "Halt lifted, boss. Orders may go out again, inside every limit. (Stop, if it was on, is still on.)"
NOT_HALTED_TEXT = "There was no halt to lift, boss. Nothing changed."
HALT_UNAVAILABLE_TEXT = "The halt switch could not be reached from chat, boss - use Halt everything in the Meowth window."
# 1.10.1: !news. The handler is given a text function only: it can read the news, never a setting or the Event guard.
NEWS_UNAVAILABLE_TEXT = "The news could not be read just now, boss - the News page in the Meowth window has it."
MAX_REPLY_CHARS = 1900


class CommandHandler:
    """Answers the owner's typed commands from a STATUS dict; stop()/resume() are called exactly once per command."""

    def __init__(self, status: Callable[[], dict], stop: Callable[[], None], resume: Callable[[], None],
                 rng: random.Random | None = None, halt: Callable[[], Any] | None = None,
                 unhalt: Callable[[], Any] | None = None, news: Callable[[], str] | None = None) -> None:
        self._status = status
        self._news = news
        self._stop = stop
        self._resume = resume
        self._rng = rng
        self._halt = halt
        self._unhalt = unhalt

    @staticmethod
    def halt_word(text: str) -> str | None:
        """'halt' or 'unhalt' when the message STARTS with that command (after mentions / the name), else None."""
        match = _LEADING_HALT_RE.match(text or "")
        return match.group(1).lower() if match else None

    def _halt_reply(self, word: str) -> str:
        action = self._halt if word == "halt" else self._unhalt
        if action is None:
            return persona.notice(HALT_UNAVAILABLE_TEXT, rng=self._rng)
        try:
            changed = action()
        except Exception as exc:
            log.warning("Chat command %s failed: %s", word, type(exc).__name__)
            return persona.notice(HALT_UNAVAILABLE_TEXT, rng=self._rng)
        if word == "halt":
            return persona.notice(HALTED_TEXT, rng=self._rng)
        return persona.notice(UNHALTED_TEXT if changed is not False else NOT_HALTED_TEXT, rng=self._rng)

    @staticmethod
    def find_command(text: str) -> str | None:
        """The word (lower-case, without '!') of the first '!word' in text that is one of Meowth's commands."""
        for match in _BANG_RE.finditer(text or ""):
            word = match.group(1).lower()
            if word in COMMAND_WORDS_MEOWTH:
                return word
        return None

    def handle(self, text: str) -> str:
        """The reply to the owner's message `text` (always non-empty, at most 1900 characters)."""
        halt = self.halt_word(text)
        if halt is not None:
            return self._halt_reply(halt)
        word = self.find_command(text)
        if word in ("status", "health"):
            return self._with_status("status", self._status_lines)
        if word == "positions":
            return self._with_status("positions", self._position_lines)
        if word == "pending":
            return self._with_status("pending", self._pending_lines)
        if word == "orders":
            return self._with_status("orders", self._order_lines)
        if word == "news":
            return self._news_reply()
        if word == "stop":
            return self._switch(self._stop, "stopped", "stop_failed")
        if word == "resume":
            if not _LEADING_RESUME_RE.match(text or ""):
                return persona.notice(RESUME_NOT_LEADING, rng=self._rng)
            return self._switch(self._resume, "resumed", "resume_failed")
        return self.help_text()

    # ------------------------------------------------------------------ replies

    def _news_reply(self) -> str:
        """1.10.1: the read-only news summary (news_side.text_for_command), cut to one Discord message."""
        if self._news is None:
            return persona.notice(NEWS_UNAVAILABLE_TEXT, rng=self._rng)
        try:
            text = str(self._news() or "").strip()
        except Exception as exc:  # a broken news file must never break the command
            log.warning("Chat command news failed: %s", type(exc).__name__)
            text = ""
        if not text:
            return persona.notice(NEWS_UNAVAILABLE_TEXT, rng=self._rng)
        if len(text) > MAX_REPLY_CHARS:
            text = text[:MAX_REPLY_CHARS - 1].rsplit("\n", 1)[0] + "\n…"
        return text

    def help_text(self) -> str:
        facts = {command: words for command, words in HELP_LINES}
        return persona.say("help", facts, rng=self._rng)

    def _read(self) -> dict | None:
        try:
            status = self._status()
        except Exception as exc:  # the books may be busy; the reply says so instead of failing
            log.warning("Status for a chat command could not be read: %s", type(exc).__name__)
            return None
        return status if isinstance(status, dict) else None

    def _with_status(self, word: str, build: Callable[[dict], list[str]]) -> str:
        status = self._read()
        if status is not None:
            try:
                return persona.command_reply(word, build(status), rng=self._rng)
            except (KeyError, TypeError, ValueError) as exc:
                log.warning("Status for a chat command is incomplete: %s", type(exc).__name__)
        return persona.command_reply("error", [], rng=self._rng)

    def _switch(self, action: Callable[[], None], kind: str, failed: str) -> str:
        try:
            action()
        except Exception as exc:
            log.warning("Chat command %s failed: %s", kind, type(exc).__name__)
            status = self._read()
            lines = self._safe(self._status_lines, status) if status is not None else []
            return persona.command_reply(failed, lines, rng=self._rng)
        status = self._read()  # a fresh status, so the reply shows what is true now
        if status is None:
            return persona.command_reply("error", [], rng=self._rng)
        lines = self._safe(self._status_lines, status)
        try:
            facts = dict(line.split(": ", 1) for line in lines)
            return persona.say(kind, facts, rng=self._rng)
        except ValueError:
            return persona.command_reply("status", lines, rng=self._rng)

    @staticmethod
    def _safe(build: Callable[[dict], list[str]], status: dict) -> list[str]:
        try:
            return build(status)
        except (KeyError, TypeError, ValueError):
            return []

    # ------------------------------------------------------------------ lines (persona.chat_facts formats)

    @staticmethod
    def _status_lines(status: dict) -> list[str]:
        return [
            f"mode: {persona.mode_text(status)}",
            f"cash: {persona.money(status['cash_usd'])}",
            f"invested: {persona.money(status['invested_usd'])}",
            f"equity: {persona.money(status['equity_usd'])}",
            f"lifetime income: {persona.money(status['lifetime_income_usd'])}",
            f"pot cap: {persona.money(status['pot_cap_usd'])}",
            f"stopped: {persona.stopped_text(status['stopped'])}",
            f"index core: {_text(status['index_core'])}",
            f"prices: {_text(status.get('prices_source', 'unknown'))}",
            f"next rebalance: {_text(status.get('next_rebalance', 'unknown'))}",
        ]

    # The list replies start with the 'mode: ...' line, so practice amounts are always labelled pretend money.

    @staticmethod
    def _position_lines(status: dict) -> list[str]:
        missing = [str(symbol) for symbol in status.get("prices_missing") or []]
        lines = [persona.position_line(item, missing) for item in status["positions"] or []]
        return [_mode_line(status), *(lines or ["none: the pot is all cash"])]

    @staticmethod
    def _pending_lines(status: dict) -> list[str]:
        lines = [f"{_text(item['id'])}: {persona.approval_line(item)}" for item in status["pending_approvals"] or []]
        return [_mode_line(status), *(lines or ["none: nothing waits for your buttons"])]

    @staticmethod
    def _order_lines(status: dict) -> list[str]:
        lines = [persona.order_line(item) for item in status["open_orders"] or []]
        return [_mode_line(status), *(lines or ["none: no order is open at the broker"])]


def _mode_line(status: dict) -> str:
    """'mode: practice (pretend money)' or 'mode: live (real money)' (persona.chat_facts' mode)."""
    return f"mode: {persona.mode_text(status)}"


def _text(value: Any) -> str:
    return " ".join(str(value).splitlines()).strip()
