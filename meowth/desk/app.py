"""The window: navigation, one refresh thread, and every action the owner can take from it.

What it can change is what the window before it could: approve or deny a waiting order, pause or allow buying, halt or
lift the halt, the Event guard, the bots' money shares. Each goes through the same checks as before. It has no way to
sell a position and none to change a trading setting.

Threads: Meowth is only ever asked from worker threads. They hand their answer to the window through one Qt signal, so
widgets are touched from the window's own thread only.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
import threading
import time
import webbrowser
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from PySide6.QtCore import QBuffer, QByteArray, QMarginsF, QObject, QPoint, Qt, Signal
from PySide6.QtGui import QKeySequence, QPageLayout, QPageSize, QPdfWriter, QShortcut, QTextDocument
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QDialog, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLineEdit, QMainWindow, QMenu, QMessageBox,
    QPlainTextEdit, QStackedWidget, QVBoxLayout, QWidget,
)

from .. import __version__, newsdesk
from .. import window as classic
from . import case, model, pages, prefs, theme, visit
from .widgets import SPACE, Notice, Pill, button, label

log = logging.getLogger(__name__)

ACTIVITY_LIMIT = 500
START_PATIENCE_SECONDS = 90
SIGN_IN_FILE = "sign_in_again_meowth.bat"
KEEP_LOOK_SECONDS = 600
OLDER = "This needs Meowth 2.1.0 or later to be running; the one that runs now is older than this window."
NOT_READ = "Meowth's books could not be read just now. The window tries again by itself."
UNSURE = ("Meowth did not answer in time, so it is not certain whether this went through. Look at what is shown here once it "
          "answers again before you repeat it.")


class Post(QObject):
    """Carries an answer from a worker thread to the window's thread."""

    arrived = Signal(str, object)


def pdf(title: str, html: str) -> bytes:
    """The page on US Letter paper."""
    kept = QBuffer()
    kept.open(QBuffer.OpenModeFlag.WriteOnly)
    paper = QPdfWriter(kept)
    paper.setTitle(title)
    paper.setCreator(f"Meowth {__version__}")
    paper.setPageSize(QPageSize(QPageSize.PageSizeId.Letter))
    paper.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)  # the document brings its own 2 cm
    document = QTextDocument()
    document.setDefaultFont(theme.font("body"))
    document.setHtml(html)
    document.print_(paper)
    del paper  # the last bytes are written when it goes
    return bytes(kept.data())


