"""The shared parts of the window: labels, cards, tables that keep their place, the chart, short notices."""

from __future__ import annotations

from datetime import date
from typing import Any, Callable

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPointF, QRectF, QSortFilterProxyModel, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFontMetricsF, QGuiApplication, QKeySequence, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton, QSizePolicy, QStyledItemDelegate, QTableView, QVBoxLayout,
    QWidget,
)

from ..util import money
from . import model
from .theme import INK, SPACE, TONES, WASH, font


def label(text: str = "", kind: str = "", wrap: bool = False, select: bool = False) -> QLabel:
    made = QLabel(text)
    made.setTextFormat(Qt.TextFormat.PlainText)  # headlines and messages come from outside: never read as markup
    if kind:
        made.setObjectName(kind)
    made.setWordWrap(wrap)
    if select:
        made.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return made


def tone(widget: QLabel, name: str) -> None:
    colour = TONES.get(name, INK["text"])
    if widget.property("tone") != name:
        widget.setProperty("tone", name)
        widget.setStyleSheet(f"color: {colour};")


def button(text: str, press: Callable[[], Any], kind: str = "", tip: str = "") -> QPushButton:
    made = QPushButton(text)
    if kind:
        made.setObjectName(kind)
    made.setCursor(Qt.CursorShape.PointingHandCursor)
    made.clicked.connect(lambda _checked=False: press())
    if tip:
        made.setToolTip(tip)
    made.setAutoDefault(False)
    return made


