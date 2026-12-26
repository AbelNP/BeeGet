# -*- coding: utf-8 -*-
"""淺色與深色外觀。顏色一律用名稱取用：theme.c("red")。"""
import os
import re
import tempfile
from pathlib import Path
from weakref import WeakKeyDictionary

from PySide6.QtCore import QPointF, QRectF, QStandardPaths, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPen, QPixmap, QPolygonF
from shiboken6 import isValid

import log

LIGHT = {
    "blue": "#1f6feb", "green": "#1a7f4b", "amber": "#9a6200", "red": "#c62828", "gray": "#5f6b7a",
    "text": "#1c2430", "soft": "#465160", "icon": "#33475f", "off": "#a3acb8", "placeholder": "#6d7887",
    "bar": "#8fb8f6", "field": "#ffffff", "scroll": "#c3cbd6", "back": "#f5f7fa", "card": "#ffffff", "line": "#dce1e8", "edge": "#c5cdd8", "track": "#e2e7ee",
    "hover": "#eaf1fd", "press": "#d6e5fc", "select": "#dbe8fd", "group": "#f0f4fa",
    "mark": "#fff0d4", "markedge": "#e0b04a", "disabled": "#f1f3f6",
    "primary": "#1f6feb", "primaryhover": "#1a5fcc", "primaryoff": "#a9c5f3", "onprimary": "#ffffff",
    "deepblue": "#1857b7", "deepgreen": "#16693e", "deepamber": "#805100", "deepred": "#ac2323", "deepgray": "#535d6a",
}
DARK = {
    "blue": "#6ea8ff", "green": "#5cc98f", "amber": "#e0ac4a", "red": "#ff8a80", "gray": "#a3afbf",
    "text": "#e6eaf0", "soft": "#b8c2cf", "icon": "#c3cede", "off": "#6b7686", "placeholder": "#8e9aab",
    "bar": "#41669f", "field": "#1b1f26", "scroll": "#4a5463", "back": "#1b1f26", "card": "#232830", "line": "#363d48", "edge": "#4b5564", "track": "#3a424e",
    "hover": "#2d3a4f", "press": "#36486a", "select": "#2f4263", "group": "#282e38",
    "mark": "#4a3b1a", "markedge": "#a07c2c", "disabled": "#262b33",
    "primary": "#2f6fdb", "primaryhover": "#3f7fe9", "primaryoff": "#2b4470", "onprimary": "#ffffff",
    "deepblue": "#a4c8ff", "deepgreen": "#83d6aa", "deepamber": "#e7be72", "deepred": "#ffafa9", "deepgray": "#bec6d2",
}
now = dict(LIGHT)
made = {}                       # 畫好的圖示 {(圖形, 顏色名稱): QIcon}；換外觀時清掉
follow = WeakKeyDictionary()    # {元件: {設定方式: 內容}}，換外觀時要一起換的；元件消失就自動移除

