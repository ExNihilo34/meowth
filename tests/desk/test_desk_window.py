"""The window itself, end to end against a made-up Meowth."""

from __future__ import annotations

import json
import threading
from datetime import date, datetime, timedelta, timezone

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QScrollArea, QTableView

from meowth import window as classic
from meowth.desk import app as desk_app
from meowth.desk import model


def words(widget):
    return "\n".join(w.text() for w in widget.findChildren(QLabel) if w.isVisible())


def press(page, text):
    QApplication.processEvents()  # new rows appear on the next turn of the event loop
    found = [b for b in page.findChildren(QPushButton) if b.text() == text and b.isVisible()]
    assert found, f"no button {text!r}"
    assert found[0].isEnabled()
    QTest.mouseClick(found[0], Qt.MouseButton.LeftButton)


def test_every_page_opens_by_keyboard_and_shows_its_figures(opened, qt):
    desk, _ = opened(waiting=2)
    desk.activateWindow()
    for number, name in enumerate(model.PAGES, start=1):
        desk.show_page(name)
        qt.processEvents()
        assert desk.stack.currentWidget() is desk.pages[name] and desk.nav[name].isChecked(), number
    desk.show_page("Overview")
    assert "$6,008.07" in words(desk.pages["Overview"]) and desk.nav["Approvals"].text() == "Approvals  (2)"


def test_approving_real_money_asks_first_and_no_means_no(opened, pump):
    desk, demo = opened(waiting=1)
    desk.show_page("Approvals")
    asked = []
    desk.sure = lambda *a, **k: asked.append(a) or False
    press(desk.pages["Approvals"], "Approve...")
    pump(seconds=0.2)
    assert asked and demo.approvals.items["demo0"]["status"] == "pending"
    desk.sure = lambda *a, **k: True
    press(desk.pages["Approvals"], "Approve...")
    assert pump(lambda: demo.approvals.items["demo0"]["status"] == "approved")
    assert pump(lambda: not desk.busy)


def test_a_double_click_sends_one_answer(opened, pump, monkeypatch):
    desk, demo = opened(waiting=2)
    sent, gate, real = [], threading.Event(), desk.api.post
    monkeypatch.setattr(desk.api, "post", lambda path, *a: (sent.append(path), gate.wait(3), real(path, *a))[-1])
    item = model.approvals(desk.snapshot["state"])[0]
    desk.decide(item, "deny")
    desk.decide(item, "deny")
    gate.set()
    assert pump(lambda: not desk.busy) and len(sent) == 1
    assert [i["status"] for i in demo.approvals.items.values()] == ["denied", "pending"]


def test_no_answer_to_an_action_is_reported_as_uncertain(opened, pump, monkeypatch):
    desk, _ = opened()

    def silent(*_a):
        raise classic.ApiError("Meowth is not running", 0)

    monkeypatch.setattr(desk.api, "post", silent)
    desk.toggle_buying()
    assert pump(lambda: not desk.busy)
    assert "not certain" in desk.notice.text() and desk.notice.isVisible()


def test_pause_and_halt_go_there_and_back(opened, pump):
    desk, demo = opened()
    page = desk.pages["Overview"]
    desk.show_page("Overview")
    press(page, "Pause buying")
    assert pump(lambda: demo.engine.stop_file.exists() and not desk.busy)
    desk.render_snapshot(desk.read())
    press(page, "Allow buying again")
    assert pump(lambda: not demo.engine.stop_file.exists() and not desk.busy)
    desk.render_snapshot(desk.read())
    desk.sure = lambda *a, **k: True
    press(page, "Halt everything...")
    assert pump(lambda: demo.engine.halt and not desk.busy)
    desk.render_snapshot(desk.read())
    assert desk.pill.text() == "Halted" and "Everything is halted" in words(page)
    press(page, "Lift the halt...")
    assert pump(lambda: not demo.engine.halt)


def test_lost_connection_keeps_the_last_figures_marked_old_and_blocks_actions(opened, qt):
    desk, demo = opened(waiting=1)
    demo.vanish()
    desk.render_snapshot(desk.read())
    page = desk.pages["Overview"]
    desk.show_page("Overview")
    assert "$6,008.07" in words(page) and "Figures from" in desk.status.text() and desk.pill.text() == "Not running"
    assert not page.halt.isEnabled() and not page.pause.isEnabled()
    desk.show_page("Approvals")
    assert not any(b.isEnabled() for b in desk.pages["Approvals"].findChildren(QPushButton))
    demo.connect()
    desk.render_snapshot(desk.read())
    assert desk.pill.text() == "Live, real money"


