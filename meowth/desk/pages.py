"""The pages. Each has `show_snapshot(snapshot)`, which redraws only what changed, and asks the window (`desk`) to act."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QBoxLayout, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QProgressBar, QRadioButton, QScrollArea, QSlider, QTextBrowser, QVBoxLayout, QWidget,
)

from .. import window as classic
from ..util import money
from . import history, model, record, statement, visit
from .theme import INK, SPACE, font
from .widgets import Chart, NeedRow, Table, button, card, clear, label, tone


WIDEST = 1700  # on a very wide window a row stays short enough to read across


class Page(QWidget):
    name = ""
    lead = ""
    fills = False  # True: the page has its own layout for a very wide window

    def __init__(self, desk: Any) -> None:
        super().__init__()
        self.setObjectName("page")
        self.desk = desk
        self._shown: dict[str, Any] = {}
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(3 * SPACE, 2 * SPACE + 4, 3 * SPACE, 2 * SPACE)
        self.box.setSpacing(SPACE + 4)
        self.top = QHBoxLayout()
        self.top.setSpacing(SPACE)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.title = label(self.name, "title")
        words.addWidget(self.title)
        self.lead_label = label(self.lead, "muted", wrap=True)
        self.lead_label.setVisible(bool(self.lead))
        words.addWidget(self.lead_label)
        self.top.addLayout(words, 1)
        self.box.addLayout(self.top)
        self.build()

    def build(self) -> None: ...

    def show_snapshot(self, snapshot: dict) -> None: ...

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._keep_readable()

    def _keep_readable(self) -> None:
        spare = 0 if self.fills else self.width() - int(WIDEST * self.desk.scale)
        self.box.setContentsMargins(3 * SPACE, 2 * SPACE + 4, max(3 * SPACE, spare), 2 * SPACE)

    def scale_to(self, scale: float) -> None:
        self._keep_readable()
        for table in self.findChildren(Table):
            table.scale_to(scale)

    def search_box(self) -> QLineEdit | None:
        return None

    def changed(self, part: str, value: Any) -> bool:
        if part in self._shown and self._shown[part] == value:
            return False
        self._shown[part] = value
        return True

    def say_lead(self, text: str) -> None:
        self.lead_label.setText(text)
        self.lead_label.setVisible(bool(text))


def scrolled(inner: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    area.setWidget(inner)
    return area


# ------------------------------------------------------------------------------------------- Overview


class Overview(Page):
    name = "Overview"
    fills = True

    def build(self) -> None:
        self.title.setWordWrap(True)
        self.pause = button("Pause buying", self.desk.toggle_buying, tip="Meowth keeps what it holds and may still sell")
        self.halt = button("Halt everything...", self.desk.toggle_halt, "danger", "Nothing at all is sent to the broker")
        for made in (self.pause, self.halt):
            self.top.addWidget(made, 0, Qt.AlignmentFlag.AlignTop)

        inner = QWidget()
        body = QVBoxLayout(inner)
        body.setContentsMargins(0, 0, SPACE // 2, 0)
        body.setSpacing(2 * SPACE)
        self.needs_box = QVBoxLayout()
        self.needs_box.setSpacing(SPACE)
        self.needs_holder = QWidget()
        self.needs_holder.setLayout(self.needs_box)
        self.needs_box.setContentsMargins(0, 0, 0, 0)
        body.addWidget(self.needs_holder)

        self.figures = QWidget()  # hidden until there is an account to show
        self.figures.hide()
        self.columns = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.figures)
        self.columns.setContentsMargins(0, 0, 0, 0)
        self.columns.setSpacing(2 * SPACE)
        left = QVBoxLayout()
        left.setSpacing(2 * SPACE)
        total = QVBoxLayout()
        total.setSpacing(0)
        total.addWidget(label("Total value", "muted"))
        self.hero = label("...", "hero", select=True)
        self.hero.setAccessibleName("Total value")
        total.addWidget(self.hero)
        self.against = label("", "strong", wrap=True)
        self.pot = label("", "muted", wrap=True)
        self.against.hide()
        total.addWidget(self.against)
        total.addWidget(self.pot)
        left.addLayout(total)

        self.strip = QGridLayout()
        self.strip.setHorizontalSpacing(3 * SPACE)
        self.strip.setVerticalSpacing(SPACE)
        self.cells: list[tuple[QWidget, QLabel, QLabel]] = []
        for _number in range(4):
            cell = QWidget()
            box = QVBoxLayout(cell)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(1)
            name, value = label("", "small"), label("", "figure", select=True)
            box.addWidget(name)
            box.addWidget(value)
            self.cells.append((cell, name, value))
        left.addLayout(self.strip)

        frame, box = card()
        head = QHBoxLayout()
        mine, theirs = label("\u2501  Meowth", "small"), label("\u2505  Same deposits in the S&P 500", "small")
        tone(mine, "live")
        tone(theirs, "practice")
        head.addWidget(mine)
        head.addSpacing(SPACE)
        head.addWidget(theirs)
        head.addStretch(1)
        self.ranges = QButtonGroup(self)
        for text in model.RANGES:
            made = button(text, lambda name=text: self.desk.set_range(name), "range")
            made.setCheckable(True)
            made.setAccessibleName({"1W": "One week", "1M": "One month", "3M": "Three months", "1Y": "One year"}.get(text, "All days"))
            self.ranges.addButton(made)
            head.addWidget(made)
        box.addLayout(head)
        self.chart = Chart()
        box.addWidget(self.chart, 1)
        left.addWidget(frame, 1)
        self.columns.addLayout(left, 1)

        self.side = QWidget()
        side = QVBoxLayout(self.side)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(2 * SPACE)
        self.since_card, box = card()
        self.since_card.hide()
        box.addWidget(label("Since you last looked", "strong"))
        self.since_when = label("", "small")
        box.addWidget(self.since_when)
        self.since_grid = QGridLayout()
        self.since_grid.setVerticalSpacing(SPACE)
        self.since_grid.setColumnStretch(1, 1)
        box.addLayout(self.since_grid)
        side.addWidget(self.since_card)
        frame, self.next_box = card()
        self.next_box.addWidget(label("What is next", "strong"))
        self.next_grid = QGridLayout()
        self.next_grid.setVerticalSpacing(SPACE)
        self.next_box.addLayout(self.next_grid)
        side.addWidget(frame)
        frame, box = card()
        box.addWidget(label("Without asking you", "strong"))
        self.free = label("", "muted", wrap=True)
        box.addWidget(self.free)
        self.free_bar = QProgressBar()
        self.free_bar.setTextVisible(False)
        self.free_bar.hide()
        self.free_bar.setRange(0, 1000)
        self.free_bar.setAccessibleName("Share of this month's hands-free amount used")
        box.addSpacing(4)
        box.addWidget(self.free_bar)
        side.addWidget(frame)
        self.orders_card, self.orders_box = card()
        self.orders_card.hide()
        side.addWidget(self.orders_card)
        side.addStretch(1)
        self.columns.addWidget(self.side)

        self.wide = Table("Largest holdings", ("Symbol", "Value", "Gain", "Gain %"), (110, 120, 120, 90), 0, right=(1, 2, 3), toned=(2, 3))
        self.wide.sort_by(1, True)
        self.wide.setMinimumWidth(520)
        self.wide.doubleClicked.connect(lambda _i: self.desk.show_page("Holdings"))
        self.columns.addWidget(self.wide, 0)
        body.addWidget(self.figures, 1)
        self.fill = QWidget()  # takes the room while the figures are hidden
        body.addWidget(self.fill, 1)
        self.scroll = scrolled(inner)
        self.box.addWidget(self.scroll, 1)
        self._arrange()

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self) -> None:
        """Three shapes: side cards below on a small window, beside it normally, holdings too on a very wide one."""
        scale = self.desk.scale
        wide, narrow = self.width() >= 1700 * scale, self.width() < 820 * scale
        self.wide.setVisible(wide)
        self.columns.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        self.side.setMinimumWidth(0 if narrow else int(290 * scale))
        self.side.setMaximumWidth(16777215 if narrow else int(330 * scale))
        across = 2 if self.width() < 640 * scale else 4
        if self.changed("across", across):
            for number, (cell, _n, _v) in enumerate(self.cells):
                self.strip.removeWidget(cell)
                self.strip.addWidget(cell, number // across, number % across)
            for column in range(4):
                self.strip.setColumnStretch(column, 1 if column < across else 0)

    def scale_to(self, scale: float) -> None:
        super().scale_to(scale)
        self.chart.scale = scale
        self._arrange()

    def show_series(self, equity: list, benchmark: list, name: str) -> None:
        for made in self.ranges.buttons():
            made.setChecked(made.text() == name)
        mine = model.in_range(model.points(equity), name)
        first = mine[0][0] if mine else None
        theirs = [p for p in model.points(benchmark) if first is not None and p[0] >= first]
        self.chart.show_series(mine, theirs)
        text, colour = model.market_words(equity, benchmark)
        self.against.setText(text)
        self.against.setVisible(bool(text))
        tone(self.against, colour)

    def show_snapshot(self, snapshot: dict) -> None:
        running, state = bool(snapshot.get("ok")), snapshot.get("state") or {}
        items = snapshot["needs"]
        sentence, _colour = model.headline(snapshot, items)
        self.title.setText(sentence)
        if self.changed("needs", (items, sentence)):
            focus = self.needs_holder.isAncestorOf(self.focusWidget()) if self.focusWidget() else False
            clear(self.needs_box)
            for need in items:
                row = NeedRow(need, sentence)
                row.pressed.connect(self.desk.act)
                self.needs_box.addWidget(row)
            self.needs_holder.setVisible(bool(items))
            if focus:
                self.chart.setFocus()  # the button that had the focus is gone: do not leave the keyboard nowhere
        busy = self.desk.busy
        self.pause.setEnabled(running and "buying" not in busy)
        self.halt.setEnabled(running and "halt" not in busy)
        self.figures.setVisible(bool(state))
        self.fill.setVisible(not state)
        if not state:
            return
        self.pause.setVisible(not state.get("stopped"))  # the way back is the button in the list below
        self.halt.setVisible(not state.get("halted"))
        self.hero.setText(money(classic._num(state.get("equity_usd"))))
        tone(self.hero, "" if running else "off")
        self.pot.setText(model.pot_words(state))
        for (_cell, name, value), (text, shown, colour) in zip(self.cells, model.figures(state)):
            name.setText(text)
            value.setText(shown)
            value.setAccessibleName(f"{text}: {shown}")
            tone(value, colour)
        since = self.desk.since
        told = visit.story(since, self.desk.latest, self.desk.entries)
        if self.changed("since", (since and since["at"], told)):
            self.since_card.setVisible(bool(told))
            clear(self.since_grid)
            if told:
                self.since_when.setText(model.when_text(since["at"]))
            for number, (name, value, colour) in enumerate(told):
                self.since_grid.addWidget(label(name, "muted"), number, 0, Qt.AlignmentFlag.AlignTop)
                shown = label(value, "strong", wrap=True)
                shown.setAlignment(Qt.AlignmentFlag.AlignRight)
                tone(shown, colour)
                self.since_grid.addWidget(shown, number, 1)
        coming = model.upcoming(state, snapshot.get("expiry"))
        if self.changed("next", coming):
            clear(self.next_grid)
            for number, (name, value) in enumerate(coming):
                self.next_grid.addWidget(label(name, "muted"), number, 0)
                shown = label(value, "strong", wrap=True)
                shown.setAlignment(Qt.AlignmentFlag.AlignRight)
                self.next_grid.addWidget(shown, number, 1)
        text, share = model.hands_free(state)
        self.free.setText(text)
        self.free_bar.setValue(int(share * 1000))
        self.free_bar.setVisible(share > 0)
        orders = model.open_orders(state)
        if self.changed("orders", orders):
            clear(self.orders_box)
            self.orders_card.setVisible(bool(orders))
            if orders:
                self.orders_box.addWidget(label("Orders in progress", "strong"))
                for what, waiting in orders[:6]:
                    self.orders_box.addWidget(label(what, "", wrap=True))
                    self.orders_box.addWidget(label(waiting, "small", wrap=True))
                if len(orders) > 6:
                    self.orders_box.addWidget(label(f"and {len(orders) - 6} more", "small"))
        self.wide.fill([(row[0], row[4], row[6], row[7]) for row in model.holdings(state)])


# ------------------------------------------------------------------------------------------- Holdings


class Holdings(Page):
    name = "Holdings"

    def build(self) -> None:
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find a symbol")
        self.find.setClearButtonEnabled(True)
        self.find.setAccessibleName("Find a symbol")
        self.find.setMaximumWidth(240)
        self.find.textChanged.connect(self._filter)
        self.top.addWidget(self.find, 0, Qt.AlignmentFlag.AlignTop)
        self.save = button("Save as CSV...", lambda: self.desk.save_csv("Meowth holdings", model.HOLDINGS_COLUMNS, self.table.shown_rows()))
        self.top.addWidget(self.save, 0, Qt.AlignmentFlag.AlignTop)
        self.table = Table("Holdings", model.HOLDINGS_COLUMNS, (120, 110, 120, 150, 120, 130, 120, 90), 0,
                           right=(1, 2, 3, 4, 5, 6, 7), toned=(6, 7))
        column, down = self.desk.prefs["holdings_sort"]
        self.table.sort_by(min(column, len(model.HOLDINGS_COLUMNS) - 1), bool(down))
        self.table.horizontalHeader().sortIndicatorChanged.connect(
            lambda at, order: self.desk.remember(holdings_sort=[at, int(order == Qt.SortOrder.DescendingOrder)]))
        inner = QWidget()
        body = QVBoxLayout(inner)
        body.setContentsMargins(0, 0, SPACE // 2, 0)
        body.setSpacing(2 * SPACE)
        self.table.setMinimumHeight(200)
        body.addWidget(self.table, 3)
        self.box.addWidget(scrolled(inner), 1)
        self.fall_card, box = card()
        box.addWidget(label("What a fall would cost", "strong"))
        box.addWidget(label("Meowth does not sell because prices fall: its rule looks at the holdings again at the next rebalance. Funds "
                            "that move two or three times their index can lose more than the market does.", "muted", wrap=True))
        self.fall_grid = QGridLayout()
        self.fall_grid.setHorizontalSpacing(3 * SPACE)
        self.fall_grid.setVerticalSpacing(SPACE)
        self.fall_grid.setColumnStretch(0, 1)
        box.addLayout(self.fall_grid)
        self.fall_card.hide()
        body.addWidget(self.fall_card)
        self.story_card, box = card()
        self.story = label("", "strong", wrap=True, select=True)
        box.addWidget(self.story)
        self.trades = Table("Trades of this holding", record.TRADE_COLUMNS, (210, 90, 90, 110, 110, 120, 120), 0, right=(3, 4, 5, 6),
                            toned=(6,), key=(0, 1, 2, 3))
        self.trades.sort_by(0, True)
        self.trades.setMinimumHeight(150)
        box.addWidget(self.trades)
        self.story_card.hide()
        body.addWidget(self.story_card, 2)
        self.table.chosen.connect(lambda _row: self._tell_story())

    def _tell_story(self) -> None:
        """The chosen holding's own trades, under the table."""
        row, entries = self.table.current_row(), self.desk.entries
        self.story_card.setVisible(row is not None)
        self.fall_card.setVisible(row is None and self.fall_grid.count() > 0)
        if row is None:
            return
        symbol = row[0][0]
        self.story.setText(record.story(entries, symbol) if entries is not None else
                           self.desk.no_books or "The trades show once this window has reached Meowth.")
        self.trades.fill(record.trade_rows(entries, symbol))
        self.trades.setVisible(bool(entries))

    def search_box(self) -> QLineEdit:
        return self.find

    def _filter(self, text: str = "") -> None:
        self.table.filter.look_for(self.find.text())
        self._count()

    def _count(self) -> None:
        total, shown = len(self.table.source.rows), self.table.filter.rowCount()
        if not total:
            self.say_lead("Nothing is held right now. The next rebalance decides what to buy.")
        elif shown != total:
            self.say_lead(f"{shown} of {total} holdings shown" + ("" if shown else ". Clear the search to see them all."))
        else:
            self.say_lead(f"{total} holding{'' if total == 1 else 's'} worth {money(sum(r[4][1] for r in self.table.source.rows))}")
        self.save.setEnabled(shown > 0)

    def show_snapshot(self, snapshot: dict) -> None:
        if snapshot.get("state"):
            self.table.fill(model.holdings(snapshot["state"]))
            self._count()
            told = model.falls(snapshot["state"])
            if self.changed("falls", told):
                clear(self.fall_grid)
                for number, (what, loss, left) in enumerate([("", "Loss", "Account then"), *told] if told else []):
                    for column, text in enumerate((what, loss, left)):
                        shown = label(text, "small" if number == 0 else "muted" if column == 0 else "strong", wrap=column == 0)
                        if column:
                            shown.setAlignment(Qt.AlignmentFlag.AlignRight)
                        self.fall_grid.addWidget(shown, number, column)
            self._tell_story()


