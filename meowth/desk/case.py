"""What Claude needs to know when something is wrong with Meowth, on one page, with the private parts taken out.

The owner reads it first and copies it with a button; nothing is sent anywhere. It never opens .env, the sign-in
file, the access key or the books.
"""

from __future__ import annotations

import getpass
import platform
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import __version__
from ..util import parse_ts, read_json, read_text_with_retry
from . import model

TAIL_BYTES = 400_000
MOST_LINES = 30
LONGEST = 300
READ = 900  # of a line, before cleaning: the patterns get slow on very long ones
SWITCHES = ("HALT", "STOP", "SHUTDOWN", "NEEDS_ATTENTION")
_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\S* (WARNING|ERROR|CRITICAL|INFO|DEBUG) (\S+): (.*)$")
_HIDE = (
    (re.compile(r"(?i)\b([\w-]*(?:authorization|bearer|password|passwd|secret|token|api[ _-]?key))\b[\"']?(?:\s*[:=]\s*|\s+(?=\S*\d))"
                r"[\"']?(?:bearer\s+|basic\s+)?[^\s\"',;]+"), r"\1 <hidden>"),
    (re.compile(r"([?&#][\w.-]+=)[^\s&#\"']+"), r"\1<hidden>"),
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), "<e-mail>"),
    (re.compile(r"(?i)([a-z]:[\\/]+users[\\/]+)[^\\/\r\n\"']+"), r"\1<you>"),
    (re.compile(r"(?=[\w\-.~+/=%]*\d)[\w\-.~+/=%]{24,}|[\w\-.~+/=%]{40,}"), "<hidden>"),
    (re.compile(r"(?i)(account\D{0,24})\d{3,}"), r"\1<hidden>"),
    (re.compile(r"-?\$\s?-?[\d,]*\.?\d+"), "$<hidden>"),
    (re.compile(r"(?i)[-+]?\d[\d,]*(?:\.\d+)?(\s?(?:usd|dollars?|shares?)\b)"), r"<hidden>\1"),
    (re.compile(r"(?i)(\b(?:usd|shares of [a-z.]{1,6}:?|ledger has|robinhood reports)\s)[-+]?\d[\d,]*(?:\.\d+)?"), r"\1<hidden>"),
    (re.compile(r"[€£]\s?-?\d[\d,]*(?:\.\d+)?"), "<hidden>"),
    (re.compile(r"(?i)((?:_usd|\bcash|\bequity|\bbalance)[\"']?\s?[:=]\s?)-?\d[\d,]*(?:\.\d+)?"), r"\1<hidden>"),
    (re.compile(r"(?i)\b(bearer)\s+[^\s\"',;]+"), r"\1 <hidden>"),
    (re.compile(r"\bsk-[\w-]+"), "<hidden>"),
    (re.compile(r"(?i)\b(password|passwd|passcode|client_secret)\b(\W{1,4})[^\s\"',;]+"), r"\1\2<hidden>"),
    (re.compile(r"(?i)(?<!error )(?<!exit )(?<!status )(\bcode\b(?:\s+is\s+|\W{1,3}))(?=[a-z-]*\d)[a-z0-9-]{5,}"), r"\1<hidden>"),
    (re.compile(r"((?i:\bcode)\W{1,3})(?!E[A-Z]+\b)[A-Z]{6,}\b"), r"\1<hidden>"),
    (re.compile(r"(?i)(\baccount(?:[ _](?:number|no|id))?(?:\s+is\s+|\W{1,3}))(?=[a-z]*\d)[a-z0-9]{5,}"), r"\1<hidden>"),
    (re.compile(r"\(?\b\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b"), "<hidden>"),
    (re.compile(r"\d{7,}"), "<hidden>"),
)


def clean(text: str) -> str:
    """The text without keys, sign-in codes, e-mail addresses, account numbers, amounts of money and the user's name."""
    if len(text) > READ:  # cut between words: half a key would not be known as one
        text = (text[:READ].rsplit(None, 1) or [""])[0]
    for pattern, instead in _HIDE:
        text = pattern.sub(instead, text)
    try:
        user = getpass.getuser()
    except (OSError, ImportError, KeyError):
        user = ""
    if len(user) >= 3:
        text = re.sub(rf"(?<!\w){re.escape(user)}(?!\w)", "<you>", text, flags=re.IGNORECASE)
    return text