def card(margin: int = 2 * SPACE) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("card")
    box = QVBoxLayout(frame)
    box.setContentsMargins(margin, margin - 2, margin, margin - 2)
    box.setSpacing(SPACE // 2)
    return frame, box


def clear(layout: Any) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout() is not None:
            clear(item.layout())


class Pill(QLabel):
    """A short state label: always words, the colour only supports them."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("pill")
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    def say(self, text: str, name: str) -> None:
        self.setText(text)
        self.setAccessibleName(f"State: {text}")
        self.setStyleSheet(f"background: {WASH.get(name, INK['raised'])}; color: {TONES.get(name, INK['text'])};")


class NeedRow(QFrame):
    """One thing that wants the owner, with its one button."""

    pressed = Signal(str)

    def __init__(self, need: model.Need, headline: str = "") -> None:
        super().__init__()
        self.setObjectName("need")
        colour = TONES[need.level]
        self.setStyleSheet(f"#need {{ background: {WASH[need.level]}; border: 0; border-left: 3px solid {colour}; border-radius: 4px; }}")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 12, 10)
        words = QVBoxLayout()
        words.setSpacing(2)
        head = label(need.title, "strong", wrap=True)
        said = need.title == headline and bool(need.detail)  # the page's own title says it already
        words.addWidget(head)
        if said:
            head.hide()
        if need.detail:
            words.addWidget(label(need.detail.strip(), "" if said else "muted", wrap=True, select=True))
        row.addLayout(words, 1)
        self.button: QPushButton | None = None
        if need.action:
            self.button = button(need.button, lambda: self.pressed.emit(need.action), "primary" if need.action == "start" else "")
            row.addWidget(self.button, 0, Qt.AlignmentFlag.AlignVCenter)


# ------------------------------------------------------------------------------------------- tables


class Rows(QAbstractTableModel):
    """(shown, sort key) cells. A refresh with the same rows changes cells in place."""

    SORT = Qt.ItemDataRole.UserRole

    def __init__(self, columns: tuple[str, ...], right: tuple[int, ...] = (), toned: tuple[int, ...] = ()) -> None:
        super().__init__()
        self.columns, self.right, self.toned = columns, set(right), set(toned)
        self.rows: list[tuple[model.Cell, ...]] = []

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008, N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008, N802
        return 0 if parent.isValid() else len(self.columns)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        shown, key = self.rows[index.row()][index.column()]
        if role == Qt.ItemDataRole.DisplayRole:
            return shown
        if role == self.SORT:
            return key
        if role == Qt.ItemDataRole.ToolTipRole:
            return shown if len(shown) > 40 else None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            side = Qt.AlignmentFlag.AlignRight if index.column() in self.right else Qt.AlignmentFlag.AlignLeft
            return int(side | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ForegroundRole and index.column() in self.toned:
            if isinstance(key, float) and abs(key) > 0.0004 and any(c.isdigit() for c in shown):  # "too new" is no loss
                return QColor(INK["good"] if key > 0 else INK["bad"])
        return None

    def headerData(self, section: int, way: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> Any:  # noqa: N802
        if way == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.columns[section]
        if way == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.TextAlignmentRole:
            side = Qt.AlignmentFlag.AlignRight if section in self.right else Qt.AlignmentFlag.AlignLeft
            return int(side | Qt.AlignmentFlag.AlignVCenter)
        return None


class Filter(QSortFilterProxyModel):
    """Every word typed must appear somewhere in the row; `only` limits one column to one value."""

    def __init__(self) -> None:
        super().__init__()
        self.words: list[str] = []
        self.only: tuple[int, str] | None = None
        self.setSortRole(Rows.SORT)
        self.setDynamicSortFilter(True)

    def look_for(self, text: str, only: tuple[int, str] | None = None) -> None:
        self.beginFilterChange()
        self.words, self.only = text.casefold().split(), only
        self.endFilterChange()

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:  # noqa: N802
        cells = self.sourceModel().rows[row]
        if self.only is not None and cells[self.only[0]][0] != self.only[1]:
            return False
        text = " ".join(shown for shown, _key in cells).casefold()
        return all(word in text for word in self.words)

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:  # noqa: N802
        a, b = left.data(Rows.SORT), right.data(Rows.SORT)
        try:
            return a < b
        except TypeError:
            return str(a) < str(b)


class KeepColour(QStyledItemDelegate):
    """A gain stays cyan and a loss stays red in the chosen row too."""

    def initStyleOption(self, option: Any, index: QModelIndex) -> None:  # noqa: N802
        super().initStyleOption(option, index)
        colour = index.data(Qt.ItemDataRole.ForegroundRole)
        if colour is not None:
            option.palette.setBrush(QPalette.ColorRole.HighlightedText, colour)


class Table(QTableView):
    """A sortable list that keeps the chosen row, the scroll position and the order through every refresh."""

    chosen = Signal(object)

    def __init__(self, name: str, columns: tuple[str, ...], widths: tuple[int, ...], stretch: int, right: tuple[int, ...] = (),
                 toned: tuple[int, ...] = (), key: tuple[int, ...] = (0,)) -> None:
        super().__init__()
        self.key_columns, self.widths, self.stretch, self.scale = key, widths, stretch, 1.0
        self.source = Rows(columns, right, toned)
        self.filter = Filter()
        self.filter.setSourceModel(self.source)
        self.setModel(self.filter)
        self.setItemDelegate(KeepColour(self))
        self.setAccessibleName(name)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTabKeyNavigation(False)  # Tab leaves the table; the arrow keys move inside it
        self.verticalHeader().hide()
        self.setSortingEnabled(True)
        self.horizontalHeader().setHighlightSections(False)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.horizontalHeader().setMinimumSectionSize(56)
        self.scale_to(1.0)
        copy = QAction("Copy row", self)
        copy.setShortcut(QKeySequence.StandardKey.Copy)
        copy.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        copy.triggered.connect(self.copy_row)
        self.addAction(copy)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.selectionModel().selectionChanged.connect(lambda *_a: self.chosen.emit(self.current_row()))

    def scale_to(self, scale: float) -> None:
        self.scale = scale
        self.verticalHeader().setDefaultSectionSize(int(32 * scale))
        self.fit()

    def fit(self) -> None:
        """Roomy columns when they fit; otherwise as narrow as their words allow, and sideways scrolling only after that."""
        room = self.viewport().width()
        wide = [int(width * self.scale) for width in self.widths]
        if sum(wide) > room:
            header = self.horizontalHeader()
            wide = [min(w, max(header.sectionSizeHint(n), self.sizeHintForColumn(n) + 8)) for n, w in enumerate(wide)]
        rest = room - sum(w for n, w in enumerate(wide) if n != self.stretch)
        wide[self.stretch] = max(wide[self.stretch], rest)
        for column, width in enumerate(wide):
            self.setColumnWidth(column, width)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.fit()

    def sort_by(self, column: int, descending: bool) -> None:
        self.sortByColumn(column, Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder)

    def current_row(self) -> tuple[model.Cell, ...] | None:
        chosen = self.selectionModel().selectedRows()
        return self.source.rows[self.filter.mapToSource(chosen[0]).row()] if chosen else None

    def _key(self, row: tuple[model.Cell, ...]) -> tuple:
        return tuple(row[column] for column in self.key_columns)

    def fill(self, rows: list[tuple[model.Cell, ...]]) -> None:
        if rows == self.source.rows:
            return
        old = self.source.rows
        if [self._key(r) for r in old] == [self._key(r) for r in rows]:
            self.source.rows = rows
            if rows:
                last = self.source.index(len(rows) - 1, len(self.source.columns) - 1)
                self.source.dataChanged.emit(self.source.index(0, 0), last)
            return
        chosen, place = self.current_row(), self.verticalScrollBar().value()
        self.source.beginResetModel()
        self.source.rows = rows
        self.source.endResetModel()
        self.fit()
        if chosen is not None:
            wanted = self._key(chosen)
            for number, row in enumerate(rows):
                if self._key(row) == wanted:
                    self.selectRow(self.filter.mapFromSource(self.source.index(number, 0)).row())
                    break
        self.verticalScrollBar().setValue(place)

    def shown_rows(self) -> list[tuple[model.Cell, ...]]:
        """What the owner sees: filtered and in the order on the screen."""
        return [self.source.rows[self.filter.mapToSource(self.filter.index(n, 0)).row()] for n in range(self.filter.rowCount())]

    def copy_row(self) -> None:
        row = self.current_row()
        if row is not None:
            QGuiApplication.clipboard().setText("\t".join(shown for shown, _key in row))


# ------------------------------------------------------------------------------------------- the chart


class Chart(QWidget):
    """Account value against the same deposits in the S&P 500. Point at it, or use the arrow keys, for one day."""

    def __init__(self, shares: bool = False) -> None:
        super().__init__()
        self.mine: list[tuple[date, float]] = []
        self.theirs: list[tuple[date, float]] = []
        self.at: int | None = None
        self.scale = 1.0
        self.me = "Meowth"
        self.shares = shares  # True: growth in percent instead of dollars
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(170)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName("Growth in percent over time" if shares else "Account value over time")

    def words(self, value: float) -> str:
        return f"{value:+.1%}" if self.shares else money(value)

    def show_series(self, mine: list[tuple[date, float]], theirs: list[tuple[date, float]]) -> None:
        if (mine, theirs) == (self.mine, self.theirs):
            return
        self.mine, self.theirs, self.at = mine, theirs, None
        self._describe()
        self.update()

    def _describe(self) -> None:
        if len(self.mine) < 2:
            self.setAccessibleDescription("No chart yet: two days of history are needed.")
            return
        (first, start), (last, end) = self.mine[0], self.mine[-1]
        self.setAccessibleDescription(f"From {self.words(start)} on {model.day_words(first)} to {self.words(end)} on {model.day_words(last)}. "
                                      "Use the left and right arrow keys to read single days.")

    def _frame(self) -> QRectF:
        metrics = QFontMetricsF(font("small", self.scale))
        left = metrics.horizontalAdvance("$00,000") + 14
        return QRectF(left, 12, max(10.0, self.width() - left - 14), max(10.0, self.height() - 12 - metrics.height() - 12))

    def _place(self) -> tuple[QRectF, list[float], Callable[[date], float], Callable[[float], float]]:
        frame = self._frame()
        values = [v for _d, v in self.mine] + [v for _d, v in self.theirs]
        ticks = model.nice_ticks(min(values), max(values), 4 if self.height() > 220 else 3)
        low, high = ticks[0], ticks[-1]
        first = self.mine[0][0].toordinal()
        span = max(1, self.mine[-1][0].toordinal() - first)
        return (frame, ticks, lambda day: frame.left() + (day.toordinal() - first) / span * frame.width(),
                lambda value: frame.bottom() - (value - low) / (high - low) * frame.height())

    def paintEvent(self, _event: Any) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(font("small", self.scale))
        if self.hasFocus():
            painter.setPen(QPen(QColor(INK["cyan"]), 2))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 5, 5)
        if len(self.mine) < 2:
            painter.setPen(QColor(INK["muted"]))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "The chart starts once Meowth has two days of history.")
            return
        frame, ticks, x_of, y_of = self._place()
        metrics = QFontMetricsF(painter.font())
        decimals = 0 if ticks[-1] - ticks[0] >= 4 else 2
        for tick in ticks:
            y = round(y_of(tick)) + 0.5
            painter.setPen(QPen(QColor(INK["line"]), 1))
            painter.drawLine(QPointF(frame.left(), y), QPointF(frame.right(), y))
            painter.setPen(QColor(INK["muted"]))
            painter.drawText(QRectF(0, y - metrics.height() / 2, frame.left() - 8, metrics.height()),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._mark(tick, decimals))
        self._days(painter, frame, metrics, x_of)
        for series, colour, width in ((self.theirs, INK["cyan"], 1.5), (self.mine, INK["accent"], 2.4)):
            if len(series) < 2:
                continue
            path = QPainterPath(QPointF(x_of(series[0][0]), y_of(series[0][1])))
            for day, value in series[1:]:
                path.lineTo(x_of(day), y_of(value))
            pen = QPen(QColor(colour), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            if series is self.theirs:
                pen.setDashPattern([5, 3])  # told apart without colour too
            painter.setPen(pen)
            painter.drawPath(path)
        if self.at is not None and self.at < len(self.mine):
            self._reading(painter, frame, metrics, x_of, y_of)

    def _mark(self, tick: float, decimals: int) -> str:
        if self.shares:
            return "0%" if abs(tick) < 1e-9 else f"{tick * 100:+.4g}%"
        return f"${tick:,.{decimals}f}"

    def _days(self, painter: QPainter, frame: QRectF, metrics: QFontMetricsF, x_of: Callable[[date], float]) -> None:
        room = max(2, min(7, int(frame.width() // (metrics.horizontalAdvance("Sep 30") + 60))))
        count, right = len(self.mine), -1.0
        years = (self.mine[-1][0] - self.mine[0][0]).days > 800
        for step in range(room):
            day = self.mine[round(step * (count - 1) / (room - 1))][0]
            text = f"{day:%b %Y}" if years else f"{day:%b} {day.day}"
            wide = metrics.horizontalAdvance(text)
            left = min(max(frame.left(), x_of(day) - wide / 2), frame.right() - wide)
            if left <= right + 12:
                continue
            painter.drawText(QPointF(left, self.height() - metrics.descent() - 2), text)
            right = left + wide

    def _reading(self, painter: QPainter, frame: QRectF, metrics: QFontMetricsF, x_of: Any, y_of: Any) -> None:
        day, value = self.mine[min(self.at or 0, len(self.mine) - 1)]
        x = x_of(day)
        painter.setPen(QPen(QColor(INK["control"]), 1))
        painter.drawLine(QPointF(x, frame.top()), QPointF(x, frame.bottom()))
        lines = [(f"{day:%a} {model.day_words(day, True)}", INK["muted"]), (f"{self.me} {self.words(value)}", INK["accent"])]
        other = dict(self.theirs).get(day)
        if other is not None:
            lines.append((f"S&P 500 {self.words(other)}", INK["cyan"]))
        painter.setPen(QPen(QColor(INK["bg"]), 2))
        for series_value, colour in ((other, INK["cyan"]), (value, INK["accent"])):
            if series_value is not None:
                painter.setBrush(QColor(colour))
                painter.drawEllipse(QPointF(x, y_of(series_value)), 5, 5)
        wide = max(metrics.horizontalAdvance(text) for text, _c in lines) + 20
        tall = metrics.height() * len(lines) + 14
        left = x + 12 if x + 12 + wide < frame.right() else x - 12 - wide
        box = QRectF(left, frame.top() + 4, wide, tall)
        painter.setPen(QPen(QColor(INK["control"]), 1))
        painter.setBrush(QColor(INK["raised"]))
        painter.drawRoundedRect(box, 5, 5)
        for number, (text, colour) in enumerate(lines):
            painter.setPen(QColor(colour))
            painter.drawText(QPointF(box.left() + 10, box.top() + 7 + metrics.ascent() + number * metrics.height()), text)

    def _move(self, index: int | None) -> None:
        if index != self.at:
            self.at = index
            if index is not None:
                day, value = self.mine[index]
                self.setAccessibleDescription(f"{model.day_words(day)}: {self.words(value)}")
            self.update()

    def mouseMoveEvent(self, event: Any) -> None:  # noqa: N802
        if len(self.mine) > 1:
            _frame, _ticks, x_of, _y = self._place()
            x = event.position().x()
            self._move(min(range(len(self.mine)), key=lambda n: abs(x_of(self.mine[n][0]) - x)))

    def leaveEvent(self, _event: Any) -> None:  # noqa: N802
        self._move(None)

    def keyPressEvent(self, event: Any) -> None:  # noqa: N802
        steps = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}
        if event.key() in steps and len(self.mine) > 1:
            last = len(self.mine) - 1
            self._move(last if self.at is None else min(last, max(0, self.at + steps[event.key()])))
        elif event.key() == Qt.Key.Key_Escape and self.at is not None:
            self._move(None)
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event: Any) -> None:  # noqa: N802
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event: Any) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self._move(None)
        self.update()


class Notice(QLabel):
    """A short message at the bottom of the window about what just happened. Problems stay until replaced or clicked."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setAccessibleName("Message")
        self.hide()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def say(self, text: str, bad: bool = False) -> None:
        name = "bad" if bad else "good"
        self.setText(text + ("   (click to close)" if bad else ""))
        self.setAccessibleDescription(text)
        self.setStyleSheet(f"background: {INK['raised']}; color: {INK['text']}; border: 1px solid {TONES[name]}; border-radius: 6px; padding: 10px 14px;")
        self.place()
        self.show()
        self.raise_()
        self.timer.stop()
        if not bad:
            self.timer.start(max(5000, 70 * len(text)))

    def place(self) -> None:
        parent = self.parentWidget()
        wide = min(620, parent.width() - 32)
        self.setFixedWidth(wide)
        self.setFixedHeight(self.heightForWidth(wide))
        self.move((parent.width() - wide) // 2, parent.height() - self.height() - 16)

    def mousePressEvent(self, _event: Any) -> None:  # noqa: N802
        self.hide()