QSS = """
QMainWindow, QDialog, QMessageBox { background: @back; }
QToolTip { background: @card; color: @text; border: 1px solid @edge; padding: 4px; }
QToolBar { background: @card; border: 0; border-bottom: 1px solid @line; padding: 6px 8px; spacing: 2px; }
QToolButton { border: 1px solid transparent; border-radius: 6px; padding: 5px 7px; color: @text; }
QToolButton:hover { background: @hover; }
QToolButton:checked { background: @mark; border-color: @markedge; }
QToolButton:pressed { background: @press; }
QToolButton:focus { border-color: @blue; }
QToolButton:disabled { color: @off; }
QMenuBar { background: @card; color: @text; } QMenuBar::item { padding: 5px 10px; } QMenuBar::item:selected { background: @hover; }
QTreeWidget, QTableView, QTableWidget, QListWidget, QTextBrowser { background: @card; color: @text; border: 1px solid @line; outline: 0; }
QTreeWidget { show-decoration-selected: 1; } QTreeWidget::item { height: 32px; border: 0; } QTreeWidget::item:selected { background: @select; color: @text; border: 0; }
QListWidget::item { height: 34px; padding: 0 8px; border: 0; } QListWidget::item:hover { background: @hover; } QListWidget::item:selected { background: @select; color: @text; }
QTableView::item { padding: 0 8px; }
QTableView::item:selected { background: @select; } QTableWidget::item:selected { color: @text; }
QHeaderView::section { background: @back; border: 0; border-bottom: 1px solid @line; padding: 6px 8px; color: @gray; } QHeaderView::section:hover { background: @hover; }
QSplitter::handle { background: @back; }
QWidget#tips { background: @group; border-top: 1px solid @line; }
QStatusBar { background: @card; border-top: 1px solid @line; } QStatusBar::item { border: 0; }
QStatusBar QLabel { padding: 3px 10px; color: @soft; }
QPushButton { background: @card; color: @text; border: 1px solid @edge; border-radius: 6px; padding: 6px 16px; }
QPushButton:hover { background: @hover; } QPushButton:focus { border-color: @blue; }
QPushButton:disabled { color: @off; background: @disabled; }
QPushButton:default { background: @primary; color: @onprimary; border-color: @primary; }
QPushButton:default:hover { background: @primaryhover; } QPushButton:default:disabled { background: @primaryoff; border-color: @primaryoff; }
QWidget#empty { background: @card; border: 1px solid @line; }
QFrame#tile { background: @group; border: 1px solid @line; border-radius: 8px; }
QPushButton#span { padding: 4px 14px; margin-left: 6px; color: @soft; }
QPushButton#span:checked { background: @select; color: @text; border-color: @blue; }
QWidget#toast { background: @card; border: 2px solid @blue; }
QLabel#notice { background: @group; color: @text; border: 1px solid @line; border-radius: 6px; padding: 8px 10px; }
QPushButton#fold { border: none; background: transparent; padding: 0 6px; color: @blue; } QPushButton#fold:hover { background: @hover; border-radius: 4px; } QPushButton#fold:disabled { color: @off; }
QPushButton#link { border: 1px solid transparent; background: transparent; padding: 6px 8px; } QPushButton#link:hover { background: @hover; } QPushButton#link:focus { border-color: @blue; }
QPushButton#strip { border: 1px solid @line; border-radius: 0; background: @card; color: @soft; text-align: left; padding: 5px 10px; } QPushButton#strip:hover { background: @hover; }
QTabWidget::pane { border: 1px solid @line; background: @card; top: -1px; }
QTabBar::tab { padding: 8px 16px; border: 1px solid transparent; color: @soft; }
QTabBar::tab:selected { background: @card; border-color: @line; border-bottom-color: @card; color: @blue; }
QLabel#section { color: @text; font-weight: bold; padding-top: 4px; }
QFrame#reading { background: @card; border: 1px solid @blue; border-radius: 6px; }
QFrame#group { background: @back; border: 1px solid @line; border-radius: 6px; } QFrame#rule { background: @line; border: none; }
QFrame#busy { background: @card; border: 1px solid @line; border-radius: 6px; } QFrame#busy QLabel#left { font-weight: 600; }
QComboBox#busy { min-height: 0; padding: 0 6px; }
QProgressBar#reading { background: @hover; border: none; border-radius: 4px; min-height: 8px; max-height: 8px; }
QProgressBar#reading::chunk { background: @blue; border-radius: 4px; }
QLabel#emptyTitle { font-size: 20px; color: @text; } QLabel#hint { color: @gray; } QLabel#number { font-size: 16px; font-weight: bold; color: @text; }
"""