def _tail(path: Path) -> list[str]:
    """The last lines of a log that may be large; [] when there is none."""
    try:
        with path.open("rb") as handle:
            size = handle.seek(0, 2)
            handle.seek(max(0, size - TAIL_BYTES))
            raw = handle.read()
    except OSError:
        return []
    lines = raw.decode("utf-8", errors="replace").splitlines()
    return lines[1:] if size > TAIL_BYTES else lines  # the first one is cut


def troubles(lines: list[str]) -> list[str]:
    """Warnings and errors, newest last, each once with how often it came; of a traceback only its last line."""
    found: dict[tuple[str, str, str], list[Any]] = {}
    current: list[Any] | None = None
    for line in lines:
        hit = _LINE.match(line)
        if hit is None:
            if current is not None and line.strip() and not line.startswith((" ", "Traceback")):
                current[2] = line.strip()
            continue
        current = None
        stamp, level, name, text = hit.groups()
        if level in ("INFO", "DEBUG"):
            continue
        key = (level, name, re.sub(r"\d+", "#", text))
        times = found.pop(key, [0])[0] + 1  # moved to the end: ordered by when it was last seen
        current = found[key] = [times, f"{stamp} {level} {name}: {text}", ""]
    return [text + (f" -> {why}" if why else "") + (f"  ({times} times)" if times > 1 else "")
            for times, text, why in list(found.values())[-MOST_LINES:]]


def _age(stamp: Any, now: datetime) -> str:
    try:
        return model.span_words(max(0.0, (now - parse_ts(stamp)).total_seconds())) + " old"
    except (TypeError, ValueError, AttributeError):
        return "without a readable time"


def _first_line(path: Path) -> str:
    try:
        return (read_text_with_retry(path).strip().splitlines() or [""])[0]
    except (OSError, ValueError):
        return "cannot be read"


def report(home: Path, snapshot: dict, now: datetime | None = None) -> str:
    """The page as plain text. Reads files, so it is made on a worker thread. Never raises for a missing file."""
    now = now or datetime.now(timezone.utc)
    home = Path(home)
    state = snapshot.get("state") or {}
    out = [f"Meowth report, {now.astimezone():%Y-%m-%d %H:%M}", "",
           f"Window {__version__}; Meowth {state.get('version', 'unknown')}; chosen version {_first_line(home / 'CURRENT')}",
           f"Windows {platform.version()}, Python {platform.python_version()}",
           "Connection: " + ("answers" if snapshot.get("ok") else str(snapshot.get("reason") or "no answer"))]
    if state:
        old = "" if snapshot.get("ok") else " (last seen)"
        out.append(f"Mode{old}: {state.get('mode', 'unknown')}; buying paused: {'yes' if state.get('stopped') else 'no'}; "
                   f"halted: {'yes' if state.get('halted') else 'no'}")
    beat = read_json(home / "health.json")
    out.append(f"Heartbeat: version {beat.get('version', '?')}, {_age(beat.get('ts') or beat.get('timestamp'), now)}"
               if isinstance(beat, dict) else "Heartbeat: none")
    check = read_json(home / "data" / "doctor_ok.json")
    out.append(f"Robinhood check: {'passed' if check.get('passed') is True else 'not passed'} for version {check.get('version', '?')}"
               if isinstance(check, dict) else "Robinhood check: not done yet")
    out.append("Robinhood sign-in: " + model.sign_in_words(snapshot.get("expiry"), now))
    there = [name for name in SWITCHES if (home / name).exists()]
    out.append("Switch files: " + (", ".join(there) if there else "none"))
    out += ["", "What the window says:"]
    out += [f"- {need.title}. {need.detail}".rstrip() for need in snapshot.get("needs") or []] or ["- Nothing needs you."]
    logs = home / "logs"
    out += ["", "Warnings and errors in the log:"]
    out += [f"- {line}" for line in troubles(_tail(logs / "meowth.log"))] or ["- none"]
    watch = [line for line in _tail(logs / "watchdog.log") if line.strip()][-5:]
    if watch:
        out += ["", "Watchdog:"] + [f"- {line.strip()}" for line in watch]
    try:
        newest = max(logs.glob("install_v*.txt"), key=lambda p: p.stat().st_mtime, default=None)
    except OSError:
        newest = None
    if newest is not None:
        out += ["", f"Last installation ({newest.name}):"] + [f"- {line.strip()}" for line in _tail(newest) if line.strip()][-15:]
    return "\n".join(line if len(line) <= LONGEST else line[:LONGEST] + "..." for line in map(clean, out)) + "\n"
