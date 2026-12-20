"""1.10.0: read-only market news (newsdesk.py, shared with Zapp 6.2.0) and the owner's Event guard (OFF).

The guard: with it ON, the automatic monthly rebalance does not START on a Fed decision day; it runs the next
trading day. Only the Meowth window writes the guard file; the meeting room and chat have no way to.
"""
import hashlib
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from meowth import news_side, newsdesk, window

try:  # works with every pytest import mode
    from .test_app_loop import utc
    from .test_round2_app import live_loop, month_rows
except ImportError:
    from test_app_loop import utc
    from test_round2_app import live_loop, month_rows

PACKAGE = Path(news_side.__file__).resolve().parent
# The same hash is pinned in Zapp 6.2.0 (tests\newsdesk.sha256): change newsdesk.py in one place, copy it to the
# other agent and update both pins.
NEWSDESK_SHA256 = "074dfe4beb5b9b603d9a7e5d9c58ee00e17bc7bb3132617a217854ce630b07c3"
FED_DAY = utc(2026, 11, 2, 15, 0)   # 10:00 New York on the first trading day; made a Fed day for these tests


def test_newsdesk_is_the_shared_file():
    assert hashlib.sha256((PACKAGE / "newsdesk.py").read_bytes()).hexdigest() == NEWSDESK_SHA256


def test_the_guard_is_off_unless_the_owner_app_switched_it_on(tmp_path):
    home = str(tmp_path)
    assert newsdesk.read_event_guard(home, "Meowth")["enabled"] is False
    path = Path(newsdesk.guard_path(home))
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"enabled": True, "set_by": "meeting-room"}), encoding="utf-8")
    assert newsdesk.read_event_guard(home, "Meowth")["enabled"] is False      # not the owner's file: OFF
    path.write_text("{broken", encoding="utf-8")
    assert newsdesk.read_event_guard(home, "Meowth")["enabled"] is False      # damaged: OFF
    with pytest.raises(ValueError):
        window.set_guard(tmp_path, True, "yes")                              # the word is GUARD
    assert "ON" in window.set_guard(tmp_path, True, "guard")
    assert newsdesk.read_event_guard(home, "Meowth")["enabled"] is True
    assert "OFF" in window.set_guard(tmp_path, False)
    assert json.loads(path.read_text(encoding="utf-8"))["set_by"] == "owner-app"


def test_only_the_window_writes_the_guard():
    """Nothing the meeting room, chat or commands run can switch the guard."""
    for name in ("partners.py", "partner_side.py", "fleet.py", "commands.py", "persona.py", "discord_adapter.py",
                 "dashboard.py", "runner.py", "news_side.py"):
        path = PACKAGE / name
        if path.exists():
            assert "set_event_guard" not in path.read_text(encoding="utf-8"), name
    assert "set_event_guard" in (PACKAGE / "window.py").read_text(encoding="utf-8")


def test_fed_day_rule():
    on = dict(newsdesk.GUARD_DEFAULTS["Meowth"], enabled=True)
    fed = utc(2026, 12, 9, 15, 0).date()
    assert newsdesk.guard_skips_rebalance_today(fed, on)
    assert not newsdesk.guard_skips_rebalance_today(fed, newsdesk.GUARD_DEFAULTS["Meowth"])  # OFF
    assert not newsdesk.guard_skips_rebalance_today(utc(2026, 12, 10, 15, 0).date(), on)


def _fed_day(monkeypatch):
    monkeypatch.setattr(newsdesk, "FOMC_DECISIONS", list(newsdesk.FOMC_DECISIONS) + ["2026-11-02"])


def test_guard_off_rebalances_on_a_fed_day_as_before(tmp_path, monkeypatch):
    _fed_day(monkeypatch)
    runtime, fake, clock, loop = live_loop(tmp_path, monkeypatch, FED_DAY)
    try:
        loop.tick()
        assert fake.placed() and not [r for r in month_rows(runtime, "waiting") if r["data"].get("event_guard")]
    finally:
        runtime.close()


def test_guard_on_waits_one_trading_day_and_never_blocks_a_started_run(tmp_path, monkeypatch):
    _fed_day(monkeypatch)
    runtime, fake, clock, loop = live_loop(tmp_path, monkeypatch, FED_DAY)
    try:
        window.set_guard(Path(runtime.paths.home), True, "GUARD")
        told = []
        loop.notify = told.append
        loop.tick()
        clock.advance(400)
        loop.tick()                                                      # asked twice: one line, one message
        assert fake.placed() == [] and loop.done_month() is None
        waiting = [r for r in month_rows(runtime, "waiting") if r["data"].get("event_guard")]
        assert len(waiting) == 1 and len([t for t in told if "Event guard" in t]) == 1
        clock.advance(86400, utc(2026, 11, 3, 15, 0))                     # the next trading day: as usual
        fake.now = clock.now.isoformat()
        loop.tick()
        assert fake.placed()
    finally:
        runtime.close()


