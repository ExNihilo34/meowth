"""2.9.0: the report for Claude says what is wrong and nothing private."""
import json

import pytest
from PySide6.QtWidgets import QApplication, QPlainTextEdit, QPushButton

from meowth.desk import case

LONG = "Zx9" * 12


@pytest.mark.parametrize("text, private", [
    (f"Authorization: Bearer {LONG}", LONG), ("authorization: Bearer abc1", "abc1"), ("password = hunter2", "hunter2"),
    ('{"access_token": "abc123"}', "abc123"), ("token abc123 refused", "abc123"), ("DISCORD_TOKEN=q.w.e", "q.w.e"),
    ("GET http://127.0.0.1/callback?code=ab1&state=cd2 failed", "ab1"), ("?code=ab1&state=cd2", "cd2"),
    ("mail someone@example.com now", "someone"), (r"in C:\Users\Some One\AppData", "Some One"), ("in C:/Users/someone/x", "someone"),
    ("account ending in 4321", "4321"), ("Account 99887766", "99887766"), ("the account is $5,935.20 now", "5,935"),
    ("lost -$41.27", "41.27"),
    ("buy of NIO costs 12340.00 USD, more than", "12340"), ("the cash available (5,000.00 USD)", "5,000"), ("about 75.5 dollars", "75.5"),
    ("ledger has 3.1234 shares, Robinhood reports 5.4321", "3.1234"), ("ledger has 3.1234 shares, Robinhood reports 5.4321", "5.4321"),
    ("sign-in code: 483920", "483920"), ("authorization code ABCDEFGHIJKL", "ABCDEFGHIJKL"), ("account 5QR12345", "5QR12345"),
    ("sk-ant-api03-abcDEF", "api03"), ("password hunter", "hunter"), ("account_number: 5QR12345", "5QR12345"), ("account number is 5QR12345", "5QR12345"),
    ("Bearer abc.def.ghi", "abc.def"), ("equity_usd: 1234.56", "1234"), ("Cash: 1234.56", "1234"), ("paid €1234.56", "1234"), ("client_secret 'abcd'", "abcd"), ("call 415-555-0134", "555-0134"), ("user 123456789012345678", "123456789012345678"), (f"key {LONG}!", LONG),
])
def test_private_parts_are_taken_out(text, private):
    assert private in text and private not in case.clean(text) and "<" in case.clean(text)


@pytest.mark.parametrize("text", [
    "The program ended with exit code 3", "HTTP status code 404", "error code: 10061", "exit code 12345", "code=ETIMEDOUT", "The account is not ready", "Robinhood check: 2 of 3", "ConnectionRefusedError: [WinError 10061] refused", "SPY: 12 of 15 months are there",
    r"C:\AI Agent\Meowth\Meowth_v2.9.0\meowth\runner.py line 675", "meowth.fleet_allocation_settings: 2026-12-24 19:35:42",
])
def test_useful_parts_stay(text):
    assert case.clean(text) == text


def test_troubles_are_counted_and_a_traceback_is_one_line():
    lines = ["2026-12-24 10:00:00,001 INFO meowth.app: fine", "2026-12-24 10:00:01,001 WARNING meowth.data: 3 prices are old",
             "2026-12-24 10:00:02,001 ERROR meowth.runner: A step failed", "Traceback (most recent call last):", '  File "x.py", line 1',
             "ValueError: no price", "2026-12-24 10:05:01,001 WARNING meowth.data: 4 prices are old"]
    assert case.troubles(lines) == ["2026-12-24 10:00:02 ERROR meowth.runner: A step failed -> ValueError: no price",
                                    "2026-12-24 10:05:01 WARNING meowth.data: 4 prices are old  (2 times)"]
    many = [f"2026-12-24 10:00:00,001 ERROR meowth.x: {chr(65 + n % 26)}{chr(65 + n // 26)} failed" for n in range(200)]
    assert len(case.troubles(many)) == case.MOST_LINES


def test_the_report_of_an_empty_folder_is_readable(tmp_path):
    text = case.report(tmp_path, {"ok": False, "reason": "Meowth is not running."})
    assert "Meowth is not running." in text and "Heartbeat: none" in text and "Robinhood check: not done yet" in text


def test_secret_files_are_never_opened(tmp_path, monkeypatch):
    from pathlib import Path

    (tmp_path / "data").mkdir()
    (tmp_path / "logs").mkdir()
    for name in (".env", "config.toml", "data/mcp_auth.json", "data/dashboard.token", "data/ledger_live.db"):
        (tmp_path / name).write_text("made-up-secret", encoding="utf-8")
    (tmp_path / "CURRENT").write_text("Meowth_v2.9.0", encoding="utf-8")
    (tmp_path / "logs" / "meowth.log").write_text("2026-12-24 10:00:00,001 ERROR meowth.x: bad\n", encoding="utf-8")
    opened, real = [], Path.open

    def note(self, *a, **k):
        opened.append(self.name)
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "open", note)
    text = case.report(tmp_path, {"ok": True, "state": {"version": "2.9.0", "mode": "live"}})
    assert "meowth.x: bad" in text and "made-up-secret" not in text and "chosen version Meowth_v2.9.0" in text
    assert not {".env", "config.toml", "mcp_auth.json", "dashboard.token", "ledger_live.db"} & set(opened)


def test_it_is_shown_first_and_copied_only_on_request(opened, pump):
    desk, demo = opened()
    (demo.home / "logs").mkdir(exist_ok=True)
    (demo.home / "logs" / "meowth.log").write_text(f"2026-12-24 10:00:00,001 ERROR meowth.x: Bearer {LONG} refused\n", encoding="utf-8")
    (demo.home / "health.json").write_text(json.dumps({"ts": "2026-12-24T10:00:00+00:00", "version": "2.9.0"}), encoding="utf-8")
    QApplication.clipboard().setText("before")
    desk.make_report()
    assert pump(lambda: getattr(desk, "report_box", None) is not None)
    shown = desk.report_box.findChild(QPlainTextEdit).toPlainText()
    assert "Connection: answers" in shown and "refused" in shown and LONG not in shown and demo_key(demo) not in shown
    assert QApplication.clipboard().text() == "before"
    {b.text(): b for b in desk.report_box.findChildren(QPushButton)}["Copy"].click()
    assert QApplication.clipboard().text().replace("\r\n", "\n").strip() == shown.strip() and not desk.report_box.isVisible()


def demo_key(demo):
    return (demo.home / "data" / "dashboard.token").read_text(encoding="utf-8")


def test_a_very_long_line_is_quick_and_keeps_its_secret(tmp_path):
    import time

    start = time.perf_counter()
    for text in (" " * 5_000, "a-" * 50_000, "x" * 100_000, ("word " * 175) + "token: " + "Qq7" * 200):
        assert "Qq7Qq7" not in case.clean(text)
    assert time.perf_counter() - start < 3