# ------------------------------------------------------------------------------------------- Plan


class Plan(Page):
    name = "Plan"
    lead = ("What a rebalance would do right now, at current prices, with the reason for every order. "
            "This only asks: nothing is ever sent from here.")

    def build(self) -> None:
        self.ask = button("Work out the plan", self.desk.ask_plan, "primary")
        self.top.addWidget(self.ask, 0, Qt.AlignmentFlag.AlignTop)
        self.summary = label("No plan has been worked out yet.", "strong", wrap=True, select=True)
        self.when = label("", "small")
        self.notes = label("", "muted", wrap=True, select=True)
        self.box.addWidget(self.summary)
        self.box.addWidget(self.when)
        self.box.addWidget(self.notes)
        self.table = Table("Planned orders", model.PLAN_COLUMNS, (70, 90, 110, 110, 110, 300, 120), 5, right=(2, 3, 4), key=(0, 1))
        self.table.sort_by(0, False)
        self.plan: dict | None = None
        row = QHBoxLayout()
        self.views = {}
        for name in ("Orders", "Ranking"):
            made = button(name, lambda view=name: self.view(view), "range")
            made.setCheckable(True)
            made.setAutoExclusive(True)
            self.views[name] = made
            row.addWidget(made)
        row.addSpacing(SPACE)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find a symbol or a reason")
        self.find.setClearButtonEnabled(True)
        self.find.setAccessibleName("Find a symbol or a reason")
        self.find.setMaximumWidth(300)
        self.find.textChanged.connect(lambda text: self.ranks.filter.look_for(text))
        row.addWidget(self.find, 1)
        self.save = button("Save as CSV...", lambda: self.desk.save_csv("Meowth ranking", model.RANK_COLUMNS, self.ranks.shown_rows()))
        row.addWidget(self.save)
        row.addStretch(0)
        self.box.addLayout(row)
        self.explained = label("", "muted", wrap=True, select=True)
        self.box.addWidget(self.explained)
        self.box.addWidget(self.table, 1)
        self.ranks = Table("Ranking of every candidate", model.RANK_COLUMNS, (60, 80, 80, 74, 340, 80, 86, 86, 92, 120), 4,
                           right=(0, 2, 3, 5, 6, 7, 8, 9), toned=(2, 5, 6, 7, 8, 9), key=(1,))
        self.ranks.sort_by(0, False)
        self.box.addWidget(self.ranks, 1)
        self.when.hide()
        self.notes.hide()
        self.view("Orders")

    def view(self, name: str) -> None:
        """Orders or the ranking behind them, in the same place."""
        self.showing = name
        self.views[name].setChecked(True)
        ranking = name == "Ranking"
        self.table.setVisible(not ranking)
        for part in (self.ranks, self.find, self.save, self.explained):
            part.setVisible(ranking)
        self.explained.setText(model.rank_words(self.plan) or "Work out the plan to see how every candidate scored.")
        self.save.setEnabled(bool(self.ranks.source.rows))

    def search_box(self) -> QLineEdit | None:
        return self.find if self.showing == "Ranking" else None

    def waiting(self) -> None:
        self.ask.setText("Working it out...")
        self.summary.setText("Asking Meowth. This can take up to a minute and a half; you can use the other pages meanwhile.")

    def answer(self, plan: dict | None, message: str, at: datetime) -> None:
        self.ask.setText("Work it out again")
        good = isinstance(plan, dict) and bool(plan.get("ok"))
        self.summary.setText(model.plan_summary(plan) if good else (message or "No plan could be made right now."))
        self.when.setText(f"Worked out at {model.clock(at)}. Prices move, so the real orders can differ." if good else "")
        self.when.setVisible(good)
        notes = "\n".join(str(n) for n in plan.get("notes") or []) if good else ""
        self.notes.setText(notes)
        self.notes.setVisible(bool(notes))
        self.table.fill(model.plan_rows(plan) if good else [])
        self.plan = plan if good else None
        self.ranks.fill(model.rank_rows(self.plan))
        self.view(self.showing)

    def show_snapshot(self, snapshot: dict) -> None:
        self.ask.setEnabled(bool(snapshot.get("ok")) and "plan" not in self.desk.busy)
        self.ask.setToolTip("" if snapshot.get("ok") else "Meowth has to be running to work out its plan")