# 輸入框、選單、方塊和捲軸：Fusion 內建的樣式和其他元件不搭，深色時外框也幾乎看不見
QSS += """
QLineEdit, QPlainTextEdit, QComboBox, QAbstractSpinBox { background: @field; color: @text; border: 1px solid @edge; border-radius: 6px; padding: 4px 8px; min-height: 20px; }
QLineEdit:hover, QComboBox:hover, QAbstractSpinBox:hover { border-color: @gray; }
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QAbstractSpinBox:focus { border-color: @blue; }
QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled { color: @off; background: @disabled; border-color: @line; }
QAbstractSpinBox QLineEdit, QComboBox QLineEdit, QTableView QLineEdit { border: 0; border-radius: 0; padding: 0; min-height: 0; background: transparent; }
QTableView QLineEdit { background: @field; }
QComboBox::drop-down, QDateTimeEdit::drop-down { subcontrol-origin: border; subcontrol-position: center right; width: 24px; border: 0; }
QComboBox::down-arrow, QDateTimeEdit::down-arrow { image: url(%down%); width: 12px; height: 12px; }
QLabel#key { background: @card; color: @text; border: 1px solid @edge; border-bottom: 2px solid @edge; border-radius: 5px; padding: 3px 9px; }
QComboBox QAbstractItemView { background: @card; color: @text; border: 1px solid @edge; outline: 0; selection-background-color: @select; selection-color: @text; }
QAbstractSpinBox { padding-right: 20px; }
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button { subcontrol-origin: border; width: 20px; border: 0; background: transparent; }
QAbstractSpinBox::up-button { subcontrol-position: top right; } QAbstractSpinBox::down-button { subcontrol-position: bottom right; }
QAbstractSpinBox::up-arrow { image: url(%up%); width: 10px; height: 10px; } QAbstractSpinBox::down-arrow { image: url(%down%); width: 10px; height: 10px; }
QStatusBar QAbstractSpinBox { padding: 1px 20px 1px 8px; }
QCheckBox::indicator, QTreeView::indicator { width: 14px; height: 14px; border: 1px solid @gray; border-radius: 4px; background: @field; }
QCheckBox::indicator:checked, QTreeView::indicator:checked { background: @primary; border-color: @primary; image: url(%check%); }
QTreeView::indicator:indeterminate { background: @primary; border-color: @primary; image: url(%part%); }
QRadioButton::indicator { width: 14px; height: 14px; border: 1px solid @gray; border-radius: 8px; background: @field; }
QRadioButton::indicator:checked { border-color: @blue;
  background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5, stop:0 @blue, stop:0.5 @blue, stop:0.6 @field, stop:1 @field); }
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled { border-color: @edge; }
QCheckBox::indicator:focus, QRadioButton::indicator:focus { border-color: @blue; }
QCheckBox:focus, QRadioButton:focus { color: @blue; }
QScrollBar { background: transparent; border: 0; margin: 0; } QScrollBar:vertical { width: 12px; } QScrollBar:horizontal { height: 12px; }
QScrollBar::handle { background: @scroll; border-radius: 4px; margin: 2px; } QScrollBar::handle:hover, QScrollBar::handle:pressed { background: @gray; }
QScrollBar::handle:vertical { min-height: 36px; } QScrollBar::handle:horizontal { min-width: 36px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; } QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
"""


def _marks():
    """把勾選、箭頭的圖示存成檔案（QSS 只能從檔案讀圖）。淺色和深色各一份。

    放在使用者資料夾而不是暫存資料夾，程式開著很多天也不會被 Windows 清掉。
    兩個資料夾都不能用時回傳空的，改用內建的樣式。
    """
    names = {"check": ("check", "onprimary"), "part": ("minus", "onprimary"), "down": ("open", "gray"), "up": ("shut", "gray")}
    look = "dark" if now["back"] == DARK["back"] else "light"
    for place in (lambda: Path(QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation)) / "BeeGet" / "cache",
                  lambda: Path(tempfile.gettempdir()) / "BeeGet"):
        try:
            folder = place()
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            continue
        files = {name: folder / f"{name}-{look}.png" for name in names}
        if all([icon(*kind).pixmap(48, 48).save(str(files[name])) or files[name].is_file() and files[name].stat().st_size for name, kind in names.items()]):
            return {name: str(f).replace(os.sep, "/") for name, f in files.items()}
    log.event("cannot save the check mark images")
    return {}


def c(name):
    return now[name]


def deep(shade):
    """同一個顏色更清楚的版本，用在有底色的地方（狀態標籤、選取的列）。shade 是 QColor。"""
    name = next((k for k in ("blue", "green", "amber", "red", "gray") if now[k] == shade.name()), None)
    return QColor(now["deep" + name]) if name else shade


def is_dark(app, mode):
    """mode：auto（跟隨 Windows）、light、dark。"""
    return mode == "dark" or mode == "auto" and app.styleHints().colorScheme() == Qt.ColorScheme.Dark


