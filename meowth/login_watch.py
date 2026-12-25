"""1.9.7: tell the owner a day before the Robinhood sign-in runs out.

Robinhood's sign-in for Meowth lasts about a week (the token answer says how long, in `expires_in`
seconds) and, as seen on 2 Dec 2026, it is not renewed by itself. When it runs out Meowth keeps running
but cannot trade until the owner signs in again in the browser. This module only READS
`<home>/data/mcp_auth.json` (never logs or sends anything from it) to work out when that will be, and:

  * 24 hours before: one Discord notice and a dashboard notice ("sign in again before ...");
  * once it has run out and Robinhood is not connected: one Discord notice that a sign-in is needed now.

Each notice is sent once per sign-in; what was sent is kept in `<home>/data/login_reminder.json`, so a
restart does not send it again. A new sign-in rewrites mcp_auth.json, which gives a new expiry and
starts over. `forget_login` is used by sign_in_again_meowth.bat to make Meowth ask for a fresh sign-in.
Nothing here places, changes or cancels an order.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .util import read_text_with_retry, replace_with_retry

log = logging.getLogger(__name__)

AUTH_FILE = "mcp_auth.json"
STATE_FILE = "login_reminder.json"
REMIND_BEFORE = timedelta(hours=24)
CHECK_EVERY_SECONDS = 60.0
PACIFIC_NOTE = "your PC's time"


def login_expiry(data_dir: Path) -> datetime | None:
    """When the saved Robinhood sign-in runs out (UTC), or None when it cannot be told.

    The token answer gives `expires_in` (seconds from when it was issued). Meowth writes the file the
    moment it gets the answer, so the file's last-change time plus `expires_in` is the expiry."""
    path = Path(data_dir) / AUTH_FILE
    try:
        data = json.loads(read_text_with_retry(path))
        saved = path.stat().st_mtime
    except (OSError, ValueError):
        return None
    tokens = data.get("tokens") if isinstance(data, dict) else None
    seconds = tokens.get("expires_in") if isinstance(tokens, dict) else None
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds <= 0:
        return None
    return datetime.fromtimestamp(saved, tz=timezone.utc) + timedelta(seconds=float(seconds))


def local_text(moment: datetime) -> str:
    """e.g. 'Tue 8 Dec at 4:02 PM' in the PC's own time zone."""
    local = moment.astimezone()
    return f"{local:%a} {local.day} {local:%b} at {local:%I:%M %p}".replace(" 0", " ")


def forget_login(data_dir: Path) -> bool:
    """Remove only the saved sign-in tokens (the app registration stays), so the next start asks the owner
    to sign in again. True when tokens were removed. The caller backs the file up first."""
    path = Path(data_dir) / AUTH_FILE
    try:
        data = json.loads(read_text_with_retry(path))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or "tokens" not in data:
        return False
    data.pop("tokens")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    replace_with_retry(tmp, path)
    return True


class LoginReminder:
    """Called from every tick; does its real work at most once a minute."""

    def __init__(
        self,
        data_dir: Path,
        tell: Callable[[str], None],
        set_notice: Callable[[str | None], None],
        connected: Callable[[], bool],
        clock_mono: Callable[[], float],
    ) -> None:
        self.data_dir = Path(data_dir)
        self.tell = tell
        self.set_notice = set_notice
        self.connected = connected
        self.clock_mono = clock_mono
        self._last_check: float | None = None

    def _state(self) -> dict:
        try:
            data = json.loads(read_text_with_retry(self.data_dir / STATE_FILE))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, state: dict) -> None:
        path = self.data_dir / STATE_FILE
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        replace_with_retry(tmp, path)

    def check(self, now: datetime) -> None:
        mono = self.clock_mono()
        if self._last_check is not None and mono - self._last_check < CHECK_EVERY_SECONDS:
            return
        self._last_check = mono
        expiry = login_expiry(self.data_dir)
        if expiry is None:
            self.set_notice(None)
            return
        now = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
        key = expiry.isoformat(timespec="seconds")
        state = self._state()
        if state.get("expiry") != key:  # a new sign-in: start over
            state = {"expiry": key}
        when = local_text(expiry)

        if now >= expiry:
            if self.connected():
                self.set_notice(None)  # Robinhood still lets Meowth in: nothing to ask for
                return
            self.set_notice(f"Robinhood sign-in ran out on {when}. Sign in again so Meowth can trade.")
            if not state.get("expired_sent"):
                self.tell(
                    f"Meowth can't trade right now: the Robinhood sign-in ran out on {when}. "
                    "Look for the Robinhood sign-in page in your browser (it opens about every 20 minutes) "
                    "and sign in, or double-click sign_in_again_meowth.bat in C:\\AI Agent\\Meowth."
                )
                state["expired_sent"] = now.isoformat(timespec="seconds")
                log.warning("The Robinhood sign-in ran out on %s; the owner was asked to sign in again", when)
                self._save(state)
            return

        if expiry - now <= REMIND_BEFORE:
            self.set_notice(f"Robinhood sign-in runs out {when}. Sign in again before then.")
            if not state.get("reminder_sent"):
                self.tell(
                    f"Reminder: Meowth's Robinhood sign-in runs out on {when} ({PACIFIC_NOTE}). "
                    "After that Meowth can't trade until you sign in again. To renew it now, double-click "
                    "sign_in_again_meowth.bat in C:\\AI Agent\\Meowth and sign in on the Robinhood page "
                    "that opens (you have 5 minutes)."
                )
                state["reminder_sent"] = now.isoformat(timespec="seconds")
                log.info("Reminded the owner that the Robinhood sign-in runs out on %s", when)
                self._save(state)
            return

        self.set_notice(None)
        if state != self._state():
            self._save(state)


def build(runtime: Any, tell: Callable[[str], None], set_notice: Callable[[str | None], None]) -> LoginReminder:
    import time

    connection = getattr(runtime, "connection", None)

    def connected() -> bool:
        return bool(connection is not None and connection.connected())

    return LoginReminder(runtime.paths.data, tell, set_notice, connected, time.monotonic)
