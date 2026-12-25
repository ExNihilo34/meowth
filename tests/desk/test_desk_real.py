"""The window against the real program: real engine, books, approvals and request loop. Practice money, no network."""

from __future__ import annotations

import threading

import pytest
from PySide6.QtWidgets import QApplication

from meowth import runner
from meowth.app import build_runtime, ensure_home
from meowth.dashboard import DashboardApp, bind_server, new_token
from meowth.desk import app as desk_app
from meowth.util import atomic_write_json, utc_now
from test_desk_window import press, words  # noqa: I001

SETTINGS = "# the owner's own note\napproval_threshold_usd = 50.0\npot_cap_usd = 300.0\n"


@pytest.fixture
def real(qt, tmp_path, monkeypatch):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("TRIUMVIRATE_SANDBOX", raising=False)
    home = tmp_path / "home"
    paths = ensure_home(home)
    (home / "config.toml").write_text(SETTINGS, encoding="utf-8")
    runtime = build_runtime(home)
    server = bind_server(0)
    token = new_token()
    server.app = DashboardApp(runtime.engine, runtime.ledger, runtime.approvals, token, server.server_port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    paths.dashboard_token.write_text(token, encoding="utf-8")
    atomic_write_json(paths.dashboard_info, {"port": server.server_port, "pid": 0, "started": utc_now().isoformat()})
    loop, over = runner.Loop(runtime), threading.Event()

    def answer():
        while not over.wait(0.05):
            loop.requests(utc_now())

    asked = threading.Thread(target=answer, daemon=True)
    asked.start()
    desk = desk_app.Desk(home, poll=False, fleet_folder=tmp_path / "fleet")
    desk.show()

    def look():
        desk.render_snapshot(desk.read())
        qt.processEvents()

    look()
    yield desk, runtime, look
    over.set()
    asked.join(5)
    desk.closing.set()
    desk.deleteLater()
    qt.processEvents()
    server.shutdown()
    server.server_close()
    runtime.close()


def test_a_month_from_plan_to_holdings(real, pump):
    desk, runtime, look = real
    assert desk.snapshot["ok"], desk.snapshot.get("reason")
    for page in desk.pages:
        desk.show_page(page)
        assert words(desk.pages[page])

    desk.show_page("Plan")
    plan = desk.pages["Plan"]
    press(plan, "Work out the plan")
    assert pump(lambda: not desk.busy, 15) and plan.summary.text().startswith("Meowth would buy")
    planned = {row[1][0] for row in plan.table.source.rows}
    press(plan, "Ranking")
    assert {r[1][0] for r in plan.ranks.source.rows if r[3][1] > 0} == planned
    assert not runtime.ledger.positions() and not runtime.approvals.pending(), "a plan must change nothing"

    runner.carry_out(runtime, "rebalance")  # every order is above the owner's threshold, so each one waits
    waiting = runtime.approvals.pending()
    assert {item["order"]["symbol"] for item in waiting} == planned
    look()
    desk.show_page("Approvals")
    page = desk.pages["Approvals"]
    QApplication.processEvents()
    assert desk.nav["Approvals"].text() == f"Approvals  ({len(waiting)})" and not runtime.ledger.positions()
    first, second = list(page.buttons)[:2]
    assert "You hold none yet; this month's target is $100.00." in words(page)
    page.buttons[first][1].click()
    assert pump(lambda: not desk.busy)
    desk.decide(next(w for w in desk_app.model.approvals(desk.snapshot["state"]) if w.id == second), "deny")
    assert pump(lambda: not desk.busy)
    states = {key: runtime.approvals.get(key)["status"] for key in (first, second)}
    assert sorted(states.values()) == ["approved", "denied"], states
    allowed = runtime.approvals.get(next(k for k, v in states.items() if v == "approved"))["order"]["symbol"]

    runner.carry_out(runtime, "rebalance")
    assert set(runtime.ledger.positions()) == {allowed}
    look()
    desk.show_page("Holdings")
    holdings = desk.pages["Holdings"]
    assert [r[0][0] for r in holdings.table.shown_rows()] == [allowed]
    holdings.table.selectRow(0)
    assert holdings.story.text().startswith(f"{allowed}: held since") and "1 buy" in holdings.story.text()
    desk.show_page("Performance")
    assert "Two days of history" in words(desk.pages["Performance"])
    desk.show_page("Reports")
    assert pump(lambda: not desk.busy) and words(desk.pages["Reports"])
    assert (desk.home / "config.toml").read_text(encoding="utf-8") == SETTINGS


def test_pause_and_halt_reach_the_real_engine(real, pump, monkeypatch):
    desk, runtime, look = real
    desk.toggle_buying()
    assert pump(lambda: not desk.busy) and runtime.engine.stopped()
    look()
    assert "paused" in words(desk.pages["Overview"]).lower()
    desk.toggle_buying()
    assert pump(lambda: not desk.busy) and not runtime.engine.stopped()
    look()
    monkeypatch.setattr(desk, "sure", lambda *a, **k: True)
    desk.toggle_halt()
    assert pump(lambda: not desk.busy) and runtime.engine.halted()
    look()
    assert "halt" in words(desk.pages["Overview"]).lower()
    desk.toggle_halt()
    assert pump(lambda: not desk.busy) and not runtime.engine.halted()
