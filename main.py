# -*- coding: utf-8 -*-
"""BeeGet：transfer.it 下載工具的 Windows 視窗介面（Python + PySide6）。"""
import csv
import ctypes
import html
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
from collections import deque
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import (QAbstractTableModel, QDateTime, QEvent, QItemSelectionModel, QLibraryInfo, QLockFile, QMimeData, QModelIndex, QObject, QPoint, QPointF, QRect, QRectF,
                            QSettings, QSize, QStringListModel, QStandardPaths, QStorageInfo, Signal, Qt, QTime, QTimer, QTranslator, QUrl)
from PySide6.QtGui import (QAction, QColor, QCursor, QDesktopServices, QFont, QGuiApplication, QIcon,
                           QKeySequence, QPainter, QPainterPath, QPalette, QPen, QPixmap, QLinearGradient, QFontMetricsF, QTextCursor)
from PySide6.QtNetwork import QLocalServer, QLocalSocket, QNetworkInformation
from PySide6.QtWidgets import (QInputDialog, QApplication, QTextBrowser, QCheckBox, QComboBox, QCompleter, QDateTimeEdit, QDoubleSpinBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListView, QListWidget, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QRadioButton, QSlider, QSpinBox, QSplitter, QStackedWidget,
                               QStyle, QStyledItemDelegate, QStyleOptionViewItem, QSystemTrayIcon, QTabWidget, QTableView, QTableWidget, QTableWidgetItem, QTimeEdit,
                               QAbstractItemView, QToolBar, QToolTip, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import extractor
import client
import lang
import log
import sound
import system
import theme
import updates
from engine import blocked, lock_of, long_path, trash, DONE, FAIL, FAST_KEEP, GB, PAUSE, RUN, UNDO_FOR, full_row, WAIT, Engine, there, when_text
from lang import tr
from taskbar import NORMAL, PAUSED, Taskbar
from theme import c as color, icon
from vault import Vault, batch

NAME = "BeeGet"
VERSION = "1.1.0"
LINK = re.compile(r"https?://(?:www\.)?transfer\.it/t/[A-Za-z0-9_-]{12}(?![A-Za-z0-9_-])")
X_COLOR = {"parts": "gray", "wait": "gray", "run": "blue", "ok": "green", "skip": "amber", "hold": "amber", "fail": "red"}
X_FAIL, X_BUSY = "解壓縮失敗", "解壓縮"     # 左側分類；X_BUSY 是正在解和等待解的
H_COLOR = {"wait": "gray", "run": "blue", "space": "amber", "error": "red"}      # 搬到儲存資料夾
TODO = "待處理"           # 左側分類：要使用者處理才會繼續的
STATE_COLOR = {TODO: "red", X_BUSY: "blue", X_FAIL: "red", RUN: "blue", DONE: "green", FAIL: "red", PAUSE: "amber", WAIT: "gray"}
ROWS = "application/x-beeget-rows"      # 清單內拖曳排序用
DOTS = "•" * 8

DOWNLOAD_PW = re.compile(r"(?:下載密碼|下载密码|提取碼|提取码|download\s*(?:password|pw))\s*(?:是|為|为)?\s*[:：=]?\s*(\S[^\n]*)", re.I)
UNZIP_PW = re.compile(r"(?:解壓縮?密碼|解压缩?密码|(?:unzip|archive|rar|zip)\s*(?:password|pw))\s*(?:是|為|为)?\s*[:：=]?\s*(\S[^\n]*)", re.I)
PASSWORD = re.compile(r"(?:密碼|密码|提取碼|提取码|password|passcode|pwd|pw)\s*(?:是|為|为)?\s*[:：=]?\s*(\S[^\n]*)", re.I)
LABELED = re.compile(r"(?:密碼|密码|password|passcode|pwd|pw)\s*(?:是|為|为)?\s*[:：=]\s*(\S[^\n]*)", re.I)     # 要有冒號，避免誤切密碼本身
CJK = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]")
CLIP_IGNORE = ("ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore")
OLD_NAMES = ("StashGet", "TransferQueue")
OLD_DEFAULTS = {"jobs": 4, "retry": 8}     # 舊版的預設值，搬移設定時改用新的預設
DAY = 86400
CLIP_WAIT = 120                 # 複製連結後，幾秒內複製的文字會填入密碼
TWIN_SIZE = 1024**2             # 小於這個大小的不檢查重複，readme 之類的檔案本來就常常一樣
METERED_ASK = 100 * 1024**2      # 使用手機流量時，這批檔案超過多大才詢問
FAT = {"FAT", "FAT16", "FAT32", "VFAT", "MSDOS"}
ADD_EVERY = 1000                # 讀取連結時，每隔幾毫秒把讀到的加入清單
CLEAR_AFTER = 10                # 完成後幾秒從清單移除，讓使用者看得到結果
ACTIONS = {"shutdown": "關機", "sleep": "睡眠", "hibernate": "休眠"}
AWAY = 5                        # 預設幾分鐘沒有動鍵盤和滑鼠，算是離開電腦
AWAYS = (1, 3, 5, 10, 30)       # 可以選的分鐘數
AUTO_WAIT = 5                   # 不用確認時，幾秒後自動開始
OLD_LINK = 14                   # 上傳超過幾天、還在排隊的連結，每天確認一次還在不在
CHECK_EVERY = 6 * 3600          # 定時任務隔多久檢查一次連結


def clean_link(m):
    """http、https 和 www 都是同一個連結，統一寫法才不會重複。"""
    return "https://transfer.it/t/" + m[0][-12:]


def trim(text):
    """去掉密碼最前和最後的空白、換行，以及從網頁或聊天軟體帶來、看不見的字元。中間的保留。"""
    a, b = 0, len(text)
    blank = lambda c: c.isspace() or unicodedata.category(c) in ("Cf", "Cc")
    while a < b and blank(text[a]):
        a += 1
    while b > a and blank(text[b - 1]):
        b -= 1
    return text[a:b]


def whole_password(text):
    """標籤後面那一行裡的密碼。密碼可以有空格；後面接著說明文字時只取第一段。"""
    text = re.split(r"\s{2,}|\t|\s+[|｜(]|\s*[，。；（]|\s+(?=(?:下載|下载|解壓縮?|解压缩?)?(?:密碼|密码)|提取[碼码])", trim(text), maxsplit=1)[0]
    text = trim(text)
    first, *rest = text.split() or [""]
    plain = rest and len(rest) < 4 and not any(CJK.search(x) or "://" in x for x in rest) and not PASSWORD.search(" ".join(rest))
    return text if plain else first


def without_download_password(text):
    """去掉「下載密碼：…」，免得被當成解壓縮密碼。同一行後面的其他內容要留著。"""
    before = None
    while before != text:
        before, text = text, DOWNLOAD_PW.sub(lambda m: m[1][len(whole_password(m[1])):], text)
    return text


def parse_links(text, notes=False):
    """從任意文字找出 [(連結, 解壓縮密碼)]；密碼寫在連結後面時一起抓出來。

    明確寫著「下載密碼」的略過不存；同時有兩種密碼時，以寫明解壓縮的為準。
    notes：# 開頭的是說明，不找密碼（匯入文字檔時使用）
    """
    if notes:  # 必須在偵測連結前排除註解，否則註解中的網址會變成任務
        text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    found, hits = {}, list(LINK.finditer(text))
    for i, m in enumerate(hits):
        rest = text[m.end():hits[i + 1].start() if i + 1 < len(hits) else len(text)]
        rest = without_download_password(rest)
        pw = UNZIP_PW.search(rest) or PASSWORD.search(rest)
        bar = re.match(r"[^\S\n]*\|[^\S\n]*([^|\n]+)", rest)
        value = whole_password(pw[1]) if pw else trim(bar[1]) if bar and "到期" not in bar[1] else ""
        link = clean_link(m)
        if value or link not in found:
            found[link] = value
    return list(found.items())


link_keys = {}                  # {連結: 下載密碼} 從文字找到的；只放在記憶體，用過就刪除，不寫入任何檔案


def take_links(text, notes=False):
    """parse_links，另外記下文字裡寫明的下載密碼，讀取連結時直接使用。"""
    found = parse_links(text, notes)
    if notes:
        text = "\n".join(x for x in text.splitlines() if not x.lstrip().startswith("#"))
    hits = list(LINK.finditer(text))
    for i, m in enumerate(hits):
        if pw := DOWNLOAD_PW.search(text[m.end():hits[i + 1].start() if i + 1 < len(hits) else len(text)]):
            link_keys[clean_link(m)] = whole_password(pw[1])
    return found


OWN_FILE = re.compile(r"\s*#[^\n]*BeeGet")      # BeeGet 匯出的檔案，第一行有名稱
OWN_PW = re.compile(r"(?:解壓縮密碼：|Archive password: )(.+)")


def read_links(text):
    """匯入的文字檔。BeeGet 自己匯出的檔案，密碼整行照原樣取回，不管裡面有什麼符號；其他檔案才用猜的。"""
    if not OWN_FILE.match(text):
        return take_links(text, notes=True)
    found, link = {}, None
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        if link and (m := OWN_PW.fullmatch(line)):
            found[link] = trim(m[1])
        elif rows := take_links(line):          # 較早匯出的，有空格的密碼寫在同一行的「|」後面
            link = rows[-1][0]
            for x, pw in rows:
                found[x] = pw or found.get(x, "")
    return list(found.items())


def message_passwords(text):
    """寄件人留言裡可能的解壓縮密碼，最多 5 個。只用來嘗試，不會存起來。"""
    text = without_download_password(text or "")
    return list(dict.fromkeys(whole_password(m[1]) for rx in (UNZIP_PW, PASSWORD) for m in rx.finditer(text)))[:5]


def default_folder():
    """預設儲存位置；沒有 D 槽的電腦改用使用者的下載資料夾。"""
    return r"D:\Downloads" if os.path.isdir("D:\\") else str(Path.home() / "Downloads")


def copied_password(text):
    """從單獨複製的文字取出解壓縮密碼，去掉「密碼：」等標籤。不像密碼，或寫明是下載密碼時回傳空字串。"""
    t = trim(text)
    if DOWNLOAD_PW.match(t):
        return ""
    m = UNZIP_PW.fullmatch(t) or LABELED.fullmatch(t)
    return whole_password(m[1]) if m else t if looks_like_password(t) and not looks_like_talk(t) else ""


def looks_like_talk(t):
    """看起來是一般文字，不是密碼：電子郵件、句子，或很長的中文。"""
    return bool(re.fullmatch(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", t) or re.search("[，。！？；]", t) or len(t.split()) > 3 or len(CJK.findall(t)) > 6)


limits = {"password": 128}       # 複製的文字超過這個長度就不當成密碼，由「選項」設定


def looks_like_password(text):
    t = text.strip()
    return 0 < len(t) <= limits["password"] and "\n" not in t and "://" not in t


def in_window(now, start, end):
    """now 是否在每日時段內；可跨午夜，例如 23:00 到 07:00。"""
    if start == end:
        return True
    return start <= now < end if start < end else now >= start or now < end


def human(n, short=False):
    """short：100 以上只留一位小數，清單的欄位才放得下。"""
    for unit, size in (("TB", 1024**4), ("GB", GB), ("MB", 1024**2)):
        if n >= size:
            return f"{n / size:.{1 if short and n >= 100 * size else 2}f} {unit}" if unit != "MB" else f"{n / size:.0f} MB"
    return f"{n / 1024:.0f} KB"


def clock(sec):
    if sec is None:
        return ""
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec // 60 % 60:02d}:{sec % 60:02d}"


def brief(sec):
    """清單上的剩餘時間：3:44、1:02:03。"""
    return clock(sec).removeprefix("00:").removeprefix("0") if sec is not None else ""


def free_space(folder):
    p = Path(folder)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


def urgency(t):
    """快到期的程度：1 是一天內，3 是三天內，0 是還早、已過期或不知道。"""
    left = t.expiry - time.time() if t.expiry else 0
    return 0 if left <= 0 or left >= 3 * DAY else 1 if left < DAY else 3


def reveal(path):
    """在檔案總管選取這個檔案；做不到就只開啟資料夾。資料夾不存在時回傳 False。"""
    path = Path(path)
    if os.name == "nt" and path.is_file() and len(str(path)) < 250:
        exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "explorer.exe")
        try:
            subprocess.Popen(f'"{exe}" /select,"{path}"')
            return True
        except OSError as e:
            log.error("explorer", e)            # 改用下面的方法開啟資料夾
    folder = path if path.is_dir() else path.parent
    return folder.is_dir() and QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


def left_text(ts):
    """離到期還有多久。"""
    days = (ts - time.time()) / 86400
    return tr("已過期") if days < 0 else tr("不到 1 天") if days < 1 else tr("剩 {0} 天", int(days))


def expiry_text(t, full=False):
    """到期日；不知道就顯示上傳日期。清單上不顯示年份，檔名才有空間；很久以後的日期只顯示年月日。full：完整內容，用在提示。"""
    ts = t.expiry
    if not ts:
        if not t.uploaded or t.lock:            # 還沒讀到檔案資訊時，沒有真正的上傳日期
            return tr("未知")
        return tr("未知（{0:%m-%d} 上傳）" if full else "{0:%m-%d} 上傳", datetime.fromtimestamp(t.uploaded))
    when = datetime.fromtimestamp(ts)
    if not full and ts - time.time() >= 300 * 86400:
        return f"{when:%Y-%m-%d}"
    return tr("{0:%Y-%m-%d}（{1}）" if full else "{0:%m-%d}（{1}）", when, left_text(ts))


def ended_text(t):
    """「已完成」裡顯示的完成時間。"""
    return when_text(t.ended) if t.ended else tr("未知")


def is_over(t):
    """下載和解壓縮都結束、不用再處理。解壓縮失敗的還需要處理，不算。"""
    return t.state == DONE and not t.home and t.x not in ("wait", "run", "hold", "parts", "fail")


def read_text(path):
    """讀取使用者的文字檔，支援記事本常見的編碼。"""
    raw = Path(path).read_bytes()
    if len(raw) > 5 * 1024**2:
        raise ValueError(tr("檔案太大"))
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = raw.decode("utf-16", "replace")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp950", "replace")
    return text


def csv_cell(x):
    """檔名可能以 = 或 + 開頭，Excel 會當成公式執行；前面加上單引號就只是文字。"""
    return "'" + x if isinstance(x, str) and x[:1] in "=+-@\t\r" and x else x


def with_memo(name, memo):
    """用途放在檔名前面，檔名太長時才不會被切掉。"""
    return tr("【{0}】{1}", memo, name) if memo else name


def file_system(folder):
    """資料夾所在磁碟的格式，例如 NTFS、FAT32；資料夾還不存在時看上一層。"""
    p = Path(folder)
    while not p.exists() and p != p.parent:
        p = p.parent
    return bytes(QStorageInfo(str(p)).fileSystemType()).decode("ascii", "replace").upper()


def matches(t, state):
    """左側分類：任務 t 是否屬於 state。「未完成」（None）不含已完成的，那些只放在「已完成」。"""
    if state is None or state == DONE:
        return is_over(t) is (state == DONE)
    if state == TODO:
        return t.needy
    return t.x == "fail" if state == X_FAIL else t.state == DONE and t.x in ("run", "wait", "hold") if state == X_BUSY else t.state == state


def color_of(t):
    """顏色名稱。"""
    if t.state == DONE and t.haul:
        return H_COLOR[t.haul]
    return "red" if t.alarm else X_COLOR[t.x] if t.state == DONE and t.x else "amber" if t.lock and t.state != FAIL or t.note in ("等待空間", "等待額度") else STATE_COLOR[t.state]


STATE_ICON = {RUN: "play", DONE: "check", FAIL: "fail", PAUSE: "pause", WAIT: "clock"}


def app_title():
    return tr("{0} － transfer.it 下載工具", NAME)


def group_title(t):
    """連結的標題；另存到新資料夾時保留後面的編號。"""
    if t.title:
        again = None if t.bare else re.search(r" \(\d+\)$", t.parts[0])
        return t.title + (again[0] if again else "")
    return t.parts[0].replace(f"_{t.xh}", "") or t.parts[0]        # 早期的清單沒有存標題


class Group:
    """同一個連結的檔案，在清單上收成一組。欄位和 Task 相同，才能共用顯示方式。"""
    lock = ""

    def __init__(self, link):
        self.link, self.tasks = link, []       # 目前這個分類看得到的檔案
        self.whole = []                         # 整組所有檔案，用來算名稱、進度和狀態

    def total(self, key):
        return sum(getattr(t, key) for t in self.whole)

    name = property(lambda self: tr("{0}（{1} 個檔案）", group_title(self.whole[0]), len(self.whole)))
    size = property(lambda self: self.total("size"))
    done = property(lambda self: self.total("done"))
    speed = property(lambda self: self.total("speed"))
    memo = property(lambda self: self.whole[0].memo if len({t.memo for t in self.whole}) == 1 else "")     # 整組相同才顯示在標題
    message = property(lambda self: self.whole[0].message)
    folder = property(lambda self: self.whole[0].folder)
    uploaded = property(lambda self: self.whole[0].uploaded)
    work_left = property(lambda self: next((x for t in self.whole if (x := t.work_left) is not None), None))
    alarm = property(lambda self: any(t.alarm for t in self.whole))
    haul = property(lambda self: next((x for x in ("run", "error", "space", "wait") if any(t.haul == x for t in self.whole)), "") if all(t.state == DONE for t in self.whole) and not self.x else "")
    h_pct = property(lambda self: max((t.h_pct for t in self.whole if t.haul == "run"), default=0))
    ended = property(lambda self: max((t.ended for t in self.whole if t.ended), default=None))
    expiry = property(lambda self: min((t.expiry for t in self.whole if t.expiry), default=None))

    @property
    def eta(self):
        return (self.size - self.done) / self.speed if self.speed > 0 else None

    @property
    def state(self):
        """最需要注意的狀態代表整組。"""
        have = {t.state for t in self.whole}
        return next(s for s in (RUN, FAIL, WAIT, PAUSE, DONE) if s in have)

    @property
    def x(self):
        """整組都下載完之後，解壓縮進行到哪裡；沒有要解的就是空字串。"""
        have = {t.x for t in self.whole} if all(t.state == DONE for t in self.whole) else ()
        return next((x for x in ("run", "wait", "hold", "parts") if x in have), "")

    @property
    def x_pct(self):
        return max((t.x_pct for t in self.whole if t.x == "run"), default=0)

    @property
    def status(self):
        n = sum(t.state == DONE for t in self.whole)
        bad = sum(t.state == FAIL or t.x == "fail" for t in self.whole)
        if not bad and self.alarm:
            return next(t.status for t in self.whole if t.alarm)
        if not bad and self.haul:
            return next(t.status for t in self.whole if t.haul == self.haul)
        return tr("{0} 個失敗", bad) if bad else tr("完成 {0}/{1}", n, len(self.whole)) if n < len(self.whole) else next(
            t.status for t in self.whole if t.x == self.x and t.x_pct == (self.x_pct if self.x == "run" else t.x_pct)) if self.x else tr("已完成")

    @property
    def color(self):
        return "red" if self.alarm or any(t.state == FAIL or t.x == "fail" for t in self.whole) else X_COLOR[self.x] if self.x else H_COLOR[self.haul] if self.haul else STATE_COLOR[self.state]


def units(tasks, grouped):
    """依目前順序分成可以一起搬動的單位：同連結的檔案，或單一檔案。"""
    if not grouped:
        return [[t] for t in tasks]
    by = {}
    for t in tasks:
        by.setdefault(t.link, []).append(t)
    return list(by.values())


COLUMNS = (1, 2, 4, 5, 6)        # 檔名以外看得到的欄。第 3 欄（速度）已併入第 4 欄，保留位置，以前存的欄寬才對得上


class TaskModel(QAbstractTableModel):
    """清單。同一個連結有兩個以上檔案時，前面多一列代表整組；搜尋時不分組。"""
    HEAD = ["檔案名稱", "大小", "進度", "速度", "速度，剩餘", "到期日", "狀態"]
    MOVABLE = True

    def __init__(self, engine):
        super().__init__(engine)
        self.engine, self.rows = engine, []
        self.state, self.grouped, self.closed = None, True, set()
        self.words = []                 # 搜尋的字，全部符合才顯示
        self.groups = {}
        self.sorted = -1, False         # 標題要顯示箭頭的欄 (欄, 是否由大到小)
        self.peek = None                # 搜尋時按標題，只改變顯示的順序 (欄, 是否由大到小)；結束搜尋就取消
        self.over = 5, True             # 「已完成」依哪一欄排序；預設最後完成的在最上面，不影響下載順序
        self.retheme()
        engine.changed.connect(self.refresh)

    def retheme(self):
        self.icons = {s: icon(k, STATE_COLOR[s]) for s, k in STATE_ICON.items()}
        self.x_icons = {x: icon(k, X_COLOR[x]) for x, k in (
            ("parts", "clock"), ("wait", "clock"), ("run", "zip"), ("ok", "check"), ("skip", "zip"), ("hold", "clock"), ("fail", "zipfail"))}
        self.key = icon("lock", "amber")
        self.arrows = {True: icon("closed", "soft"), False: icon("open", "soft")}
        self.inner = {}                 # 往右縮排的圖示

    def set_state(self, state):
        self.state = state
        self.refresh()
        self.headerDataChanged.emit(Qt.Horizontal, 0, len(self.HEAD) - 1)       # 「已完成」的標題不同

    def toggle(self, group, closed=None):
        closed = group.link not in self.closed if closed is None else closed
        (self.closed.add if closed else self.closed.discard)(group.link)
        self.refresh()

    def search(self, text):
        self.words = text.lower().split()
        if not self.words and self.peek:
            self.peek = None
            self.headerDataChanged.emit(Qt.Horizontal, 0, len(self.HEAD) - 1)
        self.refresh()

    @property
    def fixed(self):
        """顯示的順序不是下載順序，不能移動。"""
        return self.state == DONE or bool(self.peek)

    def shows(self, t):
        """目前的分類和搜尋看不看得到 t。在「未完成」搜尋時，已完成的也一起找。"""
        if not self.words:
            return matches(t, self.state)
        return self.hits(t) and (self.state is None or matches(t, self.state))

    def hits(self, t):
        """符合搜尋的字，不管在哪個分類。"""
        hay = " ".join((t.name, t.memo, t.message, t.link, t.title)).lower()
        return all(w in hay for w in self.words)

    @property
    def flat(self):
        """搜尋時不分組。"""
        return bool(self.words) or not self.grouped

    def open_groups(self):
        """目前展開、可以收合的整組。"""
        return [] if self.flat else [g for g in self.groups.values() if g.link not in self.closed]

    def fold_all(self, on):
        """on：全部收合，否則全部展開。正在下載的也一起。"""
        links = {g.link for g in self.groups.values()}
        self.closed = self.closed | links if on else self.closed - links
        self.refresh()

    def title(self, c):
        return tr("完成時間") if c == 5 and self.state == DONE else tr(self.HEAD[c])

    def ordered(self):
        """要顯示的順序。「已完成」和搜尋時有自己的排序，其他就是下載順序。"""
        over = self.state == DONE
        if not self.fixed:
            return self.engine.tasks
        c, down = self.over if over else self.peek

        def sort(items, key):
            have = [(k, x) for x in items if (k := key(x)) is not None]
            return [x for _, x in sorted(have, key=lambda p: p[0], reverse=down)] + [x for x in items if key(x) is None]
        key = lambda ts: MainWindow.sort_key(ts, 7 if c == 5 and over else c) if ts else None
        us = [sort(u, lambda t: key([t])) for u in units(self.engine.tasks, not self.flat)]
        return [t for u in sort(us, lambda u: key([t for t in u if not over or is_over(t)])) for t in u]

    def layout(self):
        if self.flat:
            return [t for t in self.ordered() if self.shows(t)]
        out, old, self.groups = [], self.groups, {}
        for unit in units(self.ordered(), True):
            left = [t for t in unit if self.shows(t)]
            if not left:
                continue
            if len(unit) > 1 and (len(left) > 1 or self.state is None):     # 其他分類只看得到組內一個檔案時，直接列出
                g = self.groups[unit[0].link] = old.get(unit[0].link) or Group(unit[0].link)
                g.tasks, g.whole = left, unit
                out.append(g)
                if g.link in self.closed:
                    continue
            out += left
        return out

    def refresh(self):
        rows = self.layout()
        if self.rows != rows:
            self.layoutAboutToBeChanged.emit()
            old = self.persistentIndexList()
            olds = [self.rows[i.row()] for i in old]
            self.rows = rows
            pos = {t: r for r, t in enumerate(rows)}
            self.changePersistentIndexList(
                old, [self.index(pos[t], i.column()) if t in pos else QModelIndex() for i, t in zip(old, olds)])
            self.layoutChanged.emit()
        elif self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, len(self.HEAD) - 1))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.HEAD)

    def flags(self, ix):
        if not ix.isValid():
            return Qt.ItemIsDropEnabled             # 只能放在兩列之間
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled

    def supportedDropActions(self):
        return Qt.MoveAction

    def mimeTypes(self):
        return [ROWS]

    def mimeData(self, indexes):
        m = QMimeData()
        m.setData(ROWS, b"1")                       # 內容看目前選取的列
        return m

    def headerData(self, s, orient, role=Qt.DisplayRole):
        if orient == Qt.Horizontal and role == Qt.DisplayRole:
            by = self.over if self.state == DONE else self.peek or self.sorted
            return self.title(s) + (("  ↓" if by[1] else "  ↑") if s == by[0] else "")
        if orient == Qt.Horizontal and role == Qt.TextAlignmentRole:
            return int(Qt.AlignVCenter | (Qt.AlignRight if s in (1, 3, 4) else Qt.AlignLeft))

    def mark(self, t):
        """名稱前面的圖示；組內的檔案往右縮排。"""
        if isinstance(t, Group):
            return self.arrows[t.link in self.closed]
        base = self.icons[WAIT] if t.haul else self.key if t.lock and t.state != FAIL else self.x_icons[t.x] if t.state == DONE and t.x else self.icons[t.state]
        if self.flat or t.link not in self.groups:
            return base
        key = base.cacheKey()
        if key not in self.inner:
            ratio = QGuiApplication.primaryScreen().devicePixelRatio() if QGuiApplication.primaryScreen() else 1
            pm = QPixmap(round(38 * ratio), round(18 * ratio))
            pm.setDevicePixelRatio(ratio)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(QRectF(20, 0, 18, 18), base.pixmap(QSize(96, 96), 1.0), QRectF(0, 0, 96, 96))
            p.end()
            self.inner[key] = pm
        return self.inner[key]

    def data(self, ix, role=Qt.DisplayRole):
        t, c = self.rows[ix.row()], ix.column()
        group = isinstance(t, Group)
        if role == Qt.DisplayRole:              # 只算要用的那一欄；每次重畫都會呼叫很多次
            if c == 0:
                top = None if group or self.flat else self.groups.get(t.link)
                return with_memo(t.name, "" if top and top.memo else t.memo)
            if c == 1:
                return "" if t.lock else human(t.size, True)
            if c == 4:
                return tr("{0}/s，{1}", human(t.speed), brief(t.eta)) if t.speed else tr("約 {0}", brief(t.work_left)) if t.work_left is not None else ""
            return (ended_text(t) if self.state == DONE else expiry_text(t)) if c == 5 else t.status if c == 6 else ""
        if role == Qt.UserRole:
            return t
        if role == Qt.DecorationRole and c == 0:
            return self.mark(t)
        if role == Qt.TextAlignmentRole and c in (1, 3, 4):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.BackgroundRole and group:
            return QColor(color("group"))
        if role == Qt.FontRole and group and c == 0:
            f = QApplication.font(); f.setBold(True)
            return f
        if role == Qt.ForegroundRole:
            if c == 6:
                return QColor(color(t.color if group else color_of(t)))
            if c == 5 and t.state != DONE and t.expiry and t.expiry - time.time() < 3 * 86400:
                return QColor(color("red"))
            if c in (1, 4, 5):                  # 次要資訊淡一點，檔名和進度才明顯
                return QColor(color("gray"))
        if role == Qt.ToolTipRole:
            if c == 5 and self.state == DONE:
                return tr("完成：{0}", f"{datetime.fromtimestamp(t.ended):%Y-%m-%d %H:%M}" if t.ended else tr("未知")) + "\n" + tr("到期日：{0}", expiry_text(t, True))
            if c == 5 and not t.lock:
                return expiry_text(t, True) + "\n" + tr("按兩下可修改到期日")
            if group:
                return tr("{0}\n{1}\n按兩下可以收合或展開", t.name, t.link) + self.said_by(t)
            if t.lock and t.state != FAIL:
                return tr("按「輸入密碼」，輸入後就會讀取檔案")
            if c == 6 and t.why:
                return t.why
            if c == 6 and (what := meaning(t)):
                return what + "\n\n" + tr("{0}\n{1}\n儲存到：{2}", t.name, t.link, self.place(t))
            return tr("{0}\n{1}\n儲存到：{2}", t.name, t.link, self.place(t)) + self.said_by(t)

    def look(self, r):
        """這一列畫面上看得到的全部內容；和上次相同就不用重畫。"""
        t = self.rows[r]
        return (t, *(self.data(self.index(r, c)) for c in range(len(self.HEAD))), self.mark(t).cacheKey(), t.color if isinstance(t, Group) else color_of(t),
                t.state, t.lock, t.x, t.x_pct, t.haul, t.h_pct, t.done * 100 // t.size if t.size else 0, remedy(t), bool(t.expiry and t.expiry - time.time() < 3 * 86400))

    @staticmethod
    def place(t):
        return f"{t.final.parent}" + (tr("（目前先放在 {0}）", t.path.parent) if t.home else "")

    @staticmethod
    def said_by(t):
        return "\n" + tr("寄件人留言：{0}", " ".join(t.message.split())[:300]) if t.message else ""


class TaskView(QTableView):
    """可以拖曳排序的清單，也接受從瀏覽器拖進來的連結。"""
    dropped = Signal(int)            # 放在第幾列之前
    linked = Signal(str)

    def __init__(self):
        super().__init__()
        self.setDragEnabled(True); self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDragDropOverwriteMode(False); self.setDropIndicatorShown(True)
        self.seen, self.skips = {}, 0       # {列: 上次的內容}；連續幾次只重畫部分

    def dataChanged(self, first, last, roles=()):
        """每 0.5 秒會通知一次整張清單，只重畫看得到而且有變化的列。每 10 次仍全部重畫一次，以防漏掉。"""
        m, top, end = self.model(), self.rowAt(0), self.rowAt(self.viewport().height() - 1)
        rows = range(max(0, top), (end if end >= 0 else m.rowCount() - 1) + 1) if top >= 0 else ()
        old, self.seen = self.seen, {r: m.look(r) for r in rows}
        self.skips = (self.skips + 1) % 10
        if not self.skips:
            return super().dataChanged(first, last, roles)
        for r in rows:
            if first.row() <= r <= last.row() and old.get(r) != self.seen[r]:
                super().dataChanged(m.index(r, 0), m.index(r, m.columnCount() - 1), roles)

    def paintEvent(self, e):
        super().paintEvent(e)
        if not self.model().rowCount():
            p = QPainter(self.viewport())
            p.setPen(QColor(color("gray")))
            p.drawText(self.viewport().rect(), Qt.AlignCenter, tr("找不到符合的任務") if self.model().words else tr("沒有未完成的任務。下載好的檔案在左側的「已完成」")
                       if self.model().state is None else tr("這個分類沒有任務"))

    def group_at(self, ix):
        t = ix.data(Qt.UserRole) if ix.isValid() else None
        return t if isinstance(t, Group) else None

    def mousePressEvent(self, e):
        ix = self.indexAt(e.position().toPoint())
        g = self.group_at(ix)
        if g and e.button() == Qt.LeftButton and ix.column() == 0 and e.position().x() - self.visualRect(ix).x() < 32:
            self.model().toggle(g)      # 點箭頭只收合，不改變選取
            return
        super().mousePressEvent(e)

    def keyPressEvent(self, e):
        g = self.group_at(self.currentIndex())
        if g and e.key() in (Qt.Key_Left, Qt.Key_Right):
            self.model().toggle(g, e.key() == Qt.Key_Left)
            return
        super().keyPressEvent(e)

    def dragEnterEvent(self, e):
        if LINK.search(e.mimeData().text()):
            return e.acceptProposedAction()
        super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if LINK.search(e.mimeData().text()):
            return e.acceptProposedAction()
        super().dragMoveEvent(e)

    def dropEvent(self, e):
        if e.source() is not self:
            if not LINK.search(e.mimeData().text()):
                return e.ignore()
            e.acceptProposedAction()
            return self.linked.emit(e.mimeData().text())
        y = e.position().toPoint().y()
        ix = self.indexAt(e.position().toPoint())
        row = self.model().rowCount() if not ix.isValid() else ix.row() + (y > self.visualRect(ix).center().y())
        e.setDropAction(Qt.IgnoreAction)        # 由主視窗調整佇列，不讓檢視元件自己刪列
        e.accept()
        self.dropped.emit(row)


class CellDelegate(QStyledItemDelegate):
    """選取的列也保留到期紅字與狀態顏色。"""

    def initStyleOption(self, opt, ix):
        super().initStyleOption(opt, ix)
        if opt.state & QStyle.State_Selected:
            opt.palette.setColor(QPalette.HighlightedText, theme.deep(ix.data(Qt.ForegroundRole) or QColor(color("text"))))


class ProgressDelegate(CellDelegate):
    def paint(self, p, opt, ix):
        super().paint(p, opt, ix)
        t = ix.data(Qt.UserRole)
        if t.lock:
            return
        pct = t.x_pct if t.x == "run" else t.h_pct if t.haul == "run" else t.done * 100 // t.size if t.size else 100 * (t.state == DONE)
        frac = pct / 100
        r = QRectF(opt.rect).adjusted(8, 0, -8, 0)
        bar = QRectF(r.left(), r.center().y() - 4, max(10, r.width() - 46), 8)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color("track")))
        p.drawRoundedRect(bar, 4, 4)
        if frac > 0:
            p.setBrush(QColor(color("blue" if t.x == "run" or t.haul == "run" else t.color if isinstance(t, Group) else "red" if t.x == "fail" else STATE_COLOR[t.state])))
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(8, bar.width() * frac), 8), 4, 4)
        p.setPen(QColor(color("text")))
        p.drawText(QRectF(bar.right(), r.top(), 46, r.height()), Qt.AlignRight | Qt.AlignVCenter, "" if t.x == "run" and t.status == tr("解壓縮中") else f"{pct}%")
        p.restore()


MEANING = {
    "驗證中": "下載好了，正在檢查檔案有沒有損壞。不會用到網路，檔案越大需要越久。",
    "等待驗證": "下載好了，等其他檔案驗證或解壓縮完就會開始。輪流做比同時做快。",
    "驗證暫停": "你正在用電腦，離開後會從原處繼續。可以在「選項 → 進階設定 → 排程與速度」關閉。",
    "等待額度": "網站暫時不讓你下載更多，會自動再試。不想等可以按「開始」。",
    "等待重試": "網站要求放慢，時間到會自動繼續。",
    "等待網路": "連不到 transfer.it，網路恢復後會自動繼續。",
    "等待空間": "磁碟空間不足，清出空間後會自動繼續。",
    "等前面的處理完": "比較快的硬碟快滿了，前面的檔案解壓縮或搬走後就會開始。",
    "等待時段": "還沒到你設定的下載時段，時間到會自動開始。",
    "等待接電源": "正在使用電池，插上電源後會自動繼續。",
    "暫時停止": "你選了暫停一段時間，時間到會自動繼續。",
    RUN: "正在下載。中斷或關閉程式，都可以從中斷處繼續。",
    WAIT: "前面的檔案下載完就會開始。想先下載這個，按右鍵選「立即下載」。",
    PAUSE: "不會自動開始。選取後按「開始」，會從中斷處繼續。",
}
X_MEANING = {
    "parts": "這是分割檔，同一套全部下載完才能解壓縮。",
    "wait": "同一顆硬碟一次只驗證或解壓縮一個，輪到了就會開始。",
    "run": "正在解壓縮。中途關閉程式，下次要從頭解壓縮；壓縮檔不會壞。",
}


def meaning(t):
    """滑鼠移到狀態上時，用一句話說明意思。"""
    if t.alarm:
        return tr("RAR5 可以提早檢查密碼。下載會繼續，現在就可以按「輸入密碼」換掉。") + ("" if isinstance(t, Group) else "\n" + tr("目前：{0}", t.plain_status))
    if t.state == DONE and t.haul:
        return tr("下載好了，正從比較快的硬碟搬到儲存資料夾。")
    if t.state == DONE:
        return tr("解開的檔案在：{0}", t.x_dir) if t.x == "ok" and t.x_dir else tr(X_MEANING[t.x]) if t.x in X_MEANING else ""
    if t.state == PAUSE and t.start_at:
        return tr("時間到會自動開始，程式要保持開啟。")
    return tr(MEANING.get(t.note) or MEANING.get(t.state, "")) if t.state != FAIL else ""


def remedy(t):
    """失敗時可以直接做的事：password（輸入密碼）、retry（重試）或空字串。"""
    if t.alarm:
        return "password"
    if isinstance(t, Group):
        return ""
    if t.lock and t.state != FAIL:
        return "password"
    if t.state == FAIL:
        return "" if t.hopeless else "retry"
    return "" if t.state != DONE or t.x != "fail" else "password" if t.x_note == "解壓密碼錯誤" else "retry"


class NameDelegate(CellDelegate):
    """剛完成、還沒看過的，檔名右邊畫一個「新」。"""

    def fresh(self, ix):
        t = ix.data(Qt.UserRole)
        return ix.model().state == DONE and any(x.fresh for x in (t.whole if isinstance(t, Group) else [t]))

    def paint(self, p, opt, ix):
        if not self.fresh(ix):
            return super().paint(p, opt, ix)
        text, m = tr("新"), opt.fontMetrics
        w = m.horizontalAdvance(text) + 14
        box = QRectF(opt.rect.right() - w - 6, opt.rect.center().y() - 10, w, 20)
        full = QStyleOptionViewItem(opt); self.initStyleOption(full, ix); full.text = ""; full.icon = QIcon()
        QApplication.style().drawControl(QStyle.CE_ItemViewItem, full, p, opt.widget)       # 底色要填滿整格
        opt = QStyleOptionViewItem(opt); opt.rect = opt.rect.adjusted(0, 0, -w - 12, 0)
        super().paint(p, opt, ix)
        p.save()
        p.setRenderHint(QPainter.Antialiasing); p.setPen(Qt.NoPen); p.setBrush(QColor(color("blue"))); p.drawRoundedRect(box, 6, 6)
        p.setPen(QColor("white")); p.drawText(box, Qt.AlignCenter, text)
        p.restore()


class StatusDelegate(CellDelegate):
    """狀態畫成淡色標籤，失敗時右邊有按鈕。底色由文字顏色調淡，深色和淺色都適用。"""
    clicked = Signal(object, str)

    @staticmethod
    def button(opt, ix):
        """(文字, 位置)；不需要按鈕時文字是空的。"""
        what = remedy(ix.data(Qt.UserRole))
        text = {"password": tr("輸入密碼"), "retry": tr("重試")}.get(what, "")
        w = opt.fontMetrics.horizontalAdvance(text) + 18 if text else 0
        return what, text, QRectF(opt.rect.right() - w - 5, opt.rect.center().y() - 11, w, 23)

    def editorEvent(self, e, model, opt, ix):
        if e.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick) and e.button() == Qt.LeftButton:
            what, _, box = self.button(opt, ix)
            if what and box.contains(e.position()):
                if e.type() == QEvent.MouseButtonRelease:
                    self.clicked.emit(ix.data(Qt.UserRole), what)
                return True
        return super().editorEvent(e, model, opt, ix)

    def initStyleOption(self, opt, ix):
        super().initStyleOption(opt, ix)
        opt.text = ""                           # 文字畫在標籤裡

    def paint(self, p, opt, ix):
        super().paint(p, opt, ix)
        tone = ix.data(Qt.ForegroundRole)
        if opt.state & QStyle.State_Selected or theme.now["back"] == theme.LIGHT["back"]:       # 深色只有選取時不夠清楚
            tone = theme.deep(tone)
        _, action, button = self.button(opt, ix)
        m, room = opt.fontMetrics, opt.rect.width() - 28 - (button.width() + 4 if action else 0)
        text = m.elidedText(ix.data(), Qt.ElideRight, max(10, room))
        box = QRectF(opt.rect.left() + 6, opt.rect.center().y() - 11, min(m.horizontalAdvance(text), room) + 18, 23)
        back = QColor(tone); back.setAlpha(30)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen); p.setBrush(back); p.drawRoundedRect(box, 6, 6)
        p.setPen(tone); p.drawText(box, Qt.AlignCenter, text)
        if action:
            p.setPen(QColor(color("edge"))); p.setBrush(QColor(color("card"))); p.drawRoundedRect(button, 6, 6)
            p.setPen(QColor(color("blue"))); p.drawText(button, Qt.AlignCenter, action)
        p.restore()


class SpeedGraph(QWidget):
    """工具列右側的即時速度：大字是現在的速度，下面是最近一分鐘的最高速度，背景是這一分鐘的變化。
    下載中是藍色，放慢時是橘色，沒有下載時只有灰色文字。視窗變窄時可以縮到 SLIM 這麼寬。"""
    WIDE, SLIM = 190, 120

    def __init__(self):
        super().__init__()
        self.setFixedSize(self.WIDE, 46)
        self.points = deque([0.0] * 60, 60)
        self.slow = False
        self.tell()

    def push(self, v, slow=False):
        self.points.append(v)
        self.slow = slow
        self.tell()
        if self.isVisible():
            self.update()

    def words(self):
        """(數字, 單位, 第二行)"""
        now, top = self.points[-1], max(self.points)
        number, unit = human(now, True).split(" ") if now else ("0", "MB")
        return number, unit + "/s", tr("最高 {0}/s", human(top, True)) if top else tr("沒有下載")

    def tell(self):
        number, unit, note = self.words()
        self.setAccessibleName(f"{number} {unit}")
        self.setToolTip(tr("目前的總速度。曲線和最高速度是最近一分鐘的") + ("\n" + tr("橘色表示現在有放慢下載") if self.slow else ""))

    def curve(self, r):
        """最近一分鐘的平滑曲線；先取三秒平均，線條才不會抖動。"""
        v = list(self.points)
        v = [sum(v[max(0, i - 2):i + 1]) / len(v[max(0, i - 2):i + 1]) for i in range(len(v))]
        top, step = max(max(v) * 1.1, 1), r.width() / (len(v) - 1)
        q = [QPointF(r.left() + i * step, r.bottom() - x / top * r.height()) for i, x in enumerate(v)]
        path = QPainterPath(q[0])
        for i in range(len(q) - 1):
            before, after = q[max(0, i - 1)], q[min(len(q) - 1, i + 2)]
            path.cubicTo(q[i] + (q[i + 1] - before) / 6, q[i + 1] - (after - q[i]) / 6, q[i + 1])
        return path

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        r = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        back = QColor(color("back"))
        p.setPen(QColor(color("line"))); p.setBrush(back); p.drawRoundedRect(r, 8, 8)

        def shade(name, alpha):
            c = QColor(color(name)); c.setAlpha(alpha)
            return c
        if any(self.points):
            tone = "amber" if self.slow else "blue"
            inside = QPainterPath(); inside.addRoundedRect(r.adjusted(.5, .5, -.5, -.5), 7, 7)
            p.save(); p.setClipPath(inside)
            line = self.curve(r.adjusted(0, 10, 0, -2))
            area = QPainterPath(line); area.lineTo(r.bottomRight()); area.lineTo(r.bottomLeft()); area.closeSubpath()
            fill = QLinearGradient(0, r.top(), 0, r.bottom()); fill.setColorAt(0, shade(tone, 95)); fill.setColorAt(1, shade(tone, 12))
            p.fillPath(area, fill)
            p.setPen(QPen(QColor(color(tone)), 1.8)); p.setBrush(Qt.NoBrush); p.drawPath(line)
            end = min(130.0, r.width() * .78)           # 左邊漸層淡出，文字才清楚
            fade = QLinearGradient(0, 0, end, 0)
            for at, alpha in ((0, 255), (.6, 232), (1, 0)):
                fade.setColorAt(at, shade("back", alpha))
            p.fillRect(QRectF(0, 0, end, self.height()), fade)
            p.restore()
        number, unit, note = self.words()
        big, small = QFont(self.font()), QFont(self.font())
        big.setPixelSize(18); big.setWeight(QFont.DemiBold); small.setPixelSize(11)
        p.setFont(big); p.setPen(QColor(color("text" if self.points[-1] else "soft"))); p.drawText(QPointF(11, 22), number)
        x = 11 + QFontMetricsF(big).horizontalAdvance(number) + 4
        p.setFont(small); p.setPen(QColor(color("soft"))); p.drawText(QPointF(x, 22), unit); p.drawText(QPointF(11, 38), note)


def row_of(*widgets, stretch=None):
    """一列元件。包成 QWidget，因為直接把 layout 交給 QFormLayout 會在結束時重複釋放記憶體。"""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    for x in widgets:
        lay.addWidget(x, 1 if x is stretch else 0)
    if stretch is None:
        lay.addStretch()
    return w


class MaskDelegate(QStyledItemDelegate):
    """密碼欄：平常顯示圓點，不透露長度；編輯時才看得到。"""
    shown = False

    def displayText(self, value, locale):
        return value if self.shown or not value else DOTS


def next_at(at):
    """下一次到這個時間的時間點；今天已經過了就是明天。"""
    when = QDateTime.currentDateTime(); when.setTime(at)
    return (when if when > QDateTime.currentDateTime() else when.addDays(1)).toSecsSinceEpoch()


def recent_folders(settings):
    """最近用過的儲存資料夾，最近的在前面。"""
    try:
        saved = json.loads(settings.value("folders", "[]"))
    except (ValueError, TypeError):
        saved = []
    return [x for x in saved if isinstance(x, str)] if isinstance(saved, list) else []


def keep_folder(settings, folder):
    """記住用過的資料夾，最多 6 個（目前這個加上 5 個以前的）。"""
    same = os.path.normcase(folder)
    settings.setValue("folders", json.dumps([folder, *(x for x in recent_folders(settings) if os.path.normcase(x) != same)][:6]))


class PurposeHints(QCompleter):
    """輸入用途時的建議清單。每一行右邊有「×」，按了就不再建議；用鍵盤選到那一行時按 Delete 也可以。"""
    CROSS = 28

    class Row(QStyledItemDelegate):
        def paint(self, p, opt, ix):
            box = QRect(opt.rect)
            opt.rect = box.adjusted(0, 0, -PurposeHints.CROSS, 0)
            view = self.parent()
            if opt.state & (QStyle.State_Selected | QStyle.State_MouseOver):
                p.fillRect(box, QColor(color("select")))
            super().paint(p, opt, ix)
            at = view.mapFromGlobal(QCursor.pos())
            hot = box.contains(at) and at.x() >= box.right() - PurposeHints.CROSS
            p.save(); p.setPen(QColor(color("red" if hot else "gray")))
            p.drawText(box.adjusted(box.width() - PurposeHints.CROSS, 0, 0, 0), Qt.AlignCenter, "×"); p.restore()

        def sizeHint(self, opt, ix):
            return QSize(super().sizeHint(opt, ix).width() + PurposeHints.CROSS, max(26, opt.fontMetrics.height() + 8))

    class View(QListView):
        """按在「×」上不算選了那一行。"""

        def cross(self, e):
            ix = self.indexAt(e.position().toPoint())
            return ix if ix.isValid() and e.position().x() >= self.visualRect(ix).right() - PurposeHints.CROSS else None

        def mousePressEvent(self, e):
            if not self.cross(e):
                super().mousePressEvent(e)

        def mouseReleaseEvent(self, e):
            if not (ix := self.cross(e)):
                super().mouseReleaseEvent(e)
            elif e.button() == Qt.LeftButton:
                self.drop(ix.data())

        def mouseMoveEvent(self, e):
            super().mouseMoveEvent(e)
            self.viewport().update()

    class Keys(QObject):
        """QCompleter 會先把 Delete 交給輸入框，所以要更早攔下來。"""

        def eventFilter(self, w, e):
            if e.type() != QEvent.KeyPress or e.key() != Qt.Key_Delete or not w.currentIndex().isValid():
                return False                    # 視窗關閉途中也會收到其他事件，不能去碰清單
            w.drop(w.currentIndex().data())
            return True

    def __init__(self, edit, engine):
        super().__init__(edit)
        self.edit, self.engine = edit, engine
        self.view = v = self.View()
        v.drop = self.drop
        self.setPopup(v)
        self.setModel(QStringListModel(self))
        self.setCaseSensitivity(Qt.CaseInsensitive); self.setFilterMode(Qt.MatchContains)
        edit.setCompleter(self)
        self.activated.connect(edit.setText)    # 輸入框沒有游標時，系統不會自己填入
        edit.textEdited.connect(lambda _: self.model().setStringList(self.engine.purposes()))
        v.setItemDelegate(self.Row(v)); v.setMouseTracking(True); v.setEditTriggers(QAbstractItemView.NoEditTriggers)
        v.setToolTip(tr("按「×」就不再建議這段文字。已經寫在檔案上的用途不會變"))
        self.keys = self.Keys(self)
        v.installEventFilter(self.keys)

    def show_all(self):
        """按了輸入框右邊的箭頭：列出全部。"""
        self.model().setStringList(self.engine.purposes())
        self.edit.setFocus()
        self.setCompletionPrefix("")
        self.complete()

    def drop(self, text):
        self.engine.forget_purpose(text)
        self.model().setStringList(self.engine.purposes())
        self.complete() if self.completionCount() else self.popup().hide()


class PurposeDialog(QDialog):
    def __init__(self, parent, label, now, engine):
        super().__init__(parent)
        self.setWindowTitle(tr("用途"))
        self.edit = QLineEdit(now, maxLength=100)
        self.hints = PurposeHints(self.edit, engine)
        self.arrow = recall(self.edit, engine.purposes, tr("以前寫過的用途"), self.hints.show_all)
        ok, cancel = QPushButton(tr("確定"), default=True), QPushButton(tr("取消")); cancel.setAutoDefault(False)
        ok.clicked.connect(self.accept); cancel.clicked.connect(self.reject)
        box = QVBoxLayout(self); box.setContentsMargins(18, 16, 18, 14); box.setSpacing(10)
        row = QHBoxLayout(); row.addStretch(); row.addWidget(ok); row.addWidget(cancel)
        box.addWidget(QLabel(label, wordWrap=True)); box.addWidget(self.edit); box.addLayout(row)
        self.resize(420, self.sizeHint().height()); self.edit.selectAll()


def ask_purpose(parent, label, now, engine):
    """輸入用途，可以選以前用過的。取消時回傳 None。"""
    d = PurposeDialog(parent, label, now, engine)
    text = clean_purpose(d.edit.text()) if d.exec() == QDialog.Accepted else None
    d.deleteLater()
    return text


def clean_purpose(text):
    return " ".join(text.split())[:100]


def recall(edit, items, tip, popup=None):
    """在輸入框右邊加上箭頭，按下去可以選以前用過的內容。popup：有自己的清單時用它。"""
    a = edit.addAction(icon("open", "gray"), QLineEdit.TrailingPosition); theme.put_icon(a, "open", "gray")
    a.setToolTip(tip)

    def show():
        if popup and items():
            return popup()
        m = QMenu(edit)
        for x in items():
            m.addAction(x.replace("&", "&&")).triggered.connect(lambda _=False, x=x: edit.setText(x))
        if m.isEmpty():
            m.addAction(tr("（還沒有紀錄）")).setEnabled(False)
        m.setAttribute(Qt.WA_DeleteOnClose)
        m.popup(edit.mapToGlobal(QPoint(0, edit.height())))
    a.triggered.connect(lambda: show())
    return a


def run_beside(d):
    """執行對話框，只擋住主視窗。會開著一段時間的視窗用這個，途中跳出的「新增下載」和倒數提示才按得動。"""
    d.setWindowModality(Qt.WindowModal)
    return d.exec()


def blocker():
    """正在擋住整個程式的詢問視窗；沒有就是 None。"""
    d = QApplication.activeModalWidget()
    return d if d and d.windowModality() == Qt.ApplicationModal else None


def hide_text(edit):
    """遮住輸入框裡的密碼，按右邊的眼睛圖示才顯示。"""
    edit.setEchoMode(QLineEdit.Password)
    eye = edit.addAction(icon("eye"), QLineEdit.TrailingPosition); theme.put_icon(eye, "eye")
    eye.setToolTip(tr("顯示或隱藏密碼")); eye.setCheckable(True)
    eye.toggled.connect(lambda on: edit.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
    return eye


def ask_secret(parent, title, label):
    """輸入密碼，預設遮住，可按眼睛圖示顯示。取消時回傳空字串。"""
    d = QInputDialog(parent)
    d.setWindowTitle(title); d.setLabelText(label); d.setTextEchoMode(QLineEdit.Password)
    d.setOkButtonText(tr("確定")); d.setCancelButtonText(tr("取消"))
    hide_text(d.findChild(QLineEdit))
    ok = d.exec() == QDialog.Accepted
    text = trim(d.textValue()) if ok else ""
    d.deleteLater()
    return text


class SevenZip(QObject):
    """在背景安裝 7-Zip。獨立於視窗，安裝到一半關掉視窗也沒關係。"""
    done = Signal(bool)
    busy = False

    def start(self, parent):
        """先說明再安裝；使用者同意才會開始。"""
        box = QMessageBox(QMessageBox.Question, tr("安裝 7-Zip"), tr("要現在安裝 7-Zip 嗎？"), parent=parent)
        box.setInformativeText(tr("會用 Windows 內建的 winget 從官方來源下載並安裝，並同意 7-Zip 的授權條款。\nWindows 可能會跳出權限確認，請按「是」。"))
        go = box.addButton(tr("安裝"), QMessageBox.AcceptRole); cancel = box.addButton(tr("取消"), QMessageBox.RejectRole)
        box.setDefaultButton(go); box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is go and not self.busy:
            self.busy = True

            def work():
                code = system.install_7zip()
                log.event(f"install 7-zip: {code}")
                self.busy = False
                try:
                    self.done.emit(any((r := extractor.resolve_tool(p)) and r[1] == extractor.SEVEN for p in extractor.find_tools()))
                except RuntimeError:            # 程式正在結束
                    pass
            threading.Thread(target=work, daemon=True).start()


seven = SevenZip()


class SevenButton(QPushButton):
    """「一鍵安裝 7-Zip」。電腦沒有 winget 時不顯示。"""

    def __init__(self, refresh):
        super().__init__()
        self.setAutoDefault(False)
        self.refresh, self.mine, self.needed = refresh, False, False
        self.clicked.connect(self.go)
        seven.done.connect(self.finished)

    def need(self, needed):
        self.needed = needed
        self.setText(tr("正在安裝 7-Zip…") if seven.busy else tr("一鍵安裝 7-Zip"))
        self.setEnabled(not seven.busy)
        self.setVisible(needed and bool(system.winget()))

    def go(self):
        self.mine = True
        seven.start(self.window())
        self.need(self.needed)

    def finished(self, ok):
        self.need(self.needed)
        self.refresh()
        if self.mine and not ok:
            QMessageBox.warning(self.window(), tr("安裝 7-Zip"), tr("沒有安裝成功，可能是取消了權限確認，或公司電腦不允許安裝。\n可以按 7-Zip 的連結到官方網站下載。"))
        self.mine = False


class Toast(QWidget):
    """螢幕正中間的小提示：倒數後自動開始下載，不搶走目前視窗的焦點。滑鼠移上去時暫停倒數，也可以拖到旁邊。"""
    go = Signal(); edit = Signal(); cancel = Signal()

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setObjectName("toast"); self.setAttribute(Qt.WA_StyledBackground); self.setAttribute(Qt.WA_ShowWithoutActivating)
        box = QVBoxLayout(self); box.setContentsMargins(18, 14, 18, 14); box.setSpacing(8)
        self.title = QLabel(objectName="section", wordWrap=True); self.hint = QLabel(objectName="hint", wordWrap=True)
        box.addWidget(self.title); box.addWidget(self.hint)
        self.always = QCheckBox(tr("以後先開視窗讓我確認，不要直接下載"))      # 和新增視窗的「以後直接下載」是一對
        self.always.setToolTip(tr("這次照樣處理，下次複製連結才會先打開新增視窗。也能在「選項」改回來"))
        box.addWidget(self.always)
        self.b_go, self.b_edit, self.b_cancel = QPushButton(tr("立即開始")), QPushButton(tr("修改…")), QPushButton(tr("取消"))
        row = QHBoxLayout(); row.addStretch()
        for b, signal in ((self.b_go, self.go), (self.b_edit, self.edit), (self.b_cancel, self.cancel)):
            b.clicked.connect(lambda _=False, signal=signal: signal.emit())
            row.addWidget(b)
        box.addLayout(row)
        self.timer = QTimer(self, interval=1000, timeout=self.tick)
        self.setFixedWidth(460)

    def begin(self, text, hint):
        """開始或重新倒數。"""
        if not self.isVisible():
            self.always.setChecked(False)
        self.text, self.left = text, AUTO_WAIT
        self.hint.setText(hint)
        self.show_left()
        self.buttons(True)
        self.appear()

    def buttons(self, on):
        for b in (self.b_go, self.b_edit, self.b_cancel, self.always):
            b.setVisible(on)

    def sample(self):
        """剛開啟這個功能時，讓使用者知道提示會出現在哪裡。"""
        self.text, self.left = "", AUTO_WAIT
        self.title.setText(tr("已開啟「直接下載」"))
        self.hint.setText(tr("之後複製 transfer.it 連結，會在這裡倒數 {0} 秒再自動加入。", AUTO_WAIT))
        self.buttons(False)
        self.appear()

    def appear(self):
        """顯示在滑鼠所在的螢幕正中間。已經顯示時不移動，可能被拖到別的位置了。"""
        self.adjustSize()
        self.mouse = QCursor.pos()              # 滑鼠本來就停在中間時不算「移上去」，否則會一直不倒數
        screen = QGuiApplication.screenAt(self.mouse) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        if not self.isVisible():
            self.move(area.center() - self.rect().center())
        self.show(); self.raise_(); self.timer.start()
        log.event(f"countdown shown at {self.x()},{self.y()} size {self.width()}x{self.height()} on {area.width()}x{area.height()}")

    def show_left(self):
        self.title.setText(tr("{0}，{1} 秒後自動加入", self.text, self.left))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.windowHandle():
            self.windowHandle().startSystemMove()       # 擋住要複製的密碼時，可以拖開

    def tick(self):
        if self.underMouse() and QCursor.pos() != self.mouse:
            return
        self.left -= 1
        if self.text:
            self.show_left()
        if self.left <= 0:
            self.stop()
            if self.text:                       # 空的是示範，沒有東西要加入
                self.go.emit()

    def stop(self):
        self.timer.stop(); self.hide()


def same_draft(a, b):
    """兩批的設定（AddDialog.details）是否相同；沒有設定的視為相同。"""
    try:
        a, b = json.loads(a), json.loads(b)
        for d in (a, b):
            if d["mode"] != "later":
                d.pop("at", None)           # 沒有定時，時間不重要
        return a == b
    except (ValueError, TypeError, KeyError):
        return True


class AddDialog(QDialog):
    """新增下載。非強制視窗：可以一邊開著，一邊在瀏覽器複製連結與密碼。"""
    submitted = Signal()
    dropped = Signal()                  # 按了取消，內容已經清掉
    SIZES = {False: QSize(500, 600), True: QSize(500, 500)}     # 預設大小：{是否收起更多設定: 大小}。連結的長度固定，不用太寬
    PW_WIDTH = 170

    def __init__(self, settings, vault):
        if lang.now == "en":            # 英文的字比較長
            self.SIZES = {k: QSize(560, v.height()) for k, v in self.SIZES.items()}
        if not settings.contains("add_slim"):       # 以前記住的寬度換成新的一次，之後自己拉的照樣記住
            for key in ("add_size", "add_size_compact", "add_pw_width"):
                settings.remove(key)
            settings.setValue("add_slim", True)
        self.pinned = settings.value("add_top", True, bool)
        super().__init__(None, Qt.Window | (Qt.WindowStaysOnTopHint if self.pinned else Qt.Widget))
        self.compact = settings.value("add_compact", True, bool)      # True 時收起「更多設定」
        self.vault, self.settings = vault, settings
        self.auto = False               # 正在倒數，視窗沒有打開也要接受密碼
        self.latest = []                # 最近加入的連結，下載密碼會記給它們
        self.purposes, self.forget_purpose = lambda: [], lambda *a: None      # 以前用過的用途，和不再建議的方法，由主視窗提供
        self.until = 0.0
        self.recent = []                # 最近加入、還沒有密碼的連結；下一次複製的文字會填給它們
        self.setWindowTitle(tr("新增下載"))
        self.setWindowIcon(icon("app"))
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(10)
        self.b_paste, self.b_del, self.b_mode, self.b_pin = b_paste, b_del, *_ = [QPushButton() for _ in range(4)]
        self.eye = QPushButton(checkable=True)
        head = QHBoxLayout()
        self.hint = QLabel(tr("壓縮檔沒有密碼就留空。連結需要下載密碼時，加入後按清單上的「輸入密碼」"), wordWrap=True)
        self.hint.setMinimumWidth(130)
        box.addWidget(self.hint)
        head.addStretch()
        for b in (self.eye, b_paste, b_del, self.b_pin):
            head.addWidget(b)
        for b in (self.eye, b_paste, b_del, self.b_mode, self.b_pin):
            b.setAutoDefault(False)
        self.b_mode.setObjectName("link"); self.b_mode.clicked.connect(lambda: self.set_compact(not self.compact))
        self.b_pin.clicked.connect(lambda: self.set_pinned(not self.pinned))
        box.addLayout(head)
        self.table = t = QTableWidget(1, 2)
        t.setHorizontalHeaderLabels([tr("連結"), tr("解壓縮密碼")])
        t.horizontalHeader().setStretchLastSection(True)       # 拖曳兩欄中間的線調整寬度
        t.horizontalHeader().setMinimumSectionSize(80)
        t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        t.horizontalHeader().setHighlightSections(False)
        t.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        t.setMinimumHeight(72)
        self.pw_width, self.fitting = settings.value("add_pw_width", self.PW_WIDTH, int), False
        t.horizontalHeader().sectionResized.connect(self.dragged)
        t.viewport().installEventFilter(self)
        t.verticalHeader().hide(); t.verticalHeader().setDefaultSectionSize(34)
        t.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.AnyKeyPressed
                          | QAbstractItemView.SelectedClicked | QAbstractItemView.EditKeyPressed)
        t.setTabKeyNavigation(False)
        t.itemChanged.connect(self.edited)
        self.mask = MaskDelegate(t)
        t.setItemDelegateForColumn(1, self.mask)
        self.eye.toggled.connect(self.show_passwords)
        box.addWidget(t, 1)
        b_paste.clicked.connect(self.paste); b_del.clicked.connect(self.remove_rows)
        a = QAction(t); a.setShortcut(QKeySequence.Paste); a.setShortcutContext(Qt.WidgetShortcut)
        a.triggered.connect(self.paste); t.addAction(a)
        self.shared = QCheckBox(tr("全部連結共用同一個密碼"))
        self.shared.setToolTip(tr("取消勾選，就能在表格裡分開填"))
        self.one_pw = QLineEdit(echoMode=QLineEdit.Password, placeholderText=tr("輸入一次，全部連結都會填入"))
        self.count = QLabel(objectName="hint"); self.count.setMinimumWidth(56)
        self.share_row = row_of(self.shared, self.one_pw, self.count, stretch=self.one_pw); self.share_row.hide()
        self.one_pw.setVisible(False); self.count.setVisible(False)
        self.shared.toggled.connect(self.set_shared); self.one_pw.textEdited.connect(self.share)
        self.one_pw.textChanged.connect(lambda text: self.count.setText(tr("{0} 個字", len(text)) if text else ""))
        box.addWidget(self.share_row)
        self.result = QLabel(wordWrap=True)
        box.addWidget(self.result)
        self.grown = 0                      # 視窗為了顯示說明多出來的高度，不算進記住的大小
        self.known, self.past = {}, ""      # 沒有放進來的連結 {連結: (密碼, 說明)}，以及「以前下載過」的說明
        self.notice = QLabel(objectName="notice", wordWrap=True, textFormat=Qt.RichText); self.notice.hide()
        self.notice.linkActivated.connect(lambda _: self.add_pairs([(link, pw) for link, (pw, _) in self.known.items()]))
        box.addWidget(self.notice)

        self.form = form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setVerticalSpacing(10)
        self.folder = QLineEdit(settings.value("folder", default_folder()))
        self.folder.textChanged.connect(self.check)
        pick = QPushButton(tr("瀏覽…")); pick.setAutoDefault(False); pick.clicked.connect(self.pick)
        form.addRow(tr("儲存到："), row_of(self.folder, pick, stretch=self.folder))
        self.space = QLabel(objectName="hint")
        form.addRow("", self.space)
        self.purpose = QLineEdit(maxLength=100, placeholderText=tr("可不填，例如：客戶 A 的測試影片"))
        self.hints = PurposeHints(self.purpose, self)
        self.arrows = [recall(self.folder, self.folders, tr("最近用過的資料夾")), recall(self.purpose, lambda: self.purposes(), tr("以前寫過的用途"), self.hints.show_all)]
        form.addRow(tr("用途："), self.purpose)
        self.has_exp = QCheckBox(tr("我知道到期日"))
        self.exp = QDateTimeEdit(QDateTime.currentDateTime().addDays(7), calendarPopup=True)
        self.exp.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.exp.setEnabled(False)
        self.has_exp.toggled.connect(self.exp.setEnabled)
        self.exp_row = row_of(self.has_exp, self.exp)
        form.addRow(tr("到期日："), self.exp_row)
        self.now = QRadioButton(tr("立即開始"), checked=True)
        self.manual = QRadioButton(tr("先加入，不下載"))
        self.later = QRadioButton(tr("定時開始"))
        self.at = QTimeEdit(QTime(23, 0))
        self.at.setDisplayFormat("HH:mm"); self.at.setEnabled(False)
        self.when = QLabel(objectName="hint")
        self.later.toggled.connect(self.at.setEnabled)
        for signal in (self.later.toggled, self.manual.toggled, self.at.timeChanged, self.has_exp.toggled, self.exp.dateTimeChanged):
            signal.connect(self.show_when)
        self.start_row = row_of(self.now, self.manual, self.later, self.at)
        form.addRow(tr("開始方式："), self.start_row)
        form.addRow("", self.when)
        box.addLayout(form)
        self.direct = QCheckBox(tr("以後直接下載，不用再開這個視窗"))
        self.direct.setToolTip(tr("按「加入下載」後生效。之後複製連結會倒數 {0} 秒再自動加入，可以取消，也能在「選項」改回來", AUTO_WAIT))
        box.addWidget(self.direct)
        self.offer()
        self.brief = QLabel(objectName="hint")      # 收起「更多設定」時，用一行字說明改過的設定

        self.ok = QPushButton(tr("加入下載"), default=True)
        keep = QPushButton(tr("存成草稿")); cancel = QPushButton(tr("取消"))
        keep.setToolTip(tr("關閉視窗但保留全部內容，下次開啟時還在"))
        for b in (keep, cancel):
            b.setAutoDefault(False)
        row = QHBoxLayout(); row.addWidget(self.b_mode); row.addWidget(self.brief, 1)
        for b in (self.ok, keep, cancel):
            row.addWidget(b)
        box.addLayout(row)
        self.ok.clicked.connect(self.submitted.emit)
        keep.clicked.connect(self.keep)
        cancel.clicked.connect(self.reject)
        self.use_defaults()
        if vault.pending:
            self.restore(settings.value("draft", ""))
        self.add_pairs(vault.pending)
        self.check()
        self.set_compact(self.compact, first=True)
        self.place()

    def offer(self):
        """還沒開啟「直接下載」時才顯示那個勾選；每次打開都要重新勾，避免不小心開啟。"""
        self.direct.setChecked(False)
        self.direct.setVisible(self.settings.value("watch", True, bool) and not self.settings.value("auto", False, bool))

    # ---------- 視窗大小 ----------
    def _key(self):
        return "add_size_compact" if self.compact else "add_size"

    def set_compact(self, on, first=False):
        """收起或展開到期日和開始方式。兩種模式各自記住大小。"""
        if not first:
            if self.isMaximized():
                self.showNormal()
            self.save_size()
            self.compact = on
            self.settings.setValue("add_compact", on)
        for w in (self.exp_row, self.start_row):
            self.form.setRowVisible(w, not on)
        self.show_when()
        size = self.settings.value(self._key())
        size = size if isinstance(size, QSize) and size.isValid() else self.SIZES[on]
        self.captions(size.width())         # 先換成圖示，才縮得到那麼小
        self.setMinimumHeight(0)            # 由 resizeEvent 重新計算
        self.layout().activate()
        self.resize(size.width(), size.height() + self.grown)
        if self.isVisible():
            self.keep_on_screen(self.pos())

    def set_pinned(self, on):
        """切換是否固定在最上層。Windows 會重新建立視窗，要再顯示一次。"""
        shown, pos = self.isVisible(), self.pos()
        self.pinned = on
        self.settings.setValue("add_top", on)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
        self.captions()
        if shown:
            self.setAttribute(Qt.WA_ShowWithoutActivating, False)
            self.move(pos)
            self.show()

    def save_size(self):
        if self.isMaximized() or self.isMinimized() or self.isFullScreen():
            return
        self.settings.setValue(self._key(), QSize(self.width(), self.height() - self.grown))
        self.settings.setValue("add_pos", self.pos())
        self.settings.setValue("add_pw_width", self.pw_width)

    def place(self):
        """放回上次的位置；沒有紀錄時由系統決定。"""
        pos = self.settings.value("add_pos")
        if isinstance(pos, QPoint):
            self.keep_on_screen(pos)

    def keep_on_screen(self, pos):
        """外接螢幕拔掉或解析度改變時，移回看得到的地方。"""
        middle = QPoint(pos.x() + self.width() // 2, pos.y() + 20)
        screen = QGuiApplication.screenAt(middle)
        area = (screen or QGuiApplication.primaryScreen()).availableGeometry()
        edge = self.frameGeometry().size() - self.size()
        x, y = edge.width(), max(edge.height(), 32)     # 還沒顯示過時不知道標題列多高，先估 32
        self.resize(min(self.width(), area.width() - x), min(self.height(), area.height() - y))
        w, h = self.width() + x, self.height() + y
        if screen is None:
            pos = area.center() - QPoint(w // 2, h // 2)
        self.move(max(area.left(), min(pos.x(), area.right() + 1 - w)), max(area.top(), min(pos.y(), area.bottom() + 1 - h)))

    def default_size(self):
        for key in ("add_size", "add_size_compact", "add_pos", "add_pw_width"):
            self.settings.remove(key)
        self.pw_width = self.PW_WIDTH
        self.resize(self.SIZES[self.compact].width(), self.SIZES[self.compact].height() + self.grown)
        self.fit()
        self.keep_on_screen(QPoint(-10**6, -10**6))     # 不在任何螢幕上，所以會放到正中間

    def hideEvent(self, e):
        self.save_size()
        if not e.spontaneous():             # 縮到工作列不算關閉
            self.known, self.past = {}, ""
            self.show_notice()
        super().hideEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.captions()
        self.tight()

    def eventFilter(self, w, e):
        if e.type() == QEvent.Resize:
            self.fit()
        return super().eventFilter(w, e)

    def fit(self):
        """密碼欄維持使用者調整的寬度，視窗變窄時最多占 45%。"""
        w = self.table.viewport().width()
        self.fitting = True
        self.table.setColumnWidth(0, w - max(80, min(self.pw_width, w * 45 // 100)))
        self.fitting = False

    def dragged(self, column, _, size):
        if column == 0 and not self.fitting:
            w = self.table.viewport().width()
            self.pw_width = max(80, w - size)
            if w - size < 80:
                self.fit()

    def tight(self):
        """說明文字換行後需要的高度也算進最小高度，縮小時才不會重疊。"""
        self.layout().activate()
        self.setMinimumHeight(max(0, self.layout().totalMinimumHeightForWidth(self.width())))

    def captions(self, width=None):
        """視窗窄的時候，按鈕只顯示圖示，也不顯示說明文字。"""
        words, width = tr("顯示密碼") + tr("貼上") + tr("移除選取"), width or self.width()
        text = width >= self.fontMetrics().horizontalAdvance(words) + 300   # 英文比較長
        self.hint.setVisible(width >= 460)
        shown = self.eye.isChecked()
        for b, kind, name, tip, words in (
                (self.eye, "eye", tr("隱藏密碼") if shown else tr("顯示密碼"), "", text),
                (self.b_paste, "paste", tr("貼上"), "", text),
                (self.b_del, "remove", tr("移除選取"), "", text),
                (self.b_mode, "closed" if self.compact else "shut", tr("更多設定") if self.compact else tr("精簡設定"), tr("到期日和開始方式"), True),
                (self.b_pin, "pin" if self.pinned else "unpin", tr("取消固定在最上層") if self.pinned else tr("固定在最上層"), "", False)):
            b.setIcon(icon(kind, "blue" if kind == "pin" else "icon"))
            b.setText(name if words else "")
            b.setToolTip(tip or name); b.setAccessibleName(name)

    def show_brief(self):
        """收起來的設定不是「立即開始」時，要看得到。"""
        how = [self.when.text() if self.later.isChecked() else tr("先加入，不下載") if self.manual.isChecked() else ""]
        if self.has_exp.isChecked():
            how.append(tr("{0} 到期", self.exp.dateTime().toString("MM-dd HH:mm")))
        self.brief.setText(tr("、").join(x for x in how if x) if self.compact else "")
        self.brief.setToolTip(self.brief.text())

    def use_defaults(self):
        """開始方式回到「選項」裡設定的預設值。"""
        self.at.setTime(QTime.fromString(self.settings.value("start_time", "23:00"), "HH:mm"))
        {"manual": self.manual, "later": self.later}.get(self.settings.value("start", "now"), self.now).setChecked(True)

    def show_when(self, *_):
        self.when.setText(tr("{0} 開始", when_text(next_at(self.at.time()))) if self.later.isChecked() else "")
        self.form.setRowVisible(self.when, self.later.isChecked() and not self.compact)
        self.show_brief()

    def show_passwords(self, on):
        self.mask.shown = on
        self.one_pw.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password)
        self.captions()
        self.table.viewport().update()

    def retheme(self):
        self.setWindowIcon(icon("app")); self.captions()
        for a in self.arrows:
            a.setIcon(icon("open", "gray"))
        self.say(*self.said); self.show_notice()
        self.check()

    # ---------- 表格 ----------
    def cell(self, r, c):
        it = self.table.item(r, c)
        return trim(it.text()) if it else ""

    def pairs(self):
        """[(連結, 解壓縮密碼)]，只含格式正確的連結；重複的連結合併。"""
        out = {}
        for r in range(self.table.rowCount()):
            if m := LINK.fullmatch(self.cell(r, 0)):
                link = clean_link(m)
                out[link] = out.get(link) or self.cell(r, 1)
        return list(out.items())

    # ---------- 共用密碼 ----------
    def set_shared(self, on):
        """勾選時，已經填的都一樣就直接沿用；取消後各列保留目前的密碼，可以分開改。"""
        self.one_pw.setVisible(on); self.count.setVisible(on)
        if on:
            self.one_pw.setText(self.same_password())
            if self.isActiveWindow():
                self.one_pw.setFocus()
        self.tight()

    def same_password(self):
        """全部連結填的都一樣時的那個密碼；有的還沒填也算，填得不一樣時是空字串。"""
        used = {pw for _, pw in self.pairs() if pw}
        return used.pop() if len(used) == 1 else ""

    def share(self, *_):
        """把共用的密碼填給每一個連結。"""
        pw = trim(self.one_pw.text())
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            if self.cell(r, 0):
                self.table.setItem(r, 1, QTableWidgetItem(pw))
        self.table.blockSignals(False)
        self.recent = [] if pw else self.recent

    def offer_shared(self):
        """有兩個以上的連結才需要共用。"""
        need = len(self.pairs()) > 1
        if not need and self.shared.isChecked():
            self.shared.setChecked(False)
        if self.share_row.isHidden() == need:
            self.share_row.setVisible(need)
            self.tight()

    def set_row(self, r, link, pw):
        for c, text in enumerate((link, pw)):
            self.table.setItem(r, c, QTableWidgetItem(text))

    def add_pairs(self, pairs):
        pairs = list(pairs)
        self.table.blockSignals(True)
        rows = {self.cell(r, 0): r for r in range(self.table.rowCount()) if self.cell(r, 0)}
        for link, pw in pairs:
            pw = pw or (trim(self.one_pw.text()) if self.shared.isChecked() else "") or self.vault.archive.get(link, "")
            if link in rows:
                r = rows[link]
                self.set_row(r, link, pw or self.cell(r, 1))
                continue
            r = next((i for i in range(self.table.rowCount()) if not self.cell(i, 0) and not self.cell(i, 1)), None)
            if r is None:
                r = self.table.rowCount()
                self.table.insertRow(r)
            self.set_row(r, link, pw)
            rows[link] = r
        self.table.blockSignals(False)
        self.check()
        if hit := self.known.keys() & {link for link, _ in pairs}:
            for link in hit:
                del self.known[link]
            self.show_notice()
        if pairs:
            self.expect([link for link, _ in pairs])

    def explain(self, known, past=""):
        """說明哪些連結沒有放進來。一直顯示到視窗關閉，不會被其他訊息蓋掉。"""
        self.known.update(known)
        self.past = past or self.past
        self.show_notice()

    def show_notice(self):
        rows = [html.escape(text) for _, text in self.known.values()]
        text = []
        if rows:
            text = [f"<b>{html.escape(tr('有 {0} 個連結沒有放進來，因為已經在清單裡：', len(rows)))}</b>", *("• " + x for x in rows[:3])]
            if len(rows) > 3:
                text.append(html.escape(tr("…還有 {0} 個（滑鼠移上來可以看全部）", len(rows) - 3)))
            text.append(f'<a href="#" style="color:{color("blue")}">{html.escape(tr("仍要加入，重新下載"))}</a>')
        if self.past:
            text.append(html.escape(self.past))
        self.notice.setText("<br>".join(text)); self.notice.setToolTip("<br>".join(rows) if len(rows) > 3 else "")
        self.notice.setVisible(bool(text))
        self.tight()
        before, self.grown = self.grown, self.notice.heightForWidth(self.width() - 36) + 10 if text else 0
        if self.grown != before and not self.isMaximized():     # 視窗跟著變高，連結表格才不會被擠小
            self.resize(self.width(), self.height() + self.grown - before)
            if self.isVisible():
                self.keep_on_screen(self.pos())

    def expect(self, links):
        """接下來複製的文字當成這些連結的密碼；已經有密碼的不算。"""
        have = dict(self.pairs())
        self.latest = [x for x in links if x in have]
        self.recent = [x for x in links if x in have and not have[x]]
        self.until = time.monotonic() + CLIP_WAIT
        if self.recent and self.settings.value("next_pw", True, bool):
            self.say(tr("✓ 已偵測到連結。壓縮檔有密碼的話，現在去複製，會自動填入"), "blue")

    def edited(self, item):
        """使用者直接在表格輸入。"""
        if item.column() == 1 and self.shared.isChecked() and trim(item.text()) != trim(self.one_pw.text()):
            self.shared.setChecked(False)       # 在表格裡改了其中一個，就不再共用
        self.check()
        if item.column() == 0 and (m := LINK.fullmatch(self.cell(item.row(), 0))):
            self.expect([clean_link(m)])

    def check(self, *_):
        t = self.table
        t.blockSignals(True)
        extra, bad = [], 0
        for r in range(t.rowCount()):
            text = self.cell(r, 0)
            if text and not LINK.fullmatch(text) and (found := take_links(text)):
                self.set_row(r, found[0][0], found[0][1] or self.cell(r, 1))    # 整理夾雜文字的貼上內容
                extra += found[1:]
            elif text and not LINK.fullmatch(text):
                bad += 1
            if it := t.item(r, 0):
                it.setForeground(QColor(color("red" if text and not LINK.search(text) else "text")))
        if not t.rowCount() or self.cell(t.rowCount() - 1, 0):
            t.insertRow(t.rowCount())       # 最後永遠留一列空白
        t.blockSignals(False)
        if extra:
            self.add_pairs(extra)
            return
        self.offer_shared()
        n = len(self.pairs())
        if bad:
            self.say(tr("有 {0} 個連結格式不正確（紅字），請修正或移除", bad), "red")
        elif n:
            self.say(tr("✓ 找到 {0} 個有效連結", n), "green")
        else:
            self.say(tr("在這裡貼上連結，或直接在瀏覽器複製連結"), "gray")
        folder = self.folder.text().strip()
        self.free = free = free_space(folder) if folder and os.path.isabs(folder) else None
        theme.tint(self.space, "" if free is not None else "red")
        self.space.setText(tr("磁碟可用空間 {0}", human(free)) if free is not None else tr("請選擇有效的資料夾"))
        self.ok.setEnabled(bool(n) and not bad and free is not None)

    def say(self, text, tone):
        self.said = (text, tone)
        self.result.setText(text)
        theme.tint(self.result, tone)
        self.tight()

    def paste(self):
        text = QGuiApplication.clipboard().text()
        r = self.table.currentRow()
        if found := take_links(text):
            self.add_pairs(found)
        elif self.table.currentColumn() == 1 and r >= 0 and self.cell(r, 0) and looks_like_password(text):
            self.table.setItem(r, 1, QTableWidgetItem(text.strip()))
        else:
            self.say(tr("剪貼簿裡沒有 transfer.it 連結"), "red")

    def remove_rows(self):
        for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(r)
        self.check()

    # ---------- 剪貼簿 ----------
    def capture_links(self, found):
        self.add_pairs(found)
        self.remember()

    def capture_password(self, text):
        """回傳等待填入的連結；只有一個時直接填入，多個時由主視窗先詢問。"""
        have = dict(self.pairs())
        links = [x for x in self.recent if x in have and not have[x]]     # 已手動填寫的不覆蓋
        if not (self.isVisible() or self.auto) or not links or time.monotonic() > self.until or not copied_password(text):
            return []
        self.recent = []
        if len(links) == 1:
            self.apply_password(links, text)
        return links

    def capture_key(self, text):
        """單獨複製的「下載密碼：…」，記給最近加入的連結。"""
        m = DOWNLOAD_PW.fullmatch(trim(text))
        if not m or not (self.isVisible() or self.auto) or not self.latest or time.monotonic() > self.until:
            return False
        link_keys.update(dict.fromkeys(self.latest, whole_password(m[1])))
        self.say(tr("✓ 已記住下載密碼，讀取連結時會自動使用，不會存檔"), "blue")
        return True

    def apply_password(self, links, text):
        have = dict(self.pairs())       # 詢問期間可能已移除或自己填好
        links = [x for x in links if x in have and not have[x]]
        if not links:
            return
        self.add_pairs([(x, copied_password(text)) for x in links])
        if len(links) > 1 and self.same_password() and all(pw for _, pw in self.pairs()):
            self.shared.setChecked(True); self.one_pw.setText(self.same_password())
        self.say(tr("✓ 已把剛複製的文字填入 {0} 個連結的解壓縮密碼。不是同一個密碼時，取消勾選就能分開填", len(links)) if len(links) > 1 else
                 tr("✓ 已把剛複製的文字填入解壓縮密碼。可按「顯示密碼」確認，不是密碼就清除"), "blue")
        self.remember()

    def forget_passwords(self):
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            if self.cell(r, 1):
                self.table.item(r, 1).setText("")
        self.table.blockSignals(False)
        self.one_pw.clear()

    def details(self):
        """連結以外的內容，和連結一起保存。"""
        mode = "later" if self.later.isChecked() else "manual" if self.manual.isChecked() else "now"
        return json.dumps({"folder": self.folder.text().strip(), "purpose": self.purpose.text(), "expiry": self.expiry(),
                           "mode": mode, "at": self.at.time().toString("HH:mm")}, ensure_ascii=False)

    def restore(self, text):
        """還原 details 保存的內容；格式不對的部分維持預設值。"""
        try:
            d = json.loads(text)
        except (ValueError, TypeError):
            return
        if not isinstance(d, dict):
            return
        if isinstance(d.get("folder"), str) and d["folder"]:
            self.folder.setText(d["folder"])
        if isinstance(d.get("purpose"), str):
            self.purpose.setText(d["purpose"])
        if "expiry" in d:
            valid = type(d["expiry"]) in (int, float) and 0 < d["expiry"] < 2**40
            self.has_exp.setChecked(valid)
            if valid:
                self.exp.setDateTime(QDateTime.fromSecsSinceEpoch(int(d["expiry"])))
        if (at := QTime.fromString(str(d.get("at", "")), "HH:mm")).isValid():
            self.at.setTime(at)
        if radio := {"now": self.now, "manual": self.manual, "later": self.later}.get(str(d.get("mode"))):
            radio.setChecked(True)

    def stop_waiting(self):
        """等密碼的時間到了：不再提示會自動填入。"""
        if self.recent and time.monotonic() > self.until:
            self.recent = []
            self.check()

    def remember(self):
        self.vault.pending = self.pairs()
        if self.vault.pending:
            self.settings.setValue("draft", self.details())
        else:
            self.settings.remove("draft")
        self.vault.save()

    def keep(self):
        self.recent = []                # 視窗關掉後，不再把複製的文字當成密碼
        self.remember()
        self.hide()

    def reject(self):                   # 取消、Esc
        busy = {link for link, *_ in self.vault.reading}
        for link in [x for x in link_keys if x not in busy]:    # 取消後不留下載密碼；還在讀取的連結仍要用
            del link_keys[link]
        self.vault.pending = []
        self.vault.save()
        self.reset()
        self.settings.remove("draft")
        self.hide()
        self.dropped.emit()

    def closeEvent(self, e):            # 按 X 視為存成草稿，避免誤關遺失
        self.keep()
        e.ignore()

    def folders(self):
        """最近用過的儲存資料夾，不含目前這個。"""
        now = os.path.normcase(self.folder.text().strip())
        return [x for x in recent_folders(self.settings) if os.path.normcase(x) != now]

    def use_folder(self, folder):
        self.folder.setText(folder)
        keep_folder(self.settings, folder)

    def reset(self):
        self.recent = []
        self.shared.setChecked(False); self.one_pw.clear()
        self.table.setRowCount(0)
        self.purpose.clear()
        self.has_exp.setChecked(False)
        self.use_defaults()
        self.check()

    def pick(self):
        d = QFileDialog.getExistingDirectory(self, tr("選擇儲存資料夾"), self.folder.text())
        if d:
            self.folder.setText(os.path.normpath(d))

    def expiry(self):
        return self.exp.dateTime().toSecsSinceEpoch() if self.has_exp.isChecked() else None


class PickDialog(QDialog):
    """下載前勾選檔案。"""

    def __init__(self, parent, tasks, shortage, reserve=GB):
        super().__init__(parent)
        self.reserve = reserve
        self.shortage = shortage        # 函式：(下載還差, 含解壓縮還差, 說明)
        self.setWindowTitle(tr("選擇要下載的檔案"))
        self.resize(680, 500)
        box = QVBoxLayout(self); box.setContentsMargins(18, 16, 18, 16); box.setSpacing(10)
        self.tree = t = QTreeWidget(columnCount=2)
        t.setHeaderLabels([tr("檔案"), tr("大小")])
        t.header().setStretchLastSection(False)
        t.header().setSectionResizeMode(0, QHeaderView.Stretch)
        t.setColumnWidth(1, 100)
        self.rows = []
        groups = {}
        for task in tasks:
            if task.link not in groups:
                top = QTreeWidgetItem([group_title(task), ""])
                top.setFlags(top.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsAutoTristate)
                t.addTopLevelItem(top)
                groups[task.link] = top
            it = QTreeWidgetItem(["/".join([*task.inside, task.name]), human(task.size)])
            it.setTextAlignment(1, int(Qt.AlignRight | Qt.AlignVCenter))
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Checked)
            groups[task.link].addChild(it)
            self.rows.append((it, task))
        for link, top in groups.items():
            top.setText(1, human(sum(x.size for _, x in self.rows if x.link == link)))
            top.setTextAlignment(1, int(Qt.AlignRight | Qt.AlignVCenter))
        t.expandAll()
        box.addWidget(t, 1)
        row = QHBoxLayout()
        self.total = QLabel()
        for text, slot in ((tr("全選"), lambda: self.mark(lambda _: True)), (tr("全不選"), lambda: self.mark(lambda _: False)),
                           (tr("反選"), lambda: self.mark(lambda on: not on))):
            b = QPushButton(text); b.setAutoDefault(False); b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        box.addLayout(row)
        self.space = QLabel(wordWrap=True)
        box.addWidget(self.total); box.addWidget(self.space)
        self.always = QCheckBox(tr("以後不用問，直接下載全部（可在「選項」改回來）"))
        row = QHBoxLayout(); row.addWidget(self.always); row.addStretch()
        self.ok = QPushButton(tr("下載勾選的檔案"), default=True)
        cancel = QPushButton(tr("取消")); cancel.setAutoDefault(False)
        row.addWidget(self.ok); row.addWidget(cancel)
        box.addLayout(row)
        self.ok.clicked.connect(self.accept); cancel.clicked.connect(self.reject)
        t.itemChanged.connect(self.count)
        self.count()

    def mark(self, rule):
        self.tree.blockSignals(True)
        for it, _ in self.rows:
            it.setCheckState(0, Qt.Checked if rule(it.checkState(0) == Qt.Checked) else Qt.Unchecked)
        self.tree.blockSignals(False)
        self.tree.viewport().update()
        self.count()

    def chosen(self):
        return [task for it, task in self.rows if it.checkState(0) == Qt.Checked]

    def count(self, *_):
        c = self.chosen()
        self.total.setText(tr("已勾選 {0} / {1} 個檔案，共 {2}", len(c), len(self.rows), human(sum(t.size for t in c))))
        down, full, _ = self.shortage(c)
        free = tr("「{0}」可用 {1}", self.rows[0][1].folder, human(free_space(self.rows[0][1].folder) or 0))
        text, tone = ((tr("{0}，空間不足，下載還差 {1}", free, human(down)), "red") if down else
                       (tr("{0}，夠下載，但解壓縮可能還差約 {1}", free, human(full)), "amber") if full else (tr("{0}，空間足夠", free), "green"))
        self.space.setText(text + tr("（已計入清單中等待的檔案，並保留 {0} GB）", self.reserve // GB))
        theme.tint(self.space, tone)
        self.ok.setEnabled(bool(c))


def away_minutes(settings):
    """離開幾分鐘後恢復全速；設定檔裡的數字不合理時用預設值。"""
    n = settings.value("busy_minutes", AWAY, int)
    return n if n in AWAYS else AWAY


def tool_report(path):
    """選擇 path 時會怎麼解壓縮：(說明, 顏色, 和其他程式的差別)"""
    tool = extractor.resolve_tool(path)
    use = extractor.plan(path)
    cannot = [k for k, v in use.items() if not v]
    sevens = [v for v in use.values() if v and v[1] == extractor.SEVEN]
    note = ""
    if not tool:
        text = tr("找不到可用的程式，請安裝 <a href=\"{0}\">7-Zip</a> 或 WinRAR 後按「自動尋找」", extractor.DOWNLOAD_7ZIP)
        tone = "red"
    elif (old := extractor.too_old(*tool)) and cannot:
        text, tone = tr("WinRAR {0} 有已被利用的安全漏洞，請更新到 7.13 以上，或改用 7-Zip", old), "red"
    elif cannot:
        text = tr("這個程式不能解 {0}，這台電腦也沒有其他程式可以代替。請安裝 <a href=\"{1}\">7-Zip</a>", tr("、").join(cannot), extractor.DOWNLOAD_7ZIP)
        tone = "red"
    else:
        home, by = Path(tool[0]).parent, {}
        for k, v in use.items():            # 同一個資料夾裡的都算是選的那個程式
            by.setdefault(tool[1] if Path(v[0]).parent == home else v[1], []).append(k)
        mine = by.pop(tool[1], [])
        other = tr("；").join(tr("{0} 會改用 {1}", tr("、").join(ks), name) for name, ks in by.items())
        if old:
            text, tone = tr("WinRAR {0} 有已被利用的安全漏洞，不會使用。{1}", old, other), "amber"
        else:
            text, tone = tr("✓ 可以使用：{0} 解 {1}", tool[1], tr("、").join(mine)) + (tr("；") + other if other else ""), "green"
            note = {extractor.WINRAR: tr("和 7-Zip 的差別：解 zip 時不會顯示百分比，解 rar 時無法先知道正確大小，空間以壓縮檔的 1.5 倍估計。"),
                    extractor.RAR: tr("和 7-Zip 的差別：無法先知道解開後的正確大小，空間以壓縮檔的 1.5 倍估計。")}.get(tool[1], "")
        if sevens and (old := extractor.outdated(*sevens[0])):
            text += tr("。但 7-Zip {0} 有已知的安全漏洞，建議到 <a href=\"{1}\">官方網站</a>更新到 25.01 以上", old, extractor.DOWNLOAD_7ZIP)
            tone = "amber"
    return text, tone, note


class SoundBox(QComboBox):
    """選擇音效：不播放、內建的聲音，或自己的 .wav。資料是 sound.play 的名稱。"""
    PICK = "?"

    def __init__(self, now):
        super().__init__()
        self.setMinimumWidth(190)
        for name, text in (("", tr("不播放")), ("ding", tr("叮（短音）")), ("chime", tr("完成（兩聲）")), ("rise", tr("上揚（三聲）")), ("low", tr("警告（低音）"))):
            self.addItem(text, name)
        self.addItem(tr("自選音效檔（.wav）…"), self.PICK)
        self.own(now)
        self.last = self.currentIndex()
        self.activated.connect(self.chosen)

    def own(self, name):
        """選取 name；不是內建的就加一個項目。"""
        i = self.findData(name)
        if i < 0:
            i = self.count() - 1
            self.insertItem(i, Path(name).name + ("" if os.path.isfile(name) else tr("（找不到檔案）")), name)
        self.setCurrentIndex(i)

    def currentData(self):
        data = super().currentData()
        return "" if data == self.PICK else data

    def chosen(self, i):
        if self.itemData(i) == self.PICK:
            self.setCurrentIndex(self.last)
            path, _ = QFileDialog.getOpenFileName(self, tr("選擇音效檔"), "", tr("音效檔 (*.wav)"))
            if path and not sound.usable(path):
                QMessageBox.warning(self, tr("選擇音效檔"), tr("無法播放這個檔案。請選一般的 .wav 檔，大小不超過 5 MB。"))
            elif path:
                self.own(os.path.normpath(path))
        self.last = self.currentIndex()


def default_fast():
    """比較快的硬碟預設用系統磁碟，通常是 SSD。"""
    return os.path.join(os.environ.get("SystemDrive", "C:") + "\\", "BeeGet")


class OptionsDialog(QDialog):
    def __init__(self, parent, settings, vault):
        super().__init__(parent)
        self.settings, self.vault, self.reports = settings, vault, {}
        self.setWindowTitle(tr("選項"))
        self.setMinimumWidth(720)
        box = QVBoxLayout(self); box.setContentsMargins(16, 14, 16, 14); box.setSpacing(12)
        self.tabs = QTabWidget()
        box.addWidget(self.tabs)
        get = settings.value

        def page(name):
            w = QWidget(); f = QFormLayout(w)
            f.setContentsMargins(18, 18, 18, 18); f.setVerticalSpacing(12); f.setHorizontalSpacing(12)
            f.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.tabs.addTab(w, name)
            return f

        def narrow(w):
            w.setMinimumWidth(130)
            return row_of(w)

        def combo(key, default, items):
            c = QComboBox()
            for value, text in items:
                c.addItem(text, value)
            c.setCurrentIndex(max(0, c.findData(get(key, default))))
            return c

        def button(text, slot):
            b = QPushButton(text); b.setAutoDefault(False); b.clicked.connect(slot)
            return b

        def tick(key, default, text):
            c = QCheckBox(text, checked=get(key, default, bool))
            f.addRow("", c)
            return c

        def boxed(title, *rows):
            """有關聯的設定框在一起。None 是分隔線，線下面是整組共用的設定。"""
            group = QFrame(objectName="group")
            v = QVBoxLayout(group); v.setContentsMargins(14, 10, 14, 11); v.setSpacing(8)
            for x in rows:
                if x is None:
                    x = QFrame(objectName="rule"); x.setFixedHeight(1)
                v.addWidget(x)
            f.addRow(title, group)
            return group

        def under(w):
            """縮排，表示要先勾選上一項。"""
            x = row_of(w); x.layout().setContentsMargins(24, 0, 0, 0)
            return x

        def hint(text):
            return QLabel(text, objectName="hint")

        def box_tick(key, default, text):
            return QCheckBox(text, checked=get(key, default, bool))

        self.kept = {}                  # {因為上一項沒開而不能選的勾選框: 原本有沒有勾}

        def needs(child, parent):
            """child 要先勾選 parent 才能用。不能選時顯示成沒有勾選；重新勾選 parent 就恢復原本的選擇。"""
            def follow(on):
                if not on and child not in self.kept:
                    self.kept[child] = child.isChecked(); child.setChecked(False)
                elif on and child in self.kept:
                    child.setChecked(self.kept.pop(child))
                child.setEnabled(on)
            follow(parent.isChecked()); parent.toggled.connect(follow)

        self.advanced = []              # (分頁, 名稱, 是否和預設值不同)，用來提醒哪些進階設定還在作用

        def adv(w, default, name=""):
            """登記一項進階設定。"""
            box = isinstance(w, QCheckBox)
            same = (lambda: self.wanted(w)) if box else w.currentData if isinstance(w, QComboBox) else w.value
            (w.toggled if box else w.currentIndexChanged if isinstance(w, QComboBox) else w.valueChanged).connect(lambda *_: self.mark())
            self.advanced.append((self.tabs.count() - 1, name or w.text(), lambda: same() != default))

        def clock_edit(key, default):
            return QTimeEdit(QTime.fromString(get(key, default), "HH:mm"), displayFormat="HH:mm")

        def period(key, text, start, end):
            """「每天某段時間」的勾選框和兩個時間。"""
            box = QCheckBox(text, checked=get(key, False, bool))
            a, b = clock_edit(*start), clock_edit(*end)
            for w in (a, b):
                w.setEnabled(box.isChecked()); box.toggled.connect(w.setEnabled)
            return box, a, b

        def speed(key):
            return QDoubleSpinBox(minimum=0, maximum=1000, singleStep=1, decimals=1, suffix=" MB/s", specialValueText=tr("不限制"),
                                  value=get(key, 0.0, float))

        # ---- 常用
        f = page(tr("常用"))
        self.folder = QLineEdit(get("folder", default_folder()))
        f.addRow(tr("儲存資料夾："), row_of(self.folder, button(tr("瀏覽…"), lambda: self.pick(self.folder)), stretch=self.folder))
        self.fast = QCheckBox(tr("先下載到比較快的硬碟"), checked=get("fast", False, bool))
        self.fast_dir = QLineEdit(get("fast_dir", "") or default_fast())
        self.b_fast = button(tr("瀏覽…"), lambda: self.pick(self.fast_dir))
        self.fast_note = hint(tr("完成後自動解壓縮或搬到儲存資料夾")); self.fast_note.setIndent(22)
        f.addRow("", row_of(self.fast, self.fast_dir, self.b_fast, stretch=self.fast_dir)); f.addRow("", self.fast_note)
        self.fast.setToolTip(tr("適合儲存資料夾在外接硬碟或傳統硬碟的電腦，選一個 SSD 上的資料夾。\n那顆硬碟至少會留 {0} 可用；放不下時，新的下載會等前面的處理完。只影響還沒開始下載的檔案", human(FAST_KEEP)))
        self.fast.toggled.connect(self.check); self.fast_dir.textChanged.connect(self.check)
        self.jobs = QSpinBox(minimum=1, maximum=20, suffix=tr(" 個"), value=get("jobs", 3, int))
        f.addRow(tr("同時下載："), narrow(self.jobs))
        self.limit = speed("limit")
        f.addRow(tr("總速度上限："), narrow(self.limit))
        self.unzip = box_tick("unzip", True, tr("下載完成後自動解壓縮"))
        self.tool_hint = QLabel(wordWrap=True, openExternalLinks=True)      # 有問題時才顯示
        self.b_seven = SevenButton(self.installed)
        self.after = combo("x_after", "delete", [("delete", tr("直接刪除壓縮檔（節省空間，無法復原）")), ("recycle", tr("移到資源回收筒（清空後才會釋放空間）")),
                                                 ("keep", tr("保留壓縮檔"))])
        boxed(tr("解壓縮："), self.unzip, self.tool_hint, self.b_seven, row_of(QLabel(tr("解壓縮成功後")), self.after, stretch=self.after))
        self.watch = box_tick("watch", True, tr("自動偵測 transfer.it 連結"))
        self.auto = box_tick("auto", False, tr("直接下載，不用確認（{0} 秒內可以取消）", AUTO_WAIT))
        self.auto.setToolTip(tr("使用目前的儲存資料夾和開始方式，連結裡的檔案全部下載。以前下載過的連結仍會先問"))
        needs(self.auto, self.watch)
        boxed(tr("複製連結時："), self.watch, under(self.auto))
        self.startup = QCheckBox(tr("自動啟動 BeeGet"), checked=bool(system.startup_command()))
        self.startup.setEnabled(os.name == "nt")
        self.start_hidden = box_tick("start_hidden", True, tr("啟動後直接縮到右下角"))
        needs(self.start_hidden, self.startup)
        boxed(tr("開機時："), self.startup, under(self.start_hidden))
        self.lang = combo("lang", "auto", [("auto", tr("跟隨 Windows")), ("zh", tr("繁體中文")), ("en", "English")])
        f.addRow(tr("語言（Language）："), narrow(self.lang))
        self.look = combo("theme", "auto", [("auto", tr("跟隨 Windows")), ("light", tr("淺色")), ("dark", tr("深色"))])
        f.addRow(tr("外觀："), narrow(self.look))

        # ---- 以下是進階：下載與儲存
        f = page(tr("下載與儲存"))
        self.retry = QSpinBox(minimum=0, maximum=50, suffix=tr(" 次"), value=get("retry", 5, int))
        self.retry.setToolTip(tr("連續這麼多次都沒有進展，才會標示為失敗"))
        f.addRow(tr("失敗重試："), narrow(self.retry))
        self.dup = combo("dup", "ask", [("ask", tr("每次詢問")), ("skip", tr("自動略過")), ("again", tr("重新下載，保留兩份"))])
        f.addRow(tr("下載過的檔案："), self.dup)
        self.pick_files = tick("pick", True, tr("連結裡有多個檔案時，先讓我勾選"))
        self.group = tick("group", True, tr("同一個連結的檔案收成一組"))
        self.clear_done = tick("clear_done", False, tr("完成後自動從清單移除"))
        self.clear_done.setToolTip(tr("下載和解壓縮都成功才會移除，檔案不會刪除。之後可以從「下載紀錄」找到"))

        self.naming = combo("naming", "title", [("title", tr("只用標題")), ("code", tr("標題加上連結代碼")), ("none", tr("不建立，直接存到儲存資料夾"))])
        f.addRow(tr("每個連結的資料夾："), self.naming)
        self.sample = QLabel(objectName="hint", wordWrap=True)
        f.addRow("", self.sample)
        self.reserve = QSpinBox(minimum=1, maximum=2000, suffix=" GB", value=get("reserve", 1, int))
        self.reserve.setToolTip(tr("下載和解壓縮都不會用到這些空間，避免磁碟被塞滿"))
        f.addRow(tr("磁碟至少保留："), row_of(self.reserve, hint(tr("下載和解壓縮共用"))))
        adv(self.retry, 5, tr("失敗重試")); adv(self.dup, "ask", tr("下載過的檔案"))
        adv(self.pick_files, True); adv(self.group, True); adv(self.clear_done, False)
        adv(self.naming, "title", tr("每個連結的資料夾")); adv(self.reserve, 1, tr("磁碟至少保留"))

        # ---- 排程與速度
        f = page(tr("排程與速度"))
        self.begin = combo("start", "now", [("now", tr("立即開始")), ("manual", tr("先加入，不下載")), ("later", tr("定時開始"))])
        self.begin.setMinimumWidth(130)
        self.begin.setToolTip(tr("新增下載時預先選好的方式，每次加入時仍可以改"))
        self.begin_at = clock_edit("start_time", "23:00")
        self.begin.currentIndexChanged.connect(lambda _: self.begin_at.setVisible(self.begin.currentData() == "later"))
        self.begin_at.setVisible(self.begin.currentData() == "later")
        f.addRow(tr("開始方式："), row_of(self.begin, self.begin_at))
        self.window, self.w_start, self.w_end = period("window", tr("只在每天這個時段下載"), ("w_start", "23:00"), ("w_end", "07:00"))
        f.addRow(tr("下載時段："), row_of(self.window, self.w_start, QLabel(tr("到")), self.w_end))
        self.slow, self.s_start, self.s_end = period("slow", tr("每天"), ("s_start", "08:00"), ("s_end", "23:00"))
        self.slow_limit = speed("slow_limit")
        self.slow_limit.setMinimum(0.1); self.slow_limit.setSpecialValueText("")
        self.slow_limit.setValue(get("slow_limit", 5.0, float))
        self.slow_limit.setEnabled(self.slow.isChecked()); self.slow.toggled.connect(self.slow_limit.setEnabled)
        f.addRow(tr("分時段放慢："), row_of(self.slow, self.s_start, QLabel(tr("到")), self.s_end, QLabel(tr("上限")), self.slow_limit))
        # 兩項共用同一個時間，所以和時間框在一起
        self.busy_slow = QCheckBox(tr("放慢下載，上限"), checked=get("busy_slow", False, bool))
        self.busy_rate = speed("busy_rate")
        self.busy_rate.setMinimum(0.1); self.busy_rate.setSpecialValueText(""); self.busy_rate.setValue(get("busy_rate", 5.0, float))
        self.busy_rate.setEnabled(self.busy_slow.isChecked()); self.busy_slow.toggled.connect(self.busy_rate.setEnabled)
        self.busy_unzip = QCheckBox("Pause extraction and verification" if lang.now == "en" else tr("暫停解壓縮和驗證"), checked=get("busy_unzip", False, bool))
        self.busy_after = combo("busy_minutes", AWAY, [(n, tr("{0} 分鐘", n)) for n in AWAYS])
        self.busy_after.setCurrentIndex(self.busy_after.findData(away_minutes(settings)))
        self.busy_after.setToolTip(tr("多久沒動鍵盤和滑鼠，算是離開。不會記錄您做了什麼"))
        boxed(tr("有人用電腦時："), row_of(self.busy_slow, self.busy_rate), self.busy_unzip, None, row_of(QLabel(tr("離開電腦")), self.busy_after, QLabel(tr("後恢復（兩項共用）"))))

        def need_after(*_):
            self.busy_after.setEnabled(self.busy_slow.isChecked() or self.busy_unzip.isChecked())
        self.busy_slow.toggled.connect(need_after); self.busy_unzip.toggled.connect(need_after); need_after()
        for w in (self.busy_slow, self.busy_unzip):
            w.setToolTip(tr("依鍵盤和滑鼠多久沒有動判斷，不會記錄您做了什麼"))
        f.addRow("", hint(tr("同時符合兩種放慢時，用比較低的上限")))
        self.battery = tick("battery", False, tr("使用電池時暫停，插上電源後繼續"))
        self.metered = tick("metered", True, tr("使用手機熱點或計量付費網路時提醒"))
        self.metered.setToolTip(tr("依 Windows 的「計量付費連線」設定判斷。沒有提醒時，請到 Windows 的網路設定開啟"))
        self.off_action = QComboBox()
        for key, word in ACTIONS.items():
            can, word = system.allowed(key), tr(word)[0].upper() + tr(word)[1:]
            self.off_action.addItem(word if can else tr("{0}（這台電腦無法使用）", word), key)
            self.off_action.model().item(self.off_action.count() - 1).setEnabled(can)
        saved = get("off_action", "shutdown")
        self.off_action.setCurrentIndex(max(0, self.off_action.findData(saved)) if system.allowed(saved) else 0)
        self.off_action.setMinimumWidth(130)
        self.off_now, self.off_was = QCheckBox(tr("這次要")), hasattr(parent, "a_off") and parent.a_off.isChecked()
        self.off_now.setChecked(self.off_was)
        self.off_now.setToolTip(tr("和「工具」選單、工具列的「完成後」按鈕是同一個開關"))
        self.off_action.activated.connect(lambda _: self.off_now.setChecked(True))      # 選了要做的事，就是這次要做
        self.off_anyway = box_tick("off_anyway", False, tr("即使有檔案失敗也執行"))
        boxed(tr("全部完成後："), row_of(self.off_now, self.off_action, hint(tr("（只對這一次有效，執行前會倒數 60 秒）"))), self.off_anyway)
        adv(self.begin, "now", tr("開始方式")); adv(self.window, False); adv(self.slow, False); adv(self.busy_slow, False, tr("有人用電腦時放慢下載")); adv(self.busy_unzip, False, tr("有人用電腦時暫停解壓縮和驗證")); adv(self.busy_after, AWAY, tr("離開電腦的時間")); adv(self.battery, False)
        adv(self.metered, True); adv(self.off_action, "shutdown", tr("全部完成後")); adv(self.off_anyway, False)

        # ---- 連結與密碼
        f = page(tr("連結與密碼"))
        self.next_pw = box_tick("next_pw", True, tr("把下一次複製的文字當成解壓縮密碼"))
        needs(self.next_pw, self.watch)
        self.pw_max = QSpinBox(minimum=8, maximum=256, suffix=tr(" 個字"), value=get("pw_max", 128, int))
        no_watch = hint(tr("要先在「常用」勾選「自動偵測 transfer.it 連結」"))

        def need_watch(*_):
            no_watch.setVisible(not self.watch.isChecked()); limit.setEnabled(self.watch.isChecked() and self.next_pw.isChecked())
        limit = under(row_of(QLabel(tr("最多")), self.pw_max, hint(tr("超過就不自動填入，仍可以自己貼上"))))
        boxed(tr("複製連結後："), self.next_pw, limit, no_watch)
        self.watch.toggled.connect(need_watch); self.next_pw.toggled.connect(need_watch); need_watch()
        self.save_pw = box_tick("save_pw", True, tr("記住每個連結的密碼（加密儲存在這台電腦）"))
        self.wiped = False
        self.wipe = button(tr("清除記住的密碼"), lambda: (setattr(self, "wiped", True), self.wipe.setEnabled(False),
                                                self.wipe.setText(tr("按確定後清除"))))
        boxed(tr("用過的密碼："), self.save_pw, row_of(self.wipe, hint(tr("不會清除下面的常用密碼"))))
        self.common = QPlainTextEdit()
        self.common.setFixedHeight(72); self.common.setTabChangesFocus(True)
        self.secret = list(vault.common)            # 遮住時保存在這裡，不放進畫面
        self.b_common = button("", self.show_common)
        w = QWidget(); lay = QVBoxLayout(w); lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.common); lay.addWidget(row_of(self.b_common)); lay.addStretch()
        f.addRow(tr("常用解壓縮密碼："), w)
        self.hide_common(bool(self.secret))
        adv(self.next_pw, True); adv(self.pw_max, 128, tr("密碼最多幾個字")); adv(self.save_pw, True)

        # ---- 解壓縮
        f = page(tr("解壓縮"))
        self.tool = QComboBox(editable=True)            # 列出找到的程式，也能自己輸入路徑
        self.tool.setInsertPolicy(QComboBox.NoInsert)
        self.tool.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.tool.addItems(extractor.find_tools())
        self.tool.setEditText(get("tool", "") or self.tool.itemText(0))
        f.addRow(tr("解壓縮程式："), row_of(self.tool, button(tr("瀏覽…"), self.pick_tool), button(tr("自動尋找"), self.search_tool),
                                 stretch=self.tool))
        self.tool_state = QLabel(wordWrap=True, openExternalLinks=True)
        f.addRow("", self.tool_state)
        self.tool_note = QLabel(objectName="hint", wordWrap=True)
        f.addRow("", self.tool_note)
        self.b_seven2 = SevenButton(self.installed)
        f.addRow("", row_of(self.b_seven2))
        self.scope = combo("x_scope", "all", [("all", tr("所有壓縮檔")), ("pw", tr("只有填了密碼的"))])
        f.addRow(tr("自動解壓縮："), self.scope)
        self.where = combo("x_where", "beside", [("beside", tr("壓縮檔旁邊，建立同名資料夾")), ("same", tr("和壓縮檔同一層，不另建資料夾")),
                                                   ("fixed", tr("指定的資料夾"))])
        f.addRow(tr("解壓縮到："), self.where)
        self.x_folder = QLineEdit(get("x_folder", ""))
        self.x_row = row_of(self.x_folder, button(tr("瀏覽…"), lambda: self.pick(self.x_folder)), stretch=self.x_folder)
        f.addRow("", self.x_row)
        self.clash = combo("x_clash", "rename", [("rename", tr("兩個都保留，新的名稱加上編號")),
                                                 ("overwrite", tr("覆蓋同名檔案")), ("skip", tr("不解壓縮"))])
        f.addRow(tr("已有同名項目時："), self.clash)
        cores = os.cpu_count() or 1
        self.level = combo("x_level", "normal", [("quiet", tr("安靜：最多 {0} 個執行緒，讓其他程式優先", extractor.threads("quiet"))),
                                                 ("normal", tr("一般：最多 {0} 個執行緒", extractor.threads("normal"))),
                                                 ("full", tr("全速：不限制"))])
        self.level.setToolTip(tr("這台電腦有 {0} 個執行緒。越安靜，CPU 溫度越低，但需要更久。從下一個壓縮檔開始生效", cores))
        f.addRow(tr("解壓縮強度："), self.level)
        self.rest = combo("x_rest", "0", [("0", tr("不休息")), *((str(n), tr("休息 {0} 分鐘", n)) for n in (1, 3, 5))])
        self.rest.setToolTip(tr("連續解壓縮很多檔案時，讓硬碟降溫。單一大檔案解壓縮途中不會休息"))
        f.addRow(tr("解完一組後："), self.rest)
        self.auto_join = tick("auto_join", False, tr("不同連結的同名分割檔，不用問就合併"))
        self.auto_join.setToolTip(tr("開啟「完成後關機」時，不論這個設定都會自動合併，才不會停在詢問視窗"))
        adv(self.auto_join, False); adv(self.scope, "all", tr("自動解壓縮的範圍")); adv(self.where, "beside", tr("解壓縮到")); adv(self.clash, "rename", tr("已有同名項目時"))
        adv(self.level, "normal", tr("解壓縮強度")); adv(self.rest, "0", tr("解完一組後休息"))

        # ---- 通知
        f = page(tr("通知"))
        self.notify = tick("notify", True, tr("全部下載結束時顯示通知"))
        self.remind = tick("remind", True, tr("檔案快到期時提醒（要有填到期日）"))
        self.recheck = tick("recheck", True, tr("定期檢查定時和排隊很久的連結，失效時通知"))
        self.news = tick("news", True, tr("自動檢查新版本（每天一次，只提醒，不會自動安裝）"))
        self.news.setVisible(bool(updates.REPO))
        for w in (self.notify, self.remind, self.recheck, self.news):
            adv(w, True)
        self.sounds, rows = {}, QWidget()
        grid = QGridLayout(rows); grid.setContentsMargins(0, 0, 0, 0); grid.setHorizontalSpacing(12); grid.setVerticalSpacing(7); grid.setColumnStretch(3, 1)
        for key, text in (("link", tr("偵測到連結")), ("file", tr("一個檔案完成")), ("all", tr("全部完成")), ("fail", tr("下載或解壓縮失敗"))):
            c = self.sounds[key] = SoundBox(get("snd_" + key, sound.EVENTS[key]))
            b = button(tr("試聽"), lambda _=False, c=c: sound.play(c.currentData(), self.volume.value()))
            c.currentIndexChanged.connect(lambda _, c=c, b=b: b.setEnabled(bool(c.currentData()))); b.setEnabled(bool(c.currentData()))
            n = len(self.sounds) - 1; grid.addWidget(QLabel(text), n, 0); grid.addWidget(c, n, 1); grid.addWidget(b, n, 2)
            adv(c, sound.EVENTS[key], tr("{0}的音效", text))
        self.volume = QSlider(Qt.Horizontal, minimum=10, maximum=100, singleStep=10, pageStep=10); self.volume.setFixedWidth(190)
        self.volume.setValue(get("snd_volume", 60, int))
        level = QLabel(f"{self.volume.value()}%", objectName="hint"); self.volume.valueChanged.connect(lambda n: level.setText(f"{n}%"))
        self.quiet = box_tick("snd_quiet", True, tr("全螢幕（看影片、玩遊戲）時不播放"))
        boxed(tr("音效："), rows, None, row_of(QLabel(tr("音量")), self.volume, level, hint(tr("（四種共用）"))), self.quiet)
        adv(self.volume, 60, tr("音量")); adv(self.quiet, True)

        # ---- 程式
        f = page(tr("程式"))
        self.resume = tick("resume", False, tr("開啟程式後，自動繼續未完成的下載"))
        self.to_tray = tick("to_tray", True, tr("關閉視窗時縮到右下角，繼續下載"))
        adv(self.resume, False); adv(self.to_tray, True)
        self.b_purposes = button(tr("清除用過的用途"), self.clear_purposes); self.b_purposes.setToolTip(tr("輸入用途時不再建議以前寫過的文字。已經寫在檔案上的用途不會變"))
        self.b_purposes.setEnabled(bool(self.purposes()))
        holder = row_of(self.b_purposes); holder.setContentsMargins(12, 8, 0, 0)
        f.addRow(holder)

        self.names = [self.tabs.tabText(i) for i in range(self.tabs.count())]
        self.b_more = QPushButton(objectName="link"); self.b_more.setAutoDefault(False)
        self.b_more.clicked.connect(lambda: self.show_advanced(not self.more))
        self.changed = QLabel(objectName="hint"); self.wrong = ""       # wrong：不能按「確定」的原因
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = bb.button(QDialogButtonBox.Ok)
        self.ok.setText(tr("確定")); self.ok.setDefault(True)
        bb.button(QDialogButtonBox.Cancel).setText(tr("取消"))
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        self.reset = False                      # 使用者要求恢復預設值，由主視窗處理
        self.b_reset = button(tr("恢復預設值"), self.ask_reset); self.b_reset.setToolTip(tr("所有選項、欄寬、視窗大小和工具列按鈕"))
        foot = QHBoxLayout(); foot.addWidget(self.b_more); foot.addWidget(self.changed, 1); foot.addWidget(self.b_reset); foot.addWidget(bb)
        box.addLayout(foot)
        self.show_advanced(get("options_more", False, bool))
        self.mark()
        self.setMinimumWidth(max(720, self.tabs.tabBar().sizeHint().width() + 48))      # 分頁標籤要全部看得到
        for w in (self.folder, self.x_folder):
            w.textChanged.connect(self.check)
        self.tool.editTextChanged.connect(self.check)
        self.where.currentIndexChanged.connect(self.check)
        self.naming.currentIndexChanged.connect(self.check)
        self.check()

    def purposes(self):
        e = getattr(self.parent(), "engine", None)
        return e.purposes(10**6) if e else []

    def clear_purposes(self):
        """馬上生效，不用按「確定」。"""
        used = self.purposes()
        box = QMessageBox(QMessageBox.Question, tr("清除用過的用途"), tr("要清除 {0} 個用過的用途嗎？輸入時就不會再建議。", len(used)), parent=self)
        box.setInformativeText(tr("已經寫在檔案上的用途不會變。以後又輸入同樣的文字，才會再出現。"))
        go = box.addButton(tr("清除"), QMessageBox.AcceptRole); cancel = box.addButton(tr("取消"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel); box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is go:
            self.parent().engine.forget_purpose(*used)
            self.b_purposes.setEnabled(False)

    def ask_reset(self):
        box = QMessageBox(QMessageBox.Question, tr("恢復預設值"), tr("要把所有選項恢復成預設值嗎？"), parent=self)
        box.setInformativeText(tr("包括儲存資料夾、欄寬、視窗大小和工具列按鈕。\n下載清單、下載紀錄和儲存的密碼不受影響。儲存資料夾會變成 {0}。", default_folder()))
        go = box.addButton(tr("恢復預設值"), QMessageBox.AcceptRole); cancel = box.addButton(tr("取消"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel); box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is go:
            self.reset = True
            self.reject()

    def show_advanced(self, on):
        """平常只看得到「常用」；按「進階設定」才顯示其他分頁。"""
        self.more = on
        self.settings.setValue("options_more", on)
        if not on:
            self.tabs.setCurrentIndex(0)
        self.tabs.tabBar().setVisible(on)
        self.tabs.setStyleSheet("" if on else "QTabWidget::pane { top: 0; }")      # 沒有分頁標籤時，上方的框線才看得到
        theme.put_icon(self.b_more, "shut" if on else "closed")
        self.b_more.setText(tr("精簡設定") if on else tr("進階設定"))
        self.mark()
        self.b_more.setToolTip(tr("只顯示常用的設定") if on else tr("顯示全部設定"))

    def mark(self):
        """標示改過的進階設定，收起來時也知道它們還在作用。"""
        if not hasattr(self, "changed"):        # 畫面還在建立
            return
        hit = [(tab, name) for tab, name, differs in self.advanced if differs()]
        for i, name in enumerate(self.names):
            self.tabs.setTabText(i, name + (" •" if any(tab == i for tab, _ in hit) else ""))
        theme.tint(self.changed, "red" if self.wrong else "")
        self.changed.setText(self.wrong if self.wrong or not hit else tr("改過 {0} 項（分頁標示 •）", len(hit)) if self.more else tr("改過 {0} 項", len(hit)))
        self.changed.setToolTip("\n".join(tr("{0}：{1}", self.names[tab], name) for tab, name in hit))

    def check(self, *_):
        fixed = self.where.currentData() == "fixed"
        self.x_row.setVisible(fixed)
        sub = {"code": tr("會議資料") + "_Ab3dEf6hIj9k\\", "title": tr("會議資料") + "\\"}.get(self.naming.currentData(), "")
        self.sample.setText(tr("例如：{0}", self.folder.text().strip().rstrip("\\/") + "\\" + sub + "report.zip"))
        self.wrong = (tr("「常用」的儲存資料夾無效") if not os.path.isabs(self.folder.text().strip()) else
                      tr("比較快的硬碟：資料夾無效") if self.fast.isChecked() and not os.path.isabs(self.fast_dir.text().strip()) else
                      tr("「進階設定 → 解壓縮」的資料夾無效") if fixed and not os.path.isabs(self.x_folder.text().strip()) else "")
        self.ok.setEnabled(not self.wrong)
        on, fast = self.fast.isChecked(), self.fast_dir.text().strip()
        self.fast_dir.setEnabled(on); self.b_fast.setEnabled(on)
        same = on and Path(fast).anchor.lower() == Path(self.folder.text().strip()).anchor.lower()
        self.fast_note.setText(tr("和儲存資料夾是同一顆硬碟，不會有作用，請選另一顆") if same else tr("完成後自動解壓縮或搬到儲存資料夾"))
        theme.tint(self.fast_note, "red" if same else "")
        self.mark()
        text, tone, note = self.tool_report(self.tool.currentText().strip())
        self.tool_note.setText(note); self.tool_note.setVisible(bool(note))
        self.tool_state.setText(text)
        theme.tint(self.tool_state, tone)
        self.tool_hint.setText(text if tone != "green" else ""); theme.tint(self.tool_hint, tone)
        self.tool_hint.setVisible(tone != "green")
        self.b_seven.need(tone == "red"); self.b_seven2.need(tone == "red")

    def hide_common(self, hidden):
        self.common_hidden = hidden
        self.common.setReadOnly(hidden)
        self.common.setPlainText("" if hidden else "\n".join(self.secret))
        self.common.setPlaceholderText(tr("已儲存 {0} 個密碼", len(self.secret)) if hidden else tr("每行一個。該檔案的密碼不對時，會依序嘗試"))
        self.b_common.setText(tr("顯示與修改"))
        self.b_common.setVisible(hidden)

    def show_common(self):
        self.hide_common(False)
        self.common.setFocus()

    def wanted(self, box):
        """使用者選的值；因為上一項沒開而暫時顯示成沒有勾選的，仍算原本的選擇。"""
        return self.kept.get(box, box.isChecked())

    def common_list(self):
        rows = self.secret if self.common_hidden else self.common.toPlainText().splitlines()
        return list(dict.fromkeys(x for row in rows if (x := trim(row))))

    def pick(self, edit):
        d = QFileDialog.getExistingDirectory(self, tr("選擇資料夾"), edit.text())
        if d:
            edit.setText(os.path.normpath(d))

    def pick_tool(self):
        p, _ = QFileDialog.getOpenFileName(self, tr("選擇 7z.exe 或 WinRAR.exe"), self.tool.currentText(), tr("程式 (*.exe)"))
        if p:
            self.tool.setEditText(os.path.normpath(p))

    def tool_report(self, path):
        """tool_report 的結果；同一個路徑只查一次，打字時才不會一直找。"""
        if path not in self.reports:
            self.reports[path] = tool_report(path)
        return self.reports[path]

    def installed(self):
        """裝好 7-Zip 之後：原本選的程式還能用就不換。"""
        self.reports.clear()
        if extractor.resolve_tool(self.tool.currentText().strip()):
            self.check()
        else:
            self.search_tool()

    def search_tool(self):
        self.reports.clear()
        found = extractor.find_tools()
        self.tool.clear()
        self.tool.addItems(found)
        self.tool.setEditText(found[0] if found else "")
        self.check()

    def save(self):
        x_folder = self.x_folder.text().strip()
        for key, value in (
                ("jobs", self.jobs.value()), ("limit", self.limit.value()), ("retry", self.retry.value()), ("reserve", self.reserve.value()), ("start", self.begin.currentData()),
                ("start_time", self.begin_at.time().toString("HH:mm")),
                ("folder", os.path.normpath(self.folder.text().strip())), ("fast", self.fast.isChecked()), ("fast_dir", os.path.normpath(self.fast_dir.text().strip()) if self.fast_dir.text().strip() else ""), ("dup", self.dup.currentData()),
                ("pick", self.pick_files.isChecked()), ("window", self.window.isChecked()),
                ("w_start", self.w_start.time().toString("HH:mm")), ("w_end", self.w_end.time().toString("HH:mm")),
                ("watch", self.watch.isChecked()), ("next_pw", self.wanted(self.next_pw)),
                ("save_pw", self.save_pw.isChecked()), ("unzip", self.unzip.isChecked()),
                ("tool", self.tool.currentText().strip()), ("x_scope", self.scope.currentData()),
                ("x_where", self.where.currentData()), ("x_folder", os.path.normpath(x_folder) if x_folder else ""),
                ("x_after", self.after.currentData()), ("x_clash", self.clash.currentData()),
                ("x_level", self.level.currentData()), ("x_rest", self.rest.currentData()),
                ("to_tray", self.to_tray.isChecked()), ("resume", self.resume.isChecked()),
                ("lang", self.lang.currentData()), ("theme", self.look.currentData()), ("group", self.group.isChecked()),
                ("news", self.news.isChecked()), ("remind", self.remind.isChecked()), ("recheck", self.recheck.isChecked()), ("notify", self.notify.isChecked()), ("off_anyway", self.off_anyway.isChecked()), ("off_action", self.off_action.currentData()),
                ("naming", self.naming.currentData()), ("clear_done", self.clear_done.isChecked()),
                ("slow", self.slow.isChecked()), ("battery", self.battery.isChecked()), ("busy_slow", self.busy_slow.isChecked()), ("busy_rate", self.busy_rate.value()),
                ("busy_unzip", self.busy_unzip.isChecked()), ("auto_join", self.auto_join.isChecked()), ("auto", self.wanted(self.auto)), ("metered", self.metered.isChecked()), ("slow_limit", self.slow_limit.value()),
                ("s_start", self.s_start.time().toString("HH:mm")), ("s_end", self.s_end.time().toString("HH:mm")),
                ("busy_minutes", self.busy_after.currentData()), ("pw_max", self.pw_max.value()), ("snd_volume", self.volume.value()), ("snd_quiet", self.quiet.isChecked()),
                *(("snd_" + key, c.currentData()) for key, c in self.sounds.items()),
                ("start_hidden", self.wanted(self.start_hidden))):
            self.settings.setValue(key, value)
        self.vault.common = self.common_list()
        self.failed = os.name == "nt" and self.startup.isChecked() != bool(system.startup_command()) and not system.set_startup(self.startup.isChecked())


def nice_top(value):
    """刻度的最大值：不小於 value、一半也好讀的整數。回傳 (位元組, 單位的位元組, 單位)。"""
    unit, name = next(((u, n) for u, n in ((1024**4, "TB"), (GB, "GB"), (1024**2, "MB")) if value >= u), (1024, "KB"))
    x, k = value / unit, 1
    while True:
        for step in (1, 2, 4, 6, 8):
            if x <= step * k:
                return step * k * unit, unit, name
        k *= 10


class DayChart(QWidget):
    """每天或每月的下載量。只在開啟視窗或切換範圍時計算，滑鼠移上去顯示數字。"""
    LEFT, TOP, BOTTOM = 64, 10, 26

    def __init__(self, stats, span=30):
        super().__init__()
        self.stats = stats
        self.setMinimumHeight(110)
        self.setMouseTracking(True)
        self.show_span(span)

    def show_span(self, span):
        """span：7、30（天）或 12（個月）。"""
        self.span, self.hot, today = span, -1, date.today()
        if span == 12:
            months = [divmod(today.year * 12 + today.month - 1 - n, 12) for n in reversed(range(12))]
            self.keys = [f"{y}-{m + 1:02d}" for y, m in months]
            self.marks = {i: k for i, k in enumerate(self.keys)}
        else:
            self.keys = [f"{today - timedelta(days=n)}" for n in reversed(range(span))]
            self.marks = {i: self.keys[i][5:] for i in range(span - 1, -1, -7 if span > 7 else -1)}
        if span != 12:
            self.marks[span - 1] = tr("今天")
        self.values = [[sum(v[i] for d, v in self.stats.items() if d.startswith(k)) for i in (0, 1)] for k in self.keys]
        self.total = sum(v[1] for v in self.values)
        self.update()

    def slot(self):
        return max(1, self.width() - self.LEFT - 4) / max(1, len(self.keys))

    def tip(self, i):
        n, size = self.values[i]
        return tr("{0}\n{1} 個檔案，{2}", self.keys[i], n, human(size))

    def mouseMoveEvent(self, e):
        hot = int((e.position().x() - self.LEFT) // self.slot())
        hot = hot if 0 <= hot < len(self.keys) else -1
        if hot != self.hot:
            self.hot = hot
            self.update()
            QToolTip.showText(e.globalPosition().toPoint(), self.tip(hot) if hot >= 0 else "", self)

    def leaveEvent(self, _):
        self.hot = -1
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        left, top, base, step = self.LEFT, self.TOP, self.height() - self.BOTTOM, self.slot()
        peak = max(v[1] for v in self.values)
        full, unit, name = nice_top(peak or GB)
        for part in (0, .5, 1):                 # 基準線與兩條刻度線
            y = round(base - part * (base - top)) + .5
            p.setPen(QColor(color("edge" if not part else "line")))
            p.drawLine(QPointF(left, y), QPointF(self.width(), y))
            if peak:
                p.setPen(QColor(color("gray")))
                p.drawText(QRectF(0, y - 10, left - 8, 20), Qt.AlignRight | Qt.AlignVCenter, f"{full / unit * part:g} {name}" if part else "0")
        if not peak:
            p.setPen(QColor(color("gray")))
            p.drawText(QRectF(left, top, self.width() - left, base - top), Qt.AlignCenter, tr("這段時間還沒有下載"))
        last = len(self.keys) - 1
        for i, text in self.marks.items():
            p.setPen(QColor(color("text" if i == last else "gray")))
            x = left + (i + .5) * step
            w = p.fontMetrics().horizontalAdvance(text) + 2
            p.drawText(QRectF(min(x - w / 2, self.width() - w), base + 4, w, 20), Qt.AlignCenter, text)
        p.setPen(Qt.NoPen)
        wide = min(36.0, step * .68)
        p.setClipRect(QRectF(0, 0, self.width(), base))                 # 下緣貼齊基準線，只有上緣是圓角
        for i, (_, size) in enumerate(self.values):
            if i == self.hot:
                p.setBrush(QColor(color("hover"))); p.drawRect(QRectF(left + i * step, top, step, base - top))
            if size:
                h = max(3.0, size / full * (base - top))
                p.setBrush(QColor(color("blue" if i == last else "bar")))
                p.drawRoundedRect(QRectF(left + i * step + (step - wide) / 2, base - h, wide, h + 8), 4, 4)


class Reading:
    """讀取連結的進度。同一份內容有兩種樣子：清單空白時在正中央，有檔案時是清單上方的一列。"""

    def __init__(self, cancel):
        self.page = QWidget(objectName="empty"); self.page.setAttribute(Qt.WA_StyledBackground)
        self.strip = QFrame(objectName="reading")
        self.big, self.title = QLabel(objectName="emptyTitle", alignment=Qt.AlignCenter), QLabel()
        self.big_note, self.note = QLabel(objectName="hint", alignment=Qt.AlignCenter), QLabel(objectName="hint")
        self.bars = [QProgressBar(objectName="reading", textVisible=False) for _ in range(2)]
        self.stops = [QPushButton(tr("取消讀取")), QPushButton(tr("取消"))]
        for b in self.stops:
            b.setToolTip(tr("還沒加入清單的連結會放回新增視窗"))
            b.clicked.connect(lambda: cancel())
        self.stops[0].setMinimumWidth(140); self.bars[0].setFixedWidth(340)
        box = QVBoxLayout(self.page); box.addStretch(); box.addWidget(self.big); box.addSpacing(8)
        box.addWidget(self.bars[0], 0, Qt.AlignCenter); box.addSpacing(8); box.addWidget(self.big_note)
        box.addSpacing(10); box.addWidget(self.stops[0], 0, Qt.AlignCenter); box.addStretch()
        row = QHBoxLayout(self.strip); row.setContentsMargins(14, 8, 10, 8); row.setSpacing(14)
        row.addWidget(self.title); row.addWidget(self.bars[1], 1); row.addWidget(self.note); row.addWidget(self.stops[1])
        self.note.setMinimumWidth(1)            # 視窗很窄時可以縮，不要把視窗撐大
        self.strip.hide()

    def show(self, done, total, files, added, held, waiting, hint):
        """added：已加入清單的檔案數；held：幾個連結要等讀完再問；hint：接下來會怎樣。"""
        text = tr("正在讀取連結　{0} / {1}", done, total) if total else ""
        found = tr("已加入 {0} 個檔案", added) if added else tr("已找到 {0} 個檔案", files) if files else ""
        ask = tr("{0} 個連結讀完後需要你確認", held) if held else ""
        retry = tr("{0} 個連結連線不順，正在重試", waiting) if waiting else ""
        self.big.setText(text); self.title.setText(text)
        self.note.setText(retry or tr("，").join(x for x in (found, ask) if x))
        self.big_note.setText(tr("，").join(x for x in (found, retry or ask or hint) if x))
        for b in self.bars:
            b.setRange(0, max(total, 1)); b.setValue(done)


class CheckStrip(QFrame):
    """檢查連結狀態的進度：清單上方的一列，樣子和讀取連結時相同。"""

    def __init__(self, cancel):
        super().__init__(objectName="reading")
        self.title, self.note = QLabel(), QLabel(objectName="hint")
        self.bar = QProgressBar(objectName="reading", textVisible=False)
        self.stop = QPushButton(tr("取消"), toolTip=tr("停止檢查，已經檢查過的結果會保留"))
        self.stop.clicked.connect(lambda: (self.stop.setEnabled(False), cancel()))
        row = QHBoxLayout(self); row.setContentsMargins(14, 8, 10, 8); row.setSpacing(14)
        row.addWidget(self.title); row.addWidget(self.bar, 1); row.addWidget(self.note); row.addWidget(self.stop)
        self.note.setMinimumWidth(1)            # 視窗很窄時可以縮，不要把視窗撐大
        self.hide()

    def begin(self, total):
        self.stop.setEnabled(True); self.update_for(0, total, 0, 0); self.show()

    def update_for(self, done, total, gone, unknown):
        self.title.setText(tr("正在檢查連結　{0} / {1}", done, total))
        self.bar.setRange(0, max(total, 1)); self.bar.setValue(done)
        self.note.setText("" if not done else tr("有效 {0} 個", done - gone - unknown) + (tr("，已失效 {0} 個", gone) if gone else "") + (tr("，無法確認 {0} 個", unknown) if unknown else ""))


class BusyStrip(QFrame):
    """有人用電腦時放慢：清單上方的一列，藍色長條是還有多久恢復全速。只要選項開著就一直顯示，才看得出已經開啟，清單也不會跳動。"""

    def __init__(self, settings, changed):
        super().__init__(objectName="busy")
        self.settings = settings
        self.title, self.left = QLabel(), QLabel(objectName="left")
        self.title.setMinimumWidth(1)               # 視窗很窄時可以縮，不要把視窗撐大
        self.left.setFixedWidth(40); self.left.setAlignment(Qt.AlignRight | Qt.AlignVCenter)     # 固定寬度，長條才不會跟著數字伸縮
        self.pick = QComboBox(objectName="busy", toolTip=tr("多久沒動鍵盤和滑鼠，算是離開。不會記錄您做了什麼"))
        self.pick.setFocusPolicy(Qt.ClickFocus); self.pick.setFixedHeight(25)
        for n in AWAYS:
            self.pick.addItem(tr("離開 {0} 分鐘", n), n)
        self.pick.activated.connect(lambda _: (settings.setValue("busy_minutes", self.pick.currentData()), changed()))
        self.bar = QProgressBar(objectName="reading", textVisible=False); self.bar.setRange(0, 1000); self.bar.setMinimumWidth(60)
        self.setFixedHeight(33)
        row = QHBoxLayout(self); row.setContentsMargins(12, 0, 4, 0); row.setSpacing(12)
        row.addWidget(self.title); row.addWidget(self.bar, 1); row.addWidget(self.left); row.addWidget(self.pick)
        self.hide()

    def update_for(self, idle, slow, stop, loading, unzipping):
        """idle：幾秒沒有動；slow、stop：開啟了哪些選項；loading、unzipping：正在下載、解壓縮。"""
        self.setVisible(idle is not None and (slow or stop))
        if self.isHidden():
            return
        minutes = away_minutes(self.settings)
        if not self.pick.view().isVisible():        # 正在選的時候不要動它
            self.pick.setCurrentIndex(self.pick.findData(minutes))
        rest = max(0, minutes * 60 - idle)
        self.bar.setValue(round(rest / (minutes * 60) * 1000))
        idling = not (slow and loading or stop and unzipping)
        if not idling:                              # 只寫正在影響的
            slow, stop = slow and loading, stop and unzipping
        what = tr("、").join(x for on, x in ((slow, tr("放慢下載")), (stop, tr("暫停解壓縮和驗證"))) if on)
        at = f"{math.ceil(rest) // 60}:{math.ceil(rest) % 60:02d}"
        self.title.setText(what[0].upper() + what[1:] + (tr("（待命中）") if idling else "") if rest else tr("沒有人使用電腦，已恢復正常"))
        self.left.setText(at if rest else "")
        self.setToolTip("" if not rest else tr("使用電腦中：{0}", what) + (tr("（目前沒有檔案在處理）") if idling else "") + "\n" +
                        (tr("{0} 後恢復全速", at) if slow else tr("{0} 後繼續", at)))


class AgainDialog(QDialog):
    """重新下載前的確認。先在背景確認連結還有效，再讓使用者按「重新下載」。

    tasks：清單裡已完成的任務；records：不在清單裡的下載紀錄 [(代碼, 紀錄)]。
    """

    def __init__(self, parent, tasks, records=()):
        super().__init__(parent)
        self.engine, self.tasks, self.records = parent.engine, list(tasks), list(records)
        self.setWindowTitle(tr("重新下載"))
        self.bad, self.waiting = {}, 0      # {連結: 不能下載的原因}
        self.possible = True                # 還有檔案可以下載；沒有的話不顯示選項
        self.fresh = {}                     # 下載紀錄對應的新任務 {代碼: 任務}
        self.limits = {}                    # {連結: 到期時間}
        box = QVBoxLayout(self); box.setContentsMargins(22, 18, 22, 16); box.setSpacing(9)
        names = [t.name for t in self.tasks] + [str(r[0]) for _, r in self.records]
        size = sum(t.size for t in self.tasks) + sum(r[1] for _, r in self.records)
        title = QLabel(tr("重新下載 {0}（{1}）", names[0] if len(names) == 1 else tr("{0} 個檔案", len(names)), human(size)), objectName="section", wordWrap=True)
        title.setTextFormat(Qt.PlainText); title.setToolTip("\n".join(names[:20]))
        box.addWidget(title)
        self.state = QLabel(wordWrap=True); box.addWidget(self.state)
        self.key = QLineEdit(placeholderText=tr("下載密碼")); self.eye = hide_text(self.key); self.key.textChanged.connect(lambda _: self.show_state())
        self.b_key = QPushButton(tr("再確認一次")); self.b_key.setAutoDefault(False); self.b_key.clicked.connect(self.look)
        self.key_row = row_of(self.key, self.b_key, stretch=self.key); self.key_row.hide(); box.addWidget(self.key_row)
        self.ask = QLabel(tr("原本的檔案怎麼處理？"), objectName="section"); box.addSpacing(4); box.addWidget(self.ask)
        self.swap = QRadioButton(tr("新檔案下載完成後，把舊檔案移到資源回收筒（建議）"), checked=True)
        self.keep = QRadioButton()
        box.addWidget(self.swap); box.addWidget(self.keep)
        self.why_not = QLabel(objectName="hint", wordWrap=True); box.addWidget(self.why_not)
        self.rest = QCheckBox(); box.addWidget(self.rest)
        self.unzip = QCheckBox(tr("完成後重新解壓縮")); box.addSpacing(4); box.addWidget(self.unzip)
        why = QLabel(objectName="notice", wordWrap=True); box.addWidget(why)
        why.setText(tr("解壓縮失敗的原因是密碼不對，重新下載不會改變。請先按右鍵選「解壓縮密碼…」。") if any(t.x_note == "解壓密碼錯誤" for t in self.tasks) else
                    tr("這個檔案下載後已經驗證過內容。如果重新下載還是無法解壓縮，通常是寄件人上傳的檔案本身有問題。") if any(t.x == "fail" for t in self.tasks) else "")
        why.setVisible(bool(why.text()))
        self.space = QLabel(wordWrap=True); box.addWidget(self.space); theme.tint(self.space, "amber")
        self.ok = QPushButton(tr("重新下載"), default=True); cancel = QPushButton(tr("取消"))
        self.ok.clicked.connect(self.accept); cancel.clicked.connect(self.reject)
        row = QHBoxLayout(); row.addStretch(); row.addWidget(self.ok); row.addWidget(cancel)
        box.addSpacing(6); box.addLayout(row)
        self.setMinimumWidth(460)
        # 只選了分割檔的一部分：其他的已經不在磁碟上時，要一起下載才能解壓縮
        self.others = [o for g in self.engine.groups(self.engine.tasks) if any(t in g for t in self.tasks) for o in g
                       if o not in self.tasks and self.engine.can_again(o)]
        gone = [o for o in self.others if not there(o.path)]
        self.rest.setText(tr("同一套的其他 {0} 個分割檔也一起重新下載", len(self.others)))
        self.rest.setChecked(bool(gone)); self.rest.toggled.connect(lambda _: self.show_files())
        zips = [n for n in names if extractor.volume_of(n)]
        self.zips = bool(zips); self.unzip.setChecked(bool(zips) and self.engine.unzip["on"])
        self.look()

    def chosen(self):
        return self.tasks + (self.others if self.rest.isChecked() else [])

    def show_files(self):
        """依選擇的檔案，顯示原本的檔案要怎麼處理、空間夠不夠。"""
        tasks = self.chosen()
        olds = [t.path for t in tasks if there(t.path)] + [p for _, r in self.records if (p := self.old_path(r)) and there(p)]
        whole = self.engine.whole_sets(tasks)
        for w in (self.swap, self.keep):
            w.setVisible(bool(olds) and self.possible)
        self.ask.setVisible(self.possible); self.rest.setVisible(self.possible and bool(self.others)); self.unzip.setVisible(self.possible and self.zips)
        self.ask.setText(tr("原本的檔案怎麼處理？") if olds else tr("原本的檔案已經不在了，會下載到原來的位置。"))
        one = olds[0] if len(olds) == 1 and len(tasks) + len(self.records) == 1 else None
        self.keep.setText(tr("兩個都保留，新檔案命名為 {0}", f"{one.stem} (2){one.suffix}") if one else tr("兩個都保留，新檔案另外命名"))
        self.keep.setEnabled(whole)
        if not whole:
            self.swap.setChecked(True)
        self.why_not.setText("" if whole or not olds else tr("只重新下載一部分分割檔時，檔名要一樣才能解壓縮，所以不能兩個都保留。"))
        self.why_not.setVisible(bool(self.why_not.text()) and self.possible)
        need = {}
        for folder, size in [(t.folder, t.size) for t in tasks] + [(str(Path(self.old_path(r) or default_folder()).parent), r[1]) for _, r in self.records]:
            need.setdefault(Path(folder).anchor, [folder, 0])[1] += size
        short = max((n + self.engine.reserve - free for folder, n in need.values() if (free := free_space(folder)) is not None), default=0)
        self.space.setText(tr("磁碟空間不足，還差 {0}。下載完成前舊檔案會一直留著，所以需要兩份空間；清出空間後才會開始。", human(short)) if short > 0 else "")
        self.space.setVisible(short > 0 and self.possible)
        self.fit()

    def fit(self):
        self.layout().activate()
        w = max(self.width(), 460, self.minimumSizeHint().width())
        self.resize(w, self.layout().totalMinimumHeightForWidth(w))

    @staticmethod
    def old_path(row):
        """下載紀錄裡那個檔案原本的位置。解壓縮後紀錄的是解開的資料夾，檔案原本在它旁邊。"""
        name, *_, path, _, _ = full_row(row)
        if not path or not isinstance(path, str):
            return None
        p = Path(path)
        return p if p.name == name or p.suffix.lower() == Path(str(name)).suffix.lower() and not p.is_dir() else p.with_name(str(name))

    # ---------- 確認連結 ----------
    def look(self):
        """每個連結在背景確認一次。"""
        self.bad, self.fresh = {}, {}
        links = {t.link: (t.xh, t.token) for t in self.tasks}
        records = {}
        for key, row in self.records:
            records.setdefault("https://transfer.it/t/" + key.split(":")[0], []).append((key, row))
        self.waiting = len(links) + len(records)
        for link, (xh, token) in links.items():
            self.engine.ask(lambda xh=xh, token=token: self.engine.client.alive(xh, token), lambda got, link=link: self.on_alive(link, got))
        for link, rows in records.items():
            pw = trim(self.key.text())
            self.engine.ask(lambda link=link: self.engine.look_up(link, pw, default_folder()), lambda got, link=link, rows=rows: self.on_list(link, rows, got))
        self.show_state()

    def reason(self, e):
        code = getattr(e, "code", None)
        return "password" if code == client.PASSWORD else "gone" if code in client.PERMANENT else "offline"

    def on_alive(self, link, got):
        if isinstance(got, Exception):
            if (why := self.reason(got)) == "gone":         # 連不到網站時仍可以排入，連上後會自動開始
                self.bad[link] = why
        elif any(t.handle not in got for t in self.tasks if t.link == link):
            self.bad[link] = "gone"
        else:
            self.limits[link] = min((t.expiry for t in self.tasks if t.link == link and t.expiry), default=None)
        self.waiting -= 1
        self.show_state()

    def on_list(self, link, rows, got):
        if isinstance(got, Exception):
            self.bad[link] = self.reason(got)
        else:
            by = {t.id: t for t in got}
            for key, row in rows:
                if t := by.get(key):
                    old = self.old_path(row)
                    if old:
                        t.folder, t.parts, t.bare = str(old.parent), [old.name], True       # 放回原來的位置
                    t.memo = str(full_row(row)[4])
                    self.fresh[key] = t
                    self.limits[link] = t.expiry
            if not any(key in self.fresh for key, _ in rows):
                self.bad[link] = "gone"
        self.waiting -= 1
        self.show_state()

    def show_state(self):
        kinds = set(self.bad.values())
        good = [t for t in self.tasks if t.link not in self.bad] + list(self.fresh.values())
        tone = ""
        if self.waiting:
            text = tr("正在確認連結是否還有效…")
        elif "password" in kinds:
            text, tone = tr("這個連結需要下載密碼，輸入後按「再確認一次」。"), "amber"
        elif not good:
            text, tone = (tr("現在連不到網站，請稍後再試。舊檔案沒有更動。") if kinds == {"offline"} else
                          tr("連結已過期或失效，無法重新下載。請寄件人重新提供連結；舊檔案沒有更動。")), "red"
        else:
            left = min((x for x in self.limits.values() if x and x > time.time()), default=None)
            text = tr("會從頭下載並重新檢查內容。") + (tr("連結還有效，{0}。", left_text(left)) if left else tr("連結還有效。") if self.limits else "")
            if n := len(self.tasks) + len(self.records) - len(good):
                text, tone = tr("其中 {0} 個檔案的連結已失效，會略過，舊檔案不更動。", n) + text, "amber"
        self.key_row.setVisible("password" in kinds)
        self.state.setText(text); theme.tint(self.state, tone or "gray")
        self.b_key.setEnabled(bool(self.key.text().strip()) and not self.waiting)
        self.ok.setEnabled(not self.waiting and bool(good))
        self.possible = bool(good or self.waiting or "password" in kinds)
        self.show_files()

    def result_tasks(self):
        """(清單裡的任務, 從下載紀錄新增的任務)，不含連結失效的。"""
        return [t for t in self.chosen() if t.link not in self.bad], list(self.fresh.values())


class HistoryDialog(QDialog):
    """下載過的檔案，可以搜尋；上方顯示統計。"""
    SIZE, KEY = QSize(900, 600), "records_size"      # 統計和下載紀錄一樣大，切換時視窗不會跳動；KEY 是記住大小的設定名稱
    ROWS = 1000                         # 一次最多顯示幾筆，太多時請使用者縮小範圍
    QUICK = 300                         # 紀錄不超過這個數量時，邊打字邊搜尋

    def __init__(self, parent, engine, tab=1):
        super().__init__(parent)
        self.engine = engine
        self.setWindowTitle(tr("統計與下載紀錄"))
        outer = QVBoxLayout(self); outer.setContentsMargins(12, 10, 12, 10)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs)
        page = QWidget(); box = QVBoxLayout(page); box.setContentsMargins(14, 10, 14, 10); box.setSpacing(8)
        self.tabs.addTab(page, tr("統計"))
        self.numbers = []

        def cards(title, items):
            col = QVBoxLayout(); col.setSpacing(6)
            col.addWidget(QLabel(title, objectName="section"))
            line = QHBoxLayout(); line.setSpacing(8)
            for name, value, note, tip in items:
                tile = QFrame(objectName="tile"); cell = QVBoxLayout(tile)
                cell.setContentsMargins(12, 6, 12, 6); cell.setSpacing(0)
                number = QLabel(value, objectName="number"); tile.setToolTip(tip)
                cell.addWidget(QLabel(name, objectName="hint")); cell.addWidget(number); cell.addWidget(QLabel(note, objectName="hint"))
                line.addWidget(tile, 1)
                self.numbers.append(number)
            col.addLayout(line)
            return col
        row = QHBoxLayout(); row.setSpacing(24)
        row.addLayout(cards(tr("下載量"), [(name, human(size), tr("{0} 個檔案", n), "") for name, (n, size) in
                                          zip((tr("今天"), tr("本月"), tr("全部")), engine.totals())]), 3)
        row.addLayout(cards(tr("速度"), [(name, f"{human(v)}/s" if v else "—", tr("本月"), tr("只計算真正在下載的時間"))
                                       for name, v in zip((tr("平均速度"), tr("最快速度")), engine.speeds(f"{date.today():%Y-%m}"))]), 2)
        box.addLayout(row)
        self.chart = DayChart(engine.stats)
        self.period = QLabel(objectName="section")
        row = QHBoxLayout(); row.setSpacing(0); row.addWidget(self.period); row.addStretch()
        self.spans = {}
        for span, text in ((7, tr("7 天")), (30, tr("30 天")), (12, tr("12 個月"))):
            b = self.spans[span] = QPushButton(text, checkable=True, autoExclusive=True, objectName="span")
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, span=span: self.show_span(span))
            row.addWidget(b)
        box.addSpacing(4); box.addLayout(row); box.addWidget(self.chart, 1)
        saved = parent.settings.value("stats_span", 30, int)
        self.show_span(saved if saved in self.spans else 30)

        page = QWidget(); box = QVBoxLayout(page); box.setContentsMargins(18, 16, 18, 16); box.setSpacing(10)
        self.tabs.addTab(page, tr("下載紀錄"))
        self.tabs.setCurrentIndex(tab)
        self.find = QLineEdit(clearButtonEnabled=True, placeholderText=tr("搜尋檔名、用途、標題、留言，或壓縮檔裡的檔名"))
        self.which = QComboBox(); self.which.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.which.setMinimumContentsLength(14); self.which.setToolTip(tr("只看某個用途的檔案"))
        row = QHBoxLayout(); row.addWidget(self.find, 1); row.addWidget(self.which)
        box.addLayout(row)
        self.table = t = QTableWidget(0, 4)
        t.setHorizontalHeaderLabels([tr("檔案名稱"), tr("用途"), tr("大小"), tr("完成時間")])
        h = t.horizontalHeader(); h.setSectionResizeMode(0, QHeaderView.Stretch); h.setHighlightSections(False)
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        t.setColumnWidth(1, 210); t.setColumnWidth(2, 90); t.setColumnWidth(3, 145)
        t.verticalHeader().hide(); t.setShowGrid(False); t.setTabKeyNavigation(False)
        t.setSelectionBehavior(QTableWidget.SelectRows); t.setEditTriggers(QTableWidget.NoEditTriggers)
        box.addWidget(t, 1)
        self.about = QPlainTextEdit(readOnly=True)
        self.about.setFixedHeight(4 * self.about.fontMetrics().lineSpacing() + 24)     # 多半只有三、四行；比較多時捲動
        box.addWidget(self.about)
        self.total = QLabel(objectName="hint")
        box.addWidget(self.total)
        self.b_open = QPushButton(tr("開啟位置")); self.b_again = QPushButton(tr("重新下載…")); self.b_memo = QPushButton(tr("修改用途…")); self.b_link = QPushButton(tr("複製連結"))
        self.b_del = QPushButton(tr("刪除選取的紀錄")); self.b_all = QPushButton(tr("全部清除"))
        close = QPushButton(tr("關閉"))
        self.b_csv = QPushButton(tr("匯出 CSV…"))
        row = QHBoxLayout(); row.setSpacing(6)
        for b in (self.b_open, self.b_again, self.b_memo, self.b_link):
            row.addWidget(b)
        row.addStretch()
        for b in (self.b_csv, self.b_del, self.b_all):
            row.addWidget(b)
        for b in (self.b_open, self.b_again, self.b_memo, self.b_link, self.b_csv, self.b_del, self.b_all, close):
            b.setAutoDefault(False)
        box.addLayout(row)
        self.list_purposes()
        self.typing = QTimer(self, singleShot=True, interval=250); self.typing.timeout.connect(self.fill)
        self.find.textChanged.connect(self.find_soon); self.which.currentIndexChanged.connect(self.fill)
        t.itemSelectionChanged.connect(self.state)
        end = QHBoxLayout(); end.addStretch(); end.addWidget(close); outer.addLayout(end)
        self.b_again.clicked.connect(self.again); self.b_csv.clicked.connect(self.export); self.b_memo.clicked.connect(self.edit_purpose)
        self.b_link.clicked.connect(lambda: QGuiApplication.clipboard().setText("\n".join(self.links(self.chosen()))))
        self.b_open.clicked.connect(self.show_file); self.b_del.clicked.connect(self.delete); self.b_all.clicked.connect(self.clear)
        t.doubleClicked.connect(lambda ix: self.edit_purpose() if ix.column() == 1 else self.show_file())
        for old in ("history_size_0", "history_size_1", "stats_size"):      # 以前兩頁分開記，不再使用
            parent.settings.remove(old)
        size = parent.settings.value(self.KEY, self.SIZE)
        size = size if isinstance(size, QSize) and size.isValid() else self.SIZE
        self.resize(size.boundedTo(self.screen().availableGeometry().size()))
        self.finished.connect(lambda _: self.keep_size())
        close.clicked.connect(self.accept)
        self.fill()

    def keep_size(self):
        self.parent().settings.setValue(self.KEY, self.size())

    def show_span(self, span):
        self.parent().settings.setValue("stats_span", span)
        self.spans[span].setChecked(True)
        self.chart.show_span(span)
        self.period.setText((tr("最近 12 個月") if span == 12 else tr("最近 {0} 天", span)) + tr("，共 {0}", human(self.chart.total)))

    def list_purposes(self):
        """「只看某個用途」的選單；盡量保持目前的選擇。"""
        now = self.which.currentData()
        self.which.blockSignals(True)
        self.which.clear(); self.which.addItem(tr("全部用途"), None)
        for x in sorted({str(v[4]) for v in self.engine.history.values() if len(v) > 4 and v[4]}, key=str.lower):
            self.which.addItem(x, x)
        self.which.addItem(tr("（沒有寫用途）"), "")
        self.which.setCurrentIndex(max(0, self.which.findData(now)) if now is not None else 0)
        self.which.blockSignals(False)

    def words(self):
        return self.find.text().lower().split()

    def find_soon(self):
        """紀錄多的時候，等打字停下來再搜尋，輸入才不會頓。"""
        if len(self.engine.history) > self.QUICK:
            self.typing.start()
        else:
            self.fill()

    def fill_now(self):
        """還在等打字停下來時，先完成搜尋；匯出的內容才會和搜尋的字一致。"""
        if self.typing.isActive():
            self.fill()

    def fill(self, *_):
        self.typing.stop()
        words, which = self.words(), self.which.currentData()
        rows = []
        for k, v in self.engine.history.items():
            v = full_row(v)
            hay = " ".join((str(v[0]), str(v[4]), str(v[5].get("title", "")), str(v[5].get("message", "")), *map(str, v[5].get("files", ())))).lower()
            if all(w in hay for w in words) and (which is None or v[4] == which):
                rows.append((k, v))
        rows.sort(key=lambda kv: kv[1][2], reverse=True)
        self.keys = [k for k, _ in rows[:self.ROWS]]
        self.table.setRowCount(len(self.keys))
        for i, (_, (name, size, when, _, memo, _)) in enumerate(rows[:self.ROWS]):
            for c, text in enumerate((str(name), str(memo), human(size), f"{datetime.fromtimestamp(when):%Y-%m-%d %H:%M}")):
                self.table.setItem(i, c, QTableWidgetItem(text))
        text = tr("共 {0} 個檔案，{1}", len(rows), human(sum(v[1] for _, v in rows)))
        self.total.setText(text + (tr("，只顯示最近 {0} 個", self.ROWS) if len(rows) > self.ROWS else ""))
        self.b_all.setEnabled(bool(self.engine.history)); self.b_csv.setEnabled(bool(rows))
        self.found = rows
        self.state()

    @staticmethod
    def links(keys):
        """原始連結，不重複。從別台電腦複製過來的紀錄可能沒有。"""
        return list(dict.fromkeys(x for k in keys if ":" in k and LINK.fullmatch(x := "https://transfer.it/t/" + k.split(":")[0])))

    def describe(self, key):
        """選取的檔案的詳細內容。搜尋到壓縮檔裡的檔名時，符合的排在最前面。"""
        *_, path, memo, more = full_row(self.engine.history[key])
        files, words = [str(x) for x in more.get("files", ())], self.words()
        files.sort(key=lambda x: not (words and any(w in x.lower() for w in words)))
        rows = [(tr("用途：{0}", memo), memo), (tr("標題：{0}", more.get("title")), more.get("title")), (tr("寄件人留言：{0}", more.get("message")), more.get("message")),
                (tr("位置：{0}", path), path), *((tr("連結：{0}", x), x) for x in self.links([key])),
                (tr("壓縮檔裡有 {0} 個檔案：", more.get("count", len(files))) + "\n" + "\n".join("  " + x for x in files), files)]
        return "\n".join(text for text, value in rows if value)

    def edit_purpose(self):
        if keys := self.chosen():
            rows = [full_row(self.engine.history[k]) for k in keys]
            text = ask_purpose(self, tr("{0}\n用途（清空就會移除）：", rows[0][0] if len(rows) == 1 else tr("套用到選取的 {0} 個檔案", len(rows))),
                               str(rows[0][4]), self.engine)
            if text is not None:
                self.engine.set_purpose(keys, text)
                self.list_purposes(); self.fill()
                for r, k in enumerate(self.keys):       # 維持原本的選取
                    if k in keys:
                        self.table.selectionModel().select(self.table.model().index(r, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)

    def export(self):
        """匯出目前搜尋到的所有紀錄，不受畫面最多顯示幾筆的限制。"""
        self.fill_now()
        ask = QMessageBox(QMessageBox.Question, tr("匯出 CSV"), tr("要匯出 {0} 筆紀錄嗎？", len(self.found)), parent=self)
        also = QCheckBox(tr("包含原始連結（拿到檔案的人都能下載）"))
        ask.setCheckBox(also)
        go = ask.addButton(tr("匯出…"), QMessageBox.AcceptRole); cancel = ask.addButton(tr("取消"), QMessageBox.RejectRole)
        ask.setDefaultButton(go); ask.setEscapeButton(cancel)
        ask.exec()
        if ask.clickedButton() is go:
            self.write_csv(also.isChecked())

    def write_csv(self, links=False):
        self.fill_now()
        out = io.StringIO()
        w = csv.writer(out, lineterminator="\n")
        w.writerow([tr("檔案名稱"), tr("用途"), tr("大小（MB）"), tr("完成時間"), tr("位置"), tr("標題"), tr("寄件人留言"), tr("壓縮檔內容"), *([tr("連結")] if links else [])])
        for key, (name, size, when, path, memo, more) in self.found:
            w.writerow([csv_cell(str(name)), csv_cell(str(memo)), round(size / 1024**2, 2), f"{datetime.fromtimestamp(when):%Y-%m-%d %H:%M}", csv_cell(str(path)),
                        csv_cell(str(more.get("title", ""))), csv_cell(str(more.get("message", ""))), csv_cell("\n".join(map(str, more.get("files", ())))[:30000]),
                        *(["".join(self.links([key]))] if links else [])])
        self.parent().save_text(tr("下載紀錄") + f"_{date.today()}.csv", tr("CSV 檔 (*.csv)"), out.getvalue(), self)

    def chosen(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [k for r in rows if (k := self.keys[r]) in self.engine.history]       # 視窗開著的時候，太舊的紀錄可能已經被清掉

    def state(self):
        keys = self.chosen()
        n = len(keys)
        self.b_open.setEnabled(n == 1); self.b_del.setEnabled(n > 0); self.b_memo.setEnabled(n > 0); self.b_link.setEnabled(bool(self.links(keys))); self.b_again.setEnabled(bool(self.links(keys)))
        self.about.setPlainText(self.describe(keys[0]) if n == 1 else "")
        self.about.setPlaceholderText(tr("選一個檔案，這裡會顯示標題、留言、連結和壓縮檔內容"))

    def again(self):
        """重新下載選取的檔案，不論還在不在清單裡。"""
        keys = [k for k in self.chosen() if self.links([k])]
        if keys and self.parent().again_records(keys, self):
            self.accept()

    def show_file(self):
        if len(keys := self.chosen()) != 1:
            return
        row = self.engine.history[keys[0]]
        if len(row) < 4 or not reveal(row[3]):      # 舊版的紀錄沒有存位置
            QMessageBox.information(self, tr("下載紀錄"), tr("找不到這個檔案的位置，可能已經移動或刪除。"))

    def delete(self):
        for k in self.chosen():
            self.engine.history.pop(k, None)
        self.engine.save_history()
        self.list_purposes(); self.fill()

    def clear(self):
        q = tr("要清除全部紀錄嗎？檔案不會刪除，但之後不會再提醒你下載過。\n統計數字會保留。")
        if QMessageBox.question(self, tr("下載紀錄"), q) == QMessageBox.Yes:
            self.engine.history.clear()
            self.engine.unread.discard("history")       # 要求全部清除，不用再補讀原本的
            self.engine.save_history()
            self.list_purposes(); self.fill()


class LeftoverDialog(QDialog):
    """勾選要清理的暫存檔。預設都不勾，由使用者自己確認。"""

    def __init__(self, parent, found):
        super().__init__(parent)
        self.setWindowTitle(tr("清理沒有用的暫存檔")); self.resize(720, 420)
        box = QVBoxLayout(self); box.setContentsMargins(18, 16, 18, 14); box.setSpacing(10)
        box.addWidget(QLabel(tr("這些是下載到一半留下的檔案，已經不在清單裡。還在清單裡的不會列出來。\n還想下載的不要勾選：重新加入同一個連結、存到同一個資料夾，就能接著下載。"), wordWrap=True))
        self.tree = t = QTreeWidget(columnCount=4, rootIsDecorated=False)
        t.setHeaderLabels([tr("檔案"), tr("大小"), tr("最後寫入"), tr("資料夾")])
        self.rows = []
        for path, size, when in found:
            it = QTreeWidgetItem([path.name.rsplit(".", 2)[0], human(size), f"{datetime.fromtimestamp(when):%Y-%m-%d %H:%M}", str(path.parent)])
            it.setTextAlignment(1, int(Qt.AlignRight | Qt.AlignVCenter)); it.setFlags(it.flags() | Qt.ItemIsUserCheckable); it.setCheckState(0, Qt.Unchecked)
            it.setToolTip(0, str(path)); it.setToolTip(3, str(path.parent))
            t.addTopLevelItem(it); self.rows.append((it, path, size))
        for c, w in enumerate((270, 90, 140)):
            t.setColumnWidth(c, w)
        t.itemChanged.connect(lambda *_: self.count()); box.addWidget(t, 1)
        every = QPushButton(tr("全選")); every.setAutoDefault(False)
        every.clicked.connect(lambda: [it.setCheckState(0, Qt.Checked) for it, *_ in self.rows])
        self.total = QLabel(objectName="hint")
        self.ok = QPushButton(tr("移到資源回收筒")); self.ok.setAutoDefault(False); self.ok.clicked.connect(self.accept)
        cancel = QPushButton(tr("取消"), default=True); cancel.clicked.connect(self.reject)
        row = QHBoxLayout(); row.addWidget(every); row.addWidget(self.total, 1); row.addWidget(self.ok); row.addWidget(cancel)
        box.addLayout(row)
        self.count()

    def picked(self):
        return [(path, size) for it, path, size in self.rows if it.checkState(0) == Qt.Checked]

    def count(self):
        got = self.picked()
        self.total.setText(tr("已選 {0} 個，共 {1}", len(got), human(sum(s for _, s in got))) if got else tr("共 {0} 個，{1}", len(self.rows), human(sum(s for *_, s in self.rows))))
        self.ok.setEnabled(bool(got))


class PasswordDialog(QDialog):
    """提早發現解壓縮密碼不對：馬上告訴使用者。不擋住其他視窗，下載照常繼續；好幾個檔案合在同一個視窗。"""
    MOST = 6

    def __init__(self, window):
        super().__init__(window, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)      # 使用者可能正在別的地方打字
        self.window_, self.rows = window, {}
        box = QVBoxLayout(self); box.setContentsMargins(22, 18, 22, 16); box.setSpacing(12)
        self.title = QLabel(objectName="emptyTitle"); box.addWidget(self.title)
        box.addWidget(QLabel(tr("下載會繼續進行，不用重新下載。現在就可以換成正確的密碼，或取消下載。"), objectName="hint", wordWrap=True))
        self.list = QVBoxLayout(); self.list.setSpacing(10); box.addLayout(self.list)
        self.more = QLabel(objectName="hint"); box.addWidget(self.more)
        self.ok = QPushButton(tr("更新密碼"), default=True); self.ok.clicked.connect(self.update_all)
        later = QPushButton(tr("先下載，之後再說")); later.setAutoDefault(False); later.clicked.connect(self.reject)
        row = QHBoxLayout(); row.addStretch(); row.addWidget(self.ok); row.addWidget(later); box.addLayout(row)
        self.queue = []
        self.setMinimumWidth(640)

    def add(self, tasks):
        self.queue += [t for t in tasks if t not in self.queue and t not in self.rows]
        self.tidy()

    def make(self, t):
        w = QWidget(); g = QGridLayout(w); g.setContentsMargins(0, 0, 0, 0); g.setHorizontalSpacing(10); g.setVerticalSpacing(2)
        name = QLabel(t.name, textFormat=Qt.PlainText); f = name.font(); f.setBold(True); name.setFont(f)
        name.setMinimumWidth(1); name.setToolTip(t.name)
        info, edit, said = QLabel(objectName="hint"), QLineEdit(placeholderText=tr("輸入正確的密碼")), QLabel()
        hide_text(edit); edit.setFixedWidth(210); edit.returnPressed.connect(self.update_all)
        stop = QPushButton(tr("取消下載")); stop.setAutoDefault(False); stop.setToolTip(tr("從清單移除，並刪除下載到一半的檔案。30 秒內可以復原"))
        stop.clicked.connect(lambda: self.cancel(t))
        g.addWidget(name, 0, 0); g.addWidget(info, 1, 0); g.addWidget(edit, 0, 1); g.addWidget(said, 1, 1); g.addWidget(stop, 0, 2)
        g.setColumnStretch(0, 1)
        self.list.addWidget(w)
        self.rows[t] = w, info, edit, said

    def needed(self, t):
        return t in self.window_.engine.tasks and t.pw_bad in ("wrong", "none") and (t.alarm or t.x in ("run", "fail"))

    def tidy(self):
        """拿掉已經處理好的，補上還沒列出來的；都沒有了就關閉。"""
        for t in [t for t in self.rows if not self.needed(t) and not self.rows[t][3].property("good")]:
            self.drop(t)
        self.queue = [t for t in self.queue if self.needed(t)]
        while self.queue and len(self.rows) < self.MOST:
            self.make(self.queue.pop(0))
        for t, (_, info, *_rest) in self.rows.items():
            info.setText(tr("已下載 {0}%，{1}", t.done * 100 // t.size if t.size else 0, human(t.size)))
        n = len(self.rows) + len(self.queue)
        none = all(t.pw_bad == "none" for t in (*self.rows, *self.queue))
        self.setWindowTitle(tr("需要解壓縮密碼") if none else tr("解壓縮密碼不對"))
        self.title.setText((tr("{0} 個檔案需要解壓縮密碼", n) if none else tr("{0} 個檔案的解壓縮密碼不對", n)) if n > 1 else self.windowTitle())
        self.more.setText(tr("還有 {0} 個，處理完上面的就會列出來", len(self.queue)) if self.queue else ""); self.more.setVisible(bool(self.queue))
        if not n:
            self.hide()

    def drop(self, t):
        w = self.rows.pop(t)[0]
        self.list.removeWidget(w); w.hide(); w.deleteLater()
        QTimer.singleShot(0, self, lambda: self.resize(self.width(), self.sizeHint().height()))

    def update_all(self):
        """馬上檢查。對了一個，其他沒填的也用同一個試試看。"""
        typed = {t: trim(r[2].text()) for t, r in self.rows.items() if r[2].text().strip()}
        right = []
        for t, (_, _, edit, said) in list(self.rows.items()):
            if said.property("good"):
                continue
            tries = [typed[t]] if t in typed else []
            lock = lock_of(t.rar)
            hit = next((x for x in (tries or list(typed.values())) if lock and extractor.rar_opens(lock, x)), None)
            if hit is not None:
                self.window_.new_password(t, hit); right.append(t)
                edit.setText(hit); edit.setEnabled(False)
                said.setText(tr("✓ 密碼正確")); theme.tint(said, "green"); said.setProperty("good", True)
            elif tries:
                said.setText(tr("還是不對，請再確認")); theme.tint(said, "red"); edit.setFocus(); edit.selectAll()
        if right:
            QTimer.singleShot(1500, self, lambda: self.done_with(right))

    def done_with(self, tasks):
        for t in tasks:
            if t in self.rows:
                self.drop(t)
        self.tidy()

    def cancel(self, t):
        self.window_.take_off(self.window_.engine.group_of(t), True)
        self.window_.refresh()
        self.tidy()

    def reject(self):
        for t in (*self.rows, *self.queue):
            t.pw_told = True                    # 這次開啟不再跳出，清單上仍然是紅字
        for t in list(self.rows):
            self.drop(t)
        self.queue = []
        super().reject()


class DeleteDialog(QDialog):
    """第一次直接刪除壓縮檔前先問。不擋住其他視窗，下載照常繼續；關掉就先保留，下次解壓縮完再問。"""
    MOST = 6

    def __init__(self, window):
        super().__init__(window, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating)      # 使用者可能正在別的地方打字
        self.setWindowTitle(tr("要刪除壓縮檔嗎？"))
        box = QVBoxLayout(self); box.setContentsMargins(22, 18, 22, 16); box.setSpacing(12)
        self.title = QLabel(objectName="emptyTitle"); box.addWidget(self.title)
        box.addWidget(QLabel(tr("解壓縮已經成功，解開的檔案都會保留。目前的設定是直接刪除壓縮檔，可以節省空間，但刪除後無法復原。"), wordWrap=True))
        self.names = QLabel(textFormat=Qt.PlainText, wordWrap=True); box.addWidget(self.names)
        box.addWidget(QLabel(tr("只問這一次，以後都照你選的做。之後可以在「選項」的「解壓縮成功後」更改。"), objectName="hint", wordWrap=True))
        row = QHBoxLayout(); row.addStretch()
        self.buttons = {}
        for how, text in (("delete", tr("直接刪除")), ("recycle", tr("移到資源回收筒")), ("keep", tr("保留壓縮檔"))):
            b = self.buttons[how] = QPushButton(text); b.setAutoDefault(False)      # 按 Enter 不會誤刪
            b.clicked.connect(lambda _=False, how=how: window.choose_after(how)); row.addWidget(b)
        box.addLayout(row)
        self.buttons["keep"].setFocus()         # 不小心按到空白鍵時，也不會刪除
        self.setMinimumWidth(560); self.seen = None

    def fill(self, ts):
        if not ts:
            return self.hide()
        if self.seen == ts:
            return
        self.seen = list(ts)
        self.title.setText(tr("要刪除 {0} 個壓縮檔（{1}）嗎？", len(ts), human(sum(t.size for t in ts))))
        self.names.setText("\n".join([*(t.name for t in ts[:self.MOST]), *([tr("還有 {0} 個", len(ts) - self.MOST)] if len(ts) > self.MOST else [])]))
        QTimer.singleShot(0, self, lambda: self.resize(self.width(), self.sizeHint().height()))


class KeysDialog(QDialog):
    """快速鍵一覽（F1）。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(tr("快速鍵"))
        groups = (
            (tr("下載"), (("Ctrl+N", tr("新增下載")), ("Ctrl+V", tr("貼上連結")), ("F5", tr("開始")), ("F6", tr("暫停")))),
            (tr("尋找與開啟"), (("Ctrl+F", tr("搜尋清單")), ("Esc", tr("結束搜尋")), ("Ctrl+H", tr("下載紀錄")), ("Ctrl+O", tr("開啟檔案位置")))),
            (tr("整理清單"), (("Ctrl+A", tr("全選")), ("Alt+↑　Alt+↓", tr("上移、下移")), ("Alt+Home　Alt+End", tr("移到最前面、最後面")), ("←　→", tr("收合、展開一組")),
                              ("Delete", tr("從清單移除")), ("Shift+Delete", tr("移除並刪除檔案")), ("Ctrl+Z", tr("復原移除")))),
            (tr("程式"), (("Ctrl+P", tr("選項")), ("F1", tr("快速鍵一覽")), ("Ctrl+Q", tr("結束程式")))))
        box = QVBoxLayout(self); box.setContentsMargins(24, 18, 24, 18); box.setSpacing(14)
        cols = QHBoxLayout(); cols.setSpacing(36)
        for part in (groups[:2] + groups[3:], groups[2:3]):
            side = QGridLayout(); side.setHorizontalSpacing(14); side.setVerticalSpacing(8); r = 0
            for title, rows in part:
                side.addWidget(QLabel(title, objectName="section"), r, 0, 1, 2); side.setRowMinimumHeight(r, 30); r += 1
                for keys, what in rows:
                    caps = QHBoxLayout(); caps.setSpacing(6)
                    for k in keys.split("　"):
                        caps.addWidget(QLabel(k, objectName="key", alignment=Qt.AlignCenter))
                    caps.addStretch()
                    side.addLayout(caps, r, 0); side.addWidget(QLabel(what), r, 1); r += 1
            side.setRowStretch(r, 1); side.setColumnStretch(1, 1)
            cols.addLayout(side)
        box.addLayout(cols)
        ok = QPushButton(tr("知道了"), default=True); ok.clicked.connect(self.accept)
        row = QHBoxLayout(); row.addStretch(); row.addWidget(ok)
        box.addLayout(row)


class HelpDialog(QDialog):
    """使用說明。非強制視窗：可以照著說明操作主視窗。圖上不含文字，中英文和深淺色共用同一張。"""
    STEPS = (95, 393, 680, 960)         # 圖裡四個圖示的中心位置

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(tr("使用說明"))
        box = QVBoxLayout(self); box.setContentsMargins(26, 20, 26, 18); box.setSpacing(12)
        box.addWidget(QLabel(tr("複製連結，其他交給 {0}", NAME), objectName="emptyTitle"))
        pic = QPixmap(str(Path(__file__).with_name("help.png")))
        if not pic.isNull():
            pic.setDevicePixelRatio(2)          # 以一半大小顯示，放大螢幕比例時仍然清楚
            flow = QWidget(); flow.setFixedSize(560, pic.height() // 2 + 28)
            left = (flow.width() - pic.width() // 2) // 2
            image = QLabel(flow); image.setPixmap(pic); image.setGeometry(left, 0, pic.width() // 2, pic.height() // 2)
            for x, name in zip(self.STEPS, (tr("複製連結"), tr("複製密碼"), tr("自動下載"), tr("完成"))):
                step = QLabel(name, flow, objectName="section", alignment=Qt.AlignCenter)
                step.setGeometry(left + x // 2 - 70, pic.height() // 2 + 2, 140, 26)
            box.addWidget(flow, 0, Qt.AlignHCenter)
        text = QLabel(tr("1. 在瀏覽器複製 transfer.it 連結，視窗會自動跳出。\n2. 壓縮檔有密碼的話，2 分鐘內接著複製密碼，會自動填入。\n3. 按「加入下載」，之後會自動下載、檢查並解壓縮。\n\n想更省事，在「新增下載」視窗勾選「以後直接下載」，複製後倒數 {0} 秒就開始。\n檔案失敗時，按狀態旁的「重試」或「輸入密碼」。", AUTO_WAIT), wordWrap=True)
        text.setFixedWidth(560)
        box.addWidget(text)
        guide = QPushButton(tr("疑難排解")); guide.setAutoDefault(False); guide.clicked.connect(parent.show_guide)
        ok = QPushButton(tr("知道了"), default=True); ok.clicked.connect(self.accept)
        row = QHBoxLayout(); row.addWidget(guide); row.addStretch(); row.addWidget(ok)
        box.addLayout(row)
        box.setSizeConstraint(QVBoxLayout.SetFixedSize)


class GuideDialog(QDialog):
    """疑難排解指南。非強制視窗：可以一邊看，一邊操作主視窗。內容讀自 TROUBLESHOOTING.md。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(tr("疑難排解"))
        self.setWindowFlag(Qt.WindowMinMaxButtonsHint)
        self.resize(860, 620)
        self.toc = QListWidget(textElideMode=Qt.ElideRight, horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
        self.text = QTextBrowser(openLinks=False)
        self.text.document().setDocumentMargin(16)
        split = QSplitter(childrenCollapsible=False)
        split.addWidget(self.toc); split.addWidget(self.text)
        split.setStretchFactor(1, 1); split.setSizes([240, 620])
        box = QVBoxLayout(self); box.setContentsMargins(12, 12, 12, 12)
        box.addWidget(split)
        self.toc.currentRowChanged.connect(self.jump)
        self.text.anchorClicked.connect(self.follow)
        self.load("TROUBLESHOOTING.en.md" if lang.now == "en" else "TROUBLESHOOTING.md")

    def load(self, name):
        try:
            text = Path(__file__).with_name(name).read_text(encoding="utf-8")
        except OSError as e:
            log.error("load guide", e)
            text = tr("找不到指南的檔案，請重新安裝 {0}。", NAME)
        self.text.setMarkdown(text)
        self.heads, self.toc_rows = [], []
        block = self.text.document().begin()
        while block.isValid():
            level = block.blockFormat().headingLevel()
            if level > 1:                       # 標題前面多留一點空白，比較好讀
                f = block.blockFormat(); f.setTopMargin(28 if level == 2 else 18); f.setBottomMargin(6)
                QTextCursor(block).setBlockFormat(f)
            if level == 2:
                self.heads.append(block)
                self.toc_rows.append(block.text())
            block = block.next()
        self.toc.blockSignals(True)
        self.toc.clear(); self.toc.addItems(self.toc_rows)
        self.toc.blockSignals(False)

    def jump(self, row):
        if 0 <= row < len(self.heads):
            top = self.text.document().documentLayout().blockBoundingRect(self.heads[row]).top()
            self.text.verticalScrollBar().setValue(int(top) - 10)

    def follow(self, url):
        name = url.toString()
        if name in ("TROUBLESHOOTING.md", "TROUBLESHOOTING.en.md"):     # 切換中文與英文
            self.load(name)
        elif url.scheme() == "https":
            QDesktopServices.openUrl(url)


class Welcome(QDialog):
    """第一次使用時的設定；關閉視窗就使用預設值。"""

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.setWindowTitle(tr("歡迎使用 {0}", NAME))
        self.setWindowIcon(icon("app"))
        self.setMinimumWidth(600)
        box = QVBoxLayout(self); box.setContentsMargins(24, 20, 24, 18); box.setSpacing(12)
        box.addWidget(QLabel(tr("開始前先確認三件事"), objectName="emptyTitle"))
        box.addWidget(QLabel(tr("1. 檔案要存到哪裡？"), objectName="section"))
        self.folder = QLineEdit(settings.value("folder", default_folder()))
        pick = QPushButton(tr("瀏覽…")); pick.setAutoDefault(False); pick.clicked.connect(self.pick)
        box.addWidget(row_of(self.folder, pick, stretch=self.folder))
        self.space = QLabel(objectName="hint")
        box.addWidget(self.space)
        box.addWidget(QLabel(tr("2. 自動解壓縮需要 7-Zip 或 WinRAR"), objectName="section"))
        self.tool = QLabel(wordWrap=True, openExternalLinks=True)
        again = QPushButton(tr("重新檢查")); again.setAutoDefault(False); again.clicked.connect(self.check)
        self.b_seven = SevenButton(self.check)
        box.addWidget(row_of(self.tool, self.b_seven, again, stretch=self.tool))
        box.addWidget(QLabel(tr("3. 複製 transfer.it 連結後要怎麼做？"), objectName="section"))
        self.confirm = QRadioButton(tr("先讓我確認（建議）：跳出視窗，可以改資料夾和密碼"))
        self.direct = QRadioButton(tr("直接下載：螢幕中間倒數 {0} 秒就開始，可以取消", AUTO_WAIT))
        (self.direct if settings.value("auto", False, bool) else self.confirm).setChecked(True)
        box.addWidget(self.confirm); box.addWidget(self.direct)
        box.addSpacing(6)
        how = QLabel(tr("這些設定之後都能在「選項」修改。"),
                     objectName="hint", wordWrap=True)
        box.addWidget(how)
        self.ok = QPushButton(tr("開始使用"), default=True)
        self.ok.clicked.connect(self.accept)
        row = QHBoxLayout(); row.addStretch(); row.addWidget(self.ok)
        box.addLayout(row)
        self.folder.textChanged.connect(self.check)
        self.check()

    def pick(self):
        d = QFileDialog.getExistingDirectory(self, tr("選擇儲存資料夾"), self.folder.text())
        if d:
            self.folder.setText(os.path.normpath(d))

    def check(self, *_):
        folder = self.folder.text().strip()
        free = free_space(folder) if folder and os.path.isabs(folder) else None
        self.space.setText(tr("磁碟可用空間 {0}", human(free)) if free is not None else tr("請選擇有效的資料夾"))
        self.ok.setEnabled(free is not None)
        path = extractor.find_tool()
        tool = extractor.resolve_tool(path) if path else None
        if tool:
            text, tone, _ = tool_report(path)
        else:
            text, tone = tr("沒有找到。可以安裝 <a href=\"{0}\">7-Zip</a>（免費）後按「重新檢查」，或略過，之後再安裝", extractor.DOWNLOAD_7ZIP), "amber"
        self.b_seven.need(not tool or tone == "red")
        self.tool.setText(text)
        theme.tint(self.tool, tone)

    def accept(self):
        self.settings.setValue("folder", os.path.normpath(self.folder.text().strip()))
        self.settings.setValue("auto", self.direct.isChecked())
        super().accept()


class MainWindow(QMainWindow):
    news = Signal(str, bool)            # (新版本或空字串、「error」, 是否由使用者按的)
    SIZE = QSize(1080, 640)             # 預設大小
    WIDTHS = {1: 78, 2: 100, 3: 78, 4: 136, 5: 128, 6: 180, "side": 130}     # 預設欄寬，剛好放得下內容，其餘都留給檔名
    SMALLEST, TINY = (440, 300), 620       # 主視窗最小的大小；窄於 TINY 時收起左側分類和右下角的速度上限
    FILTERS = [("未完成", None, "list"), (RUN, RUN, "play"), (WAIT, WAIT, "clock"), (X_BUSY, X_BUSY, "zip"),
               (PAUSE, PAUSE, "pause"), (DONE, DONE, "check"), (TODO, TODO, "todo"), (FAIL, FAIL, "fail"), (X_FAIL, X_FAIL, "zipfail")]

    def __init__(self, engine, settings, vault=None):
        super().__init__()
        if lang.now == "en":            # 英文的字比較長
            self.WIDTHS = {**self.WIDTHS, 5: 122, "side": 150}
        self.vault = vault or Vault()
        engine.passwords_for = self.passwords_for
        try:
            engine.unwanted = {x for x in json.loads(settings.value("purposes_off", "[]")) if isinstance(x, str)}
        except (TypeError, ValueError):
            engine.unwanted = set()
        engine.keep_unwanted = lambda: settings.setValue("purposes_off", json.dumps(sorted(engine.unwanted)))
        self.adder = self.guide = None
        self.how = None                 # 使用說明視窗
        self.quick, self.quick_until = "", 0.0      # 右下角選單的「暫停 1 小時」（paused）或「限速」（slow）
        self.busy_now = False                       # 有人在用電腦，而且開了相關選項
        self.heard = None                           # 上次檢查時（已完成, 失敗）的任務，用來決定播放什麼音效
        self.noise = set()                          # 這一秒發生的事，見 sound.EVENTS
        self.hidden, self.kept = set(), {}          # 使用者隱藏的欄位，以及它們的寬度
        self.fold_look, self.graph_fits = None, True
        self.formats = None                         # 三種格式各由哪個程式解，見 extractor.plan；None 表示要重新查
        self.sorted = None                          # 最近按的欄位標題 (欄, 是否由大到小)
        self.battery_ok = False                     # 使用者選了「仍要下載」，到插上電源為止都有效
        self.metered_told = False
        self.network = None
        if QNetworkInformation.loadBackendByFeatures(QNetworkInformation.Feature.Metered):
            self.network = QNetworkInformation.instance()
        self.mode = "now"
        self.read_now, self.read_before = (0, 0, 0), [0, 0, 0]  # 這一批和先前各批的讀取進度；第三個是已加入的檔案數
        self.start_batch([])
        self.adding = QTimer(self, interval=ADD_EVERY, timeout=self.add_ready)
        self.scanning = False           # 有一批連結正在讀取，或正在確認要不要加入
        self.analyzing = False          # 還在讀取
        self.queue = []                 # 等著讀取的其他批
        self.items, self.auto, self.start_at = {}, False, None
        self.why_ask = ""               # 開啟了直接下載，這次卻先打開視窗的原因
        self.toast = Toast()
        self.toast.go.connect(self.auto_go); self.toast.edit.connect(self.auto_edit); self.toast.cancel.connect(self.auto_cancel)
        seven.done.connect(self.on_seven)
        self.vault.on_fail = self.password_not_saved
        engine.on_save_fail = self.history_not_saved
        self.queue = [self.revive_batch(b) for b in self.vault.batches]     # 上次結束時還沒讀完的，照各自的設定繼續
        QTimer(self, singleShot=True, interval=0, timeout=self.next_batch).start()
        self.warned_history = False
        self.warned_save = False
        self.unlocking = {}             # {連結: 清單上等待密碼的項目}
        self.next_room, self.room, self.room_seen = 0.0, None, False      # 整份清單的空間；room_seen：按過「知道了」，這次開啟不再顯示
        self.copies = []                # 詢問視窗擋住程式時複製的文字，回答完再處理
        self.quitting = False           # True 時關閉視窗就是真的結束
        self.on_quit = lambda: None
        self.power_off = system.run
        self.engine = engine
        self.settings = settings
        self.narrow, self.wide = False, {}
        self.asking = False
        self.purpose = self.draft = ""  # 這次加入時填的用途，以及全部設定（見 AddDialog.details）
        self.asked = set()              # 已問過要不要合併的分割檔
        self.shown = None
        self.setWindowTitle(app_title())
        self.setWindowIcon(icon("app"))
        self.resize(self.SIZE)
        self.setMinimumSize(*self.SMALLEST)
        self.setAcceptDrops(True)
        self._actions()
        self._toolbar()
        self._body()
        self._status()
        engine.analyzed.connect(self.on_analyzed)
        engine.reading.connect(self.on_reading)
        engine.arrived.connect(self.on_arrived)
        engine.links_checked.connect(self.on_links_checked)
        engine.site_changed.connect(self.on_site_changed); engine.bad_password.connect(self.on_bad_password); engine.doubt.connect(self.on_doubt)
        self.news.connect(self.on_news)
        self.asking_news = False
        self.taskbar = Taskbar()
        self.quiet = False              # 這次檢查連結是程式自己做的，只在失效時通知
        self.next_check = time.time() + 300
        self.next_remind = self.next_disk = self.next_bar = 0
        self.zip_box, self.zip_new = None, True     # 第一次直接刪除壓縮檔前的詢問視窗；上次沒回答的，重新開啟後再問
        self.pw_box, self.pw_wait = None, []        # 密碼不對的提醒視窗，和還沒跳出來的檔案
        self.tray_pct = None
        self.asking_disk = False            # 正在背景查詢可用空間
        self.saved_quota = 0.0
        self.removed, self.undo_until = [], 0
        self.seen_done, self.cleared = {}, 0       # 自動移除：{任務: 完成的時間}，與這一輪已移除幾個
        self.batch = set()              # 這一輪下載的任務，用來算整體進度
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.on_scheme)
        self.changed_box = None
        self.known_box, self.known_last = None, ([], 0.0)     # 「已經在清單裡」的提示窗，與上次提示的連結和時間
        engine.changed.connect(self.refresh)
        self.tray = None
        self.notice_act = None
        self.was_active = False
        self.finish_late = False        # 已經沒有工作，但還在讀取連結，所以晚一點才通知
        self.round_at = int(time.time())        # 這一輪從什麼時候開始，完成通知用
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(self.windowIcon(), self, toolTip=app_title())
            self.tray.activated.connect(
                lambda why: self.to_front() if why != QSystemTrayIcon.Context else None)
            self.tray_menu = m = QMenu()
            m.addAction(tr("開啟視窗"), self.to_front); m.addAction(self.a_add); m.addSeparator()
            m.addAction(tr("全部開始"), lambda: self.start_now([t for t in self.engine.tasks if not t.start_at and not t.hopeless]))
            m.addAction(tr("全部暫停"), lambda: self.engine.pause(list(self.engine.tasks)))
            m.addSeparator()
            m.addAction(tr("暫停 1 小時"), lambda: self.for_a_while("paused"))
            m.addAction(tr("限速 5 MB/s，1 小時"), lambda: self.for_a_while("slow"))
            m.addAction(self.a_normal); m.addSeparator()
            m.addAction(self.a_off); m.addSeparator(); m.addAction(tr("結束程式"), self.quit)
            self.tray.setContextMenu(m)
            self.tray.messageClicked.connect(self.on_notice_click)
            self.tray.show()
        QGuiApplication.clipboard().dataChanged.connect(self.on_clipboard)
        closed = self.settings.value("closed", []) or []
        self.model.closed = {closed} if isinstance(closed, str) else set(closed)
        until = self.settings.value("quota_until", 0.0, float)
        if time.time() < until < time.time() + DAY:     # 上次關閉時還在等額度，繼續等完
            engine.quota_until, engine.hold_busy = until, False
        if not self.settings.value("naming_title", False, bool):    # 預設改為「只用標題」；之後使用者改選的會保留
            self.settings.setValue("naming_title", True)
            if self.settings.value("naming") == "code":
                self.settings.setValue("naming", "title")
        self.apply_options()
        engine.sweep_stages()
        self.on_second()                    # 先判斷下載時段，再決定要不要開始
        if self.settings.value("resume", False, bool):     # 自己暫停的和定時的不算
            engine.start([t for t in engine.tasks if t.state == PAUSE and not t.held and not t.start_at])
        self.timer = QTimer(self, interval=1000, timeout=self.on_second)
        self.timer.start()
        if geo := self.settings.value("geometry"):
            self.restoreGeometry(geo)
        self.load_layout()
        self.tell_sort()
        self.refresh()
        self.view.setFocus()
        QTimer.singleShot(500, self.tell_problems)

    # ---------- 建立畫面 ----------
    def _actions(self):
        def act(text, ico, slot, key=None, tip=None):
            a = QAction(icon(ico) if ico else QIcon(), text, self)
            a.setProperty("ico", ico)
            a.triggered.connect(lambda: slot())
            if key:
                a.setShortcut(QKeySequence(key))
            a.setToolTip((tip or text) + (tr("（{0}）", key) if key else ""))
            self.addAction(a)
            return a
        self.a_add = act(tr("新增"), "add", self.add, "Ctrl+N", tr("新增下載"))
        self.a_paste = act(tr("貼上連結"), None, self.paste, "Ctrl+V")
        self.a_start = act(tr("開始"), "play", lambda: self.start_now(self.to_start()), "F5", tr("開始選取的任務；沒選就全部開始（不含定時的任務），搜尋時只開始找到的"))
        self.a_pause = act(tr("暫停"), "pause", lambda: self.engine.pause(self.targets()), "F6", tr("暫停選取的任務；沒選就全部暫停，搜尋時只暫停找到的"))
        self.a_del = act(tr("移除"), "remove", self.remove, "Delete", tr("從清單移除，不會刪除檔案"))
        self.a_up = act(tr("上移"), "up", lambda: self.move(-1), "Alt+Up", tr("提高優先順序"))
        self.a_down = act(tr("下移"), "down", lambda: self.move(1), "Alt+Down", tr("降低優先順序"))
        self.a_top = act(tr("移到最前面"), None, lambda: self.move_end(True), "Alt+Home", tr("有空位時最先下載。同一組的檔案會一起移動"))
        self.a_bottom = act(tr("移到最後面"), None, lambda: self.move_end(False), "Alt+End", tr("其他檔案都下載完才輪到。同一組的檔案會一起移動"))
        self.a_run = act(tr("開啟檔案"), None, self.open_file)
        self.a_erase = act(tr("移除並刪除檔案…"), None, self.erase, "Shift+Delete", tr("從清單移除，檔案移到資源回收筒"))
        self.a_now = act(tr("立即下載"), None, self.download_now, None, tr("馬上開始。同時下載已滿時，排在最後的那一個會先等一下"))
        self.a_name = act(tr("複製檔名"), None, self.copy_name)
        self.a_web = act(tr("在瀏覽器開啟連結"), None, self.open_web)
        self.a_keys = act(tr("快速鍵"), None, lambda: KeysDialog(self).exec(), "F1", tr("快速鍵一覽"))
        self.a_find = act(tr("搜尋…"), None, self.begin_find, "Ctrl+F")
        self.a_sort = act(tr("依到期日排序"), None, self.sort, None, tr("把最先到期的排到最前面"))
        self.a_open = act(tr("資料夾"), "folder", self.open_folder, "Ctrl+O", tr("開啟儲存資料夾"))
        self.a_opt = act(tr("選項"), "gear", self.options, "Ctrl+P", tr("設定同時下載數、速度上限等"))
        self.a_off = QAction(icon("power", "red"), "", self, checkable=True)      # 文字由 apply_options 依設定填入
        self.a_off.triggered.connect(self.off_clicked)
        self.a_quit = act(tr("結束"), "exit", self.quit, "Ctrl+Q", tr("結束程式。按視窗右上角的 X 只會縮到右下角"))
        self.a_quit.setProperty("tint", "red"); self.a_quit.setIcon(icon("exit", "red"))
        self.a_exp = act(tr("修改到期日…"), None, self.edit_expiry)
        self.a_memo = act(tr("用途…"), None, self.edit_memo, None, tr("加上容易辨認的說明，例如「客戶 A 的影片」"))
        self.a_key = act(tr("下載密碼…"), None, self.enter_password)
        self.a_unzip = act(tr("立即解壓縮"), None, self.unzip_now)
        self.a_unzip_pw = act(tr("解壓縮密碼…"), None, self.unzip_password)
        self.a_copy = act(tr("複製連結"), None, self.copy_link)
        self.a_clear = act(tr("清除已完成"), None, lambda: self.take_off(self.finished()))
        self.a_undo = act(tr("復原移除"), None, self.undo, "Ctrl+Z", tr("把剛才移除的任務放回清單"))
        self.a_normal = act(tr("恢復正常下載"), None, lambda: self.for_a_while(""))
        self.a_normal.setEnabled(False)
        self.a_again = act(tr("重新下載…"), None, self.again, None, tr("從頭下載已完成的檔案，例如檔案損壞或被刪除時"))
        self.a_fold = act(tr("全部收合"), None, lambda: self.fold_all(True))
        self.a_unfold = act(tr("全部展開"), None, lambda: self.fold_all(False))
        self.a_history = act(tr("下載紀錄"), None, self.show_history, "Ctrl+H")
        self.a_stats = act(tr("統計"), "stats", lambda: self.show_history(0), None, tr("今天、本月和全部的下載量，以及每天、每月的長條圖"))
        self.a_unplan = act(tr("取消定時開始"), None, self.cancel_schedule)
        self.a_check = act(tr("檢查連結狀態"), None, self.check_links)
        self.a_stop_x = act(tr("停止解壓縮"), None, self.engine.stop_extract)
        m = self.menuBar().addMenu(tr("任務(&T)"))
        m.addActions([self.a_add, self.a_paste]); m.addSeparator()
        m.addActions([self.a_start, self.a_pause, self.a_again, self.a_unplan, self.a_del, self.a_erase, self.a_undo, self.a_clear]); m.addSeparator()
        m.addActions([self.a_key, self.a_unzip_pw, self.a_check]); m.addSeparator()
        m.addActions([self.a_open, self.a_find, self.a_history]); m.addSeparator()
        m.addAction(tr("從文字檔匯入連結…"), self.import_links)
        self.a_export = m.addAction(tr("匯出連結…"), self.export_links); m.addSeparator()
        m.addAction(tr("結束程式"), self.quit)
        m = self.menuBar().addMenu(tr("順序(&Q)"))
        m.addActions([self.a_top, self.a_up, self.a_down, self.a_bottom]); m.addSeparator()
        m.addActions([self.a_sort, self.a_fold, self.a_unfold])
        m = self.menuBar().addMenu(tr("工具(&O)"))
        m.addActions([self.a_off, self.a_stats, self.a_opt]); m.addSeparator()
        self.a_spent = m.addAction(tr("刪除已解壓縮的壓縮檔…"), self.clear_spent)
        self.a_left = m.addAction(tr("清理沒有用的暫存檔…"), self.clear_left); m.addSeparator()
        self.bar_menu = m.addMenu(tr("工具列按鈕"))
        m.addAction(tr("開啟設定檔位置"), self.show_settings)
        m.addAction(tr("恢復預設視窗大小"), self.default_sizes)
        m = self.menuBar().addMenu(tr("說明(&H)"))
        m.addAction(tr("使用說明"), self.help); m.addAction(tr("疑難排解"), self.show_guide); m.addAction(self.a_keys)
        m.addAction(tr("複製診斷資訊"), self.copy_diagnostics)
        m.addAction(tr("開啟紀錄檔位置"), self.show_log_file)
        if updates.REPO:
            m.addAction(tr("檢查新版本"), lambda: self.check_news(True))
            m.addAction(tr("回報問題"), lambda: QDesktopServices.openUrl(QUrl(updates.WEB + "/issues")))
        m.addAction(tr("關於"), self.about)

    def _toolbar(self):
        bar = QToolBar(tr("工具列"), movable=False)
        bar.setIconSize(QSize(22, 22))
        bar.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        bar.setContextMenuPolicy(Qt.CustomContextMenu)
        bar.customContextMenuRequested.connect(lambda pos: self.bar_menu.popup(bar.mapToGlobal(pos)))
        self.addToolBar(bar)
        bar.addAction(self.a_add); bar.addSeparator()
        bar.addActions([self.a_start, self.a_pause, self.a_up, self.a_down, self.a_del]); bar.addSeparator()
        bar.addActions([self.a_open, self.a_off, self.a_stats, self.a_opt]); bar.addSeparator()
        bar.addAction(self.a_quit)
        gap = QWidget(); gl = QHBoxLayout(gap); gl.setContentsMargins(0, 0, 0, 0); gl.addStretch()
        bar.addWidget(gap)
        jobs = [bar.addWidget(QLabel(tr("同時下載 ")))]
        self.jobs = QSpinBox(minimum=1, maximum=20, value=self.settings.value("jobs", 3, int), suffix=tr(" 個"))
        self.jobs.setFixedWidth(74); self.jobs.setFocusPolicy(Qt.ClickFocus)
        self.jobs.valueChanged.connect(lambda n: (self.settings.setValue("jobs", n), self.engine.set_jobs(n)))
        self.a_jobs = jobs + [bar.addWidget(self.jobs)]
        pad = QWidget(); pad.setFixedWidth(12); bar.addWidget(pad)
        self.graph = SpeedGraph()
        self.a_graph = bar.addWidget(self.graph)
        self.bar = bar
        shown = str(self.settings.value("toolbar", "stats")).split(",")      # 預設只放最常用的
        self.extras = {}                # {名稱: (選單上的勾選項目, 動作, 放在誰前面)}
        for key, a, before in (("up", self.a_up, self.a_del), ("down", self.a_down, self.a_del), ("folder", self.a_open, self.a_opt),
                               ("off", self.a_off, self.a_opt), ("stats", self.a_stats, self.a_opt)):
            c = self.bar_menu.addAction(a.text()); c.setCheckable(True); c.setChecked(key in shown)
            c.triggered.connect(self.pick_buttons)
            self.extras[key] = c, a, before
        self.a_off.toggled.connect(lambda _: (self.fill_bar(), self.fit_bar()))
        self.fill_bar()

    def fill_bar(self):
        """依勾選顯示工具列的按鈕。沒顯示的功能仍可以用選單和快速鍵。
        「完成後關機」開啟時一定會顯示，才不會忘記電腦等一下要關機。"""
        for c, a, before in self.extras.values():
            self.bar.removeAction(a)
            if c.isChecked() or a is self.a_off and a.isChecked():
                self.bar.insertAction(before, a)

    def pick_buttons(self):
        self.settings.setValue("toolbar", ",".join(k for k, (c, *_) in self.extras.items() if c.isChecked()) or "none")
        self.fill_bar()
        self.fit_bar()

    def _body(self):
        self.tree = QTreeWidget(headerHidden=True, rootIsDecorated=False, columnCount=2)
        side = self.tree.header()
        side.setStretchLastSection(False); side.setMinimumSectionSize(20)
        side.setSectionResizeMode(0, QHeaderView.Stretch); side.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tree.setIconSize(QSize(17, 17))
        for _, state, ico in self.FILTERS:
            it = QTreeWidgetItem([""])
            it.setSizeHint(0, QSize(0, 32))
            it.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            self.tree.addTopLevelItem(it)
        self.model = TaskModel(self.engine)
        self.view = v = TaskView()
        v.setModel(self.model)
        v.setIconSize(QSize(18, 18))
        v.dropped.connect(self.drop_rows)
        v.linked.connect(lambda text: QTimer.singleShot(0, lambda: self.add(text)))
        v.setItemDelegate(CellDelegate(v))
        v.setItemDelegateForColumn(0, NameDelegate(v))
        v.setItemDelegateForColumn(2, ProgressDelegate(v))
        status = StatusDelegate(v); status.clicked.connect(self.on_remedy)
        v.setItemDelegateForColumn(6, status)
        v.setSelectionBehavior(QTableView.SelectRows)
        v.setShowGrid(False); v.setWordWrap(False)
        v.setTextElideMode(Qt.ElideMiddle)      # 檔名太長時縮短中間，才看得到開頭、分割檔編號和副檔名
        v.setTabKeyNavigation(False)
        v.verticalHeader().hide(); v.verticalHeader().setDefaultSectionSize(36)
        v.setContextMenuPolicy(Qt.CustomContextMenu)
        v.customContextMenuRequested.connect(self.menu)
        v.doubleClicked.connect(self.on_double)
        h = v.horizontalHeader()
        h.setHighlightSections(False); h.setMinimumSectionSize(60)
        h.setSectionsClickable(True)
        h.sectionClicked.connect(self.sort_column)
        h.setContextMenuPolicy(Qt.CustomContextMenu); h.customContextMenuRequested.connect(self.column_menu)
        self.b_fold, self.b_unfold = (QPushButton(a.text(), h.viewport(), objectName="fold", cursor=Qt.PointingHandCursor) for a in (self.a_fold, self.a_unfold))
        self.b_fold.setToolTip(self.a_fold.toolTip())
        for b, on in ((self.b_fold, True), (self.b_unfold, False)):
            b.setFocusPolicy(Qt.NoFocus); b.clicked.connect(lambda _=False, on=on: self.fold_all(on)); b.hide()
        for signal in (h.sectionResized, h.geometriesChanged):
            signal.connect(lambda *_: self.place_fold())
        v.horizontalScrollBar().valueChanged.connect(lambda _: self.place_fold())
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        for c in COLUMNS:
            v.setColumnWidth(c, self.WIDTHS[c])
        v.selectionModel().selectionChanged.connect(lambda *_: self.refresh())
        self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self.tree.currentItemChanged.connect(
            lambda it, _: (self.seen(), self.model.set_state(self.FILTERS[self.tree.indexOfTopLevelItem(it)][1]), self.refresh()))

        empty = QWidget(objectName="empty")
        empty.setAttribute(Qt.WA_StyledBackground)
        e = QVBoxLayout(empty); e.addStretch()
        self.e_title = QLabel(objectName="emptyTitle", alignment=Qt.AlignCenter); e.addWidget(self.e_title)
        self.e_hint = QLabel(objectName="hint", alignment=Qt.AlignCenter); e.addWidget(self.e_hint)
        b = QPushButton(tr("新增下載"), default=True); b.clicked.connect(self.add); b.setMinimumWidth(140)
        e.addSpacing(10); e.addWidget(b, 0, Qt.AlignCenter); e.addStretch()
        none = QWidget(objectName="empty")          # 搜尋不到，或「待處理」都處理好了
        none.setAttribute(Qt.WA_StyledBackground)
        n = QVBoxLayout(none); n.addStretch()
        self.n_title = QLabel(objectName="emptyTitle", alignment=Qt.AlignCenter, textFormat=Qt.PlainText); self.n_title.setMinimumWidth(1); n.addWidget(self.n_title)
        self.n_hint = QLabel(objectName="hint", alignment=Qt.AlignCenter); n.addWidget(self.n_hint)
        self.b_clear, self.b_past = QPushButton(tr("清除搜尋")), QPushButton(tr("查下載紀錄"))
        self.b_clear.clicked.connect(self.end_find); self.b_past.clicked.connect(lambda: self.show_history(1, self.find.text().strip()))
        row = QHBoxLayout(); row.addStretch(); row.addWidget(self.b_clear); row.addWidget(self.b_past); row.addStretch()
        n.addSpacing(10); n.addLayout(row); n.addStretch()
        self.reading = Reading(self.cancel_scan)
        self.s_scan = self.reading.title
        self.stack = QStackedWidget()
        for w in (empty, v, self.reading.page, none):
            self.stack.addWidget(w)

        self.log = QTableWidget(0, 2)
        self.log.setHorizontalHeaderLabels([tr("時間"), tr("訊息")])
        self.log.horizontalHeader().setStretchLastSection(True)
        self.log.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.log.setColumnWidth(0, 100)
        self.log.verticalHeader().hide(); self.log.verticalHeader().setDefaultSectionSize(26)
        self.log.setShowGrid(False); self.log.setEditTriggers(QTableWidget.NoEditTriggers)
        self.log.setSelectionBehavior(QTableWidget.SelectRows); self.log.setTabKeyNavigation(False)
        self.log.setContextMenuPolicy(Qt.CustomContextMenu)
        self.log.customContextMenuRequested.connect(self.log_menu)
        a = QAction(self.log); a.setShortcut(QKeySequence.Copy); a.setShortcutContext(Qt.WidgetShortcut)
        a.triggered.connect(self.copy_log); self.log.addAction(a)

        right = QSplitter(Qt.Vertical, childrenCollapsible=False)
        self.find = QLineEdit(clearButtonEnabled=True, placeholderText=tr("搜尋檔名、標題、用途或連結，按 Esc 結束"))
        self.find.textChanged.connect(lambda text: (self.model.search(text), self.refresh()))
        self.s_else = QLabel(); self.s_else.setContentsMargins(6, 0, 0, 0); self.s_else.hide()      # 搜尋時，其他分類也有符合的
        self.s_else.linkActivated.connect(lambda _: self.search_all())
        for key, slot in ((Qt.Key_Escape, self.end_find), (Qt.Key_Down, self.view.setFocus)):
            a = QAction(self.find); a.setShortcut(QKeySequence(key)); a.setShortcutContext(Qt.WidgetShortcut)
            a.triggered.connect(lambda _=False, slot=slot: slot()); self.find.addAction(a)
        self.find.hide()
        self.b_log = QPushButton(objectName="strip")
        self.b_log.setFocusPolicy(Qt.NoFocus)
        self.b_log.clicked.connect(lambda: self.show_details(self.log.isHidden()))
        upper = QWidget(); ul = QVBoxLayout(upper); ul.setContentsMargins(0, 0, 0, 0); ul.setSpacing(6)
        self.busy_strip = BusyStrip(self.settings, self.on_second)
        self.check_strip = CheckStrip(lambda: self.engine.check_stop.set())
        self.engine.check_progress.connect(self.check_strip.update_for)
        ul.addWidget(self.find); ul.addWidget(self.s_else); ul.addWidget(self.reading.strip); ul.addWidget(self.check_strip); ul.addWidget(self.busy_strip); ul.addWidget(self.stack, 1); ul.addWidget(self.b_log)
        right.addWidget(upper); right.addWidget(self.log)
        right.setStretchFactor(0, 1); right.setSizes([440, 140])
        self.vsplit, self.log_sizes = right, [440, 140]
        self.details = self.settings.value("details", False, bool)     # 使用者自己打開的，下次也打開
        self.folded = None                      # 自動展開後，使用者又收起來的失敗任務
        self.log.setVisible(self.details)
        self.split = main = QSplitter(childrenCollapsible=False)
        main.addWidget(self.tree); main.addWidget(right)
        main.setStretchFactor(1, 1); main.setSizes([self.WIDTHS["side"], 980])
        root = QWidget(); lay = QVBoxLayout(root); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(0)
        inner = QWidget(); il = QVBoxLayout(inner); il.setContentsMargins(8, 8, 8, 8); il.addWidget(main)
        lay.addWidget(inner, 1)
        self.tip_bar = QWidget(objectName="tips")
        self.tip_bar.setAttribute(Qt.WA_StyledBackground)
        lay.addWidget(self.tip_bar)
        self.setCentralWidget(root)

    def show_details(self, on):
        """按「詳細資訊」：打開會記住；收起時，正在看的失敗任務也不再自動打開。"""
        self.details = on
        self.settings.setValue("details", on)
        sel = self.selected()
        self.folded = None if on else sel[0] if sel else None
        self.show_log_panel(sel[0] if sel else None)

    def show_log_panel(self, t):
        """平常收起來；選到需要處理的檔案時自動展開，說明原因。"""
        if t is not self.folded:
            self.folded = None
        on = self.details or t is not None and bool(t.why) and t is not self.folded
        self.b_log.setIcon(icon("open" if on else "closed"))
        self.b_log.setText(tr("詳細資訊：{0}", t.name) if t else tr("詳細資訊"))
        if on == self.log.isHidden():
            if not on:
                self.log_sizes = self.vsplit.sizes()
            self.log.setVisible(on)
            if on:
                self.vsplit.setSizes(self.log_sizes)
                self.log.scrollToBottom()
                QTimer.singleShot(0, lambda: self.view.scrollTo(self.view.currentIndex()))

    def _status(self):
        self.s_count, self.s_left, self.s_sched, self.s_disk = QLabel(), QLabel(), QLabel(), QLabel()
        for w in (self.s_count, self.s_left, self.s_sched):
            self.statusBar().addWidget(w)
        self.s_space = QLabel()
        self.s_room, self.s_pw = QLabel(), QLabel()
        for x in (self.s_room, self.s_pw):
            theme.tint(x, "amber")
        self.s_room.setToolTip(tr("解開後的大小是估算的。空間不夠時會自動等待，清出空間後再繼續"))
        self.s_room.linkActivated.connect(self.hide_room); self.s_pw.linkActivated.connect(lambda _: self.fix_password())
        self.s_quota = QLabel()
        self.s_quota.setToolTip(tr("不想等的話，按「立即重試」會馬上開始到設定的數量"))
        self.s_quota.linkActivated.connect(lambda _: self.engine.retry_quota())
        self.s_rest = QLabel()
        self.s_rest.setToolTip(tr("解壓縮完一組後讓硬碟降溫，時間到會自動繼續。可以在「選項 → 進階設定 → 解壓縮」調整"))
        self.s_rest.linkActivated.connect(lambda _: (self.engine.skip_rest(), self.on_second()))
        self.s_hold = QLabel()
        self.s_hold.linkActivated.connect(self.on_hold_link)
        self.s_fail = QLabel()
        self.s_fail.linkActivated.connect(lambda _: self.retry_failed())
        self.s_lap = QLabel()
        self.s_lap.linkActivated.connect(lambda _: (self.engine.wind_down(False), self.on_second()))
        self.s_undo = QLabel()
        self.s_undo.linkActivated.connect(lambda _: self.undo())
        # 需要留意的事放在狀態列上方獨立一行，沒有事就不顯示，也不會和狀態列的文字擠在一起
        self.s_tool = QLabel()                      # 清單裡有解不開的格式，下載前就先提醒
        theme.tint(self.s_tool, "amber")
        self.s_tool.linkActivated.connect(lambda _: self.options("unzip"))
        self.tips = [self.s_lap, self.s_fail, self.s_tool, self.s_pw, self.s_space, self.s_room, self.s_quota, self.s_hold, self.s_rest, self.s_undo]
        row = QHBoxLayout(self.tip_bar); row.setContentsMargins(14, 5, 14, 5); row.setSpacing(28)
        for w in self.tips:
            w.setMinimumWidth(1)            # 視窗很窄時可以縮，不要把視窗撐大
            row.addWidget(w)
        row.addStretch(1)
        self.limit_name = QLabel(tr("速度上限")); self.statusBar().addPermanentWidget(self.limit_name)
        self.limit = QDoubleSpinBox(minimum=0, maximum=1000, singleStep=1, decimals=1, suffix=" MB/s", specialValueText=tr("不限制"))
        self.limit.setKeyboardTracking(False)
        self.limit.setToolTip(tr("所有下載加起來的速度上限，0 表示不限制"))
        self.limit.valueChanged.connect(self.quick_limit)
        self.statusBar().addPermanentWidget(self.limit)
        self.statusBar().addPermanentWidget(self.s_disk)

    def resizeEvent(self, e):
        """視窗變窄時依序收起次要資訊，檔名才看得清楚。"""
        super().resizeEvent(e)
        if not hasattr(self, "split"):
            return
        w = self.width()
        before = self.widths()              # 要在收起欄位之前記下來，收起的欄位量不到寬度
        self.fit_bar()
        self.show_columns()
        for x in (self.split.widget(0), self.limit_name, self.limit):
            x.setVisible(w >= self.TINY)
        if self.narrow != (w < 1000):       # 只在跨過門檻時調整，保留使用者自己拉的寬度
            self.narrow = w < 1000
            self.s_disk.setVisible(not self.narrow)      # 讓位給剩餘時間；空間不足時仍會另外提示
            if self.narrow:
                self.wide = {**self.wide, **before}
                self.set_widths({"side": self.WIDTHS["side"]})
            else:
                self.set_widths(self.wide)

    def fit_bar(self):
        """工具列放不下時依序：縮窄速度圖、收起「同時下載」、只顯示圖示、收起「統計」（選單裡仍有）；速度圖最後才收，其他按鈕一定留著。"""
        text, icons = Qt.ToolButtonTextUnderIcon, Qt.ToolButtonIconOnly
        for style, graph, jobs, stats in ((text, True, True, True), (text, True, False, True), (icons, True, True, True), (icons, True, False, True), (icons, True, False, False),
                                          (icons, False, True, True), (icons, False, False, True)):
            self.bar.setToolButtonStyle(style); self.a_graph.setVisible(graph)
            for a in self.a_jobs:
                a.setVisible(jobs)
            if button := self.bar.widgetForAction(self.a_stats):
                button.setVisible(stats); button.setMaximumWidth(16777215 if stats else 0)
            self.graph_fits = graph
            self.graph.setFixedWidth(SpeedGraph.WIDE)
            self.bar.layout().invalidate()
            over = self.bar.sizeHint().width() - self.width()
            if graph and 0 < over <= SpeedGraph.WIDE - SpeedGraph.SLIM:
                self.graph.setFixedWidth(SpeedGraph.WIDE - over)
                self.bar.layout().invalidate()
                over = 0
            if over <= 0:
                break

    # ---------- 欄位 ----------
    def show_columns(self):
        """使用者隱藏的欄位，加上視窗變窄時先收起的次要欄位。"""
        for c in COLUMNS:
            self.view.setColumnHidden(c, c in self.hidden or c in self.squeezed())
        self.view.setColumnHidden(3, True)
        self.place_fold()

    def squeezed(self):
        """視窗太窄時暫時收起的欄位：依序收狀態、到期日、大小，盡量留住檔名、進度、速度和剩餘時間。"""
        out = set()
        if self.width() < 960:
            room = self.width() - (self.WIDTHS["side"] if self.width() >= self.TINY else 0) - 20 - sum(self.column_width(c) for c in COLUMNS if c not in self.hidden)
            for c in (6, 5, 1, 4):
                if room >= (100 if c == 4 else 200):     # 使用者把欄位拉得很寬時，才會收到速度
                    break
                if c not in self.hidden:
                    out.add(c); room += self.column_width(c)
        return out

    def hide_columns(self, hidden):
        hidden = set(hidden)
        for c in hidden - self.hidden:
            self.kept[c] = self.view.columnWidth(c) or self.wide.get(c, self.WIDTHS[c])
        back = {c: self.kept.pop(c) for c in self.hidden - hidden if c in self.kept}
        self.hidden = hidden
        self.show_columns()
        self.set_widths(back)
        self.settings.setValue("columns_hidden", ",".join(map(str, sorted(hidden))))

    def column_width(self, c):
        """第 c 欄的寬度；暫時看不到的欄位也有。"""
        return self.kept.get(c) or self.view.columnWidth(c) or self.wide.get(c, self.WIDTHS[c])

    def give_widths(self, widths):
        """使用者指定的欄寬；沒有顯示的先記住。"""
        for c, w in widths.items():
            if c in self.kept:
                self.kept[c] = w
            self.view.setColumnWidth(c, w)
        self.wide = {**self.wide, **widths}
        self.save_layout()

    def column_menu(self, pos):
        m = QMenu(self)
        for c in COLUMNS:
            a = m.addAction(self.model.title(c) + (tr("（視窗較窄，暫時收起）") if c in self.squeezed() - self.hidden else ""))
            a.setCheckable(True); a.setChecked(c not in self.hidden)
            a.triggered.connect(lambda on, c=c: self.hide_columns(self.hidden - {c} if on else self.hidden | {c}))
        m.addSeparator()
        m.addAction(tr("依內容自動調整"), self.fit_columns)
        m.addAction(tr("設定欄寬…"), self.ask_columns)
        m.addAction(tr("還原預設"), self.reset_columns)
        m.addSeparator(); m.addActions([self.a_fold, self.a_unfold])
        m.exec(self.view.horizontalHeader().viewport().mapToGlobal(pos))

    def fit_columns(self):
        """依內容調整；進度是長條圖，用預設寬度。"""
        h = self.view.horizontalHeader()
        self.give_widths({c: self.WIDTHS[2] if c == 2 else max(60, min(400, max(self.view.sizeHintForColumn(c), h.sectionSizeHint(c)) + 8))
                          for c in COLUMNS if not self.view.isColumnHidden(c)})

    def reset_columns(self):
        self.hide_columns(set())
        self.give_widths({c: self.WIDTHS[c] for c in COLUMNS})

    def ask_columns(self):
        d = QDialog(self); d.setWindowTitle(tr("設定欄寬"))
        box = QVBoxLayout(d); box.setContentsMargins(20, 16, 20, 16); box.setSpacing(12)
        grid = QGridLayout(); grid.setHorizontalSpacing(18); box.addLayout(grid)
        rows = {}
        for c in COLUMNS:
            on = QCheckBox(self.model.title(c), checked=c not in self.hidden)
            wide = QSpinBox(minimum=60, maximum=600, suffix=tr(" 像素"), value=self.column_width(c)); wide.setMinimumWidth(120)
            wide.setEnabled(on.isChecked()); on.toggled.connect(wide.setEnabled)
            grid.addWidget(on, c, 0); grid.addWidget(wide, c, 1)
            rows[c] = on, wide
        box.addWidget(QLabel(tr("檔名欄自動使用剩下的寬度。視窗較窄時，會先收起「狀態」，「速度，剩餘」最後才收起。"), objectName="hint", wordWrap=True))
        back = QPushButton(tr("還原預設")); back.setAutoDefault(False)
        back.clicked.connect(lambda: [(on.setChecked(True), wide.setValue(self.WIDTHS[c])) for c, (on, wide) in rows.items()])
        ok = QPushButton(tr("確定"), default=True); cancel = QPushButton(tr("取消"))
        ok.clicked.connect(d.accept); cancel.clicked.connect(d.reject)
        row = QHBoxLayout(); row.addWidget(back); row.addStretch(); row.addWidget(ok); row.addWidget(cancel); box.addLayout(row)
        if run_beside(d):
            self.hide_columns({c for c, (on, _) in rows.items() if not on.isChecked()})
            self.give_widths({c: wide.value() for c, (_, wide) in rows.items()})

    # ---------- 收合 ----------
    def fold_all(self, on):
        """全部收合或全部展開，每個分類都能用。"""
        self.model.fold_all(on)
        self.refresh()

    def tell_fold(self):
        """標題旁的「全部收合」和「全部展開」；用不到的變灰，沒有分組時都不顯示。"""
        m = self.model
        can = bool(m.open_groups()), not m.flat and any(g.link in m.closed for g in m.groups.values())
        self.a_fold.setEnabled(can[0]); self.a_unfold.setEnabled(can[1])
        if (now := (can, self.b_fold.font().key())) != self.fold_look:
            self.fold_look = now
            self.b_fold.setEnabled(can[0]); self.b_unfold.setEnabled(can[1])
            self.place_fold()

    def place_fold(self):
        """兩個按鈕放在標題右邊；欄位太窄時只放得下一個，就放用得到的那個。"""
        h, can = self.view.horizontalHeader(), self.fold_look[0] if self.fold_look else (False, False)
        x = h.sectionViewportPosition(0) + 8 + h.fontMetrics().horizontalAdvance(self.model.headerData(0, Qt.Horizontal)) + 6
        end = h.sectionViewportPosition(0) + h.sectionSize(0)
        pair = [(self.b_fold, can[0]), (self.b_unfold, can[1])]
        both = x + sum(b.sizeHint().width() for b, _ in pair) <= end
        for i, (b, on) in enumerate(pair):
            w = b.sizeHint().width()
            show = any(can) and (both or on and not (i and can[0])) and x + w <= end
            b.setVisible(show)
            if show:
                b.setGeometry(x, 1, w, max(1, h.height() - 3))
                x += w

    def widths(self):
        return {**{c: self.view.columnWidth(c) for c in COLUMNS if not self.view.isColumnHidden(c)}, **self.kept, "side": self.split.sizes()[0]}

    def set_widths(self, widths):
        for c, w in widths.items():
            if c in self.kept:
                self.kept[c] = w
            elif c != "side":
                self.view.setColumnWidth(c, w)
        if "side" not in widths:
            return
        side = widths["side"]
        self.split.setSizes([side, max(1, self.width() - side)])

    def load_layout(self):
        """還原上次的欄寬與分隔位置；資料不合理就用預設值。"""
        gone = self.settings.value("columns_hidden", "")        # 只有一欄時，ini 讀出來可能不是文字
        self.hide_columns({int(x) for x in re.findall(r"[1-6]", str(gone))})
        try:
            cols = [int(x) for x in self.settings.value("columns", []) or []]
            split = [int(x) for x in self.settings.value("messages", []) or []]
        except (TypeError, ValueError):
            return
        if len(cols) == 7 and all(40 <= x <= 1200 for x in cols):
            widths = {**dict(enumerate(cols[:6], 1)), "side": cols[6]}
            if not self.settings.contains("columns_merged"):    # 以前存的：沒調整過的欄換成新的預設寬度
                old = {1: (84,), 2: (136, 116, 108), 3: range(2000), 4: range(2000), 5: (160, 150, 140), 6: (186, 128), "side": range(140, 186)}
                widths = {k: self.WIDTHS[k] if w in old[k] else w for k, w in widths.items()}
            if not self.settings.contains("columns_dates") and widths[5] in (80, 92, 96):      # 到期日欄加寬，才放得下日期
                widths[5] = self.WIDTHS[5]
            if self.narrow:
                self.wide = widths
            else:
                self.set_widths(widths)
        if len(split) == 2 and min(split) > 0:
            self.log_sizes = split
            self.vsplit.setSizes(split)

    def save_layout(self):
        now = {**self.WIDTHS, **self.wide, **({} if self.narrow else self.widths())}
        self.settings.setValue("columns", [str(now[k]) for k in (1, 2, 3, 4, 5, 6, "side")])
        self.settings.setValue("columns_merged", True); self.settings.setValue("columns_dates", True)
        self.settings.setValue("messages", [str(x) for x in (self.log_sizes if self.log.isHidden() else self.vsplit.sizes())])

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(1500, self.fresh_taskbar)     # 工作列按鈕剛建立，之前設的進度不算

    def fresh_taskbar(self):
        self.taskbar.last = None
        self.refresh()

    # ---------- 外觀 ----------
    def retheme(self):
        """換外觀後，重畫所有圖示和有顏色的文字。"""
        for a in self.actions():
            if a.property("ico"):
                a.setIcon(icon(a.property("ico"), a.property("tint") or "icon"))
        self.a_off.setIcon(icon("power", "red"))
        for i, (_, state, ico) in enumerate(self.FILTERS):
            self.tree.topLevelItem(i).setIcon(0, icon(ico, STATE_COLOR.get(state, "icon")))
        self.s_space.setStyleSheet(f"color:{color('red')}")
        self.s_quota.setStyleSheet(f"color:{color('amber')}")
        self.s_rest.setStyleSheet(f"color:{color('amber')}")
        self.s_hold.setStyleSheet(f"color:{color('amber')}")
        self.s_fail.setStyleSheet(f"color:{color('red')}")
        self.model.retheme(); self.model.refresh(); self.refresh()
        self.graph.update()
        if self.adder:
            self.adder.retheme()
        theme.refresh()                         # 開著的選項、選檔等視窗

    def use_theme(self):
        theme.apply(QApplication.instance(), self.settings.value("theme", "auto"))
        self.retheme()

    def on_scheme(self, *_):
        """Windows 切換深色或淺色。"""
        dark = theme.is_dark(QApplication.instance(), self.settings.value("theme", "auto"))
        if dark != (theme.now["back"] == theme.DARK["back"]):
            QTimer.singleShot(0, self.use_theme)

    # ---------- 更新畫面 ----------
    def selected(self):
        """選取的任務；選到整組時就是組內所有檔案。"""
        out = {}
        for ix in sorted(self.view.selectionModel().selectedRows()):
            t = ix.data(Qt.UserRole)
            out.update(dict.fromkeys(t.tasks if isinstance(t, Group) else [t]))
        return list(out)

    def on_double(self, ix):
        t = ix.data(Qt.UserRole)
        if t.lock:
            self.enter_password()
        elif ix.column() == 5 and self.model.state != DONE:
            self.edit_expiry()
        elif isinstance(t, Group):
            self.model.toggle(t)
        else:
            self.open_folder()

    def on_remedy(self, t, what):
        """按了失敗項目旁的「重試」或「輸入密碼」。先選取它，再做和選單相同的事。"""
        row = next((i for i, x in enumerate(self.model.rows) if x is t), None)
        if row is None:
            return
        self.view.selectRow(row)
        if what == "retry":
            self.unzip_now() if t.state == DONE else self.engine.start([t])
        else:
            QTimer.singleShot(0, self.enter_password if t.lock else (lambda: self.ask_passwords([x for x in (t.whole if isinstance(t, Group) else [t]) if x.alarm])) if t.alarm else self.unzip_password)       # 等滑鼠事件結束再開視窗

    def begin_find(self):
        self.find.show(); self.find.setFocus(); self.find.selectAll()

    def search_all(self):
        """保留搜尋的字，改到「未完成」：在那裡搜尋時，已完成的也會列出。"""
        self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self.find.setFocus()

    def tell_else(self):
        m = self.model
        n = sum(m.hits(t) and not m.shows(t) for t in self.engine.tasks) if m.words and m.state is not None else 0
        self.s_else.setText(tr("其他分類還有 {0} 個符合　<a href=\"#\" style=\"color:{1}\">顯示全部</a>", n, color("blue")) if n else "")
        self.s_else.setVisible(bool(n))

    def end_find(self):
        self.find.clear(); self.find.hide()
        self.view.setFocus()

    def targets(self):
        """按鈕要處理的任務：選取的；沒選取時是全部，搜尋時只有找到的。"""
        return self.selected() or [t for t in self.engine.tasks if not self.model.words or self.model.shows(t)]

    def to_start(self):
        """「開始」要處理的任務：定時的要選取才算；已經失效的連結不再重試。"""
        sel = self.selected()
        return [t for t in sel or self.targets() if t.state in (PAUSE, FAIL, WAIT) and not t.lock and not t.hopeless and (sel or not t.start_at)]

    def tell_scope(self, sel, start, pause):
        """搜尋時沒有選取，按鈕寫出會處理幾個。"""
        some = bool(self.model.words) and not sel
        for a, text, found, n in ((self.a_start, tr("開始"), "開始找到的 {0} 個", start), (self.a_pause, tr("暫停"), "暫停找到的 {0} 個", pause)):
            text = tr(found, n) if some and n else text
            if a.text() != text:
                a.setText(text)
                self.fit_bar()

    def refresh(self):
        tasks, sel = self.engine.tasks, self.selected()
        for i, (name, state, _) in enumerate(self.FILTERS):
            n = sum(matches(t, state) for t in tasks)
            it = self.tree.topLevelItem(i)
            it.setText(0, tr(name)); it.setText(1, f"{n} ")
            it.setHidden(not n and state not in (None, RUN, DONE) and it is not self.tree.currentItem())
            it.setForeground(0, QColor(color("text" if n else "gray")))
            it.setForeground(1, QColor(color("gray" if not n or state not in (TODO, FAIL, X_FAIL) else "red")))
        self.show_page()
        self.tell_else()
        pool = self.targets()
        start, pause = [t for t in self.to_start() if t.state != WAIT or t.note == "等待額度"], [t for t in pool if t.state in (RUN, WAIT)]
        self.a_start.setEnabled(bool(start))
        self.a_key.setEnabled(any(t.lock for t in sel))
        self.a_pause.setEnabled(bool(pause))
        self.tell_scope(sel, len(start), len(pause))
        self.a_sort.setEnabled(len(tasks) > 1)
        self.a_clear.setEnabled(bool(self.finished()))
        self.a_undo.setEnabled(bool(self.removed))
        self.a_check.setEnabled(not self.engine.checking and any(t.state in (PAUSE, WAIT, FAIL) and not t.lock for t in pool))
        self.a_unplan.setEnabled(any(t.start_at for t in pool))
        self.a_stop_x.setEnabled(any(t.x == "run" for t in sel))
        self.a_now.setEnabled(any(t.state in (PAUSE, WAIT, FAIL) and not t.lock and not t.hopeless for t in sel))
        for a in (self.a_del, self.a_exp, self.a_copy, self.a_memo, self.a_name, self.a_web):
            a.setEnabled(bool(sel))
        for a in (self.a_up, self.a_down, self.a_top, self.a_bottom):       # 「已完成」有自己的排序，移動了也看不出來
            a.setEnabled(bool(sel) and not self.model.fixed)
        self.a_erase.setEnabled(bool(sel) and not any(t.x == "run" or t.haul == "run" for t in sel))
        self.a_run.setEnabled(len(sel) == 1 and sel[0].state == DONE)
        self.a_export.setEnabled(bool(tasks))
        zips = [t for t in sel if extractor.volume_of(t.name)]
        self.a_unzip_pw.setEnabled(bool(zips))
        self.a_unzip.setEnabled(any(t.state == DONE and t.x not in ("run", "wait") for t in zips))
        left = sum(t.size - t.done for t in tasks if t.state in (RUN, WAIT))
        speed = sum(t.speed for t in tasks)
        self.s_count.setText(tr("完成 {0} / {1}", sum(t.x != 'fail' for t in self.finished()), len(tasks)))
        self.speed_text = tr("{0}/s　", human(speed)) if speed and not self.graph_fits else ""      # 速度圖收起時改顯示在這裡
        self.s_left.setText(self.speed_text + tr("剩餘 {0}", human(left)) + (("" if self.narrow else tr("，約 {0}", clock(left / speed))) + self.finish_text(left / speed) if speed else "") if left else "")
        self.a_again.setEnabled(any(self.engine.can_again(t) for t in sel))
        self.tell_fold()
        self.tell_failed()
        self.tell_tool()
        self.show_tips()
        self.show_log(sel[0] if sel else None)
        self.show_log_panel(sel[0] if sel else None)
        active = [t for t in tasks if t.state in (RUN, WAIT)]
        self.batch = (self.batch | set(active)) & set(tasks) if active else set()
        size = sum(t.size for t in self.batch)
        pct = sum(t.done for t in self.batch) * 100 // size if size else 0
        title = tr("{0}% － {1}", pct, NAME) if active else app_title()
        if self.windowTitle() != title:
            self.setWindowTitle(title)
        self.tray_pct = pct if active else None
        held = self.engine.offline or self.engine.quota_until > time.time()
        self.taskbar.show(int(self.winId()), pct if active else None, PAUSED if held else NORMAL)

    def tray_text(self):
        """滑鼠移到右下角圖示時顯示。Windows 最多顯示 127 個字。"""
        e, tasks = self.engine, self.engine.tasks
        lines = [NAME + (f"　{self.tray_pct}%" if self.tray_pct is not None else "")]
        loading = [t for t in tasks if t.state == RUN and not t.checking]
        speed, left = sum(t.speed for t in tasks), sum(t.size - t.done for t in tasks if t.state in (RUN, WAIT))
        check, unzip = sum(t.checking for t in tasks), len(e.groups(e.x_group)) if e.x_group else 0
        rest = sum(not is_over(t) and t.state != FAIL and t.x != "fail" for t in tasks)
        if loading:
            lines.append(tr("下載 {0} 個", len(loading)) + (tr("，{0}/s", human(speed)) if speed else ""))
        if check or unzip:
            lines.append(tr("，").join(x for x in (tr("驗證 {0} 個", check) if check else "", tr("解壓縮 {0} 個", unzip) if unzip else "") if x))
        if loading and left:
            lines.append(tr("剩餘 {0}", human(left)) + (self.finish_text(left / speed) if speed else ""))
        elif rest and not (loading or check or unzip):
            lines.append(tr("等待中，還有 {0} 個檔案", rest) if any(t.state == WAIT for t in tasks) else tr("已暫停，還有 {0} 個檔案", rest))
        elif tasks and not rest:
            lines.append(tr("全部完成") if not any(t.state == FAIL or t.x == "fail" for t in tasks) else tr("已結束，有失敗的檔案"))
        return "\n".join(lines)[:127]

    def download_now(self):
        went = self.engine.hurry([t for t in self.selected() if not t.hopeless])
        if any(t.state == WAIT for t in went):
            self.engine.retry_quota()
        if not went:
            return
        if self.engine.hold_why or self.engine.offline or self.engine.last_lap:
            self.statusBar().showMessage(tr("已排到最前面，可以下載時會先開始"), 8000)
        else:
            self.statusBar().showMessage(tr("立即下載「{0}」", went[0].name) if len(went) == 1 else tr("立即下載選取的 {0} 個檔案", len(went)), 8000)

    def copy_name(self):
        QGuiApplication.clipboard().setText("\n".join(t.name for t in self.selected()))
        self.statusBar().showMessage(tr("已複製檔名"), 4000)

    def open_web(self):
        links = list(dict.fromkeys(t.link for t in self.selected()))
        if len(links) > 5 and QMessageBox.question(self, tr("在瀏覽器開啟連結"), tr("會開啟 {0} 個分頁，要繼續嗎？", len(links))) != QMessageBox.Yes:
            return
        for x in links:
            QDesktopServices.openUrl(QUrl(x))

    def seen(self):
        """離開「已完成」或關閉視窗：看過了，拿掉「新」。"""
        if self.model.state == DONE:
            for t in self.engine.tasks:
                t.fresh = False

    def start_now(self, tasks):
        """使用者按「開始」：正在等待額度的，也馬上再試。"""
        self.engine.start(tasks)
        if any(t.state == WAIT for t in tasks):
            self.engine.retry_quota()

    # ---------- 暫時停止 ----------
    def for_a_while(self, kind):
        """從右下角選單暫停或限速一小時；空字串是立即恢復。"""
        self.quick, self.quick_until = kind, time.time() + 3600 if kind else 0.0
        self.on_second()

    def metered(self):
        """手機熱點或 Windows 標示為計量付費的網路。"""
        return self.settings.value("metered", True, bool) and self.network is not None and self.network.isMetered()

    def check_holds(self):
        """決定現在能不能下載，並在狀態列說明原因。每秒執行一次。"""
        s, e, now = self.settings, self.engine, time.time()
        if self.quick and not now < self.quick_until <= now + 3601:      # 時間到，或時鐘被調過
            self.quick = ""
        battery = s.value("battery", False, bool) and system.on_battery()
        if not battery:
            self.battery_ok = False
        window = not s.value("window", False, bool) or in_window(
            QTime.currentTime().toString("HH:mm"), s.value("w_start", "23:00"), s.value("w_end", "07:00"))
        e.hold("paused" if self.quick == "paused" else "battery" if battery and not self.battery_ok else "" if window else "window")
        self.a_normal.setEnabled(bool(self.quick))
        running = any(t.state == RUN for t in e.tasks)
        metered = running and self.metered()
        if metered and not self.metered_told:
            self.metered_told = True
            self.notice(tr("正在使用手機流量"), tr("目前是手機熱點或計量付費網路，下載會用掉流量。不想繼續的話，請到主視窗按「暫停」。"))
        elif not self.metered():
            self.metered_told = False
        text, link, tip = "", "", ""
        if self.quick:
            until = f"{datetime.fromtimestamp(self.quick_until):%H:%M}"
            text = tr("暫停到 {0}", until) if self.quick == "paused" else tr("限速 5 MB/s 到 {0}", until)
            link = tr("立即恢復")
        elif e.hold_why == "battery" and any(t.state == WAIT or t.x == "wait" for t in e.tasks):
            text, link, tip = tr("使用電池，已暫停"), tr("仍要下載"), tr("插上電源後會自動繼續。可以在「選項 → 進階設定 → 排程與速度」關閉")
        elif metered:
            text, link, tip = tr("使用手機流量中"), tr("暫停"), tr("目前是手機熱點或計量付費網路")
        self.s_hold.setText(f'{text}　<a href="#" style="color:{color("blue")}">{link}</a>' if text else "")
        self.s_hold.setToolTip(tip)

    def on_hold_link(self, _):
        if self.quick:
            self.for_a_while("")
        elif self.engine.hold_why == "battery":
            self.battery_ok = True
            self.on_second()
        else:
            self.engine.pause(list(self.engine.tasks))
            self.on_second()

    def finish_text(self, seconds):
        """預計幾點完成。下載時段結束前做不完時就不顯示，免得誤導。"""
        s, end = self.settings, time.time() + seconds
        if seconds > 365 * DAY:                 # 快停住的時候會算出幾萬年，日期會超出 Windows 能處理的範圍
            return ""
        if s.value("window", False, bool) and end > next_at(QTime.fromString(s.value("w_end", "07:00"), "HH:mm")):
            return ""
        same = date.fromtimestamp(end) == date.today()
        return tr("，{0} 完成", f"{datetime.fromtimestamp(end):%H:%M}" if self.narrow and same else when_text(end))

    def show_tips(self):
        for w in self.tips:
            w.setVisible(bool(w.text()))
        self.tip_bar.setVisible(any(w.text() for w in self.tips))

    def tell_failed(self):
        bad = [t for t in self.engine.tasks if t.state == FAIL]
        zips = sum(t.state == DONE and t.x == "fail" for t in self.engine.tasks)
        text = tr("、").join([*([tr("{0} 個解壓縮失敗", zips)] if zips else []), *([tr("{0} 個失敗", len(bad))] if bad else [])])     # 「全部重試」只重新下載，所以接在下載失敗後面
        if any(not t.hopeless for t in bad):
            text += tr("　<a href=\"#\" style=\"color:{0}\">全部重試</a>", color("blue"))
        self.s_fail.setText(text)
        self.s_fail.setToolTip(tr("連結已過期或失效的不會重試，請寄件人重新提供連結") if any(t.hopeless for t in bad) else "")

    def tell_tool(self):
        """清單裡有這台電腦解不開的格式時，不用等下載完才發現。"""
        if self.formats is None:
            self.formats = extractor.plan(self.engine.unzip["tool"])
        if all(self.formats.values()) or not self.engine.unzip["on"]:
            return self.s_tool.clear()
        bad = [t for t in self.engine.tasks if not (t.state == DONE and t.x in ("", "ok")) and extractor.volume_of(t.name)
               and not self.formats[extractor.format_of(t.name)] and self.engine.will_extract(t)]
        kinds = sorted({extractor.format_of(t.name) for t in bad})
        self.s_tool.setText(tr("{0} 個檔案（{1}）無法自動解壓縮，需要 7-Zip　<a href=\"#\" style=\"color:{2}\">設定</a>", len(bad), tr("、").join(kinds), color("blue")) if bad else "")

    def retry_failed(self):
        self.engine.start([t for t in self.engine.tasks if t.state == FAIL and not t.hopeless])

    def finished(self):
        """真正結束的任務；還在等待或正在解壓縮的不算。"""
        return [t for t in self.engine.tasks if t.state == DONE and not t.home and t.x not in ("wait", "run", "hold", "parts")]

    def show_log(self, t):
        key = (t, t.log_seq) if t else None
        if key == self.shown:
            return
        self.shown = key
        self.log.setHorizontalHeaderLabels([tr("時間"), tr("訊息：{0}", t.name) if t else tr("訊息")])
        rows = t.log if t else []
        self.log.setRowCount(len(rows))
        for r, (ts, text) in enumerate(rows):
            self.log.setItem(r, 0, QTableWidgetItem(f"{datetime.fromtimestamp(ts):%H:%M:%S}"))
            self.log.setItem(r, 1, QTableWidgetItem(text))
        self.log.scrollToBottom()

    def copy_log(self):
        """複製選取的訊息；沒選就全部複製。"""
        rows = sorted({i.row() for i in self.log.selectedIndexes()}) or range(self.log.rowCount())
        QGuiApplication.clipboard().setText("\n".join("  ".join(self.log.item(r, c).text() for c in (0, 1)) for r in rows))

    def log_menu(self, pos):
        if self.log.rowCount():
            m = QMenu(self)
            m.addAction(tr("複製選取的訊息") if self.log.selectedIndexes() else tr("複製全部訊息"), self.copy_log)
            m.exec(self.log.viewport().mapToGlobal(pos))

    def drop_boxes(self):
        """關掉的詢問視窗不會自己釋放。程式常常開著很多天，所以偶爾清一次；有視窗開著時不動。"""
        if not QApplication.activeModalWidget():
            for box in self.findChildren(QMessageBox, options=Qt.FindDirectChildrenOnly):
                if not box.isVisible():
                    box.deleteLater()

    def on_second(self):
        self.check_finished()
        self.graph.push(sum(t.speed for t in self.engine.tasks), self.slowed())
        busy = any(t.state == RUN or t.x == "run" or t.haul == "run" for t in self.engine.tasks)
        if time.monotonic() >= self.next_disk:      # 閒置時少查，外接硬碟才能休息
            self.next_disk = time.monotonic() + (2 if busy and self.isVisible() else 30)
            folder = self.settings.value("folder", default_folder())

            def show(free):
                self.asking_disk = False
                self.s_disk.setText(tr("磁碟可用 {0}", human(free)) if isinstance(free, int) else "")
            if not self.s_disk.text():
                show(free_space(folder))
            elif not self.asking_disk:          # 硬碟很忙時可能要等，不要讓畫面停住
                self.asking_disk = True
                self.engine.ask(lambda: free_space(folder), show)
        if time.monotonic() >= self.next_bar:       # 檔案總管重新啟動後，工作列的進度要重新設定
            self.next_bar = time.monotonic() + 60
            self.drop_boxes()
            self.taskbar.last = None
            if self.taskbar.ptr is None:
                self.taskbar = Taskbar()
        s = self.settings
        limited = s.value("window", False, bool)
        self.check_holds()
        self.check_use()
        self.apply_speed()
        self.clear_finished()
        planned = [t for t in self.engine.tasks if t.state == PAUSE and t.start_at and not t.lock]
        self.engine.keep_awake = bool(planned) or any(t.state == WAIT or t.x == "wait" for t in self.engine.tasks) and self.engine.hold_why != "battery"     # 用電池等待時，讓電腦可以睡眠
        if due := [t for t in planned if t.start_at <= time.time()]:
            self.engine.start(due)
            planned = [t for t in planned if t not in due]
        text = []
        if planned:
            text.append(tr("定時 {0} 個，最近 {1} 開始", len(planned), when_text(min(t.start_at for t in planned))))
        if self.slow_now():
            text.append(tr("限速時段，上限 {0} MB/s", f"{self.engine.limit.rate / 1024**2:.1f}".removesuffix(".0")))
        if limited:
            text.append(tr("下載時段 {0}–{1}", s.value('w_start', '23:00'), s.value('w_end', '07:00'))
                        + ("" if self.engine.hold_why != "window" else tr("，現在等待中")))
        self.s_sched.setText(tr("　").join(text))
        short = self.engine.space_short
        self.s_space.setText(tr("空間不足，還差 {0}", human(short)) if short else "")
        if time.monotonic() >= self.next_room:      # 整份清單要算一下，不用每秒都算
            self.next_room = time.monotonic() + 10
            self.room = self.engine.room_for_all()
        show = self.room and not short and not self.room_seen
        self.s_room.setText(tr("{0} 放不下整份清單：約需 {1}，可用 {2}，大約能完成前 {3} 個檔案　<a href=\"#\" style=\"color:{4}\">知道了</a>",
                               self.room[0].rstrip("\\/") or "/", human(self.room[1], True), human(self.room[2], True), self.room[3], color("blue")) if show else "")
        self.engine.early_passwords()
        self.show_passwords()
        self.ask_delete()
        bad = [t for t in self.engine.tasks if t.alarm]
        self.s_pw.setText((tr("「{0}」", html.escape(bad[0].name)) if len(bad) == 1 else tr("{0} 個壓縮檔", len(bad))) + tr("的解壓縮密碼不對或沒有填　<a href=\"#\" style=\"color:{0}\">輸入密碼</a>", color("blue")) if bad else "")
        until = self.engine.quota_until
        if until != self.saved_quota and not self.engine.hold_busy:
            self.saved_quota = until
            self.settings.setValue("quota_until", until)
        hold = tr("網站要求放慢，預計 {0} 自動繼續", when_text(until)) if self.engine.hold_busy else ""
        self.s_quota.setText(tr("連不到 transfer.it，網路恢復後自動繼續") if self.engine.offline else hold if hold and until > time.time() else self.engine.quota_text() + tr("　<a href=\"#\" style=\"color:{0}\">立即重試</a>", color("blue"))
                             if until > time.time() else "")
        rest = self.engine.rest_until() if any(t.x == "wait" for t in self.engine.tasks) else 0
        self.s_rest.setText(tr("硬碟休息到 {0}　<a href=\"#\" style=\"color:{1}\">立即繼續</a>", time.strftime("%H:%M", time.localtime(rest)), color("blue")) if rest else "")
        if self.adder and self.adder.isVisible():
            self.adder.show_when(); self.adder.stop_waiting()
        if self.s_undo.text() and time.monotonic() > self.undo_until:     # 過期就不能復原，也不再占用記憶體
            self.removed = []
            self.s_undo.clear()
            self.a_undo.setEnabled(False)
        self.last_lap()
        self.show_tips()
        if self.tray and (text := self.tray_text()) != self.tray.toolTip():
            self.tray.setToolTip(text)
        self.auto_news()
        self.auto_remind()
        self.auto_check()
        self.offer_join()
        self.make_noise()

    def make_noise(self):
        """依剛才發生的事播放音效；同時發生時只播最重要的一個。"""
        tasks = self.engine.tasks
        done = {t for t in tasks if t.state == DONE and not t.home and t.x not in ("run", "wait", "fail")}
        bad = {t for t in tasks if t.state == FAIL or t.x == "fail"}
        if self.heard is not None:              # 剛開啟時，清單裡原有的不算
            self.noise |= ({"file"} if done - self.heard[0] else set()) | ({"fail"} if bad - self.heard[1] else set())
        self.heard = done, bad
        self.hear()

    def hear(self):
        s, noise, self.noise = self.settings, self.noise, set()
        name = next((x for k in ("fail", "all", "file", "link") if k in noise and (x := str(s.value("snd_" + k, sound.EVENTS[k]) or ""))), "")
        if name and not (s.value("snd_quiet", True, bool) and system.full_screen()):
            sound.play(name, s.value("snd_volume", 60, int))

    def clear_finished(self):
        """把成功的檔案從清單移除。同一個連結要全部成功；有失敗或未解壓縮的就整組留著。"""
        if not self.settings.value("clear_done", False, bool):
            self.seen_done.clear()
            return
        now, ready = time.monotonic(), []
        for g in units(self.engine.tasks, True):        # 同一個連結全部完成才一起移除，整組的進度才不會倒退
            if all(t.state == DONE and t.x in ("", "ok") and not t.home and not t.busy for t in g):
                ready += g
        self.seen_done = {t: self.seen_done.get(t, now) for t in ready}
        if gone := [t for t in ready if now - self.seen_done[t] >= CLEAR_AFTER]:
            self.cleared += len(gone) if self.was_active else 0     # 這一輪結束時一起計入完成數量
            self.engine.remove(gone)

    def pop(self, title, text, act=None):
        """Windows 通知；act 是點通知時要做的事，預設叫出主視窗。"""
        self.notice_act = act
        self.tray.showMessage(title, text, self.windowIcon())

    def on_notice_click(self):
        (self.notice_act or self.to_front)()

    def show_result(self):
        """點「下載結束」的通知：有失敗就跳到失敗的檔案，否則開啟最後完成的檔案位置。"""
        bad = [t for t in self.engine.tasks if t.state == FAIL or t.x == "fail"]
        if bad:
            self.to_front()
            return self.select_tasks(bad)
        for row in sorted(self.engine.history.values(), key=lambda v: v[2], reverse=True)[:1]:
            path = Path(str(row[3])) if len(row) > 3 else None
            if path and path.is_dir():
                return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            if path and reveal(path):
                return
            if path and path.parent.is_dir():
                return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
        self.to_front()

    def notice(self, title, text):
        """不打斷使用者的通知。"""
        self.last_notice = text
        log.event("notice shown")
        self.statusBar().showMessage(text, 60000)
        if self.tray:
            self.pop(title, text)

    def auto_remind(self):
        """三天內和一天內到期時各提醒一次。"""
        if time.time() < self.next_remind or not self.settings.value("remind", True, bool):
            return
        self.next_remind = time.time() + 60
        due = []
        for t in self.engine.tasks:
            level = urgency(t) if t.state != DONE else 0
            if level and (not t.warned or level < t.warned):
                t.warned = level
                due.append(t)
        if due:
            first = min(due, key=lambda t: t.expiry)
            text = tr("「{0}」{1} 到期，還沒下載完", first.name, when_text(first.expiry))
            self.notice(tr("檔案快到期了"), text + (tr("，另外還有 {0} 個", len(due) - 1) if len(due) > 1 else ""))

    def auto_check(self):
        """定時和等待下載時段的任務，每隔幾小時確認連結還在不在。"""
        e = self.engine
        if time.time() < self.next_check or e.checking or e.offline or not self.settings.value("recheck", True, bool):
            return
        todo = [t for t in e.tasks if t.state == PAUSE and t.start_at and not t.lock or t.state == WAIT and not e.allowed]
        old = [t for t in e.tasks if t.state in (WAIT, PAUSE) and not t.lock and t.uploaded and time.time() - t.uploaded > OLD_LINK * DAY]
        if old and abs(time.time() - self.settings.value("old_checked", 0.0, float)) > DAY:        # 排很久的，每天確認一次
            self.settings.setValue("old_checked", time.time())
            todo = list(dict.fromkeys([*todo, *old]))
        self.next_check = time.time() + (CHECK_EVERY if todo else 300)      # 沒有定時任務時，過幾分鐘再看
        self.quiet = bool(e.check_links(todo))

    def offer_join(self):
        """不同連結的同名分割檔，問過才合併。還在讀取連結時先不問，等到齊再說。"""
        if self.asking or self.scanning or not any(t.x == "parts" for t in self.engine.tasks) or QApplication.activeModalWidget():
            return
        for g in self.engine.join_candidates():
            key = tuple(sorted(t.id for t in g))
            if key in self.asked:
                continue
            self.asked.add(key)
            self.asking = True
            if self.a_off.isChecked() or self.settings.value("auto_join", False, bool):     # 沒有人在，不能停在詢問視窗
                g[0].say(tr("自動合併不同連結的分割檔"))
                self.engine.join_group(g)
                self.asking = False
                return
            ok = QMessageBox.question(self, tr("合併分割檔"), tr("這些分割檔來自不同連結，是同一套嗎？\n確定的話會合併解壓縮。\n\n")
                                      + "\n".join(t.name for t in g[:10])) == QMessageBox.Yes
            self.asking = False
            if ok and all(t in self.engine.tasks for t in g):
                self.engine.join_group(g)
            return

    # ---------- 操作 ----------
    def add(self, text=None, activate=True):
        """開啟新增視窗；text 為 None 時帶入剪貼簿裡還沒加過的連結。"""
        if box := blocker():                    # 打開了也按不動，先請使用者回答
            box.raise_(); box.activateWindow()
            return
        d = self.open_adder(activate)
        if text is None:
            found = take_links(QGuiApplication.clipboard().text())
            new = self.new_only(found)
            d.add_pairs(new)
            self.tell_known(d, found, new)
        else:
            d.add_pairs(take_links(text))

    def paste(self):
        """主動貼上：清單裡已有的連結也帶入，才能補選檔案或重新下載。"""
        self.add(QGuiApplication.clipboard().text())

    # ---------- 不用確認的自動下載 ----------
    def can_auto(self, new):
        """能不能直接下載：視窗沒有打開、沒有草稿，而且都沒有下載過。"""
        self.why_ask = ""
        if not self.settings.value("auto", False, bool) or self.adder and self.adder.isVisible():
            return False
        codes = {k.split(":")[0] for k in self.engine.history}
        waiting = self.adder.pairs() and not self.adder.auto if self.adder else self.vault.pending
        if waiting or self.vault.drafts:        # 新增視窗還沒建立時，上次的草稿在 vault 裡
            self.why_ask = tr("還有沒加入的草稿，所以先打開視窗，沒有自動下載。")
        elif any(link.rsplit("/", 1)[-1] in codes for link, _ in new):
            self.why_ask = tr("有以前下載過的連結，所以先打開視窗，沒有自動下載。")
        if self.why_ask:
            log.event("countdown skipped")
        return not self.why_ask

    def auto_add(self, new, left_out):
        d = self.ready_adder()
        d.auto = True
        d.capture_links(new)
        d.expect([link for link, _ in new])
        n = len(d.pairs())
        self.toast.begin(tr("偵測到 {0} 個連結", n), (tr("有 {0} 個已經在清單裡，沒有重複加入。", left_out) if left_out else "")
                         + (tr("壓縮檔有密碼的話，現在去複製。") if d.recent and self.settings.value("next_pw", True, bool) else "")
                         + tr("滑鼠移到這裡會暫停倒數，擋住時可以拖開。"))

    def auto_go(self):
        self.toast.stop()                       # 按「立即開始」時也要關閉提示
        d = self.adder
        if not self.auto_on():                  # 倒數時關閉了功能
            self.auto_ended()
            return
        d.auto = False
        if d.ok.isEnabled():
            self.submit(auto=True)
            self.ask_next_time()
        else:                                   # 例如儲存資料夾無效，要使用者處理
            self.open_adder()

    def auto_on(self):
        return self.settings.value("watch", True, bool) and self.settings.value("auto", False, bool)

    def auto_ended(self):
        """倒數時關閉了「直接下載」或「自動偵測」：不送出，改到新增視窗確認。"""
        self.open_adder().say(tr("已關閉直接下載。連結還在這裡，要下載請按「加入下載」"), "amber")

    def ask_next_time(self):
        """倒數時勾選了「以後先開視窗讓我確認」：這次處理完才關閉「直接下載」。"""
        if self.toast.always.isChecked():
            self.toast.always.setChecked(False)
            self.settings.setValue("auto", False)
            self.tell_empty()

    def auto_edit(self):
        self.ask_next_time()
        self.open_adder()

    def auto_cancel(self):
        self.toast.stop()
        self.adder.auto = False
        self.adder.reject()
        self.ask_next_time()

    def on_seven(self, ok):
        """裝好 7-Zip 後，把之前因為沒有程式而沒解開的壓縮檔解開。"""
        if ok:
            self.apply_options()
            self.unzip_skipped()

    def unzip_skipped(self):
        """換了或裝好解壓縮程式：之前沒有程式可以解的，現在能解了就接著解。"""
        self.formats = extractor.plan(self.engine.unzip["tool"])
        self.engine.extract([t for t in self.engine.tasks if t.state == DONE and t.x == "skip" and t.x_note == "tool" and self.formats[extractor.format_of(t.name)]])

    def ready_adder(self):
        """準備好新增視窗，但不顯示。"""
        if self.adder is None:
            self.adder = AddDialog(self.settings, self.vault)
            self.adder.submitted.connect(self.submit)
            self.adder.dropped.connect(self.next_draft)
            self.adder.purposes, self.adder.forget_purpose = self.engine.purposes, self.engine.forget_purpose
        if not self.adder.isVisible() and not self.adder.pairs():       # 草稿有自己的儲存位置
            self.adder.folder.setText(self.settings.value("folder", default_folder()))
        return self.adder

    def open_adder(self, activate=True):
        d = self.ready_adder()
        self.toast.stop(); d.auto = False
        if not d.isVisible() and not d.pairs():
            self.take_draft()
        if not d.isVisible():
            d.offer()
            d.setAttribute(Qt.WA_ShowWithoutActivating, not activate)   # 自動跳出時不搶焦點
            d.place()
            d.show()
            d.expect([link for link, _ in d.pairs()])       # 之前「存成草稿」的連結也可以接著填密碼
        if activate:
            d.raise_(); d.activateWindow()
        elif not d.pinned:                  # 沒有固定在最上層時，可能被瀏覽器擋住
            d.raise_(); QApplication.alert(d)
        return d

    def default_sizes(self):
        """主視窗、新增視窗、統計與下載紀錄都回到預設大小，主視窗移到螢幕中間。"""
        self.settings.remove(HistoryDialog.KEY)
        self.showNormal()
        area = self.screen().availableGeometry()
        self.resize(self.SIZE.boundedTo(area.size()))
        QMainWindow.move(self, area.center() - self.rect().center())    # self.move 是調整下載順序
        if self.adder:
            if self.adder.isMaximized():
                self.adder.showNormal()
            self.adder.default_size()
        else:
            for key in ("add_size", "add_size_compact", "add_pos", "add_pw_width"):
                self.settings.remove(key)

    def new_only(self, pairs):
        """自動偵測時，濾掉已經在清單裡的連結，避免一直跳視窗。手動新增不受限。"""
        have = {t.link for t in self.engine.tasks}
        return [p for p in pairs if p[0] not in have]

    def submit(self, auto=False):
        """把視窗裡的連結排進讀取的隊伍。前一批還沒讀完也可以繼續加。"""
        d = self.adder
        items = d.pairs()
        folder = os.path.normpath(d.folder.text().strip())
        d.use_folder(folder)
        self.settings.setValue("folder", folder)
        if not auto and d.direct.isChecked():
            self.settings.setValue("auto", True)
            self.tell_empty()
        mode = "now" if d.now.isChecked() else "later" if d.later.isChecked() else "manual"
        self.queue.append(self.revive_batch(batch(items, d.details(), next_at(d.at.time()) if mode == "later" else None, auto)))
        self.settings.remove("draft")
        self.vault.pending = []
        self.keep_reading()             # 加入清單前先保留，中途結束也不會遺失
        self.settings.sync()
        self.vault.save()                       # 存不了會提醒；仍然可以下載，內容還在記憶體裡
        d.reset(); d.hide()
        if not auto:
            self.to_front()
        self.next_batch()
        self.next_draft()

    @staticmethod
    def revive_batch(b):
        """把一批的存檔內容變成讀取佇列的格式。"""
        try:
            d = json.loads(b["draft"])
        except ValueError:
            d = {}
        d = d if isinstance(d, dict) else {}
        folder, expiry, mode = d.get("folder"), d.get("expiry"), d.get("mode")
        return {"items": dict(b["items"]), "unlocking": {}, "place": (os.path.normpath(folder) if isinstance(folder, str) and folder else default_folder(),
                expiry if type(expiry) in (int, float) and 0 < expiry < 2**40 else None), "purpose": clean_purpose(str(d.get("purpose") or "")),
                "mode": "manual" if mode == "manual" or mode == "later" and not b["start_at"] else "later" if mode == "later" else "now",
                "start_at": b["start_at"], "draft": b["draft"], "auto": b["auto"]}

    def keep_reading(self):
        """還沒加入清單的連結：正在處理的和排隊的。每批連同自己的設定保存。"""
        now = {"items": self.items, "draft": self.draft, "start_at": self.start_at, "auto": self.auto}
        self.vault.batches = [batch(b["items"].items(), b["draft"], b["start_at"], b["auto"]) for b in (now, *self.queue) if b["items"]]

    def take_draft(self):
        """把下一批等著確認的連結放進新增視窗。"""
        if not self.vault.drafts:
            return False
        b = self.vault.drafts.pop(0)
        self.adder.restore(b["draft"]); self.adder.add_pairs(b["items"])
        self.adder.remember()
        return True

    def next_draft(self):
        """處理完一批後，接著顯示下一批。"""
        if not self.quitting and self.vault.drafts and not self.adder.isVisible() and not self.adder.pairs():
            self.open_adder()
            self.tell_drafts()

    def tell_drafts(self, note=""):
        """說明新增視窗裡的連結為什麼在這裡，以及後面還有幾批。"""
        n = len(self.vault.drafts)
        more = tr("另外還有 {0} 批設定不同的連結，處理完這一批後會接著顯示。", n) if n else ""
        if note or more:
            self.adder.say(" ".join(x for x in (note, more) if x), "amber")

    def next_batch(self):
        """讀取下一批。一次只處理一批，確認視窗才不會互相干擾。"""
        if self.quitting:
            return
        if self.scanning or not self.queue:
            self.show_scan()
            return
        b = self.queue.pop(0)
        self.items, self.unlocking, self.place, self.purpose = b["items"], b["unlocking"], b["place"], b["purpose"]
        self.engine.use_purpose(self.purpose)
        self.mode, self.start_at, self.draft, self.auto = b["mode"], b["start_at"], b["draft"], b["auto"]
        self.scan(b.get("passwords") or [(link, link_keys.get(link, "")) for link in self.items])

    def show_scan(self):
        """顯示讀取連結的進度，包括排隊中的批次。"""
        now = len(self.ranks) if self.analyzing else 0
        n = now + sum(len(b["items"] or b["unlocking"]) for b in self.queue)
        if not n:
            self.read_before = [0, 0, 0]
        done, files, waiting = self.read_now if now else (0, 0, 0)
        before, found, added = self.read_before
        hint = (tr("讀完就會自動開始下載") if self.asks_first() else tr("讀到的檔案會先開始下載") if self.mode == "now" else tr("讀到的檔案會先加入清單"))
        self.reading.show(before + done, before + n if n else 0, found + files, added, len(self.held) if now else 0, waiting, hint)
        self.show_page()

    def show_page(self):
        """清單空白時顯示提示或讀取進度；清單有檔案時，讀取進度放在上方一列。"""
        tasks, busy = bool(self.engine.tasks), bool(self.s_scan.text())
        words = bool(self.model.words)
        none = tasks and not self.model.rows and (words or self.model.state == TODO)
        if none:
            text = self.find.text().strip()
            self.n_title.setText(tr("沒有找到「{0}」", text if len(text) <= 40 else text[:39] + "…") if words else tr("沒有需要處理的檔案"))
            self.n_hint.setText(tr("以前下載過、已經從清單移除的，可以在下載紀錄裡找") if words else tr("失敗、缺密碼或空間不足的檔案會列在這裡"))
            self.b_clear.setVisible(words); self.b_past.setVisible(words)
        self.stack.setCurrentIndex(3 if none else 1 if tasks else 2 if busy else 0)
        self.reading.strip.setVisible(tasks and busy)

    def on_reading(self, *state):
        if self.analyzing and not self.quitting:
            self.read_now = state
            self.show_scan()

    def start_batch(self, links):
        """重設這一批的讀取狀態。"""
        self.ranks = {link: i for i, link in enumerate(links)}      # {連結: 貼上的順序}
        self.arrived = {}               # 讀到了，等下一秒處理：{連結: (任務清單, 失敗種類)}
        self.added, self.held = set(), set()    # 已經加入清單的連結；讀完整批再問的連結
        self.joined, self.listed = [], []       # 讀取途中加入的任務；讀取途中列出的、需要下載密碼的項目

    def on_arrived(self, link, tasks, kind):
        if self.analyzing and not self.quitting and kind in ("", "password"):
            self.arrived[link] = (tasks, kind)

    def asks_first(self):
        """整批讀完才能決定要不要加入：輸入下載密碼的，以及用手機流量時（要算出總共多大）。"""
        return bool(self.unlocking) or self.mode == "now" and self.metered()

    def add_ready(self, force=False):
        """把讀到的連結先加入清單，不用等整批讀完。需要詢問使用者的留到最後，這裡絕對不能跳出視窗。"""
        if self.quitting or not self.analyzing or not self.arrived or self.asks_first():
            return
        if not force and QApplication.activeModalWidget():      # 使用者正在回答別的問題，先不要動清單
            return
        ready, self.arrived = self.arrived, {}
        links = [x for x in self.ranks if x in ready and x in self.items and x not in self.added]
        locked = [x for x in links if ready[x][1]]
        plain = [x for x in links if not ready[x][1] and self.no_question(ready[x][0])]
        self.engine._free.clear()
        tasks = [t for x in plain for t in ready[x][0]]
        if any(self.shortage(tasks)[:2]):               # 放不下全部：逐一挑放得下的，其他的最後再問
            tasks, fit = [], []
            for x in plain:
                if not any(self.shortage([*tasks, *ready[x][0]])[:2]):
                    tasks += ready[x][0]; fit.append(x)
            plain = fit
        done = [*plain, *locked]
        self.held |= set(links) - set(done)
        if done:
            for link in done:
                if self.items[link]:
                    self.vault.archive[link] = self.items[link]
            self.listed += self.list_locked(locked, {x for x in locked if link_keys.get(x)})
            for t in tasks:
                t.memo = self.purpose
            if tasks:
                self.accept_tasks(tasks, asked=True)
                self.joined += tasks
                self.read_before[2] += len(tasks)
            self.added |= set(done)
            for link in done:
                link_keys.pop(link, None)
            if self.engine._save():                     # 清單確定存檔了，才能清除保留的連結
                for link in done:
                    del self.items[link]
                self.keep_reading()
            self.vault.save()
        self.show_scan()

    def no_question(self, tasks):
        """同一個連結的檔案可不可以直接加入，不用問使用者（磁碟空間另外檢查）。"""
        here = {t.id for t in self.engine.tasks}
        return (self.takes_all(tasks) and not self.twins(tasks) and not any(t.exists or t.id in here or t.id in self.engine.history for t in tasks)
                and not any(t.size >= 4 * GB and file_system(t.folder) in FAT for t in tasks))

    def list_locked(self, links, wrong):
        """把需要下載密碼的連結列在清單上；wrong：附的密碼不對。回傳新增的項目。"""
        folder, expiry = self.place
        new = [t for link in links if (t := self.engine.add_locked(link, folder, expiry, self.mode == "manual", self.start_at))]
        for t in new:
            t.memo = self.purpose
            if t.link in wrong:
                t.lock = "wrong"
        if links:
            self.arrange()
            self.engine.changed.emit()
        return new

    def scan(self, items):
        """在背景讀取連結；items：[(連結, 下載密碼)]。"""
        self.scanning = self.analyzing = True
        self.start_batch([link for link, _ in items])
        self.read_now = (0, 0, 0)
        self.show_scan()
        self.adding.start()
        folder, expiry = self.place
        self.engine.analyze(items, expiry, folder)

    def cancel_scan(self):
        """取消讀取，連同排隊中的。已經讀到、不用詢問的先加入清單。需要密碼的還列在清單上，之後可以再輸入。"""
        if self.quitting or not (self.analyzing or self.queue):
            return
        back = []
        if self.analyzing:
            self.add_ready(True)
            self.adding.stop()
            self.engine.cancel_analyze()
            self.scanning = self.analyzing = False
            back.append((self.items, self.draft))
            self.items, self.unlocking = {}, {}
        back += [(b["items"], b["draft"]) for b in self.queue]
        self.queue = []
        self.show_scan()
        for items, draft in back:
            if items:
                self.bring_back(items.items(), draft=draft)

    def bring_back(self, pairs, note="", draft=None):
        """沒有加入的連結放回新增視窗，連同儲存位置、用途等設定。視窗裡已經有設定不同的另一批時，先排隊，不混在一起。"""
        d, draft = self.ready_adder(), self.draft if draft is None else draft
        if d.pairs() and not same_draft(d.details(), draft):
            self.vault.drafts.append(batch(pairs, draft))
        else:
            if not d.pairs():
                d.restore(draft)
            d.add_pairs(pairs)
        self.items = {}
        self.keep_reading()
        d.remember()
        self.open_adder()
        self.tell_drafts(note)

    def enter_password(self):
        """輸入選取連結的下載密碼，正確就讀取檔案並開始下載。密碼不會存檔。"""
        busy = [t for b in ({"unlocking": self.unlocking}, *self.queue) for t in b["unlocking"].values()]
        locked = [t for t in self.selected() if t.lock and t not in busy]
        if not locked:
            return
        title = locked[0].name if len(locked) == 1 else tr("套用到選取的 {0} 個連結", len(locked))
        text = ask_secret(self, tr("下載密碼"), tr("{0}\n請輸入下載密碼：", title)).strip()
        if text:
            self.queue.append({"items": {}, "unlocking": {t.link: t for t in locked}, "place": (locked[0].folder, locked[0].expiry), "purpose": "", "mode": "now",
                               "start_at": None, "draft": "", "auto": False, "passwords": [(t.link, text) for t in locked]})
            self.next_batch()

    def on_unlocked(self, tasks, errors):
        waiting, self.unlocking = self.unlocking, {}
        for link, why, kind in errors:
            t = waiting[link]
            t.say(why)
            if kind == "password":
                t.lock = "wrong"
            elif kind == "gone":
                t.state, t.fail = FAIL, "連結已失效"
        if errors:
            QMessageBox.warning(self, tr("部分連結無法讀取"), "\n".join(tr("{0}\n　{1}", x, why) for x, why, _ in errors))
        for link, old in waiting.items():
            new = [t for t in tasks if t.link == link]
            if not new or old not in self.engine.tasks:         # 讀取時已經從清單移除
                continue
            for t in new:                       # 沿用加入時的資料夾、到期日與開始方式
                t.expiry, t.memo = old.expiry or t.expiry, old.memo
            self.engine.relocate(new, old.folder)
            self.mode = "later" if old.start_at else "manual" if old.held else "now"
            self.start_at = old.start_at
            folder = self.settings.value("folder")
            went = self.accept_tasks(new)
            if folder is not None:              # 解鎖的是以前加入的連結，不能改掉現在的預設資料夾
                self.settings.setValue("folder", folder)
            added = [t for t in self.engine.tasks if t in new]
            if added and old in self.engine.tasks:
                if self.settings.value("manual", False, bool):      # 自己排過順序：放回原本的位置
                    at = self.engine.tasks.index(old)
                    head = [t for t in self.engine.tasks[:at] if t not in added]
                    tail = [t for t in self.engine.tasks[at + 1:] if t not in added]
                    self.engine.tasks = head + added + tail
                self.engine.remove([old])
            elif went and old in self.engine.tasks:         # 全部都下載過而略過：這一列已經沒有用了
                self.engine.remove([old])
        self.engine.changed.emit()

    # ---------- 剪貼簿 ----------
    def on_clipboard(self):
        if self.settings.value("watch", True, bool) and not QGuiApplication.clipboard().ownsClipboard():
            self.read_clipboard()

    def read_clipboard(self, tries=4):
        """其他程式剛複製完時，Windows 剪貼簿可能還被占用而讀不到，稍後再試幾次。"""
        if self.quitting or not self.settings.value("watch", True, bool):
            return
        mime = QGuiApplication.clipboard().mimeData()
        formats = mime.formats() if mime else []
        if any(x in f for f in formats for x in CLIP_IGNORE):
            return                      # 密碼管理程式標示「不要監看」的內容
        text = mime.text() if mime and mime.hasText() else ""
        if text:
            self.on_copied(text)
        elif tries > 1 and (not formats or mime.hasText()):
            QTimer.singleShot(120, lambda: self.read_clipboard(tries - 1))

    def on_copied(self, text):
        if self.copies or blocker():            # 詢問視窗擋住時，新增視窗會按不動；照順序記下來，回答完再處理
            if not self.copies:
                QTimer.singleShot(200, self.after_question)
            self.copies = [*self.copies, text][-20:]
            return
        self.take_copy(text)

    def after_question(self):
        if self.quitting:
            return
        if blocker():
            QTimer.singleShot(200, self.after_question)
            return
        texts, self.copies = self.copies, []
        for text in texts:
            self.take_copy(text)

    def take_copy(self, text):
        text = text[:200000]                    # 後面也不可能是密碼
        if found := take_links(text):
            self.noise.add("link"); self.hear()
            if (new := self.new_only(found)) and self.can_auto(new):
                self.auto_add(new, len(found) - len(new))
            elif new:
                d = self.open_adder(activate=False)
                d.capture_links(new)
                self.tell_known(d, found, new)
                if self.why_ask:
                    d.explain({}, " ".join(x for x in (self.why_ask, d.past) if x))
            else:
                self.show_known([link for link, _ in found])
        elif self.adder and self.adder.capture_key(text):
            if self.adder.auto:
                self.toast.begin(self.toast.text, tr("已記住下載密碼。"))
        elif self.adder and self.settings.value("next_pw", True, bool):
            links = self.adder.capture_password(text)
            if links and self.adder.auto:       # 沒有視窗可以確認：同一批都用這個密碼，不對時會再試其他的
                if len(links) > 1:              # 只有一個時已經填好了
                    self.adder.apply_password(links, text)
                self.toast.begin(self.toast.text, tr("已把剛複製的文字當成解壓縮密碼。不對的話請按「修改」。"))
            elif len(links) > 1:
                QTimer.singleShot(0, lambda: self.ask_password(links, text))

    def tell_known(self, d, found, new):
        """在新增視窗說明：哪些連結沒有放進來、為什麼，以及哪些以前下載過。"""
        have = {link for link, _ in new}
        codes = {link.rsplit("/", 1)[-1] for link in have}
        old = [v[2] for k, v in self.engine.history.items() if k.split(":")[0] in codes]
        d.explain({link: (pw, "　".join(self.about_link(link).split("\n"))) for link, pw in found if link not in have},
                  tr("這裡面有以前下載過的檔案（{0:%Y-%m-%d} 完成）。", datetime.fromtimestamp(max(old))) if old else "")

    def about_link(self, link):
        """清單裡某個連結的名稱和狀態，兩行。"""
        ts = [t for t in self.engine.tasks if t.link == link]
        g = Group(link)
        g.tasks = g.whole = ts
        done = [self.engine.history[t.id][2] for t in ts if t.id in self.engine.history]
        row = f"{ts[0].name if len(ts) == 1 else g.name}\n" + tr("狀態：{0}", ts[0].status if len(ts) == 1 else g.status)
        if done and all(t.state == DONE for t in ts):
            row += tr("，{0:%Y-%m-%d %H:%M} 下載完成", datetime.fromtimestamp(max(done)))
        return row

    def show_known(self, links):
        """複製的連結都已經在清單裡：跳出提示說明，不搶走目前視窗的焦點。"""
        last, when = self.known_last
        if links == last and time.monotonic() - when < 2:
            return                          # 同一次複製，Windows 可能通知好幾次
        self.known_last = links, time.monotonic()
        if self.known_box:
            self.known_box.close()
        lines = [self.about_link(link) for link in links[:5]]
        if len(links) > 5:
            lines.append("…")
        self.known_box = box = QMessageBox(QMessageBox.Information, NAME, "", parent=self)
        box.setText(tr("這個連結已經在清單裡，沒有重複加入") if len(links) == 1 else tr("這 {0} 個連結都已經在清單裡，沒有重複加入", len(links)))
        box.setInformativeText("\n\n".join(lines))
        show = box.addButton(tr("在清單中顯示"), QMessageBox.ActionRole)
        again = box.addButton(tr("重新下載…"), QMessageBox.ActionRole)
        close = box.addButton(tr("關閉"), QMessageBox.RejectRole)
        for b in (show, again):
            b.setAutoDefault(False)
        box.setDefaultButton(close); box.setEscapeButton(close)
        show.clicked.connect(lambda: self.show_links(links))
        again.clicked.connect(lambda: self.add("\n".join(links)))

        def gone():
            if self.known_box is box:
                self.known_box = None
        box.finished.connect(gone)
        box.setAttribute(Qt.WA_DeleteOnClose); box.setAttribute(Qt.WA_ShowWithoutActivating)
        box.setWindowFlag(Qt.WindowStaysOnTopHint)
        box.setModal(False)
        box.show()

    def show_links(self, links):
        """把視窗帶到前面，並選取這些連結的任務。"""
        self.to_front()
        self.select_tasks([t for t in self.engine.tasks if t.link in links])

    def select_tasks(self, tasks):
        """切到看得到這些任務的分類，展開並選取。"""
        links = list(dict.fromkeys(t.link for t in tasks))
        self.find.clear(); self.find.hide()
        done = all(is_over(t) for t in tasks)
        self.tree.setCurrentItem(self.tree.topLevelItem([s for _, s, _ in self.FILTERS].index(DONE if done else None)))
        for link in links:
            self.model.closed.discard(link)
        self.model.refresh()
        self.view.clearSelection()
        pick, flags = self.view.selectionModel(), QItemSelectionModel.Select | QItemSelectionModel.Rows
        rows = [i for i, t in enumerate(self.model.rows) if t in tasks]
        for i in rows:
            pick.select(self.model.index(i, 0), flags)
        if rows:
            self.view.scrollTo(self.model.index(rows[0], 0))
        self.view.setFocus()

    def ask_password(self, links, text):
        if not self.adder or not self.adder.isVisible():
            return
        if QMessageBox.question(self.adder, tr("套用密碼"), tr("要把剛複製的文字當成這 {0} 個連結的解壓縮密碼嗎？", len(links))) == QMessageBox.Yes and self.adder.isVisible():
            self.adder.apply_password(links, text)

    # ---------- 關機與結束 ----------
    def save_all(self):
        queue_ok = self.engine._save()
        if self.adder:
            self.adder.remember()  # 將目前尚未送出的欄位也存入草稿
        vault_ok = self.vault.save()
        self.settings.sync()
        return queue_ok and vault_ok and self.settings.status() == QSettings.NoError

    @property
    def action(self):
        a = self.settings.value("off_action", "shutdown")
        return a if a in ACTIONS and system.allowed(a) else "shutdown"      # 換到不支援休眠的電腦時改為關機

    @property
    def action_word(self):
        return tr(ACTIONS[self.action])

    def off_clicked(self, on):
        n = sum(t.state == PAUSE and not t.start_at for t in self.engine.tasks)
        if on and n:
            QMessageBox.information(self, self.a_off.text(), tr("清單裡有 {0} 個暫停的任務。\n要先開始或移除這些任務，才會自動{1}。", n, self.action_word))

    def blocking(self):
        """還不能關機或睡眠的原因；可以時回傳空字串。"""
        ts = self.engine.tasks
        if self.scanning or self.queue or self.engine.leaving or any(t.state in (RUN, WAIT) or t.x in ("wait", "run") or t.haul in ("wait", "run") for t in ts):
            return tr("還有下載或解壓縮在進行")
        if self.adder and self.adder.auto:
            return tr("有連結正在倒數，還沒加入清單")
        if any(t.lock and t.state != FAIL for t in ts):
            return tr("有連結需要下載密碼")
        if any(t.state == PAUSE for t in ts):
            return tr("還有暫停或定時的任務")
        if any(t.x in ("hold", "parts") or t.x == "skip" and t.x_note not in ("exists", "unused") for t in ts):
            return tr("有壓縮檔還沒解開")
        if any(t.home for t in ts):
            return tr("有檔案還沒搬到儲存資料夾")
        if any(t.state == FAIL or t.x == "fail" for t in ts) and not self.settings.value("off_anyway", False, bool):
            return tr("有檔案下載或解壓縮失敗")
        return ""

    def countdown_off(self, seconds=60):
        self.to_front()
        box = QMessageBox(QMessageBox.Warning, tr("準備{0}", self.action_word), "", parent=self)
        box.setWindowFlag(Qt.WindowStaysOnTopHint)
        cancel = box.addButton(tr("取消{0}", self.action_word), QMessageBox.RejectRole)
        now = box.addButton(tr("立即{0}", self.action_word), QMessageBox.AcceptRole)
        box.setDefaultButton(cancel); box.setEscapeButton(cancel)
        end = time.monotonic() + seconds
        result, word = [], self.action_word

        def tick():
            left = int(end - time.monotonic() + 0.99)
            box.setText(tr("全部下載已結束，電腦將在 {0} 秒後{1}。", max(0, left), word))
            if self.blocking():             # 倒數途中加入新任務就停止倒數，等它完成再說
                result.append("busy")
            elif left <= 0:
                result.append("off")
            if result:
                timer.stop(); box.done(0)
        timer = QTimer(box, interval=200, timeout=tick)
        tick(); timer.start()
        if not result:
            box.exec()
        timer.stop()
        if "busy" in result:
            return
        self.a_off.setChecked(False)
        if "off" in result or box.clickedButton() is now:
            if why := self.blocking():          # 按「立即」的瞬間剛好有新任務
                self.notice(self.a_off.text(), tr("沒有{0}：{1}", word, why))
                return
            if not self.save_all():         # 存檔失敗不能關機或睡眠
                self.notice(self.a_off.text(), tr("資料尚未成功存檔，已取消電源動作。"))
                return
            if self.action == "shutdown":
                self.quitting = True
                self.close()
                self.power_off("shutdown")
            elif not self.power_off(self.action):
                self.notice(self.a_off.text(), tr("無法進入{0}，請確認 Windows 的電源設定", word))

    def quit(self):
        if busy := self.engine.working():
            return self.ask_quit(len(busy))
        self.quit_now()

    def ask_quit(self, n):
        """正在驗證或解壓縮，中斷就要從頭來，所以多一個「做完再結束」。"""
        self.to_front()
        box = QMessageBox(QMessageBox.Question, tr("結束程式"), tr("正在驗證或解壓縮，要做完再結束嗎？"), parent=self)
        box.setInformativeText(tr("現在結束的話，下次要從頭驗證或解壓縮。下載好的檔案都會保留，不用重新下載。") + "\n\n"
                               + tr("「做完再結束」：先停止下載，把目前的 {0} 個做完就自動結束。下次開啟後，下載會從中斷處繼續。", n))
        later = box.addButton(tr("做完再結束"), QMessageBox.AcceptRole); now = box.addButton(tr("馬上結束"), QMessageBox.DestructiveRole); cancel = box.addButton(tr("取消"), QMessageBox.RejectRole)
        box.setDefaultButton(later); box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is now:
            self.quitting = True
            self.close()
        elif box.clickedButton() is later:
            self.engine.wind_down(True)
            self.on_second()

    def last_lap(self):
        """每秒檢查：按了「做完再結束」，做完就關閉。"""
        if not self.engine.last_lap:
            return self.s_lap.clear()
        busy = self.engine.working()
        if not self.quitting and not busy and not any(t.busy for t in self.engine.tasks) and not blocker():
            self.quitting = True
            QTimer.singleShot(0, self.close)
        self.s_lap.setText(tr("做完目前的 {0} 個驗證或解壓縮就會自動結束　<a href=\"#\" style=\"color:{1}\">取消</a>", len(busy), color("blue")))

    def quit_now(self):
        if any(t.state == RUN for t in self.engine.tasks) and any(t.x == "run" for t in self.engine.tasks):
            q = tr("還有檔案正在下載和解壓縮，確定要結束嗎？\n下載：下次開啟後按「開始」，會從中斷處繼續。\n解壓縮：壓縮檔會保留，下次開啟後會從頭解壓縮。")
        elif any(t.state == RUN for t in self.engine.tasks):
            q = tr("還有檔案正在下載，確定要結束嗎？\n下次開啟後按「開始」，會從中斷處繼續。")
        elif any(t.x == "run" for t in self.engine.tasks):
            q = tr("正在解壓縮，確定要結束嗎？\n壓縮檔會保留，下次開啟後會重新解壓縮。")
        elif any(t.state == WAIT or t.start_at for t in self.engine.tasks):
            q = tr("還有等待或定時的任務，程式結束後不會執行，確定要結束嗎？\n定時的時間會保留；下次開啟時如果已經過了，會立即開始。")
        else:
            q = ""
        if q:
            self.to_front()
            if QMessageBox.question(self, tr("結束程式"), q) != QMessageBox.Yes:
                return
        self.quitting = True
        self.close()

    def end_session(self):
        """Windows 登出或關機：直接存檔結束，不要擋住系統。"""
        self.quitting = True
        if self.adder:
            self.adder.remember(); self.adder.save_size()
        self.vault.save()
        self.save_layout()
        self.settings.sync()
        self.engine.shutdown()

    def options(self, page=""):
        """page：unzip 直接打開「解壓縮」分頁。"""
        d = OptionsDialog(self, self.settings, self.vault)
        if page:
            d.show_advanced(True); d.tabs.setCurrentIndex(d.names.index(tr("解壓縮")))
        after = self.settings.value("x_after", "delete")
        before, was_auto = self.settings.value("lang", "auto"), self.settings.value("auto", False, bool)
        if run_beside(d) == QDialog.Accepted:
            d.save()
            if self.settings.value("lang", "auto") != before:
                QMessageBox.information(self, tr("語言（Language）"), tr("重新開啟程式後，會改用新的語言。\nRestart BeeGet to apply the new language."))
            if d.failed:
                QMessageBox.warning(self, tr("開機時自動啟動"), tr("無法變更開機自動啟動的設定，可能受到公司電腦的限制。"))
            if d.wiped or not d.save_pw.isChecked():
                self.vault.forget()
                if self.adder:
                    self.adder.forget_passwords()
            self.apply_options()
            if self.engine.unzip["after"] != after:         # 還沒回答就改了設定，照新的做
                self.settle_zips(self.engine.unzip["after"])
            if d.off_now.isChecked() != d.off_was:
                self.a_off.setChecked(d.off_now.isChecked()); self.off_clicked(self.a_off.isChecked())
            self.unzip_skipped()
            if self.adder:
                self.adder.use_defaults()
                self.adder.offer()
            self.vault.save()
            self.next_disk = 0
            self.on_second()
            if after == "keep" and self.settings.value("x_after") != "keep":        # 只對之後的有效，所以問一下以前留下的
                self.engine.ask(self.engine.spent, lambda got: isinstance(got, tuple) and got[0] and self.ask_spent(*got, old=True))
            if not self.auto_on() and self.toast.isVisible():
                if self.adder and self.adder.auto:
                    self.auto_ended()
                self.toast.stop()
            if d.auto.isChecked() and d.watch.isChecked() and not was_auto and not self.toast.isVisible():
                self.toast.sample()
        elif d.reset:
            self.reset_options()
        d.deleteLater()

    # 恢復預設值時保留的：不是選項，或記錄「舊版的設定已經換過」
    KEEP = {"draft", "folders", "quota_until", "columns_merged", "columns_dates", "add_slim", "naming_title", "old_checked", "purposes_off"}

    def reset_options(self):
        """所有選項、欄寬、視窗大小和工具列按鈕回到預設值；清單、紀錄和密碼不動。"""
        s = self.settings
        before = s.value("lang", "auto")
        for key in s.allKeys():
            if key not in self.KEEP:
                s.remove(key)
        for c, *_ in self.extras.values():
            c.setChecked(False)
        self.extras["stats"][0].setChecked(True)            # 預設有「統計」
        self.pick_buttons()
        if os.name == "nt" and system.startup_command():
            system.set_startup(False)
        self.default_sizes(); self.reset_columns(); self.show_details(False)
        self.apply_options()
        self.sort_by(5); self.tell_sort(); self.model.refresh()
        if self.adder:
            self.adder.use_folder(default_folder()); self.adder.use_defaults(); self.adder.offer()
        self.next_disk = 0
        self.on_second()
        log.event("options reset")
        self.statusBar().showMessage(tr("已恢復預設值"), 20000)
        if before != "auto":
            QMessageBox.information(self, tr("語言（Language）"), tr("重新開啟程式後，會改用新的語言。\nRestart BeeGet to apply the new language."))

    def show_settings(self):
        """在檔案總管選取 settings.ini。Microsoft Store 版 Python 會把檔案轉存到別處，所以要換成實際路徑。"""
        self.save_layout()                  # 確保檔案已經建立
        self.settings.sync()
        path = os.path.realpath(self.settings.fileName())
        if not os.path.isfile(path) or not reveal(path):
            QMessageBox.warning(self, tr("開啟設定檔位置"), tr("無法開啟或寫入設定檔：\n{0}", path))

    def apply_options(self):
        s = self.settings
        limits["password"] = max(8, min(256, s.value("pw_max", 128, int)))
        self.model.grouped = s.value("group", True, bool)
        self.arrange()
        self.use_theme()
        self.jobs.setValue(s.value("jobs", 3, int))
        self.engine.set_jobs(self.jobs.value())
        self.apply_speed()
        self.engine.naming = s.value("naming", "title")
        self.tell_empty()
        self.a_off.setText(tr("完成後{0}", self.action_word)); self.extras["off"][0].setText(self.a_off.text())
        self.fit_bar()
        self.a_off.setToolTip(tr("全部下載和解壓縮成功後讓電腦{0}，執行前會倒數 60 秒。只對這一次有效", self.action_word))
        self.engine.max_retry = s.value("retry", 5, int)
        self.engine.reserve = max(1, s.value("reserve", 1, int)) * GB
        self.vault.persist = s.value("save_pw", True, bool)
        self.limit.blockSignals(True)
        self.limit.setValue(s.value("limit", 0.0, float))
        self.limit.blockSignals(False)
        self.engine.fast = (s.value("fast_dir", "") or default_fast()) if s.value("fast", False, bool) else ""
        self.engine.unzip = {
            "flat": s.value("x_where", "beside") == "same",
            "on": s.value("unzip", True, bool), "tool": s.value("tool", "") or extractor.find_tool(),
            "ask": not s.value("x_delete_ok", False, bool), "scope": s.value("x_scope", "all"), "after": s.value("x_after", "delete"), "clash": s.value("x_clash", "rename"),
            "level": s.value("x_level", "normal"), "rest": s.value("x_rest", 0, int),
            "folder": s.value("x_folder", "") if s.value("x_where", "beside") == "fixed" else ""}
        self.formats = None
        self.engine.forget_checks()             # 常用密碼或解壓縮的設定可能改了

    def tell_empty(self):
        """清單空白時的提示；關閉自動偵測時，複製連結不會有反應，說法不同。"""
        watch = self.settings.value("watch", True, bool)
        self.e_title.setText(tr("複製 transfer.it 連結就會開始") if watch else tr("還沒有下載任務"))
        auto = watch and self.settings.value("auto", False, bool)
        self.e_hint.setText(tr("螢幕中間會倒數後自動加入。也可以按 Ctrl+V，或把連結拖進來") if auto else tr("會自動跳出新增視窗。也可以按 Ctrl+V，或把連結拖進來") if watch else
                            tr("複製 transfer.it 連結後按 Ctrl+V，或把連結拖進來"))

    def password_not_saved(self):
        """密碼沒有存成功：每次開啟程式只提醒一次。"""
        if not self.warned_save:
            self.warned_save = True
            QTimer.singleShot(0, lambda: self.tell(tr("密碼無法存檔"), tr("連結和解壓縮密碼沒有存到磁碟，關閉程式後會消失。\n請確認程式資料夾可以寫入，而且磁碟還有空間。")))

    def history_not_saved(self):
        """下載紀錄沒有存成功：每次開啟程式只提醒一次。原本的檔案沒有動。"""
        if not self.warned_history and not self.quitting:
            self.warned_history = True
            QTimer.singleShot(0, lambda: self.quitting or self.tell(tr("下載紀錄無法存檔"), tr("最近的下載紀錄沒有存到磁碟，原本的紀錄還在。\n請確認程式資料夾可以寫入，而且磁碟還有空間。")))

    def tell(self, title, text):
        """不擋住操作的提示窗。"""
        box = QMessageBox(QMessageBox.Warning, title, text, QMessageBox.Close, self)
        box.button(QMessageBox.Close).setText(tr("關閉"))
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.setModal(False)
        box.show()

    def tell_problems(self):
        """啟動時讀取資料遇到的問題。"""
        if self.engine.load_problem:
            self.tell(tr("下載清單"), self.engine.load_problem)
            self.engine.load_problem = ""
        if self.vault.unreadable:
            self.vault.unreadable = False
            self.tell(tr("密碼"), tr("儲存的密碼無法解開，可能是從別台電腦或別的 Windows 帳號複製過來的，請重新輸入。"))

    def passwords_for(self, t):
        own = [self.vault.unzip.get(t.id), self.vault.archive.get(t.link)]
        return [p for p in own if p], [*message_passwords(t.message), *self.vault.common]

    def quick_limit(self, value):
        self.settings.setValue("limit", value)
        self.apply_speed()

    def slowed(self):
        """下載現在有沒有放慢：分時段、有人用電腦，或從右下角選單限速一小時。"""
        return self.quick == "slow" or self.slow_now() or self.busy_now and self.settings.value("busy_slow", False, bool)

    def slow_now(self):
        s = self.settings
        return s.value("slow", False, bool) and in_window(QTime.currentTime().toString("HH:mm"), s.value("s_start", "08:00"),
                                                         s.value("s_end", "23:00"))

    def in_use(self, idle):
        """有人正在用這台電腦。判斷不出來時當成沒有。"""
        return idle is not None and idle < away_minutes(self.settings) * 60

    def check_use(self):
        """有人用電腦時放慢下載、暫停解壓縮。每秒執行一次；兩個選項都沒開就不檢查。"""
        s = self.settings
        slow, stop = s.value("busy_slow", False, bool), s.value("busy_unzip", False, bool)
        idle = system.idle_seconds() if slow or stop else None
        self.busy_now = self.in_use(idle)
        self.busy_strip.update_for(idle, slow, stop, any(t.state == RUN for t in self.engine.tasks), any(t.x in ("run", "wait") or t.checking for t in self.engine.tasks))
        self.engine.pause_extract(stop and self.busy_now)

    def apply_speed(self):
        """總速度上限；在分時段限速的時間內，取兩者較低的。"""
        rates = [self.settings.value("limit", 0.0, float)]
        if self.slow_now():
            rates.append(self.settings.value("slow_limit", 5.0, float))
        if self.busy_now and self.settings.value("busy_slow", False, bool):
            rates.append(self.settings.value("busy_rate", 5.0, float))
        if self.quick == "slow":
            rates.append(5.0)
        rate = int(min((x for x in rates if x > 0), default=0) * 1024**2)
        if rate != self.engine.limit.rate:
            self.engine.limit.set_rate(rate)

    def to_front(self):
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.show(); self.raise_(); self.activateWindow()

    def check_finished(self):
        """佇列從有工作變成沒有工作時通知一次；手動暫停不算。還在讀取連結時不算結束，等讀完再說。"""
        tasks = self.engine.tasks
        active = any(t.state in (RUN, WAIT) or t.x in ("wait", "run") or t.haul in ("wait", "run") for t in tasks)
        worked, self.engine.worked = self.was_active or self.engine.worked, False      # 一秒內就完成的也算
        if worked and not active and (self.scanning or self.queue):
            self.was_active = self.finish_late = True
            return
        late, self.finish_late = self.finish_late and not active, False
        paused = any(t.state == PAUSE for t in tasks)
        if worked and not active and paused and self.a_off.isChecked():
            self.last_notice = tr("沒有{0}：{1}", self.action_word, self.blocking())
            self.statusBar().showMessage(self.last_notice, 60000)
            if self.tray:
                self.pop(tr("沒有{0}", self.action_word), self.blocking())
        elif worked and not active and not paused and (tasks or late and self.cleared):     # 等讀取時，下載好的可能已經自動移除
            bad = sum(t.state == FAIL or t.x == "fail" for t in tasks)
            text = tr("{0} 個檔案已完成", self.cleared + sum(t.state == DONE and t.x != 'fail' for t in tasks))
            self.cleared = 0
            text = self.with_purposes(text) + (tr("，{0} 個失敗", bad) if bad else "")
            why = self.blocking() if self.a_off.isChecked() else ""
            if why:
                text += tr("。沒有{0}：{1}", self.action_word, why)
                self.statusBar().showMessage(tr("沒有{0}：{1}", self.action_word, why), 60000)
            if self.settings.value("notify", True, bool):
                QApplication.alert(self)
                if self.tray:
                    self.pop(tr("下載結束"), text, self.show_result)
            self.last_notice = text
            self.noise.add("all")
            if self.a_off.isChecked() and not why:
                QTimer.singleShot(0, self.countdown_off)
        if not active and not self.engine.tasks:
            self.cleared = 0                # 剩下的任務被手動移除時，不要把數量帶到下一輪
        self.was_active = active

    def with_purposes(self, text):
        """通知加上這一輪完成的檔案用途，不用打開程式就知道是哪些。"""
        since, self.round_at = self.round_at, int(time.time()) + 1
        rows = sorted((r for r in self.engine.history.values() if r[2] >= since and len(r) > 4 and r[4]), key=lambda r: r[2])
        used = list(dict.fromkeys(str(r[4]) for r in rows))
        if not used:
            return text
        return tr("{0}（{1}）", text, tr("、").join(used[:3]) + (tr("等") if len(used) > 3 else ""))

    def on_analyzed(self, tasks, errors):
        if self.quitting or not self.analyzing:
            return
        self.add_ready(True)            # 最後一秒讀到的
        self.adding.stop()
        self.analyzing = False
        self.read_before[0] += len(self.ranks); self.read_before[1] += len(tasks)
        tasks = [t for t in tasks if t.link not in self.added]
        errors = [e for e in errors if e[0] not in self.added]
        self.show_scan()
        # 選檔與警告對話框會運行巢狀事件迴圈；處理完成前禁止另一批覆寫 self.items。
        try:
            self._consume_analysis(tasks, errors)
        finally:
            self.scanning = False
            QTimer.singleShot(0, self.next_batch)

    def _consume_analysis(self, tasks, errors):
        if self.unlocking:
            return self.on_unlocked(tasks, errors)
        bad = {link: kind for link, _, kind in errors}
        locked = [link for link, kind in bad.items() if kind == "password"]
        for link, pw in self.items.items():
            if pw and (link in locked or any(t.link == link for t in tasks)):
                self.vault.archive[link] = pw
        again = [(link, pw) for link, pw in self.items.items() if bad.get(link) == "retry"]
        wrong = {link for link in locked if link_keys.get(link)}        # 文字裡寫的下載密碼不對
        for link in self.items:
            if bad.get(link) != "retry":
                link_keys.pop(link, None)
        self.vault.save()
        if rest := [e for e in errors if e[2] != "password"]:
            text = "\n".join(tr("{0}\n　{1}", x, why) for x, why, _ in rest)
            self.tell(tr("部分連結無法讀取"), text) if self.auto else QMessageBox.warning(self, tr("部分連結無法讀取"), text)
        for t in tasks:
            t.memo = self.purpose
        links, note, both = {t.link for t in tasks}, "", [*self.joined, *tasks]
        if tasks and not self.accept_tasks(tasks):
            again += [(link, pw) for link, pw in self.items.items() if link in links]
            note = tr("沒有加入清單，連結還在這裡。不需要的話，按「取消」清除")
        elif both and self.auto:
            t, n = both[0], len({t.link for t in both})
            self.notice(tr("已自動加入"), tr("{0}（{1} 個檔案）", with_memo(group_title(t) if n == 1 else tr("{0} 個連結", n), t.memo), len(both)))
        new = self.list_locked(locked, wrong)
        if tasks and not note:
            self.read_before[2] += len(tasks)
        if new := [t for t in [*self.listed, *new] if t in self.engine.tasks]:
            self.select_tasks(new)
        if n := len(new) or len(locked):
            self.statusBar().showMessage(tr("有 {0} 個連結需要下載密碼，請按清單上的「輸入密碼」", n), 60000)
        # 任務可能已進入記憶體，但尚未寫到 tasks.json；先落盤才可清除 reading。
        if not self.engine._save():
            again = list(self.items.items())
            note = tr("下載清單無法存檔，已保留連結草稿，請確認磁碟和資料夾權限。")
        if again:                           # 帶回新增視窗，稍後再試
            self.bring_back(again, note)
            return
        self.items = {}
        self.keep_reading()
        if self.adder and self.adder.pairs():
            self.adder.remember()           # 讀取時又加入的另一批
        else:
            self.settings.remove("draft")
            self.vault.save()

    def takes_all(self, tasks):
        """不用問要下載哪些檔案。"""
        return len(tasks) < 2 or self.auto or self.engine.one_set(tasks) or not self.settings.value("pick", True, bool)

    def choose(self, tasks):
        """讓使用者勾選檔案；取消則回傳空清單。"""
        if self.takes_all(tasks):
            return tasks
        d = PickDialog(self, tasks, self.shortage, self.engine.reserve)
        ok = run_beside(d) == QDialog.Accepted
        out = d.chosen() if ok else []
        if ok and d.always.isChecked():
            self.settings.setValue("pick", False)
        d.deleteLater()
        return out

    def still_there(self, t):
        """以前下載過的檔案（或解開後的資料夾）現在還在不在。"""
        if t.exists:
            return True
        row = self.engine.history.get(t.id, [])
        if len(row) > 3 and there(row[3]):
            return True
        return any(o.id == t.id and (there(o.path) or o.x_dir and there(o.x_dir)) for o in self.engine.tasks)

    def duplicates(self, tasks):
        """處理下載過的檔案。壓縮檔可能解完就刪了，所以也要看下載紀錄。"""
        here = {t.id for t in self.engine.tasks}
        old = [t for t in tasks if t.exists or t.id in here or t.id in self.engine.history]
        if not old:
            return tasks
        gone = [t for t in old if not self.still_there(t)]
        mode = self.settings.value("dup", "ask")
        if self.auto and mode == "ask":         # 沒有下載紀錄但磁碟上有同名檔案：驗證內容，正確就不用重新下載
            mode = "skip"
        if mode == "ask":
            box = QMessageBox(QMessageBox.Question, tr("下載過的檔案"), "", parent=self)
            box.setText(tr("有 {0} 個檔案以前下載過，要重新下載嗎？", len(old)) if not gone else
                        tr("有 {0} 個檔案以前下載過，其中 {1} 個現在找不到了，要重新下載嗎？", len(old), len(gone)))
            rows = [t.name + (tr("（找不到檔案）") if t in gone else "") for t in [*gone, *(t for t in old if t not in gone)]]
            box.setInformativeText("\n".join(rows[:8]) + ("\n…" if len(rows) > 8 else "")
                                   + tr("\n\n選「略過」時，沒有下載紀錄的同名檔案會先驗證內容，不正確才重新下載。"))
            skip = box.addButton(tr("略過這些"), QMessageBox.AcceptRole)
            missing = box.addButton(tr("只下載找不到的"), QMessageBox.ActionRole) if gone and len(gone) < len(old) else None
            again = box.addButton(tr("重新下載"), QMessageBox.ActionRole)
            cancel = box.addButton(tr("取消"), QMessageBox.RejectRole)
            for b in (missing, again):
                if b:
                    b.setAutoDefault(False)
            box.setDefaultButton(skip); box.setEscapeButton(cancel)
            box.exec()
            if box.clickedButton() is cancel:
                return None
            if missing is not None and box.clickedButton() is missing:
                tasks = [t for t in tasks if t not in old or t in gone]
                mode, old = "again", gone
            else:
                mode = "again" if box.clickedButton() is again else "skip"
        if mode == "skip":
            rest = [t for t in tasks if t not in old or t.exists and t.id not in here
                    and t.id not in self.engine.history]    # 來路不明的同名檔案，交給下載流程驗證
            if not rest and self.settings.value("dup", "ask") == "skip":
                self.statusBar().showMessage(tr("{0} 個檔案以前下載過，已略過", len(old))
                                             + (tr("，其中 {0} 個現在找不到了", len(gone)) if gone else ""), 15000)
            return rest
        links, used = {t.link for t in old}, {str(t.path).lower() for t in self.engine.tasks}
        for link in links:              # 同一個連結整批換到新資料夾，分割檔才不會被拆開
            batch = [t for t in tasks if t.link == link]
            if any(there(t.path) or str(t.path).lower() in used for t in batch):
                self.engine.allocate(batch)
            for t in batch:
                t.look_at_disk()
        return tasks

    def twins(self, tasks):
        """和清單或下載紀錄裡的檔名、大小都相同，但來自不同連結的，可能是同一個檔案。分割檔要整套都相同才算。"""
        key = lambda name, size: (str(name).lower(), size)
        seen = {}
        for t in self.engine.tasks:
            if not t.lock:
                seen.setdefault(key(t.name, t.size), set()).add(t.xh)
        for k, row in self.engine.history.items():
            seen.setdefault(key(row[0], row[1]), set()).add(k.split(":")[0])
        out = []
        for g in self.engine.groups([t for t in tasks if t.size >= TWIN_SIZE and t.id not in self.engine.history]):
            if all(seen.get(key(t.name, t.size), set()) - {t.xh} for t in g):
                out += g
            for t in g:                             # 同一批裡的兩個連結也比對
                seen.setdefault(key(t.name, t.size), set()).add(t.xh)
        return out

    def skip_twins(self, tasks):
        """可能重複的先問；取消時回傳 None。"""
        same = self.twins(tasks)
        if not same:
            return tasks
        if self.auto:
            self.to_front()
        box = QMessageBox(QMessageBox.Question, tr("可能重複的檔案"), tr("有 {0} 個檔案（{1}）和已經有的檔名、大小都相同，但連結不同。要略過嗎？", len(same), human(sum(t.size for t in same))), parent=self)
        box.setInformativeText("\n".join(t.name for t in same[:8]) + ("\n…" if len(same) > 8 else ""))
        skip = box.addButton(tr("略過這些"), QMessageBox.AcceptRole); keep = box.addButton(tr("仍要下載"), QMessageBox.ActionRole); cancel = box.addButton(tr("取消"), QMessageBox.RejectRole)
        keep.setAutoDefault(False); box.setDefaultButton(skip); box.setEscapeButton(cancel)
        box.exec()
        hit = box.clickedButton()
        return None if hit is cancel else tasks if hit is keep else [t for t in tasks if t not in same]

    def accept_tasks(self, tasks, asked=False):
        """確認後加入清單。使用者按了取消時回傳 False，連結要還給他。asked：已經檢查過，不用再詢問。"""
        busy = {t.id for t in self.engine.tasks if t.state != DONE}
        tasks = [t for t in tasks if t.id not in busy]
        if not tasks:
            self.statusBar().showMessage(tr("這些檔案都已經在清單裡了"), 8000)
            return True
        for step in (self.separate,) if asked else (self.choose, self.duplicates, self.skip_twins, self.separate, self.check_big, self.check_space, self.check_metered):
            tasks = step(tasks)
            if not tasks:                       # 略過所有下載過的檔案，不算取消
                return step in (self.duplicates, self.skip_twins) and tasks is not None
        for t in tasks:                     # 先排好順序再開始，先到期的才會先下載
            at, rank = len(self.engine.tasks), self.ranks.get(t.link, -1)
            while at and self.ranks.get(self.engine.tasks[at - 1].link, -1) > rank:     # 同一批的照貼上的順序，不管哪個先讀完
                at -= 1
            self.engine.tasks.insert(at, t)
        self.settle(tasks)
        if self.mode == "later":
            for t in tasks:
                t.start_at = self.start_at
        for t in tasks:
            t.warned = urgency(t)           # 剛加入時使用者已經看到到期日，不用馬上提醒
        self.engine.admit(tasks, self.mode == "now")
        self.on_second()
        self.model.refresh()
        if not (asked and self.joined) and not any(self.model.shows(t) for t in tasks):   # 同一批只切換一次；停在別的分類或正在搜尋時，要看得到剛加入的
            self.select_tasks(tasks)
        return True

    def separate(self, tasks):
        """不同連結可能有相同的檔案路徑（資料夾只用標題或不建立時）：後加入的整批換到新資料夾。"""
        used = {str(t.path).lower() for t in self.engine.tasks}
        for link in dict.fromkeys(t.link for t in tasks):
            batch = [t for t in tasks if t.link == link]
            if any(blocked(t.path) or str(t.path).lower() in used or any(str(p).lower() in used for p in t.path.parents) for t in batch):
                self.engine.allocate(batch, used)
                for t in batch:
                    t.look_at_disk()
            used |= {str(t.path).lower() for t in batch}
        return tasks

    def shortage(self, tasks):
        """(下載還差多少, 含解壓縮還差多少, 說明文字)"""
        down = full = 0
        keep = self.engine.reserve
        lines = []
        for folder, free, d, f in self.engine.space_plan(tasks):
            if d + keep - free > 0 or f + keep - free > 0:
                lines.append(tr("{0}　可用 {1}（保留 {3} GB），下載需要 {2}", Path(folder).anchor, human(free), human(d), keep // GB)
                             + (tr("，連同解壓縮約 {0}", human(f)) if f > d else ""))
            down = max(down, d + keep - free if d else 0)
            full = max(full, f + keep - free if f else 0)
        return max(0, down), max(0, full), "\n".join(lines)

    def check_space(self, tasks):
        """空間不足就警告；回傳使用者決定要加入的任務。"""
        while True:
            self.engine._free.clear()
            down, full, detail = self.shortage(tasks)
            if not full:
                self.settings.setValue("folder", tasks[0].folder)
                return tasks
            if self.auto:
                self.to_front()
            box = QMessageBox(QMessageBox.Warning, tr("磁碟空間"), "", parent=self)
            fit = go = None
            other = box.addButton(tr("換資料夾…"), QMessageBox.AcceptRole)
            if down:
                box.setText(tr("磁碟空間不足，下載還差 {0}", human(down)))
                fit = box.addButton(tr("只加入放得下的"), QMessageBox.ActionRole)
                fit.setAutoDefault(False)
                chosen = []
                for g in sorted(self.engine.groups(tasks), key=lambda g: g[0].order):   # 分割檔整組一起
                    if not self.shortage([*chosen, *g])[0]:
                        chosen += g
                fit.setEnabled(bool(chosen))
            else:
                box.setText(tr("夠下載，但解壓縮時可能還差約 {0}", human(full)))
                go = box.addButton(tr("仍要加入"), QMessageBox.ActionRole)
                go.setAutoDefault(False)
                detail += tr("\n\n解開後的大小是估算的。空間真的不夠時，會保留壓縮檔並等待，清出空間後自動繼續。")
                if self.engine.unzip["after"] != "delete":
                    detail += tr("\n在「選項」設定解壓縮成功後直接刪除壓縮檔，可以減少需要的空間。")
            cancel = box.addButton(tr("取消"), QMessageBox.RejectRole)
            box.setInformativeText(detail)
            box.setDefaultButton(other); box.setEscapeButton(cancel)
            box.exec()
            hit = box.clickedButton()
            if fit is not None and hit is fit:
                return chosen
            if go is not None and hit is go:
                return tasks
            if hit is not other:
                return []
            d = QFileDialog.getExistingDirectory(self, tr("選擇其他資料夾"), tasks[0].folder)
            if d:
                self.engine.relocate(tasks, os.path.normpath(d)); keep_folder(self.settings, os.path.normpath(d))
                self.separate(tasks)        # 新的資料夾裡也可能有同名的任務
                tasks = self.check_big(tasks)
                if not tasks:
                    return []

    def check_big(self, tasks):
        """FAT32 磁碟放不下 4 GB 以上的單一檔案：下載前就提醒，不用等到最後才失敗。"""
        while True:
            big = [t for t in tasks if t.size >= 4 * GB and file_system(t.folder) in FAT]
            if not big:
                return tasks
            if self.auto:
                self.to_front()
            box = QMessageBox(QMessageBox.Warning, tr("磁碟格式"), tr("這個磁碟放不下 4 GB 以上的檔案"), parent=self)
            box.setInformativeText(tr("{0} 是 FAT32 格式，單一檔案最大 4 GB。以下檔案會失敗：\n\n{1}\n\n請改存到其他磁碟，或把隨身碟改成 exFAT 或 NTFS 格式（格式化會清除裡面的資料）。",
                                      Path(big[0].folder).anchor, "\n".join(f"{t.name}　{human(t.size)}" for t in big[:6]) + ("\n…" if len(big) > 6 else "")))
            other = box.addButton(tr("換資料夾…"), QMessageBox.AcceptRole)
            rest = [t for t in tasks if t not in big]
            skip = box.addButton(tr("略過這些"), QMessageBox.ActionRole)
            skip.setAutoDefault(False); skip.setEnabled(bool(rest))
            cancel = box.addButton(tr("取消"), QMessageBox.RejectRole)
            box.setDefaultButton(other); box.setEscapeButton(cancel)
            box.exec()
            if box.clickedButton() is skip:
                return rest
            if box.clickedButton() is not other:
                return []
            if d := QFileDialog.getExistingDirectory(self, tr("選擇其他資料夾"), tasks[0].folder):
                self.engine.relocate(tasks, os.path.normpath(d)); keep_folder(self.settings, os.path.normpath(d))
                self.separate(tasks)

    def check_metered(self, tasks):
        """用手機熱點時，大檔案先問過再下載。定時的到時候網路可能不同，開始後才提醒。"""
        size = sum(t.size for t in tasks)
        if self.mode != "now" or size < METERED_ASK or not self.metered():
            return tasks
        if self.auto:
            self.to_front()
        box = QMessageBox(QMessageBox.Question, tr("正在使用手機流量"), tr("這批檔案共 {0}，要用手機流量下載嗎？", human(size)), parent=self)
        box.setInformativeText(tr("目前是手機熱點或計量付費網路。選「先不下載」會加入清單，之後選取檔案按「開始」就能下載。"))
        later = box.addButton(tr("先不下載"), QMessageBox.AcceptRole)
        go = box.addButton(tr("仍要下載"), QMessageBox.ActionRole); go.setAutoDefault(False)
        cancel = box.addButton(tr("取消"), QMessageBox.RejectRole)
        box.setDefaultButton(later); box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is go:
            self.metered_told = True            # 已經問過，不用再通知
        elif box.clickedButton() is later:
            self.mode = "manual"
        else:
            return []
        return tasks

    # ---------- 連結狀態與診斷 ----------
    def check_links(self):
        n = self.engine.check_links(self.targets())
        if n:
            self.quiet = False
            self.checks = n
            self.check_strip.begin(n)
            self.refresh()

    def on_links_checked(self, results):
        kinds = [k for k, _ in results.values()]
        gone, unknown = kinds.count("gone"), kinds.count("unknown")
        if self.quiet:
            self.quiet = False
            if gone:
                self.notice(tr("連結已失效"), tr("清單裡有 {0} 個連結已失效，請寄件人重新提供", gone))
            return
        self.check_strip.hide()
        if not results:
            return
        cut = self.checks - len(results)
        text = tr("有效 {0} 個", kinds.count('ok')) + (tr("，已失效 {0} 個", gone) if gone else "") + (tr("，無法確認 {0} 個", unknown) if unknown else "")
        info = (tr("已取消，還有 {0} 個沒有檢查。\n", cut) if cut > 0 else "") + (tr("已失效的任務已標示為失敗，請寄件人重新提供連結。\n") if gone else "") + (
            tr("無法確認的可能是網路或網站暫時有問題，請稍後再試。") if unknown else "")
        box = QMessageBox(QMessageBox.Warning if gone else QMessageBox.Information, tr("檢查連結狀態"), text, parent=self)
        box.setInformativeText(info.strip())
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.open()

    def diagnostics(self):
        """去識別化的診斷資訊：不含連結、檔名、路徑、密碼。"""
        e, s = self.engine, self.settings
        tool = extractor.resolve_tool(e.unzip["tool"])
        count = {}
        for t in e.tasks:
            count[t.state] = count.get(t.state, 0) + 1
        return "\n".join([
            tr("{0} {1} 診斷資訊（不含連結、檔名、路徑與密碼）", NAME, VERSION), *client.versions(),
            tr("打包版本：{0}", tr("是") if getattr(sys, 'frozen', False) else tr("否")),
            tr("同時下載 {0}，重試 {1}，限速 {2}，下載時段 {3}，解壓縮程式 {4}", e.jobs, e.max_retry, tr("有") if e.limit.rate else tr("無"), tr("有") if s.value('window', False, bool) else tr("無"), tool[1] if tool else tr("無")),
            tr("偵測連結 {0}，直接下載 {1}，螢幕 {2} 個", *(tr("有") if s.value(k, v, bool) else tr("無") for k, v in (("watch", True), ("auto", False))), len(QGuiApplication.screens())),
            tr("任務：") + (tr("，").join(f"{tr(k)} {v}" for k, v in count.items()) or tr("無")), "", tr("最近的錯誤："), e.client.journal.text(), "", tr("紀錄檔："), log.tail() or tr("無")])

    def show_log_file(self):
        if not log.folder or not reveal(os.path.realpath(log.folder / "beeget.log")):
            QMessageBox.information(self, tr("開啟紀錄檔位置"), tr("目前沒有紀錄檔。"))

    def crashed(self):
        """發生沒有處理到的錯誤：程式通常還能繼續，提醒使用者可以回報。"""
        self.statusBar().showMessage(tr("發生未預期的錯誤，已經記錄。可以從「說明」選單複製診斷資訊回報"), 60000)

    def copy_diagnostics(self):
        QGuiApplication.clipboard().setText(self.diagnostics())
        self.statusBar().showMessage(tr("已複製診斷資訊，可以直接貼到回報內容"), 8000)

    def on_site_changed(self):
        """每次開啟程式只提醒一次；不擋住其他操作。"""
        if self.changed_box:
            return
        self.changed_box = box = QMessageBox(QMessageBox.Warning, tr("網站可能改版了"), tr("transfer.it 的回應和預期不同"), parent=self)
        box.setInformativeText(tr("可能是 transfer.it 改版，請更新 {0}。\n如果你在公司或公共網路，也可能是網路攔截了連線，可以換個網路再試。\n\n診斷資訊不含連結、檔名、路徑與密碼，可以附在回報裡。", NAME))
        copy = box.addButton(tr("複製診斷資訊"), QMessageBox.ActionRole)
        copy.clicked.connect(self.copy_diagnostics)
        if updates.REPO:
            box.addButton(tr("檢查新版本"), QMessageBox.ActionRole).clicked.connect(lambda: self.check_news(True))
        box.addButton(tr("關閉"), QMessageBox.RejectRole)
        box.setModal(False)
        box.show()

    # ---------- 新版本 ----------
    def auto_news(self):
        """每天最多自動檢查一次。"""
        s = self.settings
        if updates.REPO and s.value("news", True, bool) and time.time() - s.value("news_at", 0.0, float) > 86400:
            s.setValue("news_at", time.time())
            self.check_news(False)

    def check_news(self, asked):
        if self.asking_news:
            return
        self.asking_news = True

        def work():
            try:
                found = updates.newer(VERSION)
            except Exception:
                found = "error"
            try:
                self.news.emit(found, asked)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()

    def on_news(self, found, asked):
        self.asking_news = False
        if self.quitting:                       # 結束程式之後才查到，視窗已經不在了
            return
        if found in ("", "error"):
            if asked:
                QMessageBox.information(self, tr("檢查新版本"), tr("目前無法連上 GitHub，請稍後再試。") if found else tr("已經是最新版本（{0}）", VERSION))
            return
        if not asked and self.settings.value("news_told", "") == found:     # 同一個版本只主動提醒一次
            return
        self.settings.setValue("news_told", found)
        box = QMessageBox(QMessageBox.Information, tr("有新版本"), tr("{0} {1} 已經推出，你使用的是 {2}", NAME, found, VERSION), parent=self)
        box.setInformativeText(tr("更新時清單、密碼和設定都會保留。"))
        box.addButton(tr("開啟下載網頁"), QMessageBox.AcceptRole).clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(updates.WEB + "/releases/latest")))
        box.addButton(tr("以後再說"), QMessageBox.RejectRole)
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.setModal(False)
        box.show()

    # ---------- 解壓縮 ----------
    def unzip_now(self):
        self.engine.x_ended = 0.0               # 使用者要求立即解壓縮，不用等休息結束
        self.engine.extract([t for t in self.selected() if t.state == DONE])

    def hide_room(self, _=""):
        self.room_seen = True
        self.s_room.setText("")

    def ask_passwords(self, tasks, sound=False):
        """打開提醒視窗；已經開著就加進去。sound：程式自己發現的，視窗剛跳出來時響一次。"""
        d = self.pw_box = self.pw_box or PasswordDialog(self)
        shown = d.isVisible()
        d.add(tasks)
        if d.rows and not shown:
            if sound:
                self.noise.add("fail"); self.hear()
            else:
                d.setAttribute(Qt.WA_ShowWithoutActivating, False)
            d.adjustSize(); d.show(); d.raise_()
            d.setAttribute(Qt.WA_ShowWithoutActivating, True)
            if not sound:
                d.activateWindow(); next(iter(d.rows.values()))[2].setFocus()

    def show_passwords(self):
        """每秒執行：全螢幕看影片，或有別的詢問視窗時先不跳，結束後才跳。"""
        if self.pw_wait and not blocker() and not system.full_screen():
            tasks, self.pw_wait = [t for t in self.pw_wait if t.alarm and not t.pw_told and t in self.engine.tasks], []
            if tasks:
                self.ask_passwords(tasks, True)
        if self.pw_box and self.pw_box.isVisible():
            self.pw_box.tidy()

    def new_password(self, t, text):
        """已經確認正確的密碼：整套分割檔都用它，等著的馬上解壓縮。"""
        for o in self.engine.group_of(t):
            self.vault.unzip[o.id] = text
            o.pw_bad, o.pw_told = "ok", False
        self.vault.save()
        t.say(tr("已更新解壓縮密碼，檢查正確"))
        if t.state == DONE and t.x == "fail":
            self.engine.extract([t])
        self.refresh(); self.engine.changed.emit()

    def on_bad_password(self, t):
        if not t.pw_told:
            self.pw_wait.append(t); QTimer.singleShot(0, self, self.show_passwords)
        self.notice(tr("解壓縮密碼不對") if t.pw_bad == "wrong" else tr("需要解壓縮密碼"), tr("「{0}」還在下載，現在就可以先換好密碼", t.name) if t.state != DONE else t.name)

    def fix_password(self):
        """先驗證時發現密碼不對的：選取它們並輸入。"""
        bad = [t for t in self.engine.tasks if t.alarm]
        if bad:
            self.ask_passwords(bad)

    def unzip_password(self, sel=None):
        sel = [t for t in sel or self.selected() if extractor.volume_of(t.name)]
        if not sel:
            return
        text = ask_secret(self, tr("解壓縮密碼"), tr("{0}\n請輸入解壓縮密碼：", sel[0].name))
        if text:
            for t in sel:
                for o in self.engine.group_of(t):
                    self.vault.unzip[o.id] = text
                    o.pw_bad, o.pw_told = "", False     # 重新驗證
            self.vault.save()
            self.engine.extract([t for t in sel if t.state == DONE])

    def remove(self):
        sel = self.selected()
        part = [t for t in sel if t.state != DONE and there(t.part)]
        running = any(t.state == RUN or t.x == "run" for t in sel)
        purge = False
        if part or running:
            box = QMessageBox(QMessageBox.Question, tr("移除任務"), tr("要移除選取的 {0} 個任務嗎？", len(sel)), parent=self)
            keep = box.addButton(tr("只移除"), QMessageBox.AcceptRole)
            wipe = box.addButton(tr("移除並刪除暫存檔"), QMessageBox.DestructiveRole) if part else None
            cancel = box.addButton(tr("取消"), QMessageBox.RejectRole)
            box.setInformativeText(tr("已完成的檔案不會刪除。") + (
                tr("\n有 {0} 個未完成的暫存檔，共 {1}。保留的話，之後重新加入可以接著下載。", len(part), human(sum(t.done for t in part))) if part else ""))
            box.setDefaultButton(keep); box.setEscapeButton(cancel)
            box.exec()
            if box.clickedButton() is cancel:
                return
            purge = wipe is not None and box.clickedButton() is wipe
        self.take_off(sel, purge)

    def take_off(self, tasks, purge=False, trashed=()):
        """移除任務，並記住原本的位置，可以復原最近一次。trashed 的檔案已經丟進資源回收筒，復原清單沒有意義。"""
        if not tasks:
            return
        gone = set(tasks)
        self.removed = [(i, t) for i, t in enumerate(self.engine.tasks) if t in gone and t not in trashed]
        self.undo_until = time.monotonic() + UNDO_FOR
        text = tr("已移除 {0} 個任務", len(gone)) + (tr("，{0} 個檔案在資源回收筒", len(trashed)) if trashed else "")
        self.s_undo.setText(f'{text}　<a href="#" style="color:{color("blue")}">{tr("復原")}</a>' if self.removed else text)
        self.show_tips()
        self.engine.remove(tasks, purge)

    def undo(self):
        places, self.removed = self.removed, []
        self.s_undo.clear()
        if places:
            n = self.engine.restore(places)
            self.arrange()
            self.engine.changed.emit()
            self.statusBar().showMessage(tr("已復原 {0} 個任務", n), 8000)

    def show_guide(self):
        if self.guide is None:
            self.guide = GuideDialog(self)
        self.guide.show(); self.guide.raise_(); self.guide.activateWindow()

    def show_history(self, tab=1, words=""):
        """tab：0 是統計，1 是下載紀錄；words 是先填好的搜尋字。"""
        d = HistoryDialog(self, self.engine, tab)
        if words:
            d.find.setText(words); d.fill_now()
        run_beside(d)
        d.deleteLater()

    def arrange(self):
        """分組顯示時，同連結的檔案要排在一起，下載順序才會和畫面一致。"""
        self.engine.tasks = [t for u in units(self.engine.tasks, self.model.grouped) for t in u]

    # 排序：清單由上到下就是下載順序。檔名、大小、到期日會一直套用，新增的也照這個排；
    # 其他欄位的內容隨時在變，只在按的時候排一次。自己移動過順序（manual）之後就不再重排。
    STEADY = (0, 1, 5)

    def rule(self):
        """目前一直套用的排序 (欄, 是否由大到小)；自己排過順序時是 None。"""
        if self.settings.value("manual", False, bool):
            return None
        m = re.fullmatch(r"([015])(-?)", str(self.settings.value("sort", "5")))
        return (int(m[1]), bool(m[2])) if m else (5, False)

    @staticmethod
    def sort_key(tasks, c):
        """一組檔案在第 c 欄的大小；None 表示沒有資料，排在最後。"""
        size, done, speed = (sum(getattr(t, k) for t in tasks) for k in ("size", "done", "speed"))
        if c == 0:
            text = tasks[0].name if len(tasks) == 1 else group_title(tasks[0])
            return [(0, int(x), "") if x.isdecimal() else (1, 0, x) for x in re.findall(r"\d+|\D+", text.lower())]     # part2 排在 part10 前面
        if c == 5:
            return min(t.order for t in tasks)
        if c == 7:                              # 「已完成」的完成時間
            return max((t.ended for t in tasks if t.ended), default=None)
        if c == 6:
            rank = [FAIL, RUN, WAIT, PAUSE, DONE]
            return min(0 if t.x == "fail" else rank.index(t.state) for t in tasks)
        return {1: size, 2: done / size if size else 0, 3: speed or None, 4: (size - done) / speed if speed else None}[c]

    def sort_by(self, c, down=False):
        def ordered(items, key):
            have = [(k, x) for x in items if (k := key(x)) is not None]
            return [x for _, x in sorted(have, key=lambda p: p[0], reverse=down)] + [x for x in items if key(x) is None]
        us = [ordered(u, lambda t: self.sort_key([t], c)) for u in units(self.engine.tasks, self.model.grouped)]
        self.engine.tasks = [t for u in ordered(us, lambda u: self.sort_key(u, c)) for t in u]

    def by_expiry(self):
        """照目前的規則重排；預設是到期日，先到期的在前面。"""
        self.sort_by(*(self.rule() or (5, False)))
        self.tell_sort()

    def tell_sort(self):
        """標題上的箭頭：目前依哪一欄排序。自己排過順序就沒有箭頭。"""
        self.model.sorted = self.rule() or (-1, False)
        self.model.headerDataChanged.emit(Qt.Horizontal, 0, len(TaskModel.HEAD) - 1)
        self.place_fold()

    def sort_column(self, c):
        """按欄位標題：由小到大，再按一次由大到小。下載順序跟著改變。「已完成」和搜尋時只改變顯示的順序。"""
        if self.model.state == DONE:
            self.model.over = c, not self.model.over[1] if c == self.model.over[0] else c == 5
            self.model.refresh()
            return self.tell_sort()
        if self.model.words:
            self.model.peek = c, self.model.peek == (c, False)
            self.model.refresh(); self.tell_sort()
            return self.statusBar().showMessage(tr("已依「{0}」排序；搜尋時只改變顯示，不影響下載順序", tr(TaskModel.HEAD[c])), 8000)
        last = self.rule() if c in self.STEADY else self.sorted
        down = last == (c, False)
        self.sorted = c, down
        steady = c in self.STEADY
        self.settings.setValue("manual", not steady)
        if steady:
            self.settings.setValue("sort", f"{c}{'-' if down else ''}")
        self.sort_by(c, down)
        self.tell_sort()
        self.engine.changed.emit()
        self.statusBar().showMessage(tr("已依「{0}」排序，下載順序也跟著改變", tr(TaskModel.HEAD[c])) + ("" if steady else tr("（只排這一次）")), 8000)

    def settle(self, new):
        """排好剛加入的檔案。自己移動過順序時，原有的順序不變，先到期的仍會插到還沒到期的前面。"""
        rest = [t for t in self.engine.tasks if t not in new]
        if all(t.state == DONE for t in rest):          # 沒有未完成的檔案，之前移動的順序不用再維持
            self.settings.setValue("manual", False)
        if self.rule():
            return self.by_expiry()
        us = units(self.engine.tasks, self.model.grouped)
        for u in [u for u in us if all(t in new for t in u)]:
            now, due = us.index(u), self.sort_key(u, 5) + 60        # 差不到一分鐘的當成一樣，留在加入時的位置
            at = next((i for i, o in enumerate(us[:now]) if (left := [t for t in o if t.state != DONE]) and self.sort_key(left, 5) > due), now)
            us.insert(at, us.pop(now))
        self.engine.tasks = [t for u in us for t in u]
        self.tell_sort()

    def move(self, step):
        """和畫面上看得到的上一個或下一個交換，篩選時也一樣。選到整組就整組移動。"""
        sel = set(self.selected())

        def swap(rows, seen, chosen):
            pairs = list(zip(seen, seen[1:]))
            for a, b in pairs if step < 0 else reversed(pairs):
                here, other = (b, a) if step < 0 else (a, b)
                if chosen(rows[here]) and not chosen(rows[other]):
                    rows[here], rows[other] = rows[other], rows[here]

        def visible(u):
            return [t for t in u if self.model.shows(t)]
        us = units(self.engine.tasks, self.model.grouped)
        for u in us:
            if not sel.issuperset(visible(u)):      # 只選了組內的一部分：在組內移動
                swap(u, [i for i, t in enumerate(u) if t in visible(u)], lambda t: t in sel)
        swap(us, [i for i, u in enumerate(us) if visible(u)], lambda u: sel.issuperset(visible(u)))
        self.set_order([t for u in us for t in u])

    def move_end(self, front):
        """移到最前面或最後面。只選了組內的一部分時，組內先排好，整組再一起移動。"""
        sel = set(self.selected())
        us = units(self.engine.tasks, self.model.grouped)
        for u in us:
            u.sort(key=lambda t: (t in sel) != front)
        hit, rest = [u for u in us if sel & set(u)], [u for u in us if not sel & set(u)]
        self.set_order([t for u in (hit + rest if front else rest + hit) for t in u])
        rows = [i for i, t in enumerate(self.model.rows) if t in sel]
        if rows:
            self.view.scrollTo(self.model.index(rows[0], 0))

    def drop_rows(self, row):
        """拖曳排序：把選取的任務移到第 row 列之前。"""
        if self.model.state == DONE:
            return self.statusBar().showMessage(tr("「已完成」依欄位排序，不能拖曳。按標題可以改變順序"), 8000)
        if self.model.peek:
            return self.statusBar().showMessage(tr("搜尋時依欄位排序，不能拖曳。結束搜尋後再移動"), 8000)
        chosen = set(self.selected())
        for u in units(self.engine.tasks, self.model.grouped):      # 整組移動時，沒有列出來的已完成檔案也跟著走
            seen = [t for t in u if self.model.shows(t)]
            if seen and chosen.issuperset(seen):
                chosen.update(u)
        after = [x for r in self.model.rows[row:] for x in (r.whole if isinstance(r, Group) else [r]) if x not in chosen]
        rest = [t for t in self.engine.tasks if t not in chosen]
        i = rest.index(after[0]) if after else len(rest)
        self.set_order(rest[:i] + [t for t in self.engine.tasks if t in chosen] + rest[i:])

    def set_order(self, tasks):
        self.engine.tasks = tasks
        self.arrange()
        if self.rule():
            self.statusBar().showMessage(tr("已改成您排的順序。按「{0}」標題可以恢復先到期的先下載", tr(TaskModel.HEAD[5])), 15000)
        self.settings.setValue("manual", True)      # 之後不再重排；新增的只插到比它晚到期的前面
        self.tell_sort()
        self.engine.changed.emit()

    def sort(self):
        self.settings.setValue("manual", False); self.settings.setValue("sort", "5")
        self.by_expiry()
        self.engine.changed.emit()

    def edit_memo(self):
        sel = self.selected()
        if not sel:
            return
        text = ask_purpose(self, tr("{0}\n用途（清空就會移除）：", sel[0].name if len(sel) == 1 else tr("套用到選取的 {0} 個檔案", len(sel))),
                           sel[0].memo, self.engine)
        if text is not None:
            self.set_memo(sel, text)

    def set_memo(self, tasks, text):
        for t in tasks:
            t.memo = text                       # 需要下載密碼的還沒有檔案代碼，直接改
        self.engine.set_purpose([t.id for t in tasks if not t.lock], text)

    def edit_expiry(self):
        sel = self.selected()
        if not sel:
            return
        d = QDialog(self); d.setWindowTitle(tr("修改到期日"))
        lay = QVBoxLayout(d); lay.setContentsMargins(18, 16, 18, 16); lay.setSpacing(12)
        lay.addWidget(QLabel(sel[0].name if len(sel) == 1 else tr("套用到選取的 {0} 個檔案", len(sel)), textFormat=Qt.PlainText))
        e = QDateTimeEdit(calendarPopup=True); e.setDisplayFormat("yyyy-MM-dd HH:mm")
        e.setDateTime(QDateTime.fromSecsSinceEpoch(int(sel[0].expiry or time.time() + 7 * 86400)))
        lay.addWidget(e)
        bb = QDialogButtonBox()
        ok = bb.addButton(tr("確定"), QDialogButtonBox.AcceptRole); ok.setDefault(True)
        unknown = bb.addButton(tr("設為未知"), QDialogButtonBox.ResetRole)
        bb.addButton(tr("取消"), QDialogButtonBox.RejectRole)
        bb.accepted.connect(d.accept); bb.rejected.connect(d.reject); unknown.clicked.connect(lambda: d.done(2))
        lay.addWidget(bb)
        r = run_beside(d)
        if r:
            for t in sel:
                t.expiry = None if r == 2 else e.dateTime().toSecsSinceEpoch()
                t.warned = urgency(t)
            if not self.settings.value("manual", False, bool):
                self.by_expiry()
            self.engine.changed.emit()

    def open_file(self):
        t = self.selected()[0]
        path = t.path if there(t.path) else Path(t.x_dir) if t.x_dir and there(t.x_dir) else None
        if path is None:
            QMessageBox.information(self, tr("開啟檔案"), tr("找不到這個檔案，可能已經移動或刪除。"))
            return
        kind = path.suffix.lower()
        if kind in (*extractor.RISKY, *extractor.MACRO) and not path.is_dir():
            # 有些磁碟格式不支援「來自網路」標記，Windows 和 Office 不一定會警告，所以自己問
            q = tr("「{0}」可能包含巨集，巨集可以執行程式，可能傷害電腦。\n只有確定來源可靠時才開啟，而且不要隨便按「啟用內容」。要開啟嗎？", path.name) if kind in extractor.MACRO else tr("「{0}」會執行程式或指令，可能傷害電腦。\n只有確定來源可靠，而且已經掃毒時才開啟。要開啟嗎？", path.name)
            if QMessageBox.warning(self, tr("開啟檔案"), q, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.information(self, tr("開啟檔案"), tr("Windows 沒有可以開啟這種檔案的程式。"))

    def own_output(self, t, sel):
        """t 解壓縮出來、可以整個刪除的資料夾或檔案；可能含有其他東西的一律不算。"""
        if not t.x_own or not t.x_dir or t.x != "ok" or not there(t.x_dir):
            return None
        out = Path(os.path.abspath(t.x_dir))
        if out == out.parent:                   # 磁碟機的根目錄，絕對不能刪
            return None
        inside = lambda p: out == p or out in p.parents
        keep = [Path(os.path.abspath(p)) for p in (t.folder, t.path.parent, self.engine.unzip["folder"], self.settings.value("folder", default_folder()), Path.home()) if p]
        others = [o for o in self.engine.tasks if o not in sel]
        if any(inside(p) for p in keep) or any(inside(Path(os.path.abspath(p))) for o in others for p in (o.path, o.x_dir) if p):
            return None
        return out

    def erase(self):
        """從清單移除，檔案移到資源回收筒。"""
        sel = self.selected()
        files = [t for t in sel if t.state == DONE and there(t.path)]
        outs = list(dict.fromkeys(p for t in sel if (p := self.own_output(t, sel))))
        part = [t for t in sel if t.state != DONE and there(t.part)]
        if not files and not outs and not part:
            return self.remove()
        box = QMessageBox(QMessageBox.Warning, tr("移除並刪除檔案"), tr("要移除選取的 {0} 個任務，並刪除檔案嗎？", len(sel)), parent=self)
        info = []
        if files:
            info.append(tr("{0} 個已下載的檔案，共 {1}，會移到資源回收筒。", len(files), human(sum(t.size for t in files))))
        if part:
            info.append(tr("{0} 個未完成的暫存檔會直接刪除。", len(part)))
        box.setInformativeText("\n".join(info))
        also = None
        if outs:
            also = QCheckBox(tr("解壓縮出來的 {0} 個項目也一起移到資源回收筒", len(outs)))
            also.setToolTip("\n".join(str(p) for p in outs[:10]))
            box.setCheckBox(also)
        go = box.addButton(tr("移除並刪除"), QMessageBox.DestructiveRole)
        cancel = box.addButton(tr("取消"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel); box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is not go:
            return
        # 對話框開著的時候可能下載完成，或開始解壓縮，所以重新確認
        bad, stay = [], {t for t in sel if t.x == "run" or t.haul == "run"}
        bad += [f"{t.name}　{tr('正在解壓縮') if t.x == 'run' else tr('正在搬到儲存資料夾')}" for t in stay]
        sel = [t for t in sel if t in self.engine.tasks]
        files = [t for t in sel if t.state == DONE and there(t.path) and t not in stay]
        outs = [p for p in outs if any(self.own_output(t, sel) == p for t in sel if t not in stay)]
        trashed = set()
        for t in files:
            try:
                trash(t.path)
                trashed.add(t)
            except OSError as e:
                bad.append(f"{t.name}　{e.strerror or e}")
                stay.add(t)
        for p in outs if also and also.isChecked() else []:
            try:
                trash(p)
            except OSError as e:
                bad.append(f"{p.name}　{e.strerror or e}")
        for t in files:                         # 這個連結的資料夾空了就一起收掉；不是空的，系統不會刪
            p = t.path.parent
            while t not in stay and p != Path(t.folder) and Path(t.folder) in p.parents:
                try:
                    p.rmdir()
                except OSError:
                    break
                p = p.parent
        self.engine._free.clear()
        self.take_off([t for t in sel if t not in stay], True, trashed)
        if bad:
            QMessageBox.warning(self, tr("移除並刪除檔案"), tr("有 {0} 個項目沒有刪除，可能正在使用，或磁碟沒有資源回收筒：\n\n{1}", len(bad), "\n".join(bad[:8])))

    def clear_spent(self):
        """把已經解壓縮成功的壓縮檔移到資源回收筒；清單和解開的檔案都保留。"""
        self.a_spent.setEnabled(False)
        self.statusBar().showMessage(tr("正在檢查已解壓縮的壓縮檔…"))

        def then(found):
            self.a_spent.setEnabled(True)
            self.statusBar().clearMessage()
            self.ask_spent(*(found if isinstance(found, tuple) else ([], 0)))
        self.engine.ask(self.engine.spent, then)        # 檔案多、硬碟又忙的時候要一段時間

    def clear_left(self):
        """列出不在清單裡的 .part，由使用者勾選後移到資源回收筒。"""
        s, keep = self.settings, [t for _, t in self.removed]
        folders = {s.value("folder", default_folder()), s.value("fast_dir", ""), *recent_folders(s), *(t.folder for t in self.engine.tasks)}
        self.a_left.setEnabled(False)
        self.statusBar().showMessage(tr("正在尋找沒有用的暫存檔…"))

        def then(found):
            self.a_left.setEnabled(True)
            self.statusBar().clearMessage()
            if not isinstance(found, list) or not found:
                return QMessageBox.information(self, tr("清理沒有用的暫存檔"), tr("沒有找到。目前的暫存檔都還在清單裡，會繼續下載。"))
            d = LeftoverDialog(self, found)
            if run_beside(d) == QDialog.Accepted and (picked := d.picked()):
                self.drop_left([p for p, _ in picked])
            d.deleteLater()
        self.engine.ask(lambda: self.engine.leftovers(folders, keep), then)

    def drop_left(self, paths):
        used = {os.path.normcase(str(t.part)) for t in self.engine.tasks if not t.lock}         # 視窗開著的時候可能又加回清單
        paths = [p for p in paths if os.path.normcase(str(p)) not in used]
        self.statusBar().showMessage(tr("正在移到資源回收筒…"))

        def work():
            bad = []
            for p in paths:
                try:
                    trash(p)
                except OSError as e:
                    bad.append(f"{p.name}　{e.strerror or e}")
            return bad

        def done(bad):
            self.engine._free.clear()
            bad = bad if isinstance(bad, list) else [str(bad)]
            self.statusBar().showMessage(tr("已把 {0} 個暫存檔移到資源回收筒", len(paths) - len(bad)), 10000)
            if bad:
                QMessageBox.warning(self, tr("清理沒有用的暫存檔"), tr("有 {0} 個項目沒有刪除，可能正在使用，或磁碟沒有資源回收筒：\n\n{1}", len(bad), "\n".join(bad[:8])))
        self.engine.ask(work, done)

    def ask_spent(self, ts, unsure, old=False):
        """old：剛把設定改成不保留，順便問以前留下的。"""
        note = tr("另外 {0} 個無法確認是否都解開了，會保留。", unsure) if unsure else ""
        if not ts:
            return QMessageBox.information(self, tr("刪除已解壓縮的壓縮檔"), tr("目前沒有可以刪除的壓縮檔。") + ("\n" + note if note else ""))
        box = QMessageBox(QMessageBox.Question, tr("刪除已解壓縮的壓縮檔"), tr("之前還有 {0} 個已解壓縮的壓縮檔（{1}），要一起移到資源回收筒嗎？" if old else "要把 {0} 個已解壓縮的壓縮檔（{1}）移到資源回收筒嗎？", len(ts), human(sum(t.size for t in ts))), parent=self)
        box.setInformativeText("\n".join([tr("解開的檔案和清單都會保留。清空資源回收筒後才會釋放空間。"), *([note] if note else []), "", *(t.name for t in ts[:6]), *(["…"] if len(ts) > 6 else [])]))
        go = box.addButton(tr("移到資源回收筒"), QMessageBox.AcceptRole); cancel = box.addButton(tr("不用") if old else tr("取消"), QMessageBox.RejectRole)
        box.setDefaultButton(cancel); box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is not go:
            return
        self.a_spent.setEnabled(False)
        self.statusBar().showMessage(tr("正在移到資源回收筒…"))

        def work():
            bad, ok = {}, set(self.engine.spent()[0])       # 視窗開著的時候可能有變動，重新確認
            ts[:] = [t for t in ts if t in ok]
            for t in ts:
                try:
                    trash(t.path)
                except OSError as e:
                    bad[t] = e.strerror or str(e)
            return bad

        def done(bad):
            self.a_spent.setEnabled(True)
            self.engine._free.clear()
            if isinstance(bad, Exception):
                self.statusBar().clearMessage()
                return QMessageBox.warning(self, tr("刪除已解壓縮的壓縮檔"), str(bad))
            for t in ts:
                if t not in bad:
                    t.say(tr("壓縮檔已移到資源回收筒"))
            self.engine.changed.emit()
            self.statusBar().showMessage(tr("已把 {0} 個壓縮檔移到資源回收筒", len(ts) - len(bad)), 10000)
            if bad:
                QMessageBox.warning(self, tr("刪除已解壓縮的壓縮檔"), tr("有 {0} 個項目沒有刪除，可能正在使用，或磁碟沒有資源回收筒：\n\n{1}", len(bad), "\n".join(f"{t.name}　{e}" for t, e in list(bad.items())[:8])))
        self.engine.ask(work, done)

    def ask_delete(self):
        """每秒執行：第一次要直接刪除壓縮檔前先問。全螢幕看影片，或有別的詢問視窗時先不跳。"""
        ts = self.engine.doubtful()
        if self.zip_box and self.zip_box.isVisible():
            return self.zip_box.fill(ts)
        if not self.zip_new or not ts or blocker() or system.full_screen():
            return
        self.zip_new = False
        d = self.zip_box = self.zip_box or DeleteDialog(self)
        d.fill(ts); d.adjustSize(); d.show(); d.raise_()

    def on_doubt(self):
        self.zip_new = True

    def choose_after(self, how):
        """使用者在詢問視窗選的：記住，以後不再問。"""
        self.settings.setValue("x_delete_ok", True); self.settings.setValue("x_after", how)
        self.apply_options()
        self.settle_zips(how)

    def settle_zips(self, how):
        """處理等使用者決定的壓縮檔：delete、recycle 或 keep。"""
        ts = self.engine.doubtful()
        if self.zip_box:
            self.zip_box.hide()
        for t in ts:
            t.x_note = ""
        if not ts or how == "keep":
            return

        def work():
            bad = {}
            for t in ts:
                try:
                    if t.x_dir and not there(t.x_dir):
                        raise OSError(tr("找不到解開的檔案"))
                    os.remove(long_path(t.path)) if how == "delete" else trash(t.path)
                except OSError as e:
                    bad[t] = e.strerror or str(e)
            return bad

        def done(bad):
            self.engine._free.clear()
            if isinstance(bad, Exception):
                bad = dict.fromkeys(ts, str(bad))
            for t in ts:
                t.say(tr("壓縮檔沒有刪除：{0}", bad[t]) if t in bad else tr("已刪除壓縮檔") if how == "delete" else tr("壓縮檔已移到資源回收筒"))
            self.engine.changed.emit()
            self.statusBar().showMessage(tr("有 {0} 個壓縮檔沒有刪除，原因在詳細資訊", len(bad)) if bad else tr("已處理 {0} 個壓縮檔", len(ts)), 10000)
        self.engine.ask(work, done)

    def import_links(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("從文字檔匯入連結"), "", tr("文字檔 (*.txt *.csv *.md);;所有檔案 (*)"))
        if not path:
            return
        try:
            found = read_links(read_text(path))
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, tr("匯入連結"), tr("無法讀取這個檔案：{0}", e))
            return
        if not found:
            QMessageBox.information(self, tr("匯入連結"), tr("這個檔案裡沒有 transfer.it 連結。"))
            return
        new = self.new_only(found)
        have = {t.link: t for t in self.engine.tasks}
        late = {link: pw for link, pw in found if pw and link in have and not self.passwords_for(have[link])[0]}      # 已經在清單裡、還沒有密碼的，補上密碼
        if late:
            self.vault.archive.update(late); self.vault.save(); self.engine.forget_checks()
            self.statusBar().showMessage(tr("已替清單裡的 {0} 個連結補上解壓縮密碼", len(late)), 20000)
        d = self.open_adder()
        d.add_pairs(new)
        self.tell_known(d, found, new)

    def export_links(self):
        """匯出選取的（沒有選取就是全部）任務的連結。"""
        by = {}
        for t in self.targets():
            by.setdefault(t.link, []).append(t)
        pw = {link: next((p for t in ts for p in self.passwords_for(t)[0]), "") for link, ts in by.items()}
        box = QMessageBox(QMessageBox.Question, tr("匯出連結"), tr("要匯出 {0} 個連結嗎？", len(by)), parent=self)
        box.setInformativeText(tr("會存成文字檔，可以在另一台電腦用「從文字檔匯入連結」加入。拿到檔案的人都能下載這些內容。"))
        also = QCheckBox(tr("包含解壓縮密碼（沒有加密，任何人都看得到）"))
        also.setChecked(True)
        if any(pw.values()):
            box.setCheckBox(also)
        go = box.addButton(tr("匯出…"), QMessageBox.AcceptRole)
        cancel = box.addButton(tr("取消"), QMessageBox.RejectRole)
        box.setDefaultButton(go); box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is not go:
            return
        lines = [tr("# BeeGet 匯出的連結，{0:%Y-%m-%d}。# 開頭的是說明，匯入時會略過", datetime.now())]
        for link, ts in by.items():
            about = " ".join(with_memo(group_title(ts[0]) if not ts[0].lock else "", next((t.memo for t in ts if t.memo), "")).split())
            lines += ["", f"# {about}" if about else "#", link]
            if also.isChecked() and pw[link]:
                lines.append(tr("解壓縮密碼：{0}", pw[link]))
        self.save_text(tr("BeeGet 連結") + f"_{date.today()}.txt", tr("文字檔 (*.txt)"), "\n".join(lines) + "\n")

    def save_text(self, name, kind, text, parent=None):
        """選擇位置並存檔。加上 BOM，記事本和 Excel 才不會變成亂碼。"""
        start = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        path, _ = QFileDialog.getSaveFileName(parent or self, tr("儲存"), os.path.join(start, name), kind)
        if not path:
            return False
        try:
            Path(path).write_text(text, encoding="utf-8-sig", newline="\r\n")
        except OSError as e:
            QMessageBox.warning(parent or self, tr("儲存"), tr("無法寫入檔案：{0}", e.strerror or e))
            return False
        reveal(Path(path))
        return True

    def open_folder(self):
        """選取的檔案在檔案總管中標示出來；已解壓縮的開啟解開後的資料夾。"""
        sel = self.selected()
        if not sel:
            path = Path(self.settings.value("folder", default_folder()))
        elif sel[0].x_dir and there(sel[0].x_dir):
            path = Path(sel[0].x_dir)
        else:
            path = sel[0].path if there(sel[0].path) or sel[0].path.parent.is_dir() else Path(sel[0].folder)
        if path.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        elif not reveal(path):
            QMessageBox.information(self, app_title(), tr("資料夾還不存在：\n{0}", path))

    def copy_link(self):
        QGuiApplication.clipboard().setText("\n".join(dict.fromkeys(t.link for t in self.selected())))

    def cancel_schedule(self):
        """取消選取任務的定時；沒選就全部取消。"""
        for t in self.targets():
            if t.start_at:
                t.start_at, t.held = None, True
                t.say(tr("已取消定時開始"))
        self.engine.changed.emit()
        self.on_second()

    def menu(self, pos):
        if self.selected():
            self.row_menu().exec(self.view.viewport().mapToGlobal(pos))

    def row_menu(self):
        """清單的右鍵選單。"""
        m = QMenu(self)
        m.addActions([self.a_start, self.a_now, self.a_pause, self.a_again]); m.addSeparator()
        m.addActions([self.a_del, self.a_erase]); m.addSeparator()
        m.addAction(self.a_key); m.addSeparator()        # 一直顯示，不需要密碼時是灰色，才找得到
        m.addActions([self.a_memo, self.a_exp, self.a_unplan])
        order = m.addMenu(tr("順序"))
        order.addActions([self.a_top, self.a_up, self.a_down, self.a_bottom]); order.addSeparator()
        order.addActions([self.a_sort, self.a_fold, self.a_unfold]); m.addSeparator()
        m.addActions([self.a_unzip, self.a_unzip_pw, self.a_stop_x]); m.addSeparator()
        m.addActions([self.a_run, self.a_open, self.a_check, self.a_web, self.a_copy, self.a_name])
        return m

    # ---------- 重新下載 ----------
    def again(self):
        """重新下載選取的檔案，先確認舊檔案怎麼處理。"""
        if tasks := [t for t in self.selected() if self.engine.can_again(t)]:
            self.run_again(AgainDialog(self, tasks))

    def again_records(self, keys, parent):
        """從下載紀錄重新下載；還在清單裡的直接用那一個。回傳有沒有開始。"""
        here = {t.id: t for t in self.engine.tasks}
        tasks = [here[k] for k in keys if k in here and self.engine.can_again(here[k])]
        records = [(k, self.engine.history[k]) for k in keys if k not in here and k in self.engine.history]
        if not tasks and not records:
            QMessageBox.information(parent, tr("重新下載"), tr("這些檔案已經在下載清單裡，正在下載或等待中。"))
            return False
        return self.run_again(AgainDialog(self, tasks, records))

    def run_again(self, d):
        if not run_beside(d):
            return False
        tasks, fresh = d.result_tasks()
        here = {t.id for t in self.engine.tasks}
        fresh = [t for t in fresh if t.id not in here]      # 確認的時候可能已經從別處加入
        for t in fresh:                                     # 先當成已完成的放進清單，再和其他的一樣重新下載
            t.state, t.done, t.exists = DONE, t.size, False
        if fresh:
            self.engine.tasks += fresh
            self.settle(fresh)
        n = self.engine.again(tasks + fresh, d.keep.isChecked(), d.unzip.isChecked())
        self.model.refresh()
        if n:
            self.select_tasks(tasks + fresh)
            self.statusBar().showMessage(tr("已開始重新下載 {0} 個檔案", n), 8000)
        self.on_second()
        return bool(n)

    def help(self):
        if self.how is None:
            self.how = HelpDialog(self)
        self.how.show(); self.how.raise_(); self.how.activateWindow()

    def about(self):
        QMessageBox.about(self, tr("關於 {0}", NAME),
            tr("<b>{0} {1}</b><br>transfer.it 下載工具<br><br>", NAME, VERSION)
            + (f'<a href="{updates.WEB}">{updates.WEB}</a><br><br>' if updates.REPO else "")
            + tr("使用 PySide6、httpx、PyCryptodome 與 transferit-py。<br>本工具與 transfer.it、MEGA 沒有任何關係。"))

    def dragEnterEvent(self, e):
        if LINK.search(e.mimeData().text()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        text = e.mimeData().text()
        e.acceptProposedAction()
        QTimer.singleShot(0, lambda: self.add(text))

    def closeEvent(self, e):
        self.seen()
        if not self.quitting:
            e.ignore()
            if self.tray and self.settings.value("to_tray", True, bool):
                self.hide()
                if not self.settings.value("tray_hint", False, bool):
                    self.settings.setValue("tray_hint", True)
                    self.pop(app_title(), tr("程式仍在右下角執行。要結束請在圖示上按右鍵。"))
            else:
                QTimer.singleShot(0, self.quit)
            return
        self.timer.stop()
        try:
            QGuiApplication.clipboard().dataChanged.disconnect(self.on_clipboard)
        except (RuntimeError, TypeError):       # 已經中斷過
            pass
        self.settings.setValue("geometry", self.saveGeometry())
        self.save_layout()
        self.settings.setValue("jobs", self.jobs.value())
        self.settings.setValue("closed", sorted(self.model.closed & {t.link for t in self.engine.tasks}))
        self.toast.stop(); self.toast.deleteLater()
        if self.pw_box:
            self.pw_box.hide()
        self.engine.shutdown()
        if self.adder:
            self.adder.remember()
            self.adder.hide(); self.adder.deleteLater()
        self.settings.sync()                    # 接著可能就要關機，不能等系統自己寫入
        if self.tray:
            self.tray.hide()
        e.accept()
        self.on_quit()


DATA_FILES = ("settings.ini", "tasks.json", "history.json", "stats.json", "passwords.dat")


def program_folder():
    return Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent


def writable(folder):
    try:
        test = folder / f".write-{uuid.uuid4().hex}"
        test.write_bytes(b"")
        test.unlink()
        return True
    except OSError:
        return False


def adopt(data, state):
    """程式資料夾還沒有資料時，沿用上次使用的位置；回傳來源，沒有就回傳 None。

    state 是 %LOCALAPPDATA%\\BeeGet，放單一執行的鎖定檔，和 location.txt（記錄上次的資料位置）。
    早期的資料也放在那裡，搬過來之後刪除；從別的程式資料夾則只複製，原本的保留。
    """
    note = state / "location.txt"
    try:
        last = Path(note.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        last = state
    source = None
    if data != state and not any((data / f).exists() for f in DATA_FILES):
        source = next((p for p in (last, state) if p.is_absolute() and p != data and any((p / f).is_file() for f in DATA_FILES)), None)
    if source:
        files = [f for f in DATA_FILES if (source / f).is_file()]
        try:
            for f in files:
                shutil.copy2(source / f, data / f)
        except OSError:                     # 沒有全部複製成功就還原，下次再試
            for f in files:
                (data / f).unlink(missing_ok=True)
            return None
        for f in files if source == state else ():
            try:
                (state / f).unlink()
            except OSError:
                pass                        # 沒刪掉也沒關係，之後以程式資料夾的為準
    try:
        note.write_text(str(data), encoding="utf-8")
    except OSError:
        pass
    return source


def open_settings(data):
    return QSettings(str(data / "settings.ini"), QSettings.IniFormat)


def registry(name):
    """舊版把選項存在登錄檔。"""
    s = QSettings(name, name)
    s.setFallbacksEnabled(False)
    return s


def migrate(data, settings, stored=registry, state=None):
    """沿用舊版的清單、密碼與選項。

    早期的選項存在登錄檔，搬到 settings.ini 成功後才刪除登錄檔那一份。
    更早的名稱（OLD_NAMES）只複製不刪除，而且仍是舊預設值的選項改用新的預設。
    """
    used = (data / "tasks.json").exists()       # 已經用過 BeeGet。刪除 settings.ini 是要恢復預設值，不能搬回更早的選項
    before = stored(NAME)
    if before.allKeys() and not settings.allKeys():
        for key in before.allKeys():
            settings.setValue(key, before.value(key))
        settings.sync()
        if settings.status() == QSettings.NoError:
            before.clear()
    for name in OLD_NAMES:
        old = (state or data).with_name(name)
        if old.is_dir() and not (data / "tasks.json").exists():
            for f in ("tasks.json", "passwords.dat", "history.json", "stats.json"):
                if (old / f).exists():
                    try:
                        shutil.copy2(old / f, data / f)
                    except OSError as e:        # 舊檔案被占用時仍要能開啟程式
                        log.error("copy old data", e)
        before = stored(name)
        if before.allKeys() and not settings.allKeys() and not used:
            copy_settings(before, settings)


def copy_settings(before, new):
    for key in before.allKeys():
        value = before.value(key)
        if key in OLD_DEFAULTS and str(value) == str(OLD_DEFAULTS[key]):
            continue
        if key == "folder" and os.path.normcase(str(value)) == os.path.normcase(str(Path.home() / "Downloads")):
            continue
        new.setValue(key, value)


class Single:
    """同一位使用者只開一個程式；重複開啟時叫出原本的視窗。"""

    def __init__(self, data):
        self.name = f"{NAME}-{uuid.uuid5(uuid.NAMESPACE_URL, str(data).lower()).hex}"
        self.lock = QLockFile(str(data / "app.lock"))
        self.server = None

    def first(self):
        return self.lock.tryLock(200)

    def wake_other(self):
        """通知已在執行的程式；成功回傳 True。"""
        if os.name == "nt":
            ctypes.windll.user32.AllowSetForegroundWindow(-1)       # 允許對方把視窗帶到最前面
        s = QLocalSocket()
        s.connectToServer(self.name)
        if not s.waitForConnected(1500):
            return False
        s.write(b"show")
        s.waitForBytesWritten(1000)
        s.disconnectFromServer()
        return True

    def listen(self, slot):
        QLocalServer.removeServer(self.name)
        self.server = QLocalServer()
        self.server.setSocketOptions(QLocalServer.UserAccessOption)

        def come():
            while c := self.server.nextPendingConnection():
                c.disconnected.connect(c.deleteLater)
                slot()
        self.server.newConnection.connect(come)
        return self.server.listen(self.name)


def make_app(look="light"):
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(NAME)
    app.setStyle("Fusion")
    f = QFont()
    names = ["Microsoft JhengHei UI", "Noto Sans CJK TC"]
    f.setFamilies(names if lang.now == "zh" else ["Segoe UI", *names])
    f.setPointSize(10)
    app.setFont(f)
    theme.apply(app, look)
    qt = QTranslator(app)       # 「是／否」等內建按鈕顯示中文
    if lang.now == "zh" and qt.load("qtbase_zh_TW", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(qt)
    return app


if __name__ == "__main__":
    QApplication.setApplicationName(NAME)       # 決定資料夾名稱，要在讀取設定之前
    state = Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation))
    state.mkdir(parents=True, exist_ok=True)
    data = program_folder()
    if not writable(data):          # 放在 Program Files 等唯讀位置時，改用使用者自己的資料夾
        data = state
    auto = "--startup" in sys.argv      # 由 Windows 開機時啟動
    single = Single(state)
    first = single.first()          # 避免兩個視窗同時寫同一批檔案
    if first:                       # 第二個程式只負責叫出原本的視窗，不寫紀錄檔
        log.start(state / "logs")
        log.catch()
        log.event(f"start {VERSION}")
    source = adopt(data, state) if first else None
    prefs = open_settings(data)
    fresh = False
    if first:
        migrate(data, prefs, state=state)
        fresh = not prefs.allKeys() and not (data / "tasks.json").exists()
    lang.use(prefs.value("lang", "auto"))
    if os.name == "nt" and not getattr(sys, "frozen", False):       # 用 run.bat 執行時，工作列顯示 BeeGet 而不是 Python
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(NAME)
    app = make_app(prefs.value("theme", "auto"))
    if not first:
        if auto:                    # 開機自動啟動時已經有一個在執行，不用叫出視窗
            sys.exit(0)
        if not single.wake_other():
            QMessageBox.information(None, app_title(), tr("程式已經在執行中，請切換到原本的視窗。"))
        sys.exit(0)
    if os.name == "nt":             # 讓安裝程式知道 BeeGet 正在執行，先請使用者關閉再更新
        mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "BeeGetRunning")
    app.setQuitOnLastWindowClosed(False)
    if fresh and not auto:
        Welcome(prefs).exec()
    w = MainWindow(Engine(data / "tasks.json"), prefs, Vault(data / "passwords.dat"))
    w.on_quit = lambda: (log.event("exit"), app.quit())
    log.on_crash = w.crashed
    single.listen(w.to_front)
    app.commitDataRequest.connect(lambda _: w.end_session())
    system.refresh_startup()
    if not (auto and w.tray and prefs.value("start_hidden", True, bool)):
        w.show()
    if source:
        w.statusBar().showMessage(tr("已沿用原本的清單和設定：{0}", source), 20000)
    sys.exit(app.exec())