def apply(app, mode):
    """套用外觀；標題列和系統對話框也一起換。"""
    want = {"dark": Qt.ColorScheme.Dark, "light": Qt.ColorScheme.Light}.get(mode, Qt.ColorScheme.Unknown)
    if mode in ("dark", "light"):
        now.update(DARK if mode == "dark" else LIGHT)   # 先換好，下一行發出的通知才不會讓視窗再套用一次
    app.styleHints().setColorScheme(want)
    now.update(DARK if is_dark(app, mode) else LIGHT)
    made.clear()
    pal = QPalette()
    for role, name in ((QPalette.Window, "back"), (QPalette.WindowText, "text"), (QPalette.Base, "card"),
                       (QPalette.AlternateBase, "back"), (QPalette.Text, "text"), (QPalette.Button, "card"),
                       (QPalette.ButtonText, "text"), (QPalette.ToolTipBase, "card"), (QPalette.ToolTipText, "text"),
                       (QPalette.Highlight, "primary"), (QPalette.HighlightedText, "onprimary"), (QPalette.Accent, "primary"),
                       (QPalette.Link, "blue"), (QPalette.LinkVisited, "blue"), (QPalette.PlaceholderText, "placeholder"),
                       (QPalette.Light, "card"), (QPalette.Midlight, "line"), (QPalette.Mid, "edge"), (QPalette.Dark, "edge")):
        pal.setColor(role, QColor(now[name]))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(now["off"]))
    app.setPalette(pal)
    css, marks = QSS, _marks()
    for name in sorted(now, key=len, reverse=True):     # 長的先換，避免 @mark 吃掉 @markedge。要在填入路徑之前，使用者名稱可能有 @
        css = css.replace("@" + name, now[name])
    for name, path in marks.items():
        css = css.replace(f"url(%{name}%)", f'url("{path}")')
    if not marks:                       # 沒有圖檔：拿掉這些規則，勾選和箭頭由 Qt 自己畫
        css = re.sub(r"^Q(CheckBox|TreeView)::indicator.*$|^.*url\(%.*$", "", css, flags=re.M)
    app.setStyleSheet(css)


def tint(widget, tone):
    """設定文字顏色並記住顏色名稱，換外觀時才能一起換。tone 空白表示一般顏色。"""
    widget.setStyleSheet(f"color:{c(tone)}" if tone else "")
    _follow(widget, tint, tone)


def put_icon(target, kind, color="icon"):
    """設定按鈕或動作的圖示，換外觀時會一起換。"""
    target.setIcon(icon(kind, color))
    _follow(target, put_icon, kind, color)


def _follow(target, how, *args):
    follow.setdefault(target, {})[how] = args


def refresh():
    """換外觀後，更新 tint 和 put_icon 設定過、而且還在的元件。

    只處理自己記下的元件。不能用 QApplication.allWidgets()：它會連 Qt 內部正在刪除的元件一起取出，可能讓程式當掉。
    """
    for target, looks in list(follow.items()):
        if isValid(target):
            for how, args in list(looks.items()):
                how(target, *args)
        else:
            follow.pop(target, None)


def icon(kind, color="icon"):
    """圖示畫一次就留著重複使用。color 是顏色名稱。"""
    key = (kind, color)
    if key not in made:
        made[key] = _draw(kind, color)
    return made[key]


