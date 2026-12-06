"""FleetBrain: all of Meowth's Discord conversation logic, synchronous, with no Discord or network code.

The Discord adapter turns events into calls (on one worker thread) and posts the Outgoing list it
gets back. FleetBrain decides what is answered and how:

- #meowth: only the owner. A typed !command goes to CommandHandler; a first word such as "stop"
  or "approve" gets the how_to text; anything else gets one guarded model reply.
- #break_room (the shared agents channel): the shared roundtable decides; Claudia's
  certification requests are answered by certify's rules only.
- tick(): at most one daily message to another agent, when the roundtable says it is due.

The model proposes, code executes: model text is only ever posted (after persona.guard_reply);
it never reaches CommandHandler, approvals, orders or settings, and the model has no tools.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import certify, persona
from .commands import CommandHandler
from .llm import ChatResult, UsageMeter
from .roundtable import Message
from .util import copy_aside, read_bytes_with_retry, replace_with_retry

log = logging.getLogger(__name__)

SAFETY_WORDS: frozenset[str] = frozenset({"stop", "halt", "pause", "resume", "approve", "deny", "liquidate", "sell"})
GREETING_WORDS = frozenset({"hey", "hi", "hello", "yo", "thanks"})
MAX_TURNS = 10
MAX_TURN_CHARS = 3500
MEOWTH_MAX_CHARS = 1500
SHARED_MAX_CHARS = 1900
CERT_REASON_MAX_CHARS = 300
MAX_CERT_CALLS_PER_DAY = 5
MAX_CERT_IDS_KEPT = 1000
STATE_FILE = "fleet_state.json"
STATE_RETRY_SECONDS = 60.0  # an unreadable state file is read again at most this often
MY_NAME = "Meowth"

_LEADING_MENTION_RE = re.compile(r"^\s*<(?:@[!&]?|#)\d+>")
_NAME_RE = re.compile(r"meowth[,:]?", re.IGNORECASE)


@dataclass(frozen=True)
class IncomingMessage:
    channel_id: int
    author_id: int
    author_name: str
    content: str
    is_bot: bool = False
    ts: float = 0.0


@dataclass(frozen=True)
class Outgoing:
    """One message to post. mention_user_ids lists the only users the post may ping."""

    channel_id: int
    text: str
    reply_to_incoming: bool = False
    mention_user_ids: tuple[int, ...] = ()


def strip_leading_mentions(text: str) -> str:
    """The text without the Discord mentions it starts with."""
    rest = text or ""
    while True:
        match = _LEADING_MENTION_RE.match(rest)
        if match is None:
            return rest.strip()
        rest = rest[match.end():]


def _bare(word: str) -> str:
    return "".join(ch for ch in word.lower() if ch.isalnum())


def first_word(text: str) -> str:
    """The first word after leading mentions, the name Meowth and at most one greeting (in any order),
    lower-cased with its punctuation removed."""
    words = strip_leading_mentions(text or "").split()
    name_seen = greeting_seen = False
    index = 0
    while index < len(words):
        word = words[index]
        if _LEADING_MENTION_RE.fullmatch(word):
            index += 1
            continue
        if not name_seen and _NAME_RE.fullmatch(word):
            name_seen = True
            index += 1
            continue
        if not greeting_seen and _bare(word) in GREETING_WORDS:
            greeting_seen = True
            index += 1
            continue
        return _bare(word)
    return ""


def _empty_state() -> dict:
    return {"turns": [], "paused_day": None, "cert_day": None, "cert_calls": 0, "cert_ids": [],
            "cert_blocked_day": None}


def _valid_state(data: Any) -> dict | None:
    if not isinstance(data, dict):
        return None
    state = _empty_state()
    turns = data.get("turns", [])
    if not isinstance(turns, list):
        return None
    for turn in turns:
        if (not isinstance(turn, dict) or turn.get("role") not in ("user", "assistant")
                or not isinstance(turn.get("content"), str)):
            return None
    state["turns"] = [{"role": turn["role"], "content": turn["content"]} for turn in turns]
    for key in ("paused_day", "cert_day", "cert_blocked_day"):
        value = data.get(key)
        if value is not None and not isinstance(value, str):
            return None
        state[key] = value
    calls = data.get("cert_calls", 0)
    if isinstance(calls, bool) or not isinstance(calls, int) or calls < 0:
        return None
    state["cert_calls"] = calls
    ids = data.get("cert_ids", [])
    if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
        return None
    state["cert_ids"] = list(ids)
    return state


class FleetBrain:
    """Meowth's conversation logic; never raises from on_message, tick or startup."""

    def __init__(
        self,
        *,
        owner_id: int,
        meowth_channel_id: int,
        agents_channel_id: int | None,
        roundtable: Any,
        my_bot_id: int | None,
        claudia_bot_id: int | None,
        model: Callable[[str, list[dict]], ChatResult] | None,
        meter: UsageMeter | None,
        status: Callable[[], dict],
        commands: CommandHandler,
        state_dir: str | os.PathLike,
        version: str,
        metric: Callable[[str, float], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.owner_id = owner_id
        self.meowth_channel_id = meowth_channel_id
        self.agents_channel_id = agents_channel_id
        self.roundtable = roundtable
        self.my_bot_id = my_bot_id
        self.claudia_bot_id = claudia_bot_id
        self.model = model
        self.meter = meter
        self.status = status
        self.commands = commands
        self.state_dir = Path(state_dir)
        self.version = str(version)
        self.metric = metric
        self.clock = clock
        self.now = now if now is not None else (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()
        self._started = False
        self._state_unread = False  # True while the state file exists but cannot be read
        self._state_tried_at: float | None = None
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            log.warning("The chat state folder could not be created (%s); chat memory is kept in memory only",
                        type(exc).__name__)
        self._state = self._load()

    # ------------------------------------------------------------------ public

    def startup(self) -> list[Outgoing]:
        """The 'Meowth v<version> up' post for #meowth on the first call; [] afterwards."""
        try:
            with self._lock:
                if self._started:
                    return []
                self._started = True
                mode = "unknown"
                try:
                    spent = self.meter.spent_this_month() if self.meter is not None else 0.0
                    cap = self.meter.monthly_cap_usd if self.meter is not None else 0.0
                    mode = persona.chat_facts(self.status(), version=self.version, chat_spent_usd=spent,
                                              chat_cap_usd=cap)["mode"]
                except Exception as exc:
                    log.warning("Status for the start-up post could not be read: %s", type(exc).__name__)
                try:
                    text = persona.say("up", {"version": self.version, "mode": mode})
                except ValueError:
                    text = f"Meowth v{persona.safe_line(self.version)} up"
                return [Outgoing(self.meowth_channel_id, text)]
        except Exception:
            log.exception("Start-up post failed")
            return []

    def on_message(self, msg: IncomingMessage) -> list[Outgoing]:
        try:
            with self._lock:
                return self._on_message(msg)
        except Exception:
            log.exception("A chat message could not be handled")
            return []

    def tick(self) -> list[Outgoing]:
        """The day's one message to another agent, when the roundtable says it is due."""
        try:
            with self._lock:
                return self._daily_start()
        except Exception:
            log.exception("The daily agent message failed")
            return []

    def learn_my_bot_id(self, user_id: int) -> None:
        """Called by the adapter once Discord says who this bot is (used when AGENT_PEERS lacks Meowth)."""
        with self._lock:
            if self.my_bot_id is None:
                self.my_bot_id = user_id
            elif self.my_bot_id != user_id:
                log.warning("AGENT_PEERS gives Meowth another bot id than the one Discord reports; check AGENT_PEERS")

    # ------------------------------------------------------------------ routing

    def _on_message(self, msg: IncomingMessage) -> list[Outgoing]:
        if self.my_bot_id is not None and msg.author_id == self.my_bot_id:
            return []
        if self.agents_channel_id is not None and msg.channel_id == self.agents_channel_id:
            return self._shared(msg)
        if msg.channel_id == self.meowth_channel_id:
            return self._meowth(msg)
        return []

    # ------------------------------------------------------------------ #meowth

    def _meowth(self, msg: IncomingMessage) -> list[Outgoing]:
        if msg.author_id != self.owner_id or msg.is_bot:
            return []
        content = msg.content or ""
        channel = self.meowth_channel_id
        if CommandHandler.find_command(content) is not None or CommandHandler.halt_word(content) is not None:
            return self._command_reply(channel, content)
        if first_word(content) in SAFETY_WORDS:
            return [Outgoing(channel, persona.say("how_to"))]
        sent = strip_leading_mentions(content)
        if not sent:
            return []
        facts = self._chat_facts()
        if facts is None:
            return self._paused()
        messages = self._conversation(sent)
        text = self._call(facts, messages)
        self._state["turns"].append({"role": "user", "content": sent})  # stored as sent, also when the call failed
        if text is None:
            self._trim_and_save()
            return self._paused()
        reply = persona.guard_reply(text, MEOWTH_MAX_CHARS, facts)
        if reply is not None:
            self._state["turns"].append({"role": "assistant", "content": reply})
        self._trim_and_save()
        return [Outgoing(channel, reply, reply_to_incoming=True)] if reply is not None else []

    def _command_reply(self, channel: int, text: str) -> list[Outgoing]:
        try:
            reply = self.commands.handle(text)
        except Exception:
            log.exception("A chat command failed")
            reply = "That command hit a snag, boss - the dashboard has the numbers and the Stop button."
        reply = str(reply or "").strip()
        return [Outgoing(channel, reply)] if reply else []

    def _paused(self) -> list[Outgoing]:
        """persona.say('chat_paused') at most once per UTC day."""
        today = self._today()
        if self._state.get("paused_day") == today:
            return []
        self._state["paused_day"] = today
        self._save()
        return [Outgoing(self.meowth_channel_id, persona.say("chat_paused"))]

    def _stored_turns(self) -> list[dict]:
        turns = list(self._state["turns"])[-MAX_TURNS:]
        while turns and sum(len(turn["content"]) for turn in turns) > MAX_TURN_CHARS:
            turns.pop(0)
        return turns

    def _conversation(self, new_text: str) -> list[dict]:
        """Stored turns plus the new owner message, same-role neighbours merged, starting with the owner."""
        merged: list[dict] = []
        for turn in [*self._stored_turns(), {"role": "user", "content": new_text}]:
            if merged and merged[-1]["role"] == turn["role"]:
                merged[-1] = {"role": turn["role"], "content": merged[-1]["content"] + "\n\n" + turn["content"]}
            else:
                merged.append(dict(turn))
        while merged and merged[0]["role"] == "assistant":
            merged.pop(0)
        return merged

    def _trim_and_save(self) -> None:
        self._state["turns"] = self._stored_turns()
        self._save()

    # ------------------------------------------------------------------ the shared channel

    def _shared(self, msg: IncomingMessage) -> list[Outgoing]:
        if self.claudia_bot_id is not None and msg.author_id == self.claudia_bot_id:
            return self._certification(msg)
        if msg.author_id == self.owner_id and not msg.is_bot and CommandHandler.halt_word(msg.content or "") is not None:
            out = self._command_reply(self.agents_channel_id, msg.content or "")  # 1.4.0: !halt works here too
            for item in out:
                self._remember(item.text)
            return out
        table = self.roundtable
        if table is None:
            return []
        decision = table.decide(Message(msg.author_id, msg.author_name, msg.content, msg.is_bot, msg.ts))
        kind = getattr(decision, "kind", "ignore")
        channel = self.agents_channel_id
        if kind == "command":
            if msg.author_id != self.owner_id or msg.is_bot:  # the owner's own typed command only
                return []
            out = self._command_reply(channel, getattr(decision, "command", "") or msg.content)
            for item in out:
                self._remember(item.text)
            return out
        if kind == "answer":
            if not getattr(decision, "must_answer", False) and not self._unnamed_call_left():
                return []
            reply = self._shared_reply(msg, decision)
            if reply is None:
                return []
            self._remember(reply)
            return [Outgoing(channel, reply, reply_to_incoming=True)]
        if kind == "peer_reply":
            peer = getattr(decision, "peer", "")
            peer_id = self._peer_id(peer)
            if peer_id is None:
                return []
            with self._peer_spend():  # 1.3.0: bot-to-bot talk draws on the fleet's peer share
                reply = self._shared_reply(msg, decision)
            if reply is None:
                return []
            posted = table.outgoing(peer, reply)
            table.record_peer_reply()
            self._remember(posted)
            return [Outgoing(channel, posted, mention_user_ids=(peer_id,))]
        return []

    def _peer_spend(self) -> Any:
        """The meter's peer block when it has one (FleetMeter); a plain UsageMeter needs none."""
        block = getattr(self.meter, "peer_spend", None)
        return block() if callable(block) else contextlib.nullcontext()

    def _unnamed_call_left(self) -> bool:
        """An unnamed message may use the model only while a third of the day's calls stays free."""
        if self.meter is None:
            return False
        return self.meter.calls_today() < self.meter.max_calls_per_day * 2 // 3

    def _shared_reply(self, msg: IncomingMessage, decision: Any) -> str | None:
        facts = self._chat_facts()
        if facts is None:
            return None
        table = self.roundtable
        prompt = table.prompt_for(Message(msg.author_id, msg.author_name, msg.content, msg.is_bot, msg.ts), decision)
        text = self._call(facts, [{"role": "user", "content": prompt}])
        if text is None or table.is_pass(text):
            return None
        return persona.guard_reply(text, SHARED_MAX_CHARS, facts)

    def _peer_id(self, peer: str) -> int | None:
        table = self.roundtable
        if not peer or peer == getattr(table, "me", MY_NAME):
            return None
        peer_id = dict(getattr(table, "peers", {}) or {}).get(peer)
        return peer_id if isinstance(peer_id, int) and not isinstance(peer_id, bool) else None

    def _remember(self, text: str) -> None:
        if self.roundtable is None:
            return
        try:
            self.roundtable.remember_mine(text)
        except Exception as exc:
            log.warning("The roundtable could not record Meowth's post: %s", type(exc).__name__)

    # ------------------------------------------------------------------ certification

    def _certification(self, msg: IncomingMessage) -> list[Outgoing]:
        if self.my_bot_id is None:
            return []
        request = certify.parse_request(msg.content or "", self.my_bot_id)
        if request is None:
            return []
        if request.author.strip().lower() == MY_NAME.lower() or request.target.strip().lower() == MY_NAME.lower():
            return []  # Meowth never judges a change by or for itself
        if not self._state_ready(force=True):
            return []  # the stored ids are unknown while the state file cannot be read: fail closed
        today = self._today()
        if self._state.get("cert_day") != today:
            self._state["cert_day"], self._state["cert_calls"] = today, 0
        if self._state.get("cert_blocked_day") == today:
            return []
        if request.proposal_id in self._state["cert_ids"]:
            return []
        if self._state["cert_calls"] >= MAX_CERT_CALLS_PER_DAY:
            return []
        facts = self._chat_facts()
        if facts is None:
            return []
        # Stored and counted before the call: a crash or a failure never leads to a second call for this id.
        # When the id cannot be stored durably there is no call at all (fail closed), and nothing is counted.
        ids_before, calls_before = self._state["cert_ids"], self._state["cert_calls"]
        self._state["cert_ids"] = (ids_before + [request.proposal_id])[-MAX_CERT_IDS_KEPT:]
        self._state["cert_calls"] = calls_before + 1
        if not self._save():
            self._state["cert_ids"], self._state["cert_calls"] = ids_before, calls_before
            log.warning("Certification request %s not answered: its id could not be stored first",
                        persona.safe_line(request.proposal_id)[:80])
            return []
        text = self._call(facts, [{"role": "user", "content": certify.build_prompt(request)}])
        if text is None:
            return []
        verdict = certify.parse_verdict(text)
        if verdict is None:
            return []
        yes, reason = verdict
        line = certify.answer_line(request.proposal_id, yes,
                                   persona.guard_reply(reason, max_chars=CERT_REASON_MAX_CHARS) or "")
        self._remember(line)
        return [Outgoing(self.agents_channel_id, line)]

    # ------------------------------------------------------------------ the daily start

    def _daily_start(self) -> list[Outgoing]:
        table = self.roundtable
        if table is None or self.agents_channel_id is None or self.model is None or self.meter is None:
            return []
        if not self.meter.allow() or not table.start_due():
            return []
        with self._peer_spend():  # 1.3.0: starting a conversation is bot-to-bot talk
            facts = self._chat_facts()
            if facts is None:
                return []
            table.record_start()
            text = self._call(facts, [{"role": "user", "content": table.start_prompt()}])
        if text is None:
            return []
        parsed = table.parse_start(text)
        if not parsed:
            return []
        peer, body = parsed
        peer_id = self._peer_id(peer)
        if peer_id is None:
            return []
        reply = persona.guard_reply(body, SHARED_MAX_CHARS, facts)
        if reply is None:
            return []
        posted = table.outgoing(peer, reply)
        self._remember(posted)
        return [Outgoing(self.agents_channel_id, posted, mention_user_ids=(peer_id,))]

    # ------------------------------------------------------------------ the model

    def _chat_facts(self) -> dict[str, str] | None:
        """The facts for a model call, or None when chat is unavailable (no model or meter, bad status, cap)."""
        if self.model is None or self.meter is None:
            return None
        try:
            facts = persona.chat_facts(self.status(), version=self.version,
                                       chat_spent_usd=self.meter.spent_this_month(),
                                       chat_cap_usd=self.meter.monthly_cap_usd)
            if not self.meter.allow():
                return None
        except Exception as exc:
            log.warning("Chat is unavailable for this message: %s", type(exc).__name__)
            return None
        return facts

    def _call(self, facts: dict[str, str], messages: list[dict]) -> str | None:
        """One model call; the meter counts it (a failed one as 0 tokens). None when it failed."""
        system = persona.system_prompt(facts)
        started = self.clock()
        try:
            result = self.model(system, messages)
        except Exception as exc:
            log.warning("Chat model call failed: %s", type(exc).__name__)
            self._record(0, 0)
            return None
        ended = self.clock()
        self._record(getattr(result, "input_tokens", 0), getattr(result, "output_tokens", 0))
        if self.metric is not None:
            try:
                self.metric("chat_reply_seconds", ended - started)
            except Exception as exc:
                log.warning("The chat_reply_seconds metric could not be written: %s", type(exc).__name__)
        text = getattr(result, "text", None)
        return text if isinstance(text, str) else None

    def _record(self, input_tokens: Any, output_tokens: Any) -> None:
        try:
            self.meter.record(input_tokens, output_tokens)
        except ValueError:
            self.meter.record(0, 0)  # unusable token counts: the call still counts toward the day's limit
        except Exception as exc:
            log.warning("The chat call could not be counted: %s", type(exc).__name__)

    # ------------------------------------------------------------------ state

    def _today(self) -> str:
        moment = self.now()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).date().isoformat()

    @property
    def _state_path(self) -> Path:
        return self.state_dir / STATE_FILE

    def _load(self) -> dict:
        """The stored state. A file that exists but cannot be read right now is left untouched (never
        overwritten) and read again later; until then no certification request is answered."""
        self._state_tried_at = time.monotonic()
        path = self._state_path
        try:
            raw = read_bytes_with_retry(path)
        except FileNotFoundError:
            self._state_unread = False
            return _empty_state()
        except OSError as exc:
            log.warning("The chat state file cannot be read right now (%s); it is kept as it is and read again "
                        "later, and no certification request is answered until then", type(exc).__name__)
            self._state_unread = True
            return _empty_state()
        self._state_unread = False
        try:
            state = _valid_state(json.loads(raw.decode("utf-8")))
        except (ValueError, RecursionError):  # not UTF-8 (UnicodeDecodeError is a ValueError) or not JSON
            state = None
        if state is not None:
            return state
        return self._damaged(path)

    def _damaged(self, path: Path) -> dict:
        """Fail closed: the damaged bytes are copied to .bad, then one atomic replace writes a fresh state
        that blocks certification for the rest of the UTC day. If that write fails the damaged file stays,
        so a restart the same day is still closed."""
        bad = path.with_name(path.name + ".bad")
        where = f"copied to {bad.name}" if copy_aside(path, bad) else "it could not be copied aside"
        state = _empty_state()
        state["cert_blocked_day"] = self._today()
        self._state = state
        replaced = self._save()
        log.warning("The chat state file is damaged (%s; %s): #meowth memory starts empty and no certification "
                    "request is answered for the rest of today (UTC)", where,
                    "replaced by a fresh file" if replaced else "left in place for now")
        return state

    def _state_ready(self, force: bool = False) -> bool:
        """True when the stored state is known. While the file cannot be read it is tried again (at most
        once a minute unless forced); changes made meanwhile are merged into what it holds."""
        if not self._state_unread:
            return True
        if not force and self._state_tried_at is not None \
                and time.monotonic() - self._state_tried_at < STATE_RETRY_SECONDS:
            return False
        pending = self._state
        stored = self._load()
        if self._state_unread:
            self._state = pending
            return False
        merged = dict(stored)  # certification ids and counts come only from the file
        merged["turns"] = list(stored["turns"]) + list(pending["turns"])
        days = [day for day in (stored.get("paused_day"), pending.get("paused_day")) if day]
        merged["paused_day"] = max(days) if days else None
        self._state = merged
        return True

    def _save(self) -> bool:
        """Write the state atomically; False (logged, never raised) when it was not written."""
        if self._state_unread and not self._state_ready():
            log.info("The chat state file still cannot be read; it is not overwritten (changes kept in memory)")
            return False
        path = self._state_path
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(json.dumps(self._state, ensure_ascii=False, sort_keys=True), encoding="utf-8")
            replace_with_retry(tmp, path)
            return True
        except OSError as exc:
            log.warning("The chat state file could not be written (%s); kept in memory", type(exc).__name__)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False