def test_never_connected_shows_no_empty_figures(opened, tmp_path, qt):
    desk = desk_app.Desk(tmp_path, poll=False)
    desk.show()
    desk.render_snapshot(desk.read())
    qt.processEvents()
    shown = words(desk.pages["Overview"])
    assert "Meowth is not running" in shown and "Total value" not in shown and not (tmp_path / "data").exists()
    for name in model.PAGES:
        desk.show_page(name)
    desk.deleteLater()


def test_a_refresh_keeps_choice_scroll_and_order(opened, qt):
    desk, demo = opened()
    desk.show_page("Activity")
    table = desk.pages["Activity"].table
    table.selectRow(40)
    qt.processEvents()
    chosen, place = table.current_row(), table.verticalScrollBar().value()
    demo.ledger.log("order", "a new line on top")
    desk.render_snapshot(desk.read())
    assert table.current_row() == chosen and place > 0 and table.verticalScrollBar().value() == place
    assert table.shown_rows()[0][2][0] == "a new line on top"


def test_search_filter_and_whole_text(opened):
    desk, _ = opened()
    desk.show_page("Activity")
    page = desk.pages["Activity"]
    page.find.setText("third try")
    assert {r[1][0] for r in page.table.shown_rows()} == {"Problem"} and "match" in page.lead_label.text()
    page.table.selectRow(0)
    assert len(page.detail.text()) > 400  # the first window cut this at 300
    page.find.setText("zzz")
    assert "Nothing matches" in page.lead_label.text() and not page.save.isEnabled()
    page.find.clear()
    page.kind.setCurrentText("Order")
    assert {r[1][0] for r in page.table.shown_rows()} == {"Order"}


def test_csv_holds_what_is_on_the_screen(opened, tmp_path):
    desk, _ = opened()
    desk.show_page("Holdings")
    page = desk.pages["Holdings"]
    page.find.setText("hhh")
    out = tmp_path / "x.csv"
    assert desk.save_csv("Meowth holdings", model.HOLDINGS_COLUMNS, page.table.shown_rows(), path=str(out))
    text = out.read_bytes()
    assert text.startswith(b"\xef\xbb\xbf") and text.count(b"\r\n") == 2 and b"HHHH,1.02,402.7,455.21" in text
    assert desk.save_csv("x", ("a",), [], path=str(tmp_path / "no" / "x.csv")) is False and "Not saved" in desk.notice.text()


def test_reports_ask_for_local_days_and_refuse_swapped_dates(opened, pump):
    desk, demo = opened()
    desk.show_page("Reports")
    page = desk.pages["Reports"]
    assert pump(lambda: page.result.isVisible() and not desk.busy)
    assert "+$47.45" in words(page)
    desk.ask_report(date(2026, 3, 1), date(2026, 3, 2))
    assert pump(lambda: not desk.busy)
    assert demo.ledger.asked[-1] == model.utc_bounds(date(2026, 3, 1), date(2026, 3, 2))
    page.period.setCurrentText("Pick dates")
    page.start.setDate(page.end.date())
    page.end.setDate(page.end.date().addDays(-3))
    page._ask()
    assert "after the last day" in page.problem.text() and page.problem.isVisible()


def test_the_plan_only_asks_and_says_when_nothing_answered(opened, pump, monkeypatch):
    from meowth import runner

    desk, _ = opened()
    desk.show_page("Plan")
    answers = [{"message": "ok", "plan": {"ok": True, "orders": [], "notes": []}}, None]
    calls = []
    monkeypatch.setattr(runner, "hand_over", lambda paths, action, by: calls.append(action) or answers.pop(0))
    page = desk.pages["Plan"]
    press(page, "Work out the plan")
    assert pump(lambda: not desk.busy) and page.summary.text().startswith("No orders")
    press(page, "Work it out again")
    assert pump(lambda: not desk.busy) and "did not answer in time" in page.summary.text()
    assert calls == ["plan", "plan"]


