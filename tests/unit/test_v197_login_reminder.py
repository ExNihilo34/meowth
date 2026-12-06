"""1.9.7: a reminder a day before the Robinhood sign-in runs out.

On 2026-12-02 the sign-in saved on 25 Nov ran out after its `expires_in` (593855 s, about 6.9 days) and
Meowth could not trade until the owner signed in again; the owner did not know this happens.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

from meowth.login_watch import LoginReminder, forget_login, login_expiry

SAVED = datetime(2026, 11, 25, 23, 37, 10, tzinfo=timezone.utc)
LIFETIME = 593855
EXPIRY = SAVED + timedelta(seconds=LIFETIME)


def write_auth(data, saved=SAVED, lifetime=LIFETIME):
    path = data / "mcp_auth.json"
    path.write_text(json.dumps({"client_info": {"client_id": "x"},
                                "tokens": {"access_token": "a", "expires_in": lifetime, "refresh_token": "r"}}))
    os.utime(path, (saved.timestamp(), saved.timestamp()))


class Harness:
    def __init__(self, data, connected=False):
        self.told, self.notices, self.mono, self.is_connected = [], [], 0.0, connected
        self.r = LoginReminder(data, self.told.append, self.notices.append, lambda: self.is_connected, lambda: self.mono)

    def at(self, moment):
        self.mono += 61.0
        self.r.check(moment)


def test_expiry_is_file_time_plus_lifetime(tmp_path):
    write_auth(tmp_path)
    assert abs((login_expiry(tmp_path) - EXPIRY).total_seconds()) < 1


def test_no_file_or_no_tokens_means_unknown(tmp_path):
    assert login_expiry(tmp_path) is None
    (tmp_path / "mcp_auth.json").write_text(json.dumps({"client_info": {}}))
    assert login_expiry(tmp_path) is None


def test_quiet_until_a_day_before_then_one_reminder(tmp_path):
    write_auth(tmp_path)
    h = Harness(tmp_path, connected=True)
    h.at(EXPIRY - timedelta(hours=25))
    assert h.told == [] and h.notices[-1] is None
    h.at(EXPIRY - timedelta(hours=23, minutes=59))
    assert len(h.told) == 1 and "Reminder" in h.told[0] and "sign_in_again_meowth.bat" in h.told[0]
    assert "runs out" in h.notices[-1]
    h.at(EXPIRY - timedelta(hours=12))
    assert len(h.told) == 1  # once only


def test_reminder_not_repeated_after_a_restart(tmp_path):
    write_auth(tmp_path)
    Harness(tmp_path).at(EXPIRY - timedelta(hours=2))
    again = Harness(tmp_path)
    again.at(EXPIRY - timedelta(hours=1))
    assert again.told == []


def test_ran_out_and_not_connected_sends_one_sign_in_now(tmp_path):
    write_auth(tmp_path)
    h = Harness(tmp_path, connected=False)
    h.at(EXPIRY + timedelta(minutes=1))
    h.at(EXPIRY + timedelta(minutes=30))
    assert len(h.told) == 1 and "can't trade" in h.told[0]


def test_ran_out_but_still_connected_says_nothing(tmp_path):
    write_auth(tmp_path)
    h = Harness(tmp_path, connected=True)
    h.at(EXPIRY + timedelta(minutes=1))
    assert h.told == [] and h.notices[-1] is None


def test_new_sign_in_starts_over(tmp_path):
    write_auth(tmp_path)
    h = Harness(tmp_path)
    h.at(EXPIRY - timedelta(hours=1))
    newer = SAVED + timedelta(days=7)
    write_auth(tmp_path, saved=newer)
    h.at(newer + timedelta(seconds=LIFETIME) - timedelta(hours=1))
    assert len(h.told) == 2


def test_checks_at_most_once_a_minute(tmp_path):
    write_auth(tmp_path)
    h = Harness(tmp_path)
    h.at(EXPIRY - timedelta(hours=30))
    write_auth(tmp_path, lifetime=60)  # would be due now, but the next look is a minute away
    h.r.check(EXPIRY)
    assert h.told == []


def test_forget_login_keeps_the_registration(tmp_path):
    write_auth(tmp_path)
    assert forget_login(tmp_path) is True
    data = json.loads((tmp_path / "mcp_auth.json").read_text())
    assert "tokens" not in data and data["client_info"] == {"client_id": "x"}
    assert forget_login(tmp_path) is False
