"""One place for how the window looks: black ground, neon orange for Meowth and for action, cyan for the market.

Contrast on the black ground (WCAG asks 4.5 for text): text 18.9, muted 9.3, faint 6.3, orange 8.0, cyan 13.6,
red 7.3, amber 11.9. Test: tests/desk/test_desk_theme.py works these out from the values below.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap

INK = {
    "bg": "#000000", "rail": "#0a0a0a", "surface": "#0f0f10", "raised": "#1a1a1c", "hover": "#242427", "line": "#29292c",
    "control": "#77777d",  # the edge of anything that can be typed in or ticked: 3:1 or more
    "text": "#f5f5f5", "muted": "#b0b0b4", "faint": "#919196",
    "accent": "#ff7a00", "accent_hover": "#ff9433", "accent_press": "#d96800", "on_accent": "#000000",
    "cyan": "#00e5ff", "good": "#00e5ff", "bad": "#ff6b6b", "warn": "#ffb020", "danger": "#a31515", "danger_hover": "#bf2020",
}
TONES = {"good": INK["good"], "bad": INK["bad"], "warn": INK["warn"], "": INK["text"], "info": INK["muted"],
         "live": INK["accent"], "practice": INK["cyan"], "off": INK["muted"]}
WASH = {"bad": "#2a0d0d", "warn": "#2a1f08", "info": "#141416", "live": "#2b1500", "practice": "#00262b", "off": "#1a1a1c",
        "good": "#00262b"}
SPACE = 8  # every gap is a multiple of this (or half of it)
SIZES = {"hero": 34, "title": 17, "figure": 14, "body": 10, "small": 9}  # points at 100%


def family(display: bool = False) -> str:
    have = set(QFontDatabase.families())
    for name in (("Segoe UI Variable Display",) if display else ("Segoe UI Variable Text",)) + ("Segoe UI", "SF Pro Text", "Noto Sans"):
        if name in have:
            return name
    return QFont().defaultFamily()


def font(kind: str = "body", scale: float = 1.0, bold: bool = False) -> QFont:
    made = QFont(family(kind in ("hero", "title")))
    made.setPointSizeF(SIZES[kind] * scale)
    made.setWeight(QFont.Weight.DemiBold if bold or kind in ("hero", "title", "figure") else QFont.Weight.Normal)
    made.setFeature(QFont.Tag("tnum"), 1)  # figures of one width, so columns and changing totals do not jitter
    return made


def palette() -> QPalette:
    """For what the style draws itself (menus, the calendar, tick marks) so that no light-theme colour shows through."""
    made, role = QPalette(), QPalette.ColorRole
    for name, colour in ((role.Window, "bg"), (role.Base, "raised"), (role.AlternateBase, "surface"), (role.Button, "raised"),
                         (role.ToolTipBase, "raised"), (role.WindowText, "text"), (role.Text, "text"), (role.ButtonText, "text"),
                         (role.ToolTipText, "text"), (role.PlaceholderText, "muted"), (role.Highlight, "accent"),
                         (role.HighlightedText, "on_accent"), (role.Link, "cyan"), (role.Accent, "accent")):
        made.setColor(name, QColor(INK[colour]))
    for name in (role.WindowText, role.Text, role.ButtonText):
        made.setColor(QPalette.ColorGroup.Disabled, name, QColor(INK["control"]))
    return made


def art(name: str) -> str:
    """One of the four small marks shipped next to this file, as a style sheet wants it."""
    return f'url("{(Path(__file__).parent / "art" / name).as_posix()}.png")'


def style_sheet(scale: float = 1.0) -> str:
    c = INK
    pt = {name: f"{size * scale:.1f}pt" for name, size in SIZES.items()}
    return f"""
    * {{ font-family: "{family()}"; font-size: {pt['body']}; color: {c['text']}; }}
    QMainWindow, QDialog, QMessageBox, #page, #body, QScrollArea, QScrollArea > QWidget > QWidget {{ background: {c['bg']}; }}
    QToolTip {{ background: {c['raised']}; color: {c['text']}; border: 1px solid {c['line']}; padding: 4px 6px; }}
    #rail {{ background: {c['rail']}; border-right: 1px solid {c['line']}; }}
    #brand {{ font-family: "{family(True)}"; font-size: {pt['title']}; font-weight: 700; color: {c['accent']}; }}
    #hero {{ font-family: "{family(True)}"; font-size: {pt['hero']}; font-weight: 600; }}
    #title {{ font-family: "{family(True)}"; font-size: {pt['title']}; font-weight: 600; }}
    #figure {{ font-size: {pt['figure']}; font-weight: 600; }}
    #strong {{ font-weight: 600; }}
    #muted {{ color: {c['muted']}; }}
    #small {{ color: {c['muted']}; font-size: {pt['small']}; }}
    #card {{ background: {c['surface']}; border: 1px solid {c['line']}; border-radius: 8px; }}
    #card QScrollArea, #card QScrollArea > QWidget > QWidget {{ background: transparent; }}
    #pill {{ border-radius: 8px; padding: 2px 10px; font-weight: 600; font-size: {pt['small']}; }}

    QPushButton {{ background: {c['raised']}; border: 1px solid {c['line']}; border-radius: 6px; padding: 7px 14px; font-weight: 600; }}
    QPushButton:hover {{ background: {c['hover']}; }}
    QPushButton:pressed {{ background: {c['line']}; }}
    QPushButton:focus {{ border: 2px solid {c['cyan']}; padding: 6px 13px; }}
    QPushButton:disabled {{ color: {c['control']}; background: {c['surface']}; }}
    QPushButton#primary {{ background: {c['accent']}; color: {c['on_accent']}; border-color: {c['accent']}; }}
    QPushButton#primary:hover {{ background: {c['accent_hover']}; }}
    QPushButton#primary:pressed {{ background: {c['accent_press']}; }}
    QPushButton#primary:focus {{ border: 2px solid {c['text']}; }}
    QPushButton#primary:disabled {{ background: {c['raised']}; color: {c['control']}; border-color: {c['line']}; }}
    QPushButton#danger {{ background: {c['danger']}; border-color: {c['danger']}; color: #ffffff; }}
    QPushButton#danger:hover {{ background: {c['danger_hover']}; }}
    QPushButton#danger:focus {{ border: 2px solid {c['text']}; }}
    QPushButton#danger:disabled {{ background: {c['surface']}; color: {c['control']}; border-color: {c['line']}; }}
    QPushButton#nav {{ background: transparent; border: 2px solid transparent; border-radius: 6px; padding: 8px 10px;
        text-align: left; color: {c['muted']}; font-weight: 500; }}
    QPushButton#nav:hover {{ background: {c['raised']}; color: {c['text']}; }}
    QPushButton#nav:checked {{ background: {c['raised']}; color: {c['accent']}; font-weight: 600; }}
    QPushButton#nav:focus {{ border: 2px solid {c['cyan']}; }}
    QPushButton#range {{ background: transparent; border: 2px solid transparent; padding: 3px 9px; color: {c['muted']}; }}
    QPushButton#range:hover {{ color: {c['text']}; }}
    QPushButton#range:checked {{ background: {c['raised']}; color: {c['text']}; }}
    QPushButton#range:focus {{ border: 2px solid {c['cyan']}; }}
    QPushButton#link {{ background: transparent; border: 2px solid transparent; padding: 0; color: {c['text']}; text-align: left; }}
    QPushButton#link:hover {{ color: {c['cyan']}; }}
    QPushButton#link:focus {{ border: 2px solid {c['cyan']}; }}

    QLineEdit, QComboBox, QDateEdit, QDoubleSpinBox, QPlainTextEdit {{ background: {c['raised']}; border: 1px solid {c['control']};
        border-radius: 6px; padding: 6px 9px; selection-background-color: {c['accent']}; selection-color: #000000; }}
    QLineEdit:focus, QComboBox:focus, QDateEdit:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {{ border: 2px solid {c['cyan']}; padding: 5px 8px; }}
    QLineEdit:disabled, QComboBox:disabled, QDateEdit:disabled, QDoubleSpinBox:disabled {{ color: {c['control']}; border-color: {c['line']}; background: {c['surface']}; }}
    QComboBox::drop-down, QDateEdit::drop-down {{ border: 0; width: 26px; }}
    QComboBox::down-arrow, QDateEdit::down-arrow {{ image: {art('down')}; width: 12px; height: 12px; }}
    QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ border: 0; width: 24px; background: transparent; }}
    QDoubleSpinBox::up-arrow {{ image: {art('up')}; width: 10px; height: 10px; }}
    QDoubleSpinBox::down-arrow {{ image: {art('down')}; width: 10px; height: 10px; }}
    QComboBox QAbstractItemView {{ background: {c['raised']}; border: 1px solid {c['control']}; selection-background-color: {c['hover']}; selection-color: {c['accent']}; outline: 0; }}
    QCheckBox, QRadioButton {{ spacing: 8px; padding: 3px; border: 2px solid transparent; border-radius: 4px; }}
    QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; border: 1px solid {c['muted']}; background: {c['raised']}; }}
    QCheckBox::indicator {{ border-radius: 4px; }}
    QRadioButton::indicator {{ border-radius: 9px; }}
    QCheckBox::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; image: {art('tick')}; }}
    QRadioButton::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']}; image: {art('dot')}; }}
    QCheckBox:focus, QRadioButton:focus {{ border: 2px solid {c['cyan']}; }}
    QCheckBox:disabled, QRadioButton:disabled {{ color: {c['control']}; }}
    QSlider::groove:horizontal {{ height: 4px; background: {c['control']}; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {c['accent']}; border-radius: 2px; }}
    QSlider::sub-page:horizontal:disabled {{ background: {c['line']}; }}
    QSlider::groove:horizontal:disabled {{ background: {c['line']}; }}
    QSlider::handle:horizontal {{ background: {c['accent']}; width: 16px; margin: -6px 0; border-radius: 8px; }}
    QSlider::handle:horizontal:focus {{ border: 2px solid {c['text']}; }}
    QSlider::handle:horizontal:disabled {{ background: {c['line']}; }}

    QTableView {{ background: {c['surface']}; alternate-background-color: {c['surface']}; border: 1px solid {c['line']}; border-radius: 8px;
        gridline-color: transparent; selection-background-color: {c['hover']}; selection-color: {c['text']}; outline: 0; }}
    QTextBrowser {{ background: {c['surface']}; border: 1px solid {c['line']}; border-radius: 8px; }}
    QTextBrowser:focus {{ border: 2px solid {c['cyan']}; }}
    QTableView:focus {{ border: 2px solid {c['cyan']}; }}
    QTableView::item {{ padding: 0 10px; border-bottom: 1px solid {c['raised']}; }}
    QTableView::item:selected {{ background: {c['hover']}; }}
    QHeaderView {{ background: {c['surface']}; border: 0; }}
    QHeaderView::section {{ background: {c['surface']}; color: {c['muted']}; border: 0; border-bottom: 1px solid {c['line']}; padding: 7px 13px; font-size: {pt['small']}; }}
    QHeaderView::section:hover {{ color: {c['text']}; }}
    QTableCornerButton::section {{ background: {c['surface']}; border: 0; }}
    QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
    QScrollBar::handle:vertical {{ background: {c['control']}; min-height: 32px; border-radius: 4px; }}
    QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
    QScrollBar::handle:horizontal {{ background: {c['control']}; min-width: 32px; border-radius: 4px; }}
    QScrollBar::handle:hover {{ background: {c['muted']}; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; border: 0; width: 0; height: 0; }}
    QProgressBar {{ background: {c['line']}; border: 0; border-radius: 3px; min-height: 6px; max-height: 6px; }}
    QProgressBar::chunk {{ background: {c['accent']}; border-radius: 3px; }}
    QProgressBar#cyan::chunk {{ background: {c['cyan']}; }}
    QMenu {{ background: {c['raised']}; border: 1px solid {c['control']}; padding: 4px; }}
    QMenu::item {{ padding: 6px 24px 6px 12px; border-radius: 4px; }}
    QMenu::item:selected {{ background: {c['hover']}; color: {c['accent']}; }}
    """


# ------------------------------------------------------------------------------------------- icons: drawn, not shipped


def _strokes(name: str) -> list[QPainterPath]:
    """Simple line icons on a 20 x 20 grid."""
    path = QPainterPath()

    def line(*pts: tuple[float, float]) -> None:
        path.moveTo(*pts[0])
        for point in pts[1:]:
            path.lineTo(*point)

    if name == "Overview":
        line((3, 10), (10, 3.5), (17, 10))
        line((5, 9), (5, 16.5), (15, 16.5), (15, 9))
    elif name == "Holdings":
        for x, top in ((4.5, 11), (10, 4), (15.5, 8)):
            line((x, 16.5), (x, top))
    elif name == "Plan":
        line((4, 5), (6, 5)); line((9, 5), (16.5, 5))
        line((4, 10), (6, 10)); line((9, 10), (16.5, 10))
        line((4, 15), (6, 15)); line((9, 15), (13, 15))
    elif name == "Approvals":
        path.addEllipse(QRectF(3, 3, 14, 14))
        line((6.8, 10.2), (9.2, 12.6), (13.4, 7.6))
    elif name == "Activity":
        line((2.5, 10.5), (6, 10.5), (8.5, 4), (12, 16), (14.2, 10.5), (17.5, 10.5))
    elif name == "Reports":
        path.addRoundedRect(QRectF(4, 3, 12, 14), 1.5, 1.5)
        line((7, 7), (13, 7)); line((7, 10), (13, 10)); line((7, 13), (10.5, 13))
    elif name == "News":
        path.addRoundedRect(QRectF(2.5, 4, 15, 12), 1.5, 1.5)
        line((5.5, 8), (9.5, 8)); line((5.5, 12), (14.5, 12)); line((12, 8), (14.5, 8))
    elif name == "Money":
        path.addRoundedRect(QRectF(2.5, 5, 15, 10.5), 1.5, 1.5)
        path.addEllipse(QRectF(7.8, 8, 4.4, 4.4))
    elif name == "Performance":
        line((3, 3.5), (3, 16.5), (17, 16.5))
        line((6, 13), (9.5, 9), (12, 11), (16.5, 5))
    return [path]


def icon(name: str, ratio: float = 2.0) -> QIcon:
    """The navigation icon in its resting and its chosen colour."""
    made = QIcon()
    for state, colour in ((QIcon.State.Off, INK["muted"]), (QIcon.State.On, INK["accent"])):
        picture = QPixmap(int(20 * ratio), int(20 * ratio))
        picture.setDevicePixelRatio(ratio)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(colour), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        for path in _strokes(name):
            painter.drawPath(path)
        painter.end()
        made.addPixmap(picture, QIcon.Mode.Normal, state)
    return made


def app_icon() -> QIcon:
    """Meowth's mark: the orange tile of the first window, now with a cat's ears."""
    made = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 128, 256):
        picture = QPixmap(size, size)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(size / 32, size / 32)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(INK["bg"]))
        painter.drawRoundedRect(QRectF(0, 0, 32, 32), 7, 7)
        head = QPainterPath()
        head.moveTo(6, 6)
        for x, y in ((13, 11), (19, 11), (26, 6), (26, 20)):
            head.lineTo(x, y)
        head.quadTo(26, 27, 16, 27)
        head.quadTo(6, 27, 6, 20)
        head.closeSubpath()
        painter.setBrush(QColor(INK["accent"]))
        painter.drawPath(head)
        painter.setBrush(QColor(INK["bg"]))
        for x in (11.5, 20.5):
            painter.drawEllipse(QPointF(x, 18), 1.9, 2.6)
        painter.end()
        made.addPixmap(picture)
    return made