def test_money_keeps_an_edit_through_a_refresh_and_saves_what_is_shown(opened):
    desk, demo = opened()
    desk.show_page("Money")
    page = desk.pages["Money"]
    assert not page.dirty and not page.save.isEnabled()
    page.pool.setChecked(True)
    page.mix.setValue(63)  # the first window could only do steps of 5
    tick, amount = page.limits["Zapp"]
    tick.setChecked(True)
    amount.setValue(1234.56)
    desk.render_snapshot(desk.read())
    assert page.dirty and page.mix.value() == 63
    desk.sure = lambda *a, **k: False
    desk.save_money()
    assert page.dirty
    desk.sure = lambda *a, **k: True
    desk.save_money()
    assert not page.dirty and page.stored(classic.allocation_view(demo.fleet)) == (classic.SHARED_POOL, 63, None, 1234.56)
    page.mix.setValue(10)
    desk.sure = lambda *a, **k: False
    desk.close()
    assert desk.isVisible()  # unsaved: asked, and the answer was no
    page.reload()
    assert page.mix.value() == 63


def test_text_size_page_and_range_are_remembered(opened):
    desk, demo = opened()
    desk._step_text(1)
    desk.set_range("1M")
    desk.show_page("News")
    desk.close()
    again = desk_app.Desk(demo.home, poll=False, fleet_folder=demo.fleet)
    assert (again.page, again.scale, again.prefs["chart_range"]) == ("News", 1.15, "1M")
    again._text_size(100, keep=False)
    again.deleteLater()


@pytest.mark.parametrize("size, percent", [((760, 520), 100), ((1366, 768), 150), ((3440, 1440), 100)])
def test_no_button_or_page_is_cut_off(opened, qt, size, percent):
    desk, _ = opened(waiting=3)
    desk._text_size(percent, keep=False)
    desk.resize(*size)
    for name in model.PAGES:
        desk.show_page(name)
        qt.processEvents()
        page = desk.pages[name]
        assert page.width() <= desk.width() - desk.rail.width()
        for made in page.findChildren(QPushButton):
            if made.isVisible() and made.text():
                assert made.width() >= made.fontMetrics().horizontalAdvance(made.text()), (name, made.text())
        top = [page.top.itemAt(n).widget() for n in range(page.top.count()) if page.top.itemAt(n).widget()]
        for a, b in zip([w for w in top if w.isVisible()], [w for w in top if w.isVisible()][1:]):
            assert a.geometry().right() < b.geometry().left(), (name, "overlap")
    desk._text_size(100, keep=False)


def test_outside_text_is_never_read_as_markup(opened):
    desk, _ = opened(notices=["<b>bold</b><img src='http://example.com/x.png'>"])
    shown = [w for w in desk.pages["Overview"].findChildren(QLabel) if "<b>" in w.text()]
    assert shown and all(w.textFormat() == Qt.TextFormat.PlainText for w in shown)


def test_the_background_refresh_runs_and_stops(opened, pump, qt):
    _desk, demo = opened()
    desk = desk_app.Desk(demo.home, fleet_folder=demo.fleet)
    assert pump(lambda: desk.snapshot.get("ok"))
    desk.close()
    assert pump(lambda: not any(t.name == "meowth-desk-poll" for t in threading.enumerate()))
    desk.deleteLater()


def test_the_window_has_no_way_to_sell_or_to_change_a_setting():
    from pathlib import Path

    text = "\n".join(p.read_text(encoding="utf-8") for p in Path(desk_app.__file__).parent.glob("*.py"))
    for banned in ("/api/liquidate", "config.toml", "LIVE_OK", "/api/settings", "\"rebalance\", None", "QtWebEngine"):
        assert banned not in text


def test_performance_page_and_the_story_of_a_holding(opened):
    desk, _ = opened()
    desk.show_page("Performance")
    page = desk.pages["Performance"]
    shown = words(page)
    assert "S&P 500" in shown and "far too short" in shown and page.months.filter.rowCount() >= 2 and page.save.isEnabled()
    desk.show_page("Holdings")
    page = desk.pages["Holdings"]
    assert not page.story_card.isVisible()
    page.table.selectRow(0)
    symbol = page.table.current_row()[0][0]
    assert page.story_card.isVisible() and page.story.text().startswith(f"{symbol}: held since")
    assert {r[2][0] for r in page.trades.shown_rows()} == {symbol}


def test_an_older_meowth_without_the_books_question_still_works(opened, monkeypatch):
    desk, demo = opened()
    real = desk.api.get

    def old(path):
        if path.startswith("/api/entries"):
            raise classic.ApiError("not found", 404)
        return real(path)

    monkeypatch.setattr(desk.api, "get", old)
    desk.render_snapshot(desk.read())
    assert desk.snapshot["ok"]
    desk.show_page("Performance")
    assert "needs Meowth 2.1.0" in words(desk.pages["Performance"])
    desk.show_page("Holdings")
    desk.pages["Holdings"].table.selectRow(0)
    assert "older than this window" in desk.pages["Holdings"].story.text()