# ------------------------------------------------------------------------------------------- Approvals


class Approvals(Page):
    name = "Approvals"

    def build(self) -> None:
        inner = QWidget()
        self.list = QVBoxLayout(inner)
        self.list.setContentsMargins(0, 0, SPACE // 2, 0)
        self.list.setSpacing(SPACE + 4)
        self.scroll = scrolled(inner)
        self.box.addWidget(self.scroll, 1)
        self.buttons: dict[str, list[Any]] = {}
        self.expiry: dict[str, QLabel] = {}

    def show_snapshot(self, snapshot: dict) -> None:
        running = bool(snapshot.get("ok"))
        waiting = model.approvals(snapshot.get("state") or {})
        if not running:
            self.say_lead(f"{model.headline(snapshot, [])[0]}, so nothing can be decided right now.")
        elif waiting:
            self.say_lead("These orders wait for your yes. A yes is good until the end of the next trading window.")
        else:
            self.say_lead("Nothing is waiting for you. When an order needs your yes it appears here.")
        if self.changed("list", [(w.id, w.title, w.detail) for w in waiting]):
            clear(self.list)
            self.buttons, self.expiry = {}, {}
            for item in waiting:
                self.list.addWidget(self._card(item))
            self.list.addStretch(1)
        for item in waiting:
            self.expiry[item.id].setText(item.expires)
        for key, made in self.buttons.items():
            for one in made:
                one.setEnabled(running and f"decide:{key}" not in self.desk.busy)

    def _card(self, item: model.Waiting) -> QWidget:
        frame, box = card()
        row = QHBoxLayout()
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addWidget(label(item.title, "figure", wrap=True))
        words.addWidget(label(item.detail, "muted", wrap=True, select=True))
        foot = QHBoxLayout()
        kind = label("Real money" if item.real_money else "Practice money", "small")
        tone(kind, "live" if item.real_money else "practice")
        self.expiry[item.id] = label(item.expires, "small")
        foot.addWidget(kind)
        foot.addSpacing(SPACE)
        foot.addWidget(self.expiry[item.id])
        foot.addStretch(1)
        words.addLayout(foot)
        row.addLayout(words, 1)
        deny = button("Deny", lambda: self.desk.decide(item, "deny"))
        approve = button("Approve...", lambda: self.desk.decide(item, "approve"), "primary") if item.real_money else \
            button("Approve", lambda: self.desk.decide(item, "approve"), "primary")
        deny.setAccessibleName(f"Deny: {item.title}")
        approve.setAccessibleName(f"Approve: {item.title}")
        self.buttons[item.id] = [deny, approve]
        for made in (deny, approve):
            row.addWidget(made, 0, Qt.AlignmentFlag.AlignVCenter)
        box.addLayout(row)
        return frame


# ------------------------------------------------------------------------------------------- Activity


class Activity(Page):
    name = "Activity"
    ALL = "Everything"

    def build(self) -> None:
        self.find = QLineEdit()
        self.find.setPlaceholderText("Search what happened")
        self.find.setClearButtonEnabled(True)
        self.find.setAccessibleName("Search what happened")
        self.find.setMaximumWidth(280)
        self.find.setMinimumWidth(120)
        self.kind = QComboBox()
        self.kind.addItem(self.ALL)
        self.kind.setAccessibleName("Kind of entry")
        self.kind.setMinimumWidth(120)
        self.save = button("Save as CSV...", lambda: self.desk.save_csv("Meowth activity", model.ACTIVITY_COLUMNS, self.table.shown_rows(), False))
        for made in (self.find, self.kind, self.save):
            self.top.addWidget(made, 0, Qt.AlignmentFlag.AlignTop)
        self.table = Table("Activity", model.ACTIVITY_COLUMNS, (172, 110, 400), 2, key=(0, 1, 2))
        self.table.sort_by(0, True)
        self.box.addWidget(self.table, 1)
        frame, box = card()
        self.detail = label("Choose a line to read all of it.", "muted", wrap=True, select=True)
        self.detail.setMinimumHeight(44)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.detail_area = scrolled(self.detail)
        self.detail_area.setMaximumHeight(120)
        box.addWidget(self.detail_area)
        self.box.addWidget(frame)
        self.find.textChanged.connect(self._filter)
        self.kind.currentTextChanged.connect(self._filter)
        self.table.chosen.connect(self._read)

    def search_box(self) -> QLineEdit:
        return self.find

    def _read(self, row: Any) -> None:
        self.detail.setText("Choose a line to read all of it." if row is None else f"{row[0][0]}  \u00b7  {row[1][0]}\n{row[2][0]}")
        self.detail.setObjectName("muted" if row is None else "")
        self.detail.style().polish(self.detail)

    def _filter(self, _text: str = "") -> None:
        kind = self.kind.currentText()
        self.table.filter.look_for(self.find.text(), None if kind == self.ALL else (1, kind))
        self._count()

    def _count(self) -> None:
        total, shown = len(self.table.source.rows), self.table.filter.rowCount()
        self.say_lead("Nothing has been written down yet." if not total else f"The latest {total} entries" if shown == total
                      else f"{shown} of the latest {total} entries match" if shown else "Nothing matches. Clear the search to see everything.")
        self.save.setEnabled(shown > 0)

    def show_snapshot(self, snapshot: dict) -> None:
        if "activity" not in snapshot:
            return
        rows = model.activity(snapshot["activity"])
        kinds = sorted({row[1][0] for row in rows if row[1][0]})
        if self.changed("kinds", kinds):
            chosen = self.kind.currentText()
            self.kind.blockSignals(True)
            self.kind.clear()
            self.kind.addItems([self.ALL, *kinds] if chosen in (self.ALL, *kinds) else [self.ALL, chosen, *kinds])
            self.kind.setCurrentText(chosen)
            self.kind.blockSignals(False)
        self.table.fill(rows)
        self._count()


# ------------------------------------------------------------------------------------------- Performance


class Performance(Page):
    name = "Performance"
    lead = "How Meowth has done next to the S&P 500, counted from its own books."

    def build(self) -> None:
        inner = QWidget()
        body = QVBoxLayout(inner)
        body.setContentsMargins(0, 0, SPACE // 2, 0)
        body.setSpacing(2 * SPACE)
        row = QHBoxLayout()
        self.long, self.core = False, 0.0
        self.views = QButtonGroup(self)
        for text, long in (("Your account", False), ("Long history", True)):
            made = button(text, lambda chosen=long: self.view(chosen), "range")
            made.setCheckable(True)
            made.setChecked(not long)
            self.views.addButton(made)
            row.addWidget(made)
        row.addStretch(1)
        body.addLayout(row)
        row = QHBoxLayout()
        self.core_label = label("Always in the S&P 500:", "small")
        row.addWidget(self.core_label)
        self.cores = QButtonGroup(self)
        for core in history.CORES:
            made = button(f"{core:.0%}", lambda chosen=core: self.view(True, chosen), "range")
            made.setCheckable(True)
            made.setChecked(core == 0.0)
            made.setAccessibleName(f"Replay with {core:.0%} always in the S&P 500")
            self.cores.addButton(made)
            row.addWidget(made)
        row.addStretch(1)
        body.addLayout(row)
        self.strip = QGridLayout()
        self.strip.setHorizontalSpacing(3 * SPACE)
        self.strip.setVerticalSpacing(SPACE)
        self.cells: list[tuple[QWidget, QLabel, QLabel]] = []
        for _number in range(4):
            cell = QWidget()
            box = QVBoxLayout(cell)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(1)
            name, value = label("", "small"), label("", "figure", select=True)
            box.addWidget(name)
            box.addWidget(value)
            self.cells.append((cell, name, value))
        body.addLayout(self.strip)
        self.words = label("", "muted", wrap=True, select=True)
        body.addWidget(self.words)
        frame, box = card()
        head = QHBoxLayout()
        self.legend = label("\u2501  Meowth", "small")
        for made, colour in ((self.legend, "live"), (label("\u2505  S&P 500", "small"), "practice")):
            tone(made, colour)
            head.addWidget(made)
            head.addSpacing(SPACE)
        head.addStretch(1)
        box.addLayout(head)
        self.chart = Chart(shares=True)
        self.chart.setMinimumHeight(220)
        box.addWidget(self.chart)
        body.addWidget(frame, 3)
        self.chart_card = frame
        self.months = Table("Growth by month", record.MONTH_COLUMNS, (200, 130, 130, 150), 0, right=(1, 2, 3), toned=(1, 2, 3))
        self.months.sort_by(0, True)
        self.months.setMinimumHeight(180)
        body.addWidget(self.months, 2)
        self.years = Table("Growth by year", history.YEAR_COLUMNS, (200, 130, 130, 150), 0, right=(1, 2, 3), toned=(1, 2, 3))
        self.years.sort_by(0, True)
        self.years.setMinimumHeight(180)
        body.addWidget(self.years, 2)
        self.asked_others = False
        self.other_title = label("Would other settings have changed the result?", "strong", wrap=True)
        self.other_words = label("", "muted", wrap=True, select=True)
        self.others = Table("The rule with other settings", history.OTHER_COLUMNS, (170, 130, 130, 110, 130, 130), 0,
                            right=(1, 2, 3, 4, 5), toned=(4, 5))
        self.others.sort_by(0, False)
        self.others.setMinimumHeight(220)
        body.addWidget(self.other_title)
        body.addWidget(self.other_words)
        body.addWidget(self.others, 2)
        self.share_title = label("What would a fixed share in the S&P 500 have changed?", "strong", wrap=True)
        self.share_words = label("", "muted", wrap=True, select=True)
        self.shares = Table("The rule with a fixed share in the S&P 500", history.SHARE_COLUMNS, (210, 120, 110, 180, 170), 0,
                            right=(1, 2, 3, 4))
        self.shares.sort_by(0, False)
        self.shares.setMinimumHeight(210)
        body.addWidget(self.share_title)
        body.addWidget(self.share_words)
        body.addWidget(self.shares, 2)
        self.fill = QWidget()
        body.addWidget(self.fill, 1)
        self.save = button("Save trades as CSV...", lambda: self.desk.save_csv(
            "Meowth trades", record.TRADE_COLUMNS, record.trade_rows(self.desk.entries)))
        self.top.addWidget(self.save, 0, Qt.AlignmentFlag.AlignTop)
        self.box.addWidget(scrolled(inner), 1)
        self._arrange()

    def view(self, long: bool, core: float | None = None) -> None:
        """The account's own record, or the rule over many years."""
        self.long, self.core = long, self.core if core is None else core
        self.views.buttons()[int(long)].setChecked(True)
        self.cores.buttons()[history.CORES.index(self.core)].setChecked(True)
        self.show_snapshot(self.desk.snapshot)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._arrange()

    def scale_to(self, scale: float) -> None:
        super().scale_to(scale)
        self.chart.scale = scale
        self._arrange()

    def _arrange(self) -> None:
        across = 2 if self.width() < 920 * self.desk.scale else 4
        if self.changed("across", across):
            for number, (cell, _n, _v) in enumerate(self.cells):
                self.strip.removeWidget(cell)
                self.strip.addWidget(cell, number // across, number % across)
            for column in range(4):
                self.strip.setColumnStretch(column, 1 if column < across else 0)

    def show_snapshot(self, snapshot: dict) -> None:
        for made in (self.core_label, *self.cores.buttons(), self.years, self.other_title, self.other_words, self.others,
                     self.share_title, self.share_words, self.shares):
            made.setVisible(self.long)
        self.save.setVisible(not self.long)
        self.say_lead("What the rule would have done since 2004, next to the S&P 500." if self.long else self.lead)
        if self.long:
            self._show_long(snapshot.get("state") or {})
            return
        equity, benchmark = self.desk.books
        entries = self.desk.entries
        self.save.setEnabled(bool(record.trades(entries)))
        if not self.changed("input", ("account", len(equity), equity[-1:], benchmark[-1:], self.desk.no_books, None if entries is None else (len(entries), entries[-1:]))):
            return
        if entries is None and self.desk.no_books:
            done, words = record.Record(), self.desk.no_books
        else:
            done = record.work_out(equity, benchmark, entries)
            words = record.verdict(done) if snapshot.get("ok") or equity else "Your record shows once this window has reached Meowth. Long history works now."
        self.words.setText(words)
        figures = record.tiles(done)
        self._tiles(figures)
        for part in (self.chart_card, self.months):
            part.setVisible(bool(figures))
        self.fill.setVisible(not figures)
        self.legend.setText("\u2501  Meowth")
        self.chart.me, self.chart.shares = "Meowth", True
        self.chart.show_series(done.mine, done.market)
        self.months.fill(record.month_rows(done))

    def _show_others(self) -> None:
        """Worked out once, on a worker thread: twenty replays take seconds."""
        if self.asked_others:
            return
        self.asked_others = True

        def done(answer: tuple[history.Others, tuple[history.Share, ...]]) -> None:
            found, shares = answer
            self.other_words.setText(history.other_words(found))
            self.others.fill(history.other_rows(found))
            self.share_words.setText(history.share_words(shares, found.middle))
            self.shares.fill(history.share_rows(shares))

        self.other_words.setText("Working it out, a few seconds...")
        self.desk._work("others", lambda: (history.others(), history.shares()), done, changes=False,
                        failed=lambda _text: self.other_words.setText("This could not be worked out. The rest of the page is not affected."))

    def _show_long(self, state: dict) -> None:
        self._show_others()
        own = state.get("core_weight")
        own = float(own) if isinstance(own, (int, float)) and not isinstance(own, bool) else None
        if not self.changed("input", ("long", self.core, own)):
            return
        done = history.replay(self.core)
        self.words.setText(history.words(done, own))
        self._tiles(history.tiles(done))
        self.months.hide()
        self.fill.hide()
        self.chart_card.show()
        self.legend.setText("\u2501  The rule, from $100")
        self.chart.me, self.chart.shares = "The rule", False
        self.chart.show_series(done.rule, done.market)
        self.years.fill(history.year_rows(done))

    def _tiles(self, figures: list[tuple[str, str, str]]) -> None:
        for number, (cell, name, value) in enumerate(self.cells):
            cell.setVisible(number < len(figures))
            if number < len(figures):
                text, shown, colour = figures[number]
                name.setText(text)
                value.setText(shown)
                value.setAccessibleName(f"{text}: {shown}")
                tone(value, colour)


# ------------------------------------------------------------------------------------------- Reports


class Reports(Page):
    name = "Reports"
    lead = "What came in, what went out and what it earned, for the days you choose."

    def build(self) -> None:
        self.monthly = False
        row = QHBoxLayout()
        self.views = QButtonGroup(self)
        for text, monthly in (("Any days", False), ("Statements", True)):
            made = button(text, lambda chosen=monthly: self.view(chosen), "range")
            made.setCheckable(True)
            made.setChecked(not monthly)
            self.views.addButton(made)
            row.addWidget(made)
        row.addStretch(1)
        self.box.addLayout(row)
        self.days = QWidget()
        row = QHBoxLayout(self.days)
        row.setContentsMargins(0, 0, 0, 0)
        self.period = QComboBox()
        self.period.addItems(model.PERIODS)
        self.period.setAccessibleName("Period")
        self.start, self.end = QDateEdit(), QDateEdit()
        for box, name in ((self.start, "First day"), (self.end, "Last day")):
            box.setCalendarPopup(True)
            box.setDisplayFormat("ddd MMM d, yyyy")
            box.setMaximumDate(QDate.currentDate())
            box.setAccessibleName(name)
            box.setMinimumWidth(150)
        self.make = button("Show", self._ask, "primary")
        row.addWidget(self.period)
        row.addWidget(self.start)
        row.addWidget(label("to", "muted"))
        row.addWidget(self.end)
        row.addWidget(self.make)
        row.addStretch(1)
        self.box.addWidget(self.days)
        self.problem = label("", "", wrap=True)
        tone(self.problem, "bad")
        self.problem.hide()
        self.box.addWidget(self.problem)
        frame, box = card()
        self.heading = label("", "strong")
        box.addWidget(self.heading)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(4 * SPACE)
        self.grid.setVerticalSpacing(SPACE)
        self.grid.setColumnStretch(2, 1)
        box.addLayout(self.grid)
        self.foot = label("Deposits and withdrawals are your own money moving; they never count as income.", "small", wrap=True)
        box.addWidget(self.foot)
        self.result = frame
        frame.setMaximumWidth(620)
        frame.hide()
        self.box.addWidget(frame)
        self.paper = QWidget()
        inner = QVBoxLayout(self.paper)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(SPACE + 4)
        row = QHBoxLayout()
        self.month = QComboBox()
        self.month.setAccessibleName("Month or year")
        self.month.setMinimumWidth(170)
        self.month.currentIndexChanged.connect(lambda _n: self._write())
        self.save = button("Save as PDF...", self._save, "primary")
        row.addWidget(self.month)
        row.addWidget(self.save)
        row.addStretch(1)
        inner.addLayout(row)
        self.sheet = QTextBrowser()
        self.sheet.setAccessibleName("Monthly statement")
        self.sheet.setOpenLinks(False)
        self.sheet.setMaximumWidth(820)
        self.sheet.document().setDocumentMargin(2 * SPACE)
        self.sheet.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner.addWidget(self.sheet, 1)
        self.paper.hide()
        self.box.addWidget(self.paper, 1)
        self.fill = QWidget()
        self.box.addWidget(self.fill, 1)
        self.period.currentTextChanged.connect(self._period)
        self._period(self.period.currentText())
        self._fresh = True

    def view(self, monthly: bool) -> None:
        self.monthly = monthly
        self.views.buttons()[int(monthly)].setChecked(True)
        self.say_lead("One month or one year on one page, to read or to keep." if monthly else self.lead)
        self.days.setVisible(not monthly)
        self.problem.hide()
        self.result.hide()
        self.paper.setVisible(monthly)
        self.fill.setVisible(not monthly)
        if monthly:
            self.show_snapshot(self.desk.snapshot)
        elif self.make.isEnabled():
            self._ask()

    def scale_to(self, scale: float) -> None:
        super().scale_to(scale)
        self.sheet.document().setDefaultFont(font("body", scale))

    def _statement(self) -> statement.Statement | None:
        month = self.month.currentData()
        if not month or self.desk.entries is None:
            return None
        return statement.make(month, *self.desk.books, self.desk.entries, str((self.desk.snapshot.get("state") or {}).get("mode") or ""))

    def _write(self) -> None:
        made = self._statement()
        self.save.setEnabled(made is not None)
        if made is None:
            self.sheet.setPlainText(self.desk.no_books or "The first statement appears after the first daily value.")
            return
        self.sheet.setHtml(statement.as_html(made, INK["text"], INK["muted"], INK["accent"]))

    def _save(self) -> None:
        made = self._statement()
        if made is not None:
            self.desk.save_pdf(f"Meowth statement {made.month}", made.title, statement.as_html(made))

    def _period(self, name: str) -> None:
        pick = name == "Pick dates"
        for box in (self.start, self.end):
            box.setMaximumDate(QDate.currentDate())
            box.setEnabled(pick)
        if not pick:
            first, last = model.period(name, date.today())
            self.start.setDate(QDate(first.year, first.month, first.day))
            self.end.setDate(QDate(last.year, last.month, last.day))
            if getattr(self, "_fresh", False) and self.isVisible():
                self._ask()

    def dates(self) -> tuple[date, date]:
        return self.start.date().toPython(), self.end.date().toPython()

    def _ask(self) -> None:
        first, last = self.dates()
        if first > last:
            self.fail("The first day is after the last day. Swap them and press Show again.")
            return
        self.desk.ask_report(first, last)

    def fail(self, text: str) -> None:
        if self.monthly:
            return
        self.problem.setText(text)
        self.problem.show()
        self.result.hide()

    def answer(self, first: date, last: date, summary: dict) -> None:
        if self.monthly:
            return
        self.problem.hide()
        one = first == last
        self.heading.setText(model.day_words(first, True) + ("" if one else f" to {model.day_words(last, True)}"))
        clear(self.grid)
        for number, (name, value, colour) in enumerate(model.report_rows(summary)):
            part = name.startswith("from ")
            self.grid.addWidget(label(("    " if part else "") + name, "muted"), number, 0)
            shown = label(value, "" if part else "strong", select=True)
            shown.setAlignment(Qt.AlignmentFlag.AlignRight)
            tone(shown, colour)
            self.grid.addWidget(shown, number, 1)
        self.result.show()

    def showEvent(self, event: Any) -> None:  # noqa: N802
        super().showEvent(event)
        if self._fresh and not self.monthly and not self.result.isVisible() and self.make.isEnabled():
            self._ask()

    def show_snapshot(self, snapshot: dict) -> None:
        self.make.setEnabled(bool(snapshot.get("ok")) and "report" not in self.desk.busy)
        equity, benchmark = self.desk.books
        entries = self.desk.entries
        state = snapshot.get("state") or {}
        if not self.monthly or not self.changed("statement", (len(equity), equity[-1:], benchmark[-1:], state.get("mode"), self.desk.no_books,
                                                              None if entries is None else (len(entries), entries[-1:]))):
            return
        chosen, names = self.month.currentData(), statement.periods(equity)
        self.month.blockSignals(True)
        self.month.clear()
        for name in names:
            self.month.addItem(statement.name_of(name)[:1].upper() + statement.name_of(name)[1:], name)
        self.month.setCurrentIndex(max(0, self.month.findData(chosen)))
        self.month.blockSignals(False)
        self._write()


# ------------------------------------------------------------------------------------------- News


class News(Page):
    name = "News"
    lead = "Headlines that may matter for what Meowth holds. Reading only: news never changes how Meowth trades."

    def build(self) -> None:
        self.check = button("Check now", self.desk.check_news)
        self.top.addWidget(self.check, 0, Qt.AlignmentFlag.AlignTop)
        self.columns = QHBoxLayout()
        self.columns.setSpacing(2 * SPACE)
        inner = QWidget()
        self.items = QVBoxLayout(inner)
        self.items.setContentsMargins(0, 0, SPACE // 2, 0)
        self.items.setSpacing(2 * SPACE)
        self.columns.addWidget(scrolled(inner), 1)
        side = QWidget()
        cards = QVBoxLayout(side)
        cards.setContentsMargins(0, 0, SPACE // 2, 0)
        cards.setSpacing(SPACE + 4)
        self.cards: dict[str, QLabel] = {}
        for key, title in (("suggestion", "What it suggests"), ("upcoming", "Coming up, in your time"),
                           ("guard", "Event guard"), ("sources", "Sources")):
            frame, box = card()
            box.addWidget(label(title, "strong"))
            self.cards[key] = label("", "muted", wrap=True, select=True)
            box.addWidget(self.cards[key])
            if key == "guard":
                box.addWidget(label(classic.GUARD_RESEARCH.replace("_", "_\u200b"), "small", wrap=True))
                self.guard = button("Switch the Event guard on...", self.desk.toggle_guard)
                box.addSpacing(4)
                box.addWidget(self.guard, 0, Qt.AlignmentFlag.AlignLeft)
            cards.addWidget(frame)
        cards.addStretch(1)
        self.side = scrolled(side)
        self.columns.addWidget(self.side)
        self.box.addLayout(self.columns, 1)
        self.scale_to(self.desk.scale)

    def scale_to(self, scale: float) -> None:
        super().scale_to(scale)
        self._arrange()

    def _arrange(self) -> None:
        self.side.setFixedWidth(int((330 if self.width() > 760 * self.desk.scale else 256) * self.desk.scale))

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._arrange()

    def show_snapshot(self, snapshot: dict) -> None:
        self.check.setEnabled("news" not in self.desk.busy)
        self.check.setText("Checking..." if "news" in self.desk.busy else "Check now")
        view = snapshot.get("news")
        lines = classic.news_lines(view)
        if self.changed("lines", lines):
            clear(self.items)
            if not lines:
                self.items.addWidget(label("No headlines yet. Meowth reads its news sources every 30 minutes while it runs, or press "
                                           "Check now.", "muted", wrap=True))
            for level, title, meta, link in lines:
                self.items.addWidget(self._item(level, title, meta, link))
            self.items.addStretch(1)
        words = classic.news_side_text(view)
        for key, shown in self.cards.items():
            shown.setText(words[key])
        self.guard.setText(words["guard_button"])

    def _item(self, level: str, title: str, meta: str, link: str) -> QWidget:
        holder = QWidget()
        box = QVBoxLayout(holder)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(3)
        head = label({"high": "Matters for you", "medium": "Worth knowing"}.get(level, "Background"), "small")
        tone(head, {"high": "live", "medium": "practice"}.get(level, "info"))
        box.addWidget(head)
        words = label(title, "strong", wrap=True, select=True)
        box.addWidget(words)
        box.addWidget(label(meta, "small", wrap=True))
        if link.startswith(("https://", "http://")):
            open_it = button("Read it in your browser", lambda: self.desk.open_link(link), "link", link)
            open_it.setAccessibleName(f"Read in your browser: {title}")
            tone(open_it, "practice")
            box.addWidget(open_it, 0, Qt.AlignmentFlag.AlignLeft)
        return holder


# ------------------------------------------------------------------------------------------- Money


class Money(Page):
    name = "Money"
    lead = ("How much of the money in its own account each bot may use. A bot follows this only when its own settings say to use "
            "buying power, and every other limit stays.")
    MOST = 10_000_000.0

    def build(self) -> None:
        inner = QWidget()
        body = QVBoxLayout(inner)
        body.setContentsMargins(0, 0, SPACE // 2, 0)
        body.setSpacing(2 * SPACE)
        frame, box = card()
        frame.setMaximumWidth(820)
        box.setSpacing(SPACE)
        self.own = QRadioButton("Each bot may use all the money in its own account")
        self.pool = QRadioButton("Split one pool between them")
        for made in (self.own, self.pool):
            box.addWidget(made)
        mix = QHBoxLayout()
        mix.setContentsMargins(28, 0, 0, 0)
        self.mix = QSlider(Qt.Orientation.Horizontal)
        self.mix.setRange(0, 100)
        self.mix.setPageStep(5)
        self.mix.setAccessibleName("Meowth's share of the pool in percent")
        self.mix_words = label("", "strong")
        self.mix_words.setMinimumWidth(190)
        mix.addWidget(self.mix, 1)
        mix.addWidget(self.mix_words)
        box.addLayout(mix)
        box.addSpacing(SPACE)
        grid = QGridLayout()
        grid.setHorizontalSpacing(2 * SPACE)
        self.limits: dict[str, tuple[QCheckBox, QDoubleSpinBox]] = {}
        for number, agent in enumerate(("Meowth", "Zapp")):
            tick = QCheckBox(f"Never let {agent} use more than")
            amount = QDoubleSpinBox()
            amount.setRange(0.0, self.MOST)
            amount.setDecimals(2)
            amount.setSingleStep(100.0)
            amount.setGroupSeparatorShown(True)
            amount.setPrefix("$")
            amount.setMinimumWidth(170)
            amount.setAccessibleName(f"The most {agent} may use, in dollars")
            grid.addWidget(tick, number, 0)
            grid.addWidget(amount, number, 1)
            tick.toggled.connect(self._touched)
            amount.valueChanged.connect(self._touched)
            self.limits[agent] = (tick, amount)
        grid.setColumnStretch(2, 1)
        box.addLayout(grid)
        box.addSpacing(SPACE)
        row = QHBoxLayout()
        self.save = button("Save...", self.desk.save_money, "primary")
        self.undo = button("Undo changes", self.reload)
        self.state = label("", "muted", wrap=True)
        row.addWidget(self.save)
        row.addWidget(self.undo)
        row.addWidget(self.state, 1)
        box.addLayout(row)
        body.addWidget(frame)
        self.table = Table("Each bot's money", ("Bot", "Share", "Ceiling", "In its account", "Limit now", "Last live report"),
                           (100, 80, 160, 150, 200, 140), 0, right=(1, 2, 3, 4, 5))
        self.table.sort_by(0, False)
        self.table.setMinimumHeight(150)
        self.table.setMaximumHeight(200)
        body.addWidget(self.table)
        frame, box = card()
        frame.setMaximumWidth(820)
        box.addWidget(label("Shared chat money today", "strong"))
        self.chat = label("", "", wrap=True)
        box.addWidget(self.chat)
        self.chat_bar = QProgressBar()
        self.chat_bar.setObjectName("cyan")
        self.chat_bar.setTextVisible(False)
        self.chat_bar.setRange(0, 1000)
        self.chat_bar.setAccessibleName("Share of today's chat budget used")
        box.addWidget(self.chat_bar)
        self.chat_people = label("", "muted", wrap=True)
        box.addWidget(self.chat_people)
        box.addWidget(label("The bots may talk to each other and to you until the day's amount is used up; then they stay quiet until "
                            "midnight. Safety words such as !stop always work.", "small", wrap=True))
        body.addWidget(frame)
        body.addStretch(1)
        self.box.addWidget(scrolled(inner), 1)
        self.own.toggled.connect(self._touched)
        self.mix.valueChanged.connect(self._touched)
        self._loading, self._saved, self._view = False, None, None
        self._touched()

    def values(self) -> tuple[str, int, float | None, float | None]:
        """(basis, Meowth's percent, Meowth's ceiling, Zapp's ceiling) as the page shows them."""
        ceilings = [round(amount.value(), 2) if tick.isChecked() else None for tick, amount in self.limits.values()]
        return classic.OWN_ACCOUNT if self.own.isChecked() else classic.SHARED_POOL, self.mix.value(), ceilings[0], ceilings[1]

    @staticmethod
    def stored(view: dict) -> tuple[str, int, float | None, float | None]:
        agents = view.get("agents") or {}

        def ceiling(agent: str) -> float | None:
            value = (agents.get(agent) or {}).get("ceiling_usd")
            return None if value is None else round(classic._num(value), 2)

        share = classic._num((agents.get("Meowth") or {}).get("share"), 0.7)
        basis = classic.SHARED_POOL if view.get("basis") == classic.SHARED_POOL else classic.OWN_ACCOUNT
        return basis, min(100, max(0, round(share * 100))), ceiling("Meowth"), ceiling("Zapp")

    @property
    def dirty(self) -> bool:
        return self._saved is not None and self.values() != self._saved

    def reload(self) -> None:
        if self._view is None:
            return
        self._loading = True
        basis, mix, *ceilings = self.stored(self._view)
        (self.own if basis == classic.OWN_ACCOUNT else self.pool).setChecked(True)
        self.mix.setValue(mix)
        for (tick, amount), ceiling in zip(self.limits.values(), ceilings):
            tick.setChecked(ceiling is not None)
            amount.setValue(ceiling if ceiling is not None else 1000.0)
        self._loading = False
        self._saved = self.values()
        self._touched()

    def _touched(self, *_a: Any) -> None:
        if getattr(self, "_loading", True):
            return
        split = self.pool.isChecked()
        self.mix.setEnabled(split)
        self.mix_words.setText(f"Meowth {self.mix.value()}%, Zapp {100 - self.mix.value()}%" if split else "")
        for tick, amount in self.limits.values():
            amount.setEnabled(tick.isChecked())
        self.save.setEnabled(self.dirty)
        self.undo.setVisible(self.dirty)
        self.state.setText("Not saved yet." if self.dirty else "" if self._saved is not None else
                           "The saved shares could not be read, so nothing can be changed here now.")

    def show_snapshot(self, snapshot: dict) -> None:
        view = snapshot.get("allocation")
        if view is not None:
            clean = not self.dirty
            moved = self._view is None or self.stored(view) != self.stored(self._view)
            self._view = view
            if moved and clean:
                self.reload()
            elif moved:
                self.state.setText("Not saved yet. The saved values changed meanwhile; Undo changes shows them.")
        self.table.fill([tuple((cell, cell) for cell in row) for row in classic.money_rows(view)])
        text, share, people = classic.budget_text(snapshot.get("budget"))
        self.chat.setText(text)
        self.chat_bar.setValue(int(share * 1000))
        self.chat_bar.setVisible(share > 0)
        self.chat_people.setText(",  ".join(f"{agent} {amount}" for agent, amount in people))
        self.chat_people.setVisible(bool(people))


BUILD = (Overview, Holdings, Plan, Approvals, Activity, Performance, Reports, News, Money)
