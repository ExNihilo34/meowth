"""The chat model adapter (Anthropic Messages API over the standard library) and the spending meter.

AnthropicChat sends one POST per try, never offers the model any tools, retries a bounded number
of times and never lets the API key reach a message, a log line or a traceback. UsageMeter keeps
the month's spend and the day's call count in a small JSON file and fails closed: a damaged file
counts as a month already at the cap.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .util import REPLACE_RETRIES, REPLACE_RETRY_SECONDS, copy_aside, external_actions_blocked, replace_with_retry

log = logging.getLogger(__name__)

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"
DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_MAX_TOKENS = 600
RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504, 529})
# Server errors after which the request may still have been billed (408, 429 and 529 are refusals).
MAYBE_BILLED_STATUSES = frozenset({500, 502, 503, 504})
MAX_RESPONSE_BYTES = 1_000_000
# From 1.1.1 (owner's rule, 2026-11-17): chat replies on Claude Sonnet 5.5 run at low effort. Short replies come
# back faster and cheaper, and the model's hidden thinking cannot use up the max_tokens meant for the answer.
EFFORTS = frozenset({"low", "medium", "high"})
LOW_EFFORT_CHAT_MODELS = frozenset({"claude-sonnet-5-5"})


def chat_effort_for(model: str) -> str | None:
    """The effort to send for a chat model: "low" for the models in LOW_EFFORT_CHAT_MODELS, else None (not sent)."""
    return "low" if isinstance(model, str) and model.strip() in LOW_EFFORT_CHAT_MODELS else None

Transport = Callable[[str, dict, bytes, float], "tuple[int, dict]"]


@dataclass(frozen=True)
class ChatResult:
    text: str
    input_tokens: int
    output_tokens: int


class ChatError(Exception):
    """A model call failed. Always raised without a chained cause and without the key in its text."""


def _urllib_transport(url: str, headers: dict, body: bytes, timeout_s: float) -> tuple[int, dict]:
    """POST with urllib. An HTTP error status is returned with its JSON body ({} when not JSON)."""
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:  # noqa: S310 - fixed https URL
            status = int(response.status)
            raw = response.read(MAX_RESPONSE_BYTES)
    except urllib.error.HTTPError as err:
        try:
            raw = err.read(MAX_RESPONSE_BYTES)
        except OSError:
            raw = b""
        finally:
            err.close()
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            data = {}
        return int(err.code), data if isinstance(data, dict) else {}
    data = json.loads(raw.decode("utf-8"))  # a 2xx body that is not JSON raises: counted as a transport failure
    if not isinstance(data, dict):
        raise ValueError("the answer is not a JSON object")
    return status, data


def _token_count(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(value, 0)
    if isinstance(value, float) and math.isfinite(value):
        return max(int(value), 0)
    return 0


class AnthropicChat:
    """generate(system, messages) -> ChatResult through the Anthropic Messages API."""

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        timeout_s: float = 20.0,
        max_retries: int = 1,
        transport: Transport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        effort: str | None = None,
    ) -> None:
        if effort is not None and effort not in EFFORTS:
            raise ValueError("effort must be None, 'low', 'medium' or 'high'")
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("api_key must be a non-empty string")
        if not isinstance(model, str) or not model.strip():
            raise ValueError("model must be a non-empty string")
        if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or not math.isfinite(timeout_s) \
                or timeout_s <= 0:
            raise ValueError("timeout_s must be a finite number of seconds above zero")
        if isinstance(max_retries, bool) or not isinstance(max_retries, int) or not 0 <= max_retries <= 3:
            raise ValueError("max_retries must be a whole number from 0 to 3")
        self.__key = api_key.strip()
        self.model = model.strip()
        self.timeout_s = float(timeout_s)
        self.max_retries = max_retries
        self.effort = effort
        self._transport = transport
        self._sleep = sleep
        self._unrecorded_lock = threading.Lock()
        self._unrecorded = (0, 0)  # (input, output) token estimate of tries that may have been billed

    def __repr__(self) -> str:
        return (f"AnthropicChat(model={self.model!r}, timeout_s={self.timeout_s}, max_retries={self.max_retries}, "
                f"effort={self.effort!r}, api_key='<hidden>')")

    __str__ = __repr__

    def _clean(self, text: str) -> str:
        """Text from an error answer, shortened and with the key (if it were ever echoed) removed."""
        return re.sub(r"\s+", " ", str(text).replace(self.__key, "<hidden>"))[:200]

    def generate(self, system: str, messages: list[dict], max_tokens: int = DEFAULT_MAX_TOKENS) -> ChatResult:
        """One model reply. Raises ChatError for every failure (after the bounded retries)."""
        if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 1:
            raise ValueError("max_tokens must be a whole number of at least 1")
        if self._transport is None and external_actions_blocked():
            raise ChatError("dry run")
        transport = self._transport or _urllib_transport
        headers = {"x-api-key": self.__key, "anthropic-version": API_VERSION, "content-type": "application/json"}
        request: dict[str, Any] = {"model": self.model, "max_tokens": max_tokens, "system": system, "messages": messages}
        if self.effort is not None:
            request["output_config"] = {"effort": self.effort}
        body = json.dumps(request, ensure_ascii=False).encode("utf-8")
        failure = "no answer"
        for attempt in range(1 + self.max_retries):
            if attempt > 0:
                self._sleep(2 ** (attempt - 1))
            status: int | None = None
            data: Any = None
            try:
                answer_status, data = transport(API_URL, headers, body, self.timeout_s)
                status = int(answer_status)
            except Exception as exc:  # the reason is kept as a type name only: no request detail leaves here
                failure = f"connection problem ({type(exc).__name__})"
            if status is None:
                self._may_be_billed(body, max_tokens)  # handed to the transport: it may have reached the API
                log.warning("Chat model call failed: %s (try %d of %d)", failure, attempt + 1, 1 + self.max_retries)
                continue
            if status == 200:
                if not isinstance(data.get("content") if isinstance(data, dict) else None, list):
                    self._add_unrecorded(*self._usage(data))  # FleetBrain records (0, 0): count the usage here
                return self._result(data)
            if status in MAYBE_BILLED_STATUSES:
                self._may_be_billed(body, max_tokens)
            failure = f"HTTP {status}{self._detail(data)}"
            log.warning("Chat model call failed: %s (try %d of %d)", failure, attempt + 1, 1 + self.max_retries)
            if status not in RETRY_STATUSES:
                raise ChatError(f"model call failed: {failure}") from None
        raise ChatError(f"model call failed after {1 + self.max_retries} tries: {failure}") from None

    def _may_be_billed(self, body: bytes, max_tokens: int) -> None:
        """Add one try's worst-case estimate: ceil(len(body) / 3) input tokens and max_tokens output tokens."""
        self._add_unrecorded((len(body) + 2) // 3, max_tokens)

    def _add_unrecorded(self, input_tokens: int, output_tokens: int) -> None:
        with self._unrecorded_lock:
            spent_in, spent_out = self._unrecorded
            self._unrecorded = (spent_in + input_tokens, spent_out + output_tokens)

    def pop_unrecorded_estimate(self) -> tuple[int, int]:
        """(input, output) tokens of the tries since the last pop that may have been billed without any
        usage coming back (a transport failure, or HTTP 500/502/503/504), plus the usage a 200 without a
        content list reported (that call raises ChatError, so FleetBrain records it as (0, 0)), and reset
        it to (0, 0)."""
        with self._unrecorded_lock:
            estimate, self._unrecorded = self._unrecorded, (0, 0)
        return estimate

    def _detail(self, data: Any) -> str:
        error = data.get("error") if isinstance(data, dict) else None
        if isinstance(error, dict) and isinstance(error.get("type"), str):
            return f" ({self._clean(error['type'])})"
        return ""

    @staticmethod
    def _result(data: Any) -> ChatResult:
        content = data.get("content") if isinstance(data, dict) else None
        if not isinstance(content, list):
            raise ChatError("model call failed: the answer has no content list") from None
        text = "".join(
            block["text"] for block in content
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
        )
        return ChatResult(text, *AnthropicChat._usage(data))

    @staticmethod
    def _usage(data: Any) -> tuple[int, int]:
        """(input_tokens, output_tokens) from an answer's usage object; 0 for anything missing or invalid."""
        usage = data.get("usage") if isinstance(data, dict) else None
        if not isinstance(usage, dict):
            return 0, 0
        return _token_count(usage.get("input_tokens")), _token_count(usage.get("output_tokens"))


# --------------------------------------------------------------------------- the spending meter

_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
UNREADABLE_RETRY_SECONDS = 60.0


def _limit_number(value: Any, name: str, positive: bool) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    if value < 0 or (positive and value <= 0):
        raise ValueError(f"{name} must be {'above' if positive else 'at least'} zero")
    return float(value)


def _utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def parse_usage(raw: str) -> dict | None:
    """The meter's state from the file's text, or None when the text is not the meter's own shape."""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):  # RecursionError: absurdly deep nesting
        return None
    if not isinstance(data, dict):
        return None
    month, day, spent, calls = data.get("month"), data.get("day"), data.get("spent_usd"), data.get("calls")
    damaged = data.get("damaged_month")
    if not isinstance(month, str) or not _MONTH_RE.match(month) or not isinstance(day, str) or not _DAY_RE.match(day):
        return None
    if isinstance(spent, bool) or not isinstance(spent, (int, float)) or not math.isfinite(spent) or spent < 0:
        return None
    if isinstance(calls, bool) or not isinstance(calls, int) or calls < 0:
        return None
    if damaged is not None and (not isinstance(damaged, str) or not _MONTH_RE.match(damaged)):
        return None
    return {"month": month, "spent_usd": float(spent), "day": day, "calls": calls, "damaged_month": damaged}