def test_a_page_of_the_old_window_leads_to_its_new_place(opened):
    desk, _ = opened()
    desk.show_page("Fleet chat")
    assert desk.page == "Money" and "Shared chat money today" in words(desk.pages["Money"])


def test_the_plan_page_shows_the_ranking_and_finds_in_it(opened):
    from datetime import datetime

    from demo import PLAN, ranking

    desk, _ = opened()
    desk.show_page("Plan")
    page = desk.pages["Plan"]
    press(page, "Ranking")
    assert "Work out the plan" in page.explained.text() and not page.save.isEnabled()
    page.answer({**PLAN, "ranking": ranking()}, "", datetime.now())
    assert page.ranks.isVisible() and not page.table.isVisible() and page.ranks.filter.rowCount() == 40
    assert [r[0][0] for r in page.ranks.shown_rows()[:3]] == ["1", "2", "3"] and "Not ranked" in page.explained.text()
    assert page.search_box() is page.find
    page.find.setText("same bet")
    assert page.ranks.filter.rowCount() == 1
    press(page, "Orders")
    assert page.table.isVisible() and not page.find.isVisible()
    page.answer(PLAN, "", datetime.now())
    press(page, "Ranking")
    assert "needs Meowth 2.2.0" in page.explained.text()
    page.answer(None, "No.", datetime.now())
    assert page.ranks.filter.rowCount() == 0


def test_the_taskbar_calls_once_for_each_new_thing(opened, monkeypatch):
    from meowth.desk import app as desk_app

    flashes = []
    monkeypatch.setattr(desk_app.QApplication, "alert", lambda *a: flashes.append(1))
    desk, demo = opened(waiting=0)
    monkeypatch.setattr(desk, "isActiveWindow", lambda: False)
    look = lambda: desk.render_snapshot(desk.read())  # noqa: E731
    look()
    assert not flashes, "nothing new, nothing to flash for"
    demo.approvals.items.update({"n1": {"id": "n1", "status": "pending", "created_at": None, "expires_at": None,
                                            "order": {"side": "buy", "symbol": "AAA", "notional_usd": 60.0}}})
    look()
    look()
    assert len(flashes) == 1
    demo.approvals.items["n2"] = {**demo.approvals.items["n1"], "id": "n2"}
    look()
    assert len(flashes) == 2, "a second order is a new call"
    demo.vanish()
    look()
    look()
    assert len(flashes) == 3
    monkeypatch.setattr(desk, "isActiveWindow", lambda: True)
    desk.called = set()
    look()
    assert len(flashes) == 3, "no flashing at someone who is looking"


def test_the_long_history_works_without_meowth_and_leaves_the_setting_alone(opened):
    desk, demo = opened(core_weight=0.1)
    desk.show_page("Performance")
    page = desk.pages["Performance"]
    account = page.words.text()
    press(page, "Long history")
    assert "Your setting (core_weight) is 10%" in page.words.text() and page.years.filter.rowCount() == 23 and not page.months.isVisible()
    first = page.cells[0][2].text()
    press(page, "50%")
    assert page.cells[0][2].text() != first and page.core == 0.5 and "$" in page.chart.accessibleDescription()
    demo.vanish()
    desk.render_snapshot(desk.read())
    assert page.years.isVisible() and not (desk.home / "config.toml").exists()
    press(page, "Your account")
    assert page.words.text() == account and page.months.isVisible() and not page.years.isVisible()


@pytest.mark.parametrize("failure", [classic.ApiError("internal error", 500), TimeoutError("timed out")])
def test_a_meowth_that_answers_badly_is_not_called_stopped(opened, failure):
    desk, _demo = opened()

    def broken(*_args):
        raise failure

    whole = desk.api._transport
    desk.api._transport = broken if isinstance(failure, TimeoutError) else (lambda *_a: (500, b'{"error": "internal error"}'))
    desk.render_snapshot(desk.read())
    said = desk.pages["Overview"].title.text() + desk.pill.text() + " ".join(map(str, desk.snapshot["needs"]))
    assert "not running" not in said.lower() and "start" not in said.lower() and "gave no figures" in said
    desk.api._transport = whole
    desk.render_snapshot(desk.read())
    assert desk.snapshot["ok"]


