"""Meowth 1.2.0 reply style: the prompt rule, the reply-length log line and the fleet metric helpers.

- install_reply_style() adds the reply-style rule to persona.system_prompt (done once, at package import).
- install_reply_word_log() makes every chat reply write one INFO log line with its word count and its place
  in the conversation, so "average words per Meowth reply in a thread after the first reply" can be measured
  from logs/meowth.log (see reply_word_stats and `python -m meowth reply-words`).
- append_fleet_metric(home, metric, value) appends one ts/metric/value line to <home>/logs/fleet_metrics.jsonl.

Nothing here trades, sends a message or changes a limit.
"""

from __future__ import annotations

import functools
import hashlib
import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("meowth.reply_style")

REPLY_WORDS_METRIC = "meowth_reply_words_after_first"
THREAD_IDLE_SECONDS = 1800.0  # a conversation in a channel ends after 30 minutes without a Meowth reply
LOG_FILE_GLOB = "meowth.log*"
_LOG_LINE_RE = re.compile(r"reply_words thread=\S+ reply=(\d+) words=(\d+)")
_MENTION_TOKEN_RE = re.compile(r"^<@[!&]?\d+>$")

REPLY_STYLE = (
    "Reply style (keep the thread short):\n"
    "- State the standing disclaimers once per conversation, in your first reply only: that this is practice "
    "(pretend) money when the mode is practice, when the next rebalance window is, and where the prices come "
    "from (the price source).\n"
    "- In later replies of the same conversation do not repeat those disclaimers, and do not repeat that the "
    "sizing call is the boss's. Add only new information.\n"
    "- When a later reply has nothing new to add, keep it to 2 sentences or fewer.\n"
    "- If a later reply quotes a dollar figure while the mode is practice, still call it practice money, in two "
    "words and no more."
)

_INSTALL_LOCK = threading.Lock()


# --------------------------------------------------------------------------- prompt rule


def install_reply_style() -> None:
    """Wrap persona.system_prompt so every prompt ends with REPLY_STYLE. Safe to call more than once."""
    from . import persona

    with _INSTALL_LOCK:
        current = persona.system_prompt
        if getattr(current, "_meowth_reply_style", False):
            return
        allowed = tuple(getattr(persona, "ALLOWED_FACTS", ()))

        @functools.wraps(current)
        def system_prompt(facts: Any) -> str:
            filled = dict(facts or {})
            for key in allowed:  # a fact that is not known yet is said so, never invented
                filled.setdefault(key, "not known")
            return current(filled).rstrip() + "\n\n" + REPLY_STYLE

        system_prompt._meowth_reply_style = True  # type: ignore[attr-defined]
        persona.system_prompt = system_prompt


# --------------------------------------------------------------------------- reply word log


def count_words(text: str) -> int:
    """Words in a reply, not counting the leading @mention tokens of a peer reply."""
    return sum(1 for token in str(text).split() if not _MENTION_TOKEN_RE.match(token))


class ReplyWordTracker:
    """Numbers Meowth's replies within each conversation (one conversation per brain and channel)."""

    def __init__(self, idle_seconds: float = THREAD_IDLE_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        if not idle_seconds > 0:
            raise ValueError("idle_seconds must be above zero")
        self._idle = float(idle_seconds)
        self._clock = clock
        self._last: dict[Any, float] = {}
        self._count: dict[Any, int] = {}
        self._lock = threading.Lock()

    def observe(self, key: Any) -> int:
        """Record one reply in conversation `key` and return its number in that conversation (1 = first)."""
        now = self._clock()
        with self._lock:
            last = self._last.get(key)
            if last is None or now - last > self._idle:
                self._count[key] = 0
            self._count[key] = self._count.get(key, 0) + 1
            self._last[key] = now
            return self._count[key]


def _thread_label(brain: Any, channel: Any) -> str:
    """A short opaque label for a conversation (no Discord id is written to the log)."""
    return hashlib.sha256(f"{id(brain)}:{channel}".encode("utf-8")).hexdigest()[:8]


def _is_chat_reply(msg: Any, out: Any) -> bool:
    """True for a model-written reply; commands, how-to answers and certification answers do not count."""
    from .commands import CommandHandler
    from .fleet import SAFETY_WORDS, first_word

    content = getattr(msg, "content", None)
    if content is None:
        content = getattr(msg, "text", "")
    content = str(content or "")
    text = str(getattr(out, "text", "") or "")
    if not text.strip() or text.lower().startswith("certify "):
        return False
    if CommandHandler.find_command(content):
        return False
    if first_word(content) in SAFETY_WORDS:
        return False
    return bool(getattr(out, "reply_to_incoming", False) or getattr(out, "mention_user_ids", ()))


def install_reply_word_log(tracker: ReplyWordTracker | None = None) -> None:
    """Make FleetBrain.on_message log 'reply_words thread=<label> reply=<n> words=<w>' for each chat reply.

    The log line never changes what is posted, and a failure while logging is swallowed (on_message never raises).
    """
    from .fleet import FleetBrain

    with _INSTALL_LOCK:
        original = FleetBrain.on_message
        if getattr(original, "_meowth_reply_words", False):
            return
        counter = tracker if tracker is not None else ReplyWordTracker()

        @functools.wraps(original)
        def on_message(self: Any, msg: Any) -> Any:
            outs = original(self, msg)
            try:
                for out in outs or ():
                    if _is_chat_reply(msg, out):
                        channel = getattr(out, "channel_id", None)
                        number = counter.observe((id(self), channel))
                        log.info("reply_words thread=%s reply=%d words=%d",
                                 _thread_label(self, channel), number, count_words(out.text))
            except Exception:  # measuring must never stop a reply
                log.debug("Could not log the reply length", exc_info=True)
            return outs

        on_message._meowth_reply_words = True  # type: ignore[attr-defined]
        FleetBrain.on_message = on_message


def reply_word_stats(logs_dir: str | Path) -> dict:
    """Average words per reply after the first one in each conversation, read from logs/meowth.log*."""
    folder = Path(logs_dir)
    replies = 0
    words = 0
    first = 0
    for path in sorted(folder.glob(LOG_FILE_GLOB)):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            log.warning("Could not read %s: %s", path.name, exc)
            continue
        for match in _LOG_LINE_RE.finditer(text):
            number, count = int(match.group(1)), int(match.group(2))
            if number <= 1:
                first += 1
                continue
            replies += 1
            words += count
    average = (words / replies) if replies else 0.0
    return {"first_replies": first, "later_replies": replies, "later_words": words, "average": average}


# --------------------------------------------------------------------------- fleet metrics


def append_fleet_metric(home: Any, metric: str, value: float, now: datetime | None = None) -> None:
    """Append one ts/metric/value line to <home>/logs/fleet_metrics.jsonl.

    `home` is a home folder path or a HomePaths. Invalid values (NaN, infinity, bool, empty name) write nothing,
    exactly as app.append_fleet_metric does.
    """
    from .app import HomePaths
    from .app import append_fleet_metric as _append

    paths = home if isinstance(home, HomePaths) else HomePaths(Path(home))
    _append(paths, metric, value, now=now)