def _draw(kind, color):
    """自己畫的向量圖示，高 DPI 螢幕也清晰。"""
    result = QIcon()
    for tint, mode in ((color, QIcon.Normal), ("off", QIcon.Disabled)):
        tint = QColor(c(tint))
        pm = QPixmap(96, 96)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(4, 4)
        pen = QPen(tint, 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)

        def lines(*pts):
            p.drawPolyline(QPolygonF([QPointF(*q) for q in pts]))
        if kind == "add":
            lines((12, 4), (12, 20)); lines((4, 12), (20, 12))
        elif kind == "play":
            p.setBrush(tint); p.drawPolygon(QPolygonF([QPointF(7, 4), QPointF(19, 12), QPointF(7, 20)]))
        elif kind == "pause":
            pen.setWidth(4); p.setPen(pen); lines((8, 6), (8, 18)); lines((16, 6), (16, 18))
        elif kind == "remove":
            lines((4, 7), (20, 7)); lines((6, 7), (7, 20), (17, 20), (18, 7)); lines((9, 7), (9, 4), (15, 4), (15, 7))
        elif kind == "up":
            lines((12, 20), (12, 4)); lines((6, 10), (12, 4), (18, 10))
        elif kind == "down":
            lines((12, 4), (12, 20)); lines((6, 14), (12, 20), (18, 14))
        elif kind == "open":
            lines((5, 9), (12, 16), (19, 9))
        elif kind == "shut":
            lines((5, 15), (12, 8), (19, 15))
        elif kind == "closed":
            lines((9, 5), (16, 12), (9, 19))
        elif kind == "folder":
            p.drawPolygon(QPolygonF([QPointF(*q) for q in ((3, 19), (3, 5), (9, 5), (11, 8), (21, 8), (21, 19))]))
        elif kind == "clock":
            p.drawEllipse(QRectF(3, 3, 18, 18)); lines((12, 7), (12, 12), (16, 14))
        elif kind == "zip":
            p.drawRoundedRect(QRectF(4, 4, 16, 16), 2, 2); lines((12, 5), (12, 13)); lines((9, 14), (15, 14), (15, 17), (9, 17), (9, 14))
        elif kind == "stats":
            lines((4, 20), (20, 20)); lines((7, 20), (7, 13)); lines((12, 20), (12, 5)); lines((17, 20), (17, 9))
        elif kind == "zipfail":
            p.drawRoundedRect(QRectF(2.5, 3, 19, 5), 1, 1); lines((4.5, 8), (4.5, 21), (19.5, 21), (19.5, 8))
            lines((9, 11.5), (15, 17.5)); lines((15, 11.5), (9, 17.5))
        elif kind == "power":
            p.drawArc(QRectF(4, 5, 16, 16), -230 * 16, 280 * 16); lines((12, 3), (12, 11))
        elif kind == "exit":
            lines((13, 4), (5, 4), (5, 20), (13, 20)); lines((10, 12), (21, 12)); lines((17, 8), (21, 12), (17, 16))
        elif kind == "lock":
            p.drawRoundedRect(QRectF(5, 11, 14, 9), 2, 2); p.drawArc(QRectF(8, 4, 8, 13), 0, 180 * 16)
        elif kind == "eye":
            p.drawEllipse(QPointF(12, 12), 3, 3)
            lines((2.5, 12), (6, 8), (12, 6), (18, 8), (21.5, 12), (18, 16), (12, 18), (6, 16), (2.5, 12))
        elif kind == "paste":
            p.drawRoundedRect(QRectF(5, 5, 14, 16), 2, 2); lines((9, 3.5), (15, 3.5), (15, 7), (9, 7), (9, 3.5)); lines((9, 12), (15, 12)); lines((9, 16), (15, 16))
        elif kind in ("pin", "unpin"):
            if kind == "pin":
                p.setBrush(tint)
            p.drawPolygon(QPolygonF([QPointF(*q) for q in ((9, 3), (15, 3), (15, 9), (18, 13), (6, 13), (9, 9))])); lines((12, 13), (12, 21))
        elif kind == "compact":
            lines((10, 4), (10, 10), (4, 10)); lines((14, 20), (14, 14), (20, 14)); lines((10, 10), (4, 4)); lines((14, 14), (20, 20))
        elif kind == "full":
            lines((4, 10), (4, 4), (10, 4)); lines((20, 14), (20, 20), (14, 20)); lines((4, 4), (10, 10)); lines((20, 20), (14, 14))
        elif kind == "gear":
            for y, x in ((6, 15), (12, 8), (18, 13)):
                lines((4, y), (20, y)); p.setBrush(QColor(c("card"))); p.drawEllipse(QPointF(x, y), 2.4, 2.4)
        elif kind == "check":
            lines((4, 13), (10, 19), (20, 6))
        elif kind == "minus":
            lines((5, 12), (19, 12))
        elif kind == "fail":
            lines((6, 6), (18, 18)); lines((18, 6), (6, 18))
        elif kind == "todo":
            p.drawEllipse(QRectF(3, 3, 18, 18)); lines((12, 7.5), (12, 12.5)); lines((12, 16.5), (12.1, 16.5))
        elif kind == "list":
            for y in (6, 12, 18):
                lines((4, y), (4.1, y)); lines((9, y), (20, y))
        elif kind == "app":
            p.setPen(Qt.NoPen); p.setBrush(QColor(LIGHT["blue"])); p.drawRoundedRect(QRectF(1, 1, 22, 22), 5, 5)
            p.setPen(QPen(Qt.white, 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            lines((12, 5), (12, 14)); lines((8, 10.5), (12, 14.5), (16, 10.5)); lines((6, 18.5), (18, 18.5))
        p.end()
        result.addPixmap(pm, mode)
    return result