class UsageMeter:
    """The chat spending cap: money per UTC month and model calls per UTC day, kept in a JSON file."""

    def __init__(
        self,
        path: str | os.PathLike,
        monthly_cap_usd: float,
        price_in_per_mtok: float,
        price_out_per_mtok: float,
        max_calls_per_day: int = 60,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._cap = _limit_number(monthly_cap_usd, "monthly_cap_usd", positive=False)
        self._price_in = _limit_number(price_in_per_mtok, "price_in_per_mtok", positive=True)
        self._price_out = _limit_number(price_out_per_mtok, "price_out_per_mtok", positive=True)
        if isinstance(max_calls_per_day, bool) or not isinstance(max_calls_per_day, int) or max_calls_per_day < 0:
            raise ValueError("max_calls_per_day must be a whole number of zero or more")
        self._max_calls = max_calls_per_day
        self._path = Path(path)
        self._now = now if now is not None else (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()
        self._state = {"month": "", "spent_usd": 0.0, "day": "", "calls": 0, "damaged_month": None}
        self._loaded = False
        self._load_tried_at: float | None = None
        # (month, day, cost, counts as a call) recorded while the file could not be read
        self._unsaved: list[tuple[str, str, float, bool]] = []
        self._load()

    # ------------------------------------------------------------------ read-only limits

    @property
    def monthly_cap_usd(self) -> float:
        return self._cap

    @property
    def max_calls_per_day(self) -> int:
        return self._max_calls

    @property
    def path(self) -> Path:
        return self._path

    # ------------------------------------------------------------------ file

    def _month_day(self) -> tuple[str, str]:
        moment = _utc(self._now())
        return moment.strftime("%Y-%m"), moment.strftime("%Y-%m-%d")

    def _load(self) -> None:
        """Read the file once. Damaged: moved to .bad and the month counts as at the cap (fail closed)."""
        self._load_tried_at = time.monotonic()
        raw: str | None = None
        for attempt in range(REPLACE_RETRIES + 1):
            try:
                raw = self._path.read_text(encoding="utf-8")
                break
            except FileNotFoundError:
                self._loaded = True
                self._apply_unsaved()
                return
            except PermissionError:
                if attempt >= REPLACE_RETRIES:
                    break
                time.sleep(REPLACE_RETRY_SECONDS)
            except OSError:
                break
            except UnicodeDecodeError:  # not UTF-8 (for example saved as UTF-16 by Notepad or PowerShell)
                self._damaged()
                return
        if raw is None:
            log.warning("The chat spending file %s cannot be read right now; chat stays off until it can",
                        self._path.name)
            return
        state = parse_usage(raw)
        if state is None:
            self._damaged()
            return
        self._state = state
        self._loaded = True
        self._apply_unsaved()

    def _apply_unsaved(self) -> None:
        if not self._unsaved:
            return
        records, self._unsaved = self._unsaved, []
        for month, day, cost, is_call in records:
            self._roll(month, day)
            if self._state["month"] == month:
                self._state["spent_usd"] += cost
            if is_call and self._state["day"] == day:
                self._state["calls"] += 1
        self._save()

    def _damaged(self) -> None:
        """Fail closed. The damaged bytes are copied to .bad first; then one atomic replace puts a file
        recording the month at the cap in their place. If that replace fails (disk full, a lock) or the
        process dies in between, the damaged file is still there, so a restart is still at the cap."""
        month, day = self._month_day()
        bad = self._path.with_name(self._path.name + ".bad")
        where = f"copied to {bad.name}" if copy_aside(self._path, bad) else "it could not be copied aside"
        self._state = {"month": month, "spent_usd": self._cap, "day": day, "calls": 0, "damaged_month": month}
        self._loaded = True
        replaced = self._save()
        log.warning(
            "The chat spending file %s is damaged (%s; %s). Chat counts this month as already at its cap and "
            "stays off until next month.", self._path.name, where,
            "replaced by a file that records the month at the cap" if replaced
            else "left in place for now, so a restart also counts the month at the cap",
        )
        self._apply_unsaved()

    def _save(self) -> bool:
        tmp = self._path.with_name(f"{self._path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(self._state, sort_keys=True), encoding="utf-8")
            replace_with_retry(tmp, self._path)
            return True
        except OSError as exc:
            log.warning("The chat spending file could not be written (%s); counting in memory and trying again "
                        "at the next call", type(exc).__name__)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def _retry_load(self) -> None:
        if not self._loaded and (self._load_tried_at is None
                                 or time.monotonic() - self._load_tried_at >= UNREADABLE_RETRY_SECONDS):
            self._load()

    def _roll(self, month: str, day: str) -> None:
        if self._state["month"] != month:
            self._state["month"], self._state["spent_usd"] = month, 0.0
        if self._state["day"] != day:
            self._state["day"], self._state["calls"] = day, 0

    # ------------------------------------------------------------------ public

    def spent_this_month(self) -> float:
        with self._lock:
            self._retry_load()
            month, _day = self._month_day()
            if not self._loaded:
                return self._cap + sum(cost for m, _d, cost, _call in self._unsaved if m == month)
            spent = self._state["spent_usd"] if self._state["month"] == month else 0.0
            if self._state.get("damaged_month") == month:
                return max(self._cap, spent)
            return spent

    def calls_today(self) -> int:
        with self._lock:
            self._retry_load()
            _month, day = self._month_day()
            if not self._loaded:
                return sum(1 for _m, d, _c, is_call in self._unsaved if is_call and d == day)
            return int(self._state["calls"]) if self._state["day"] == day else 0

    def allow(self) -> bool:
        """True only with a cap above zero, the month's spend below it and today's calls below the limit."""
        with self._lock:
            if self._cap <= 0 or self._max_calls <= 0:
                return False
            self._retry_load()
            if not self._loaded:
                return False
            return self.spent_this_month() < self._cap and self.calls_today() < self._max_calls

    def damaged_this_month(self) -> bool:
        with self._lock:
            return self._loaded and self._state.get("damaged_month") == self._month_day()[0]

    def record(self, input_tokens: int, output_tokens: int) -> float:
        """Count one model call (record(0, 0) for a failed one) and return its cost in dollars."""
        return self._add(input_tokens, output_tokens, is_call=True)

    def add_cost(self, input_tokens: int, output_tokens: int) -> float:
        """Add the cost of these tokens to the current month without counting a call; returns the cost.

        Used for the estimate of tries that may have been billed although no usage came back."""
        return self._add(input_tokens, output_tokens, is_call=False)

    def _add(self, input_tokens: int, output_tokens: int, is_call: bool) -> float:
        for value in (input_tokens, output_tokens):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("token counts must be whole numbers of zero or more")
        cost = (input_tokens * self._price_in + output_tokens * self._price_out) / 1_000_000
        with self._lock:
            month, day = self._month_day()
            if not self._loaded:
                self._unsaved.append((month, day, cost, is_call))
                self._retry_load()
                return cost
            self._roll(month, day)
            self._state["spent_usd"] += cost
            if is_call:
                self._state["calls"] += 1
            self._save()  # a failed write keeps the totals in memory; the next record() writes them again
        return cost


def usage_snapshot(path: str | os.PathLike, monthly_cap_usd: float, max_calls_per_day: int,
                   now: datetime | None = None) -> dict:
    """A read-only view of the spending file for `doctor`: never renames or writes anything.

    Returns {"spent_usd", "calls_today", "damaged", "unreadable"}. A damaged file (not UTF-8, not the
    meter's JSON) counts as the cap with damaged True; a file that exists but cannot be read right now
    (locked, no permission) counts as the cap with unreadable True, because the meter keeps chat off
    until it can read it.
    """
    moment = _utc(now or datetime.now(timezone.utc))
    month, day = moment.strftime("%Y-%m"), moment.strftime("%Y-%m-%d")
    target = Path(path)
    capped = {"spent_usd": float(monthly_cap_usd), "calls_today": 0, "damaged": True, "unreadable": False}
    try:
        raw = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"spent_usd": 0.0, "calls_today": 0, "damaged": False, "unreadable": False}
    except OSError:
        return dict(capped, damaged=False, unreadable=True)
    except UnicodeDecodeError:
        return capped
    state = parse_usage(raw)
    if state is None:
        return capped
    spent = state["spent_usd"] if state["month"] == month else 0.0
    damaged = state["damaged_month"] == month
    if damaged:
        spent = max(float(monthly_cap_usd), spent)
    calls = state["calls"] if state["day"] == day else 0
    return {"spent_usd": spent, "calls_today": calls, "damaged": damaged, "unreadable": False}


# --------------------------------------------------------------------------- 1.3.0: the fleet-wide daily cap


class FleetMeter:
    """Meowth's own UsageMeter plus the daily chat budget shared by the whole fleet (fleet_budget.py).

    FleetBrain uses it exactly like a UsageMeter. A call is allowed only when BOTH agree; every cost
    the inner meter counts is also counted against the shared day. The shared budget failing in any
    way means "not allowed" (fail closed) and never breaks a reply that is already being written.
    """

    def __init__(self, meter: UsageMeter, budget: Any) -> None:
        self._meter = meter
        self._budget = budget
        self._local = threading.local()

    def __getattr__(self, name: str) -> Any:  # monthly_cap_usd, spent_this_month(), calls_today(), path, ...
        return getattr(self._meter, name)

    @property
    def budget(self) -> Any:
        return self._budget

    def _kind(self) -> str:
        return "peer" if getattr(self._local, "peer", False) else "owner"

    @contextlib.contextmanager
    def peer_spend(self):
        """Inside this block the call is bot-to-bot talk: it counts against the fleet's peer share."""
        previous = getattr(self._local, "peer", False)
        self._local.peer = True
        try:
            yield
        finally:
            self._local.peer = previous

    def _fleet_allows(self, kind: str) -> bool:
        try:
            return bool(self._budget.allow(kind))
        except Exception as exc:
            log.warning("The fleet chat budget could not be checked (%s); chat stays off for this message",
                        type(exc).__name__)
            return False

    def allow(self) -> bool:
        return self._meter.allow() and self._fleet_allows(self._kind())

    def allow_peer(self) -> bool:
        return self._meter.allow() and self._fleet_allows("peer")

    def _share(self, cost: float, calls: int) -> None:
        try:
            self._budget.add(cost, kind=self._kind(), calls=calls)
        except Exception as exc:
            log.warning("A chat cost could not be added to the fleet budget: %s", type(exc).__name__)

    def record(self, input_tokens: int, output_tokens: int) -> float:
        cost = self._meter.record(input_tokens, output_tokens)
        self._share(cost, 1)
        return cost

    def add_cost(self, input_tokens: int, output_tokens: int) -> float:
        cost = self._meter.add_cost(input_tokens, output_tokens)
        self._share(cost, 0)
        return cost