def test_entries_that_fail_once_keep_the_last_ones(opened):
    desk, _demo = opened()
    before, whole = desk.entries, desk.api._transport
    assert before
    desk.api._transport = lambda method, url, *rest: (500, b"{}") if "entries" in url else whole(method, url, *rest)
    desk.render_snapshot(desk.read())
    assert desk.entries == before


def test_a_deposit_is_never_shown_as_profit_when_only_the_books_fail(opened):
    """2.10.0: new daily values next to older entries turned a $5,000 deposit into +$5,000 of gain."""
    desk, demo = opened()
    desk.show_page("Performance")
    shown = [value.text() for _cell, _name, value in desk.pages["Performance"].cells]
    whole = desk.api._transport

    def books_down(method, url, *rest):
        status, body = whole(method, url, *rest)
        if "entries" in url:
            return 503, b"{}"
        if "series" in url:
            answer = json.loads(body)
            stamp = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
            answer["points"].append([stamp, answer["points"][-1][1] + 5000])
            body = json.dumps(answer).encode()
        return status, body

    desk.api._transport = books_down
    shot = desk.read()
    assert shot["ok"] and shot["books_failed"]  # so the next refresh asks again instead of waiting for its turn
    desk.render_snapshot(shot)
    assert [value.text() for _cell, _name, value in desk.pages["Performance"].cells] == shown
    assert desk.series[0][-1][1] > desk.books[0][-1][1] + 4000  # the Overview chart does show the new value


def test_books_that_fail_at_first_are_not_called_old(opened):
    desk, demo = opened()
    desk.entries, desk.no_books, desk.books = None, "", ([], [])
    whole = desk.api._transport
    desk.api._transport = lambda method, url, *rest: (503, b"{}") if "entries" in url else whole(method, url, *rest)
    desk.render_snapshot(desk.read())
    desk.show_page("Performance")
    words = desk.pages["Performance"].words.text()
    assert "older" not in words and "tries again" in words
    desk.api._transport = whole
    desk.render_snapshot(desk.read())
    assert desk.entries and "tries again" not in desk.pages["Performance"].words.text()


@pytest.mark.parametrize("width,height,percent", [(760, 520, 100), (1366, 768, 150), (1180, 760, 100), (3440, 1440, 100)])
def test_nothing_is_cut_off_at_the_side_and_wide_rows_stay_readable(opened, width, height, percent):
    desk, _demo = opened()
    desk._text_size(percent, keep=False)
    desk.resize(width, height)
    for name, page in desk.pages.items():
        desk.show_page(name)
        QApplication.processEvents()
        for area in page.findChildren(QScrollArea):
            if area.isVisible() and type(area) is QScrollArea:
                assert area.widget().width() <= area.viewport().width(), (name, area.widget().width(), area.viewport().width())
        for table in page.findChildren(QTableView):
            assert name == "Overview" or not table.isVisible() or table.width() <= 1700 * desk.scale, name


def test_the_time_of_an_older_entry_fits_its_column(opened):
    desk, _demo = opened()
    desk.show_page("Activity")
    QApplication.processEvents()
    table = desk.pages["Activity"].table
    longest = "Wed Dec 30, 12:58 PM"
    assert table.fontMetrics().horizontalAdvance(longest) + 24 <= table.columnWidth(0)


def test_holdings_show_what_a_fall_costs_until_one_is_chosen(opened):
    desk, demo = opened()
    desk.show_page("Holdings")
    page = desk.pages["Holdings"]
    assert page.fall_card.isVisible() and not page.story_card.isVisible() and page.fall_grid.count() == 15
    page.table.selectRow(0)
    assert page.story_card.isVisible() and not page.fall_card.isVisible()
    demo.engine.held.clear()
    page.table.clearSelection()
    desk.render_snapshot(desk.read())
    assert not page.fall_card.isVisible() and not page.story_card.isVisible()


def test_larger_text_gets_a_larger_smallest_window(opened):
    desk, _demo = opened()
    assert (desk.minimumWidth(), desk.minimumHeight()) == (760, 520)
    desk._text_size(150)
    room = desk.screen().availableGeometry()
    assert desk.minimumWidth() == min(1140, max(760, room.width())) and 520 < desk.minimumHeight() <= max(520, room.height())
    desk._text_size(100)
    assert (desk.minimumWidth(), desk.minimumHeight()) == (760, 520)
