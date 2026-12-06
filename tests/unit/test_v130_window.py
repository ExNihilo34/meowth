"""1.3.0: the desktop window. Its logic is tested without tkinter; one test builds the real widgets."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from meowth import window
from meowth.__main__ import build_parser
from meowth.config import Config
from meowth.dashboard import DashboardApp

SYMBOLS = ("AAA", "BBB", "CCC", "DDD")
NOW = datetime(2026, 3, 2, 15, 30, tzinfo=timezone.utc).isoformat()  # a Monday inside the trading window
TOKEN, PORT = "t" * 43, 8787
ROOT = Path(__file__).resolve().parents[2]


class World:
    def __init__(self, tmp_path, engine, ledger, approvals):
        self.engine, self.ledger, self.approvals = engine, ledger, approvals
        self.app = DashboardApp(engine, ledger, approvals, TOKEN, PORT)
        self.home = tmp_path / "home"
        (self.home / "data").mkdir(parents=True, exist_ok=True)
        self.calls: list[tuple[str, str]] = []
        self.connect()
        self.api = window.Api(self.home, transport=self.transport)
        self.no_budget = tmp_path / "no_budget_here"

    def connect(self, token: str = TOKEN) -> None:
        (self.home / "data" / "dashboard.json").write_text(json.dumps({"port": PORT}), encoding="utf-8")
        (self.home / "data" / "dashboard.token").write_text(token, encoding="utf-8")

    def transport(self, method, url, headers, body):
        assert url.startswith(f"http://127.0.0.1:{PORT}/"), url   # the window never asks anything but this PC
        path = url[len(f"http://127.0.0.1:{PORT}"):]
        self.calls.append((method, path))
        status, _headers, answer = self.app.handle(method, path, headers, body)
        return status, answer

    def gather(self):
        return window.gather(self.api, budget_folder=self.no_budget)


@pytest.fixture
def world(tmp_path, make_engine, ledger, approvals, real_orders):
    approvals.ttl_seconds = 20 * 365 * 86400   # the dashboard reads the real clock: the sample orders must not expire
    engine = make_engine(Config(allowlist=SYMBOLS, core_symbol="AAA"))
    return World(tmp_path, engine, ledger, approvals)


# --------------------------------------------------------------------------- the API client


def test_without_a_running_meowth_the_window_says_so_and_asks_nothing(world):
    (world.home / "data" / "dashboard.token").unlink()
    with pytest.raises(window.ApiError) as caught:
        world.api.get("/api/state")
    assert "not running" in str(caught.value) and world.calls == []
    snapshot = world.gather()
    assert snapshot["ok"] is False and "not running" in snapshot["reason"]
    assert window.pill_state(snapshot) == "off" and world.api.web_link() is None


def test_a_refused_connection_reads_as_not_running(tmp_path):
    def refuse(*_args):
        raise ConnectionRefusedError("nobody home")

    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    (home / "data" / "dashboard.json").write_text('{"port": 8787}', encoding="utf-8")
    (home / "data" / "dashboard.token").write_text(TOKEN, encoding="utf-8")
    snapshot = window.gather(window.Api(home, transport=refuse), budget_folder=tmp_path / "none")
    assert snapshot["ok"] is False and snapshot["reason"] == window.NOT_RUNNING


@pytest.mark.parametrize("info", ['{"port": true}', '{"port": 0}', '{"port": "8787"}', "[]", "not json"])
def test_a_damaged_address_file_reads_as_not_running(world, info):
    (world.home / "data" / "dashboard.json").write_text(info, encoding="utf-8")
    assert world.api.address() is None


def test_one_refresh_reads_state_activity_and_both_chart_lines(world):
    snapshot = world.gather()
    assert snapshot["ok"] is True, snapshot["reason"]
    assert snapshot["state"]["mode"] == "practice" and snapshot["state"]["cash_usd"] == 300.0
    assert isinstance(snapshot["activity"], list) and snapshot["equity"] == [] and snapshot["benchmark"] == []
    assert [path.split("?")[0] for _m, path in world.calls] == ["/api/state", "/api/activity", "/api/series", "/api/series"]
    assert all(method == "GET" for method, _path in world.calls)   # a refresh never changes anything
    world.calls.clear()
    light = window.gather(world.api, want_series=False, budget_folder=world.no_budget)
    assert "equity" not in light and len(world.calls) == 2


def test_an_old_access_key_is_refused_and_shown_as_a_reason(world):
    world.connect(token="x" * 43)
    with pytest.raises(window.ApiError) as caught:
        world.api.get("/api/state")
    assert caught.value.status == 401
    assert world.gather()["ok"] is False


def test_approve_deny_pause_and_resume_go_through_the_dashboard_rules(world):
    world.engine.rebalance(NOW)
    waiting = world.api.get("/api/approvals")
    assert len(waiting) == 3
    assert world.api.post(f"/api/approvals/{waiting[0]['id']}/approve")["status"] == "approved"
    assert world.api.post(f"/api/approvals/{waiting[1]['id']}/deny")["status"] == "denied"
    with pytest.raises(window.ApiError) as twice:
        world.api.post(f"/api/approvals/{waiting[0]['id']}/deny")
    assert twice.value.status == 409 and "already approved" in str(twice.value)
    world.api.post("/api/stop")
    assert world.engine.stopped() is True and window.pill_state(world.gather()) == "stopped"
    world.api.post("/api/resume")
    assert world.engine.stopped() is False and window.pill_state(world.gather()) == "practice"


def test_the_window_has_no_way_to_sell_or_to_change_settings():
    source = (ROOT / "meowth" / "window.py").read_text(encoding="utf-8")
    assert "/api/liquidate" not in source and "config.toml" not in source and "LIVE_OK" not in source
    posts = {line.split('"')[1] for line in source.splitlines() if "self.api.post(" in line and '"' in line}
    assert posts <= {"/api/resume", "/api/stop", "/api/halt", "/api/unhalt"} | {p for p in posts if p.startswith("/api/approvals/")}


# --------------------------------------------------------------------------- what it shows


def test_pill_follows_mode_pause_and_attention():
    def pill(**state):
        return window.pill_state({"ok": True, "state": {"mode": "practice", **state}})

    assert pill() == "practice" and pill(stopped=True) == "stopped"
    assert pill(mode="live") == "live" and pill(mode="live", live_paused=True) == "live_paused"
    assert pill(mode="live", needs_attention=True) == "attention"
    assert set(window.PILLS) == {"live", "live_paused", "practice", "stopped", "attention", "halted", "off"}


def test_tiles_and_holdings_after_a_month_of_buying(world):
    world.engine.cfg = Config(allowlist=SYMBOLS, core_symbol="AAA", approval_threshold_usd=1e9)
    world.engine.rebalance(NOW)
    state = world.gather()["state"]
    labels = [label for label, _value, _tone in window.tiles(state)]
    assert labels == ["Cash", "Invested", "Gain on holdings", "Income, all time", "Waiting for your yes"]
    rows = window.holdings_rows(state)
    assert len(rows) == 3 and all(row[4].startswith("$") for row in rows)
    values = [float(row[4].strip("$").replace(",", "")) for row in rows]
    assert values == sorted(values, reverse=True)   # the largest holding first


def test_waiting_orders_are_counted_and_described(world):
    world.engine.rebalance(NOW)
    state = world.gather()["state"]
    assert window.tiles(state)[-1] == ("Waiting for your yes", "3", "bad")
    headline, details = window.approval_text(state["pending_approvals"][0])
    assert headline.startswith("BUY about $") and "Practice money" in details and "expires" in details
    live = {"order": {"side": "sell", "symbol": "SPY", "notional_usd": 50, "mode": "live"}}
    assert window.approval_text(live) == ("SELL about $50.00 of SPY", window.approval_text(live)[1])
    assert "REAL money" in window.approval_text(live)[1]


def test_hands_free_sentence_for_each_setting():
    def text(**block):
        return window.hands_free_text({"hands_free": block})

    assert window.hands_free_text({}) == ("Every order waits for your yes.", 0.0)
    assert "off" in text(ask_above_usd=0.0, month_cap_usd=600.0, used_usd=0.0)[0]
    assert "off" in text(ask_above_usd=250.0, month_cap_usd=0.0, used_usd=0.0)[0]
    sentence, share = text(ask_above_usd=250.0, month_cap_usd=600.0, used_usd=150.0)
    assert "$150.00 of $600.00" in sentence and share == 0.25
    assert text(ask_above_usd=250.0, month_cap_usd=600.0, used_usd=900.0)[1] == 1.0
    assert "no monthly ceiling" in text(ask_above_usd=250.0, month_cap_usd=None, used_usd=10.0)[0]


def test_chat_budget_tile(tmp_path):
    from meowth.fleet_budget import FleetBudget

    assert window.fleet_budget_view(tmp_path) is None
    assert window.budget_text(None)[0] == "No chat has been paid for today."
    budget = FleetBudget("Meowth", tmp_path)
    assert budget.add(0.5, "owner") is True
    headline, share, people = window.budget_text(window.fleet_budget_view(tmp_path))
    assert headline.startswith("$0.50 of $2.00") and share == 0.25 and people == [("Meowth", "$0.5000")]
    assert window.budget_text({"unreadable": True})[1] == 1.0   # an unusable file shows as used up


def test_chart_lines_share_one_scale_and_need_two_points():
    assert window.chart_lines([["d1", 100.0]], [], 400, 200)["equity"] == []
    lines = window.chart_lines([["d1", 100.0], ["d2", 110.0], ["d3", 105.0]],
                               [["d1", 100.0], ["d2", 120.0], ["d3", 90.0]], 400, 200, pad=10)
    assert len(lines["equity"]) == 6 and len(lines["benchmark"]) == 6
    assert (lines["low"], lines["high"]) == (90.0, 120.0)
    assert lines["equity"][0] == 10 and lines["equity"][-2] == 390      # edge to edge
    assert lines["benchmark"][3] == 10 and lines["benchmark"][5] == 190  # its high at the top, low at the bottom
    assert all(10 <= y <= 190 for y in lines["equity"][1::2])
    assert window.chart_lines([["d1", 5.0], ["d2", 5.0]], [], 400, 200)["equity"]  # a flat line does not divide by zero


def test_small_text_helpers():
    assert window.signed(1.2) == "+$1.20" and window.signed(-3) == "-$3.00" and window.signed(0.001) == "$0.00"
    now = datetime(2026, 11, 19, 20, 0, tzinfo=timezone.utc)
    assert window.when_text("not a time") == "" and window.when_text(None) == ""
    assert len(window.when_text(now.isoformat(), now)) == 5          # today: just the time
    assert len(window.when_text("2026-11-01T12:00:00+00:00", now)) > 5
    rows = window.activity_rows([{"ts": "bad", "kind": "order", "message": "m" * 500}, "junk"])
    assert rows == [("", "order", "m" * 300)]


# --------------------------------------------------------------------------- the real widgets and the launcher


def test_the_window_builds_draws_and_survives_meowth_going_away(world):
    tkinter = pytest.importorskip("tkinter")
    try:
        root = tkinter.Tk()
    except tkinter.TclError:
        pytest.skip("this machine has no screen to draw on")
    try:
        root.withdraw()
        win = window.Window(world.home, root=root, api=world.api, poll=False)
        world.engine.rebalance(NOW)
        win.render(world.gather())
        assert win.pill.cget("text") == window.PILLS["practice"][0]
        assert win.nav["Approvals"].cget("text") == "Approvals (3)"
        assert win.hero.cget("text") == "$300.00" and len(win.approvals_box.winfo_children()) == 3
        assert str(win.pause_button.cget("state")) == "normal" and win.banner.winfo_manager() == ""
        for page in window.PAGES:
            win.show(page)
            assert win.page == page
        win.render(world.gather())                      # the same data again: nothing is rebuilt
        (world.home / "data" / "dashboard.token").unlink()
        win.render(world.gather())
        assert win.pill.cget("text") == window.PILLS["off"][0]
        assert str(win.pause_button.cget("state")) == "disabled" and "not running" in win.banner.cget("text")
        world.connect()
        win.render(world.gather())
        assert win.pill.cget("text") == window.PILLS["practice"][0] and win.banner.winfo_manager() == ""
    finally:
        root.destroy()


def test_the_command_and_the_double_click_file_exist():
    args = build_parser().parse_args(["window", "--home", "somewhere"])
    assert args.handler.__name__ == "cmd_window"
    raw = (ROOT / "home_template" / "open_window.bat").read_bytes()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")
    assert rb".venv\Scripts\pythonw.exe" in raw and b"-m meowth window --home" in raw
    raw.decode("ascii")