class Desk(QMainWindow):
    def __init__(self, home: Path, api: classic.Api | None = None, poll: bool = True, fleet_folder: Path | None = None) -> None:
        super().__init__()
        self.home, self.fleet_folder = Path(home), fleet_folder
        self.api = api or classic.Api(self.home)
        self.prefs = prefs.load(self.home)
        self.scale = self.prefs["text_size"] / 100
        self.busy: set[str] = set()
        self.snapshot: dict = {"ok": False, "reason": "Connecting to Meowth...", "needs": []}
        self.series: tuple[list, list] = ([], [])
        self.called: set[str] | None = None  # what the taskbar has already flashed for
        self.books: tuple[list, list] = ([], [])  # the daily values read together with `entries`: never newer than them
        self.entries: list | None = None  # None: not read, or the running Meowth is too old to give them
        self.no_books = ""  # why there are no entries, in words
        self.last_good: dict | None = None
        self.since: dict | None = None  # the look before this visit; None = nothing to tell
        self.latest: dict | None = None
        self.look_kept = 0.0  # when the last look was written to disk
        self.starting = 0.0
        self.closing, self.wake = threading.Event(), threading.Event()
        self.post = Post()
        self.post.arrived.connect(self._arrived)
        self.setWindowTitle("Meowth")
        self.setWindowIcon(theme.app_icon())
        self._build()
        self._keys()
        self._text_size(self.prefs["text_size"], keep=False)
        self.resize(1180, 760)
        if self.prefs["geometry"]:
            self.restoreGeometry(QByteArray.fromBase64(self.prefs["geometry"].encode("ascii", "ignore")))
        self.show_page(self.prefs["page"])
        if poll:
            threading.Thread(target=self._poll, name="meowth-desk-poll", daemon=True).start()

    # ------------------------------------------------------------------ construction

    def _build(self) -> None:
        body = QWidget()
        body.setObjectName("body")
        self.setCentralWidget(body)
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.rail = QFrame()
        self.rail.setObjectName("rail")
        side = QVBoxLayout(self.rail)
        side.setContentsMargins(12, 18, 12, 12)
        side.setSpacing(2)
        brand = label("MEOWTH", "brand")
        brand.setContentsMargins(10, 0, 0, 0)
        side.addWidget(brand)
        self.pill = Pill()
        holder = QHBoxLayout()
        holder.setContentsMargins(8, 4, 0, 14)
        holder.addWidget(self.pill)
        holder.addStretch(1)
        side.addLayout(holder)
        self.nav: dict[str, Any] = {}
        group = QButtonGroup(self)
        for number, name in enumerate(model.PAGES, start=1):
            made = button(name, lambda page=name: self.show_page(page), "nav", f"Ctrl+{number}")
            made.setCheckable(True)
            made.setIcon(theme.icon(name))
            group.addButton(made)
            side.addWidget(made)
            self.nav[name] = made
        side.addStretch(1)
        self.more = button("More", self._menu, "nav")
        side.addWidget(self.more)
        self.status = label("", "small", wrap=True)
        self.status.setContentsMargins(10, 6, 4, 0)
        side.addWidget(self.status)
        row.addWidget(self.rail)
        self.stack = QStackedWidget()
        self.pages: dict[str, pages.Page] = {}
        for made in pages.BUILD:
            page = made(self)
            self.pages[page.name] = page
            self.stack.addWidget(page)
        row.addWidget(self.stack, 1)
        self.notice = Notice(body)

    def _keys(self) -> None:
        def key(keys: Any, act: Callable[[], Any]) -> None:
            QShortcut(QKeySequence(keys), self, activated=act)

        for number, name in enumerate(model.PAGES, start=1):
            key(f"Ctrl+{number}", lambda page=name: self.show_page(page))
        key("F5", self.refresh)
        key("Ctrl+F", self._find)
        key("Ctrl+=", lambda: self._step_text(1))
        key("Ctrl++", lambda: self._step_text(1))
        key("Ctrl+-", lambda: self._step_text(-1))
        key("Ctrl+0", lambda: self._text_size(100))
        key("F1", self.show_help)

    def _menu(self) -> None:
        menu = QMenu(self)
        menu.addAction("Refresh now\tF5", self.refresh)
        menu.addAction("Open the web dashboard", self.open_web)
        if self._sign_in_file() is not None and (self.snapshot.get("state") or {}).get("mode") == "live":
            menu.addAction("Sign in to Robinhood again...", lambda: self.act("signin"))
        menu.addSeparator()
        menu.addAction("Larger text\tCtrl++", lambda: self._step_text(1)).setEnabled(self.prefs["text_size"] < prefs.TEXT_SIZES[-1])
        menu.addAction("Smaller text\tCtrl+-", lambda: self._step_text(-1)).setEnabled(self.prefs["text_size"] > prefs.TEXT_SIZES[0])
        menu.addSeparator()
        menu.addAction("Report for Claude...", self.make_report)
        menu.addAction("Keyboard shortcuts and help\tF1", self.show_help)
        menu.exec(self.more.mapToGlobal(QPoint(0, -menu.sizeHint().height())))

    # ------------------------------------------------------------------ moving around

    def show_page(self, name: str) -> None:
        name = model.MOVED.get(name, name)
        name = name if name in self.pages else "Overview"
        self.page = name
        self.nav[name].setChecked(True)
        self.stack.setCurrentWidget(self.pages[name])
        self.pages[name].show_snapshot(self.snapshot)
        self.prefs["page"] = name

    def _find(self) -> None:
        box = self.pages[self.page].search_box()
        if box is None:
            self.show_page("Activity")
            box = self.pages["Activity"].search_box()
        box.setFocus()
        box.selectAll()

    def _step_text(self, step: int) -> None:
        sizes = prefs.TEXT_SIZES
        at = min(len(sizes) - 1, max(0, sizes.index(self.prefs["text_size"]) + step))
        self._text_size(sizes[at])

    def _text_size(self, percent: int, keep: bool = True) -> None:
        self.scale = percent / 100
        QApplication.instance().setStyleSheet(theme.style_sheet(self.scale))
        self.rail.setFixedWidth(int(196 * self.scale))
        room = (self.screen() or QApplication.primaryScreen()).availableGeometry()  # larger text needs a larger window
        self.setMinimumSize(max(760, min(int(760 * self.scale), room.width())), max(520, min(int(520 * self.scale), room.height() - 40)))
        for page in self.pages.values():
            page.scale_to(self.scale)
        if keep:
            self.remember(text_size=percent)
            self.tell(f"Text size {percent}%")

    def set_range(self, name: str) -> None:
        self.remember(chart_range=name)
        self.pages["Overview"].show_series(*self.series, name)

    def remember(self, **values: Any) -> None:
        self.prefs.update(values)
        prefs.save(self.home, self.prefs)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.notice.isVisible():
            self.notice.place()

    def show_help(self) -> None:
        box = self._box(QMessageBox.Icon.NoIcon, "Meowth help", f"Meowth {__version__}",
                        "Closing this window changes nothing: Meowth keeps running on its own.\n\n"
                        "Ctrl+1 to Ctrl+9    go to a page\nCtrl+F    search\nF5    refresh now\n"
                        "Ctrl++ and Ctrl+-    larger or smaller text, Ctrl+0 for normal\nCtrl+C    copy the chosen row\n"
                        "Left and right arrow on the chart    read single days\n\n"
                        "Pause buying: no new buys; Meowth may still sell.\n"
                        "Halt everything: nothing at all is sent to the broker.\n\n"
                        "This window cannot sell a holding or change a trading setting. To sell, use the web dashboard (More).")
        box.exec()

    def make_report(self) -> None:
        """A page about the state of Meowth to paste into a chat with Claude. The owner sees it before it is copied."""
        shot = dict(self.snapshot)
        self._work("case", lambda: case.report(self.home, shot), self.show_report, changes=False)

    def show_report(self, text: str) -> None:
        box = QDialog(self)
        box.setWindowTitle("Report for Claude")
        box.resize(min(760, self.width() - 40), min(620, self.height() - 40))
        column = QVBoxLayout(box)
        column.setContentsMargins(2 * SPACE, 2 * SPACE, 2 * SPACE, 2 * SPACE)
        column.setSpacing(2 * SPACE)
        column.addWidget(label("If something is wrong, copy this and paste it into your chat with Claude. Keys, account numbers and "
                               "amounts of money are taken out. Read it first; nothing is sent from here.", wrap=True))
        sheet = QPlainTextEdit(text)
        sheet.setReadOnly(True)
        sheet.setAccessibleName("The report")
        sheet.setTabChangesFocus(True)
        column.addWidget(sheet, 1)
        row = QHBoxLayout()

        def copy() -> None:
            QApplication.clipboard().setText(text)
            box.accept()
            self.tell("Copied. Paste it into your chat with Claude.")

        row.addStretch(1)
        row.addWidget(button("Close", box.reject))
        take = button("Copy", copy, "primary")
        take.setDefault(True)
        row.addWidget(take)
        column.addLayout(row)
        take.setFocus()
        self.report_box = box
        box.open()

    # ------------------------------------------------------------------ refreshing

    def _poll(self) -> None:
        last_series = -classic.SERIES_EVERY_SECONDS
        while not self.closing.is_set():
            want = time.monotonic() - last_series >= classic.SERIES_EVERY_SECONDS
            shot = self.read(want)
            if shot["ok"] and want and not shot.get("books_failed"):
                last_series = time.monotonic()
            try:
                self.post.arrived.emit("snapshot", shot)
            except RuntimeError:  # the window is gone
                return
            slow = classic.REFRESH_MINIMISED_SECONDS if self.isMinimized() else classic.REFRESH_SECONDS
            self.wake.wait(slow)
            self.wake.clear()

    def read(self, want_series: bool = True) -> dict:
        """One refresh. Runs on a worker thread and never raises."""
        try:
            shot = classic.gather(self.api, want_series, self.fleet_folder, ACTIVITY_LIMIT)
            if shot["ok"] and want_series:
                try:
                    shot["entries"] = self.api.get("/api/entries").get("entries")
                except (classic.ApiError, AttributeError) as exc:
                    if getattr(exc, "status", None) == 404:
                        shot["entries"] = None  # an older Meowth
                    else:
                        shot["books_failed"] = True  # it passes: the last ones stay, with the values that belong to them
        except Exception as exc:  # noqa: BLE001 - whatever happens, the window says so and tries again
            log.exception("A refresh failed")
            shot = {"ok": False, "reason": f"The window could not read Meowth's answer ({type(exc).__name__})."}
        shot["expiry"] = model.sign_in_expiry(self.home)
        return shot

    def refresh(self) -> None:
        self.wake.set()

    def _arrived(self, kind: str, payload: Any) -> None:
        if self.closing.is_set():
            return
        if kind == "snapshot":
            self.render_snapshot(payload)
        else:
            payload()

    def render_snapshot(self, shot: dict) -> None:
        if shot.get("ok"):
            self.last_good = shot
            if "equity" in shot:
                self.series = (shot.get("equity") or [], shot.get("benchmark") or [])
                if not shot.get("books_failed"):
                    self.books, self.entries = self.series, shot.get("entries")
                    self.no_books = "" if self.entries is not None else OLDER
                    self._look(shot["state"])
                elif self.entries is None:
                    self.no_books = NOT_READ
            self.starting = 0.0
        elif self.last_good is not None:  # keep the last figures on the screen, clearly marked as old
            shot = {**shot, "state": self.last_good["state"], "activity": self.last_good.get("activity") or [],
                    "stale": True, "seen": self.last_good.get("at")}
        shot["needs"] = model.needs(shot, shot.get("expiry"))
        starting = bool(self.starting) and time.monotonic() - self.starting < START_PATIENCE_SECONDS
        if not shot.get("ok") and starting:
            shot["needs"] = [model.Need("info", "Meowth is starting", "Its own window opens; this one connects in a few seconds.")]
        self.snapshot = shot
        calls = model.calls(shot, shot["needs"])
        if self.called is not None and calls - self.called and not self.isActiveWindow():
            QApplication.alert(self)  # the taskbar button flashes until the owner looks; no sound, no pop-up
        self.called = calls
        text, name = model.mode_pill(shot)
        self.pill.say("Starting" if starting and not shot.get("ok") else text, name)
        count = len((shot.get("state") or {}).get("pending_approvals") or []) if shot.get("ok") else 0
        self.nav["Approvals"].setText(f"Approvals  ({count})" if count else "Approvals")
        self.setWindowTitle(f"Meowth: {count} waiting for you" if count else "Meowth")
        if shot.get("ok"):
            version = shot["state"].get("version", "?")
            self.status.setText(f"Up to date\nMeowth {version}" + (f"\nWindow {__version__}" if version != __version__ else ""))
        elif shot.get("stale"):
            seen = model.when_text(datetime.fromtimestamp(shot["seen"])) if shot.get("seen") else ""
            self.status.setText("Not connected" + (f"\nFigures from {seen}" if seen else ""))
        else:
            self.status.setText("Not connected")
        self.pages["Overview"].show_series(*self.series, self.prefs["chart_range"])
        self.pages[self.page].show_snapshot(shot)

    def _look(self, state: dict) -> None:
        """Note that the owner is looking; after hours away, keep the look before as the start of the story."""
        now = datetime.now(timezone.utc)
        self.latest = visit.look(state, self.entries, now)
        if self.latest is None or not self.isActiveWindow():
            return
        if visit.away(self.prefs["looked"], now):
            self.since, self.look_kept = self.prefs["looked"], 0.0
        self.prefs["looked"] = self.latest
        if not self.look_kept or time.monotonic() - self.look_kept > KEEP_LOOK_SECONDS:
            self.look_kept = time.monotonic()
            prefs.save(self.home, self.prefs)

    # ------------------------------------------------------------------ doing things

    def tell(self, text: str, bad: bool = False) -> None:
        self.notice.say(text, bad)

    def _work(self, key: str, work: Callable[[], Any], done: Callable[[Any], None], changes: bool = True,
              failed: Callable[[str], None] | None = None) -> bool:
        """Run `work` on its own thread, once at a time per `key`; `done` gets its answer on the window's thread."""
        if key in self.busy:
            return False
        self.busy.add(key)
        self.pages[self.page].show_snapshot(self.snapshot)

        def finish(act: Callable[[], None]) -> None:
            self.busy.discard(key)
            act()
            self.pages[self.page].show_snapshot(self.snapshot)
            self.refresh()

        def run() -> None:
            try:
                answer = work()
                act: Callable[[], None] = lambda: done(answer)
            except classic.ApiError as exc:
                text = UNSURE if changes and exc.status == 0 else f"That did not go through: {exc}"
                act = lambda: (failed or (lambda t: self.tell(t, True)))(text)
            except Exception as exc:  # noqa: BLE001 - an action must never take the window down
                log.exception("Window action failed")
                text = f"That did not go through: {exc}"
                act = lambda: (failed or (lambda t: self.tell(t, True)))(text)
            try:
                self.post.arrived.emit("done", lambda: finish(act))
            except RuntimeError:
                pass  # closed meanwhile

        threading.Thread(target=run, name=f"meowth-desk-{key.split(':')[0]}", daemon=True).start()
        return True

    def _box(self, icon: QMessageBox.Icon, title: str, text: str, detail: str = "") -> QMessageBox:
        box = QMessageBox(self)
        box.setIcon(icon)
        box.setWindowTitle(title)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(text)
        box.setInformativeText(detail)
        return box

    def sure(self, title: str, text: str, detail: str, yes: str, danger: bool = False) -> bool:
        """Ask first. The safe answer has the focus, and Escape means no."""
        box = self._box(QMessageBox.Icon.Warning, title, text, detail)
        go = box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
        go.setObjectName("danger" if danger else "primary")
        no = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(no)
        box.setEscapeButton(no)
        box.exec()
        return box.clickedButton() is go

    def act(self, name: str) -> None:
        """A button of the 'needs you' list."""
        {"start": self.start, "unhalt": self.toggle_halt, "resume": self.toggle_buying, "signin": self.sign_in,
         "approvals": lambda: self.show_page("Approvals"), "activity": lambda: self.show_page("Activity")}[name]()

    def start(self) -> None:
        if classic.start_meowth(self.home):
            self.starting = time.monotonic()
            self.render_snapshot({k: v for k, v in self.snapshot.items() if k not in ("state", "activity", "stale")})
            self.tell("Starting Meowth. Its own window opens; this one connects in a few seconds.")
        else:
            self.tell("start_meowth.bat was not found in Meowth's folder, so nothing was started.", True)

    def _sign_in_file(self) -> Path | None:
        found = self.home / SIGN_IN_FILE
        return found if found.is_file() else None

    def sign_in(self) -> None:
        found = self._sign_in_file()
        if found is None:
            self.tell(f"{SIGN_IN_FILE} was not found in Meowth's folder.", True)
        elif self.sure("Robinhood sign-in", "Sign in to Robinhood again?",
                       "A black window asks you to type SIGNIN. Meowth then restarts and your browser opens the Robinhood page. "
                       "You have 5 minutes to sign in there. No order is placed.", "Go on"):
            classic.start_script(found, self.home)
            self.tell("Follow the black window that just opened.")

    def toggle_buying(self) -> None:
        if not self.snapshot.get("ok"):
            return
        stopped = bool(self.snapshot["state"].get("stopped"))
        self._work("buying", lambda: self.api.post("/api/resume" if stopped else "/api/stop"),
                   lambda _a: self.tell("Buying is allowed again." if stopped else "Buying is paused. Selling still works."))

    def toggle_halt(self) -> None:
        if not self.snapshot.get("ok"):
            return
        halted = bool(self.snapshot["state"].get("halted"))
        if halted:
            sure = self.sure("Lift the halt", "Lift the halt?", "Meowth may send orders again, inside every limit. If Meowth halted "
                             "itself, compare with the Robinhood app first.", "Lift the halt")
        else:
            sure = self.sure("Halt everything", "Halt everything?", "Meowth will send nothing to the broker: no buys, no sells, no "
                             "liquidation, until you lift the halt. Orders already at the broker are not cancelled.", "Halt everything", True)
        if sure:
            self._work("halt", lambda: self.api.post("/api/unhalt" if halted else "/api/halt"),
                       lambda _a: self.tell("The halt is lifted." if halted else "Halted. Nothing is sent to the broker."))

    def decide(self, item: model.Waiting, action: str) -> None:
        if action == "approve" and item.real_money and not self.sure(
                "Real money", f"{item.title}?", f"This order uses real money. {item.detail}", "Approve"):
            return

        def done(answer: Any) -> None:
            status = answer.get("status", action) if isinstance(answer, dict) else action
            self.tell(f"{item.title}: {status}.")

        self._work(f"decide:{item.id}", lambda: self.api.post(f"/api/approvals/{quote(item.id, safe='')}/{action}"), done)

    def ask_plan(self) -> None:
        from .. import runner
        from ..app import HomePaths

        page = self.pages["Plan"]

        def done(answer: Any) -> None:
            if answer is None:
                page.answer(None, "Meowth did not answer in time. Nothing was requested; try again in a minute.", datetime.now())
            else:
                page.answer(answer.get("plan"), "Meowth is still working on the plan. Nothing is ordered by asking: press the button "
                            "again in a minute." if answer.get("unfinished") else str(answer.get("message") or ""), datetime.now())
                if self.page != "Plan":
                    self.tell("The plan is ready on the Plan page.")

        if self._work("plan", lambda: runner.hand_over(HomePaths(self.home), "plan", None), done, changes=False,
                      failed=lambda text: page.answer(None, text, datetime.now())):
            page.waiting()

    def ask_report(self, first: date, last: date) -> None:
        page = self.pages["Reports"]
        if not self.snapshot.get("ok"):
            page.fail("Meowth has to be running to make a report.")
            return
        start, end = model.utc_bounds(first, last)
        self._work("report", lambda: self.api.get(f"/api/summary?start={quote(start, safe='')}&end={quote(end, safe='')}"),
                   lambda answer: page.answer(first, last, answer), changes=False, failed=page.fail)

    def check_news(self) -> None:
        held = sorted((self.snapshot.get("state") or {}).get("positions") or {})
        if not held:  # not connected: keep the holdings the last check knew, so 'you hold' stays right
            held = [str(s) for s in ((self.snapshot.get("news") or {}).get("state") or {}).get("holdings") or []]

        def done(state: Any) -> None:
            good, total = state.get("feeds_ok", 0), state.get("feeds_total", 0)
            self.tell(f"News checked: {good} of {total} sources answered." if good else
                      "No news source answered. Check the internet connection.", not good)

        self._work("news", lambda: newsdesk.NewsDesk(home=str(self.home), agent="Meowth", symbols=lambda: (held, []),
                                                     version=__version__).run_once(), done, changes=False)

    def toggle_guard(self) -> None:
        on = bool(newsdesk.read_event_guard(str(self.home), "Meowth").get("enabled"))
        try:
            if on:
                if not self.sure("Event guard", "Switch the Event guard off?", "Meowth then rebalances on its usual day again.",
                                 "Switch it off"):
                    return
                words = classic.set_guard(self.home, False)
            else:
                typed, went_on = QInputDialog.getText(
                    self, "Event guard", "With the guard on, a monthly rebalance that falls on a Fed decision day waits until the next\n"
                    "trading day. Sells are never held back. Tests found no reliable benefit.\n\n"
                    f"Type {newsdesk.GUARD_WORD} to switch it on:", QLineEdit.EchoMode.Normal)
                if not went_on or typed.strip().upper() != newsdesk.GUARD_WORD:
                    self.tell("The Event guard stays off.")
                    return
                words = classic.set_guard(self.home, True, typed)
        except (OSError, ValueError) as exc:
            self.tell(f"Not changed: {exc}", True)
            return
        self.tell(words)
        self.refresh()

    def save_money(self) -> None:
        page = self.pages["Money"]
        basis, mix, mine, theirs = page.values()
        words = classic.money_summary(mix, mine, theirs, basis).replace(" Save this?", "")
        if not self.sure("The bots' money", "Save these shares?", words, "Save"):
            return
        try:
            classic.save_allocation(mix, mine, theirs, self.fleet_folder, basis)
        except (OSError, ValueError) as exc:
            self.tell(f"Not saved: {exc}", True)
            return
        view = classic.allocation_view(self.fleet_folder)
        if view is None or page.stored(view) != (basis, mix, mine, theirs):
            self.tell("The file was written but reads back differently. Look at the values shown here.", True)
        else:
            self.tell("Saved. Each bot follows it at its next money check.")
        if view is not None:
            page._view = view
            page.reload()
        self.refresh()

    def save_csv(self, name: str, columns: tuple[str, ...], rows: list, raw: bool = True, path: str | None = None) -> bool:
        if path is None:
            wanted = str(Path.home() / "Documents" / f"{name} {date.today().isoformat()}.csv")
            path, _kind = QFileDialog.getSaveFileName(self, "Save as CSV", wanted, "Spreadsheet (*.csv)")
        if not path:
            return False
        try:
            Path(path).write_bytes(b"\xef\xbb\xbf" + model.as_csv(columns, rows, raw).encode("utf-8"))  # the mark Excel needs
        except OSError as exc:
            self.tell(f"Not saved: {exc.strerror or exc}. If the file is open in Excel, close it there first.", True)
            return False
        self.tell(f"Saved {len(rows)} row{'' if len(rows) == 1 else 's'} to {Path(path).name}.")
        return True

    def save_pdf(self, name: str, title: str, html: str, path: str | None = None) -> bool:
        if path is None:
            wanted = str(Path.home() / "Documents" / f"{name}.pdf")
            path, _kind = QFileDialog.getSaveFileName(self, "Save as PDF", wanted, "PDF (*.pdf)")
        if not path:
            return False
        try:
            Path(path).write_bytes(pdf(title, html))
        except OSError as exc:
            self.tell(f"Not saved: {exc.strerror or exc}. If the file is open in another program, close it there first.", True)
            return False
        self.tell(f"Saved {Path(path).name}.")
        return True

    def open_link(self, link: str) -> None:
        if link.startswith(("https://", "http://")):
            webbrowser.open(link)

    def open_web(self) -> None:
        link = self.api.web_link()
        if link is None:
            self.tell(classic.NOT_RUNNING, True)
        else:
            webbrowser.open(link)

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        if self.pages["Money"].dirty and not self.sure("Money page", "Close without saving?",
                                                       "You changed the bots' money shares but have not saved them.", "Close"):
            event.ignore()
            return
        self.remember(geometry=bytes(self.saveGeometry().toBase64()).decode("ascii"))
        self.closing.set()
        self.wake.set()
        event.accept()


def make_app() -> QApplication:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("Meowth")
    app.setStyle("Fusion")
    app.setPalette(theme.palette())
    app.setFont(theme.font())
    return app


def keep_log(home: Path) -> None:
    """Problems of the window go to logs/window.log: opened by a double click it has no console to print them in."""
    folder = Path(home) / "logs"
    if folder.is_dir():
        try:
            to = logging.handlers.RotatingFileHandler(folder / "window.log", maxBytes=200_000, backupCount=1, encoding="utf-8", delay=True)
        except OSError:
            return
        to.setLevel(logging.WARNING)
        to.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logging.getLogger("meowth").addHandler(to)
        sys.excepthook = lambda kind, exc, trace: log.error("The window hit a problem it did not expect", exc_info=(kind, exc, trace))


def main(home: Path, page: str | None = None) -> int:
    """Open the window for this home folder; returns when it is closed."""
    keep_log(Path(home))
    if sys.platform == "win32":
        try:  # its own button in the taskbar, not Python's
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Meowth.Window")
        except Exception:  # noqa: BLE001 - decoration only
            pass
    app = make_app()
    desk = Desk(Path(home))
    if page in model.PAGES or page in model.MOVED:
        desk.show_page(page)
    desk.show()
    return app.exec()