def test_a_broken_guard_check_never_holds_the_rebalance(tmp_path, monkeypatch):
    runtime, fake, clock, loop = live_loop(tmp_path, monkeypatch, FED_DAY)
    try:
        def boom(*_a, **_k):
            raise RuntimeError("bad file")

        monkeypatch.setattr(newsdesk, "read_event_guard", boom)
        loop.tick()
        assert fake.placed()
    finally:
        runtime.close()


# ---------------------------------------------------------------- the news thread's side


class _Meter:
    def __init__(self, ok=True):
        self.ok, self.records = ok, []

    def allow(self):
        return self.ok

    def record(self, i, o):
        self.records.append((i, o))
        return 0.0


def _runtime(tmp_path, positions):
    ledger = SimpleNamespace(positions=lambda: positions)
    cfg = SimpleNamespace(fund_symbols=lambda: ("VTI", "QQQ", "SPY"))
    return SimpleNamespace(paths=SimpleNamespace(home=tmp_path), ledger=ledger, cfg=cfg)


def test_news_side_holdings_watch_and_throttle(tmp_path):
    positions = {"spy": {"cost_basis_usd": 50}, "QQQ": {"cost_basis_usd": 90}}
    side = news_side.NewsSide(_runtime(tmp_path, positions))
    side.update_symbols(now=1000.0)
    assert side.symbols() == (["QQQ", "SPY"], ["VTI"])
    positions["VTI"] = {"cost_basis_usd": 999}
    side.update_symbols(now=1100.0)                                     # inside 10 minutes: not read again
    assert side.symbols()[0] == ["QQQ", "SPY"]
    side.update_symbols(now=1000.0 + news_side.REFRESH_SECONDS)
    assert side.symbols()[0][0] == "VTI"


def test_summary_uses_the_chat_budget_and_skips_without_it(tmp_path):
    rt = _runtime(tmp_path, {})
    reply = SimpleNamespace(text=" Little effect on a broad index fund. ", input_tokens=40, output_tokens=12)
    meter = _Meter()
    fleet = SimpleNamespace(model=lambda system, messages: reply, meter=meter)
    item = {"title": "Fed holds rates", "source": "Federal Reserve", "holdings": ["SPY"]}
    assert news_side.NewsSide(rt, fleet).summarize(item) == "Little effect on a broad index fund."
    assert meter.records == [(40, 12)]
    assert news_side.NewsSide(rt, SimpleNamespace(model=fleet.model, meter=_Meter(ok=False))).summarize(item) is None
    assert news_side.NewsSide(rt, None).summarize(item) is None


def test_no_news_thread_under_tests(tmp_path):
    before = threading.active_count()
    side = news_side.NewsSide(_runtime(tmp_path, {})).start()
    assert side.desk is None and threading.active_count() == before and "pytest" in sys.modules


# ---------------------------------------------------------------- the window's News page (no screen needed)


def test_news_page_text_from_files(tmp_path):
    assert "News" in window.PAGES
    view = window.news_view(tmp_path)                                    # nothing yet: no error
    assert window.news_lines(view) == []
    side = window.news_side_text(view)
    assert "OFF" in side["guard"] and side["guard_button"].endswith("on...")
    store = newsdesk.NewsStore(str(tmp_path))
    state = {"last_checked": "2026-12-07T15:00:00+00:00", "feeds_ok": 1, "feeds_total": 2,
             "feeds": [{"name": "Fed", "ok": True}, {"name": "CoinDesk", "ok": False}],
             "suggestion": "FOMC decision soon.",
             "top": [{"title": "Fed holds rates", "level": "high", "source": "Federal Reserve",
                      "published": "2026-12-07T14:00:00+00:00", "holdings": ["SPY"], "why": "Fed",
                      "link": "https://www.federalreserve.gov/x", "meaning": "Little effect."}]}
    store.save(state)
    view = window.news_view(tmp_path)
    (level, title, meta, link), = window.news_lines(view)
    assert level == "high" and title == "Fed holds rates" and "you hold SPY" in meta and "Little effect." in meta
    assert "Not answering: CoinDesk" in window.news_side_text(view)["sources"]


def test_the_switch_needs_the_typed_word(tmp_path):
    tkinter = pytest.importorskip("tkinter")
    try:
        root = tkinter.Tk()
    except tkinter.TclError:
        pytest.skip("this machine has no screen to draw on")
    try:
        root.withdraw()
        win = window.Window(tmp_path, root=root, api=window.Api(tmp_path), poll=False)
        win.show("News")
        win.render(window.gather(win.api))
        assert not win._toggle_guard(ask=lambda _text: "yes")
        assert newsdesk.read_event_guard(str(tmp_path), "Meowth")["enabled"] is False
        assert win._toggle_guard(ask=lambda _text: "GUARD")
        assert newsdesk.read_event_guard(str(tmp_path), "Meowth")["enabled"] is True
        assert not win._toggle_guard(confirm=lambda _text: False)       # no: stays ON
        assert win._toggle_guard(confirm=lambda _text: True)
        assert newsdesk.read_event_guard(str(tmp_path), "Meowth")["enabled"] is False
    finally:
        root.destroy()
