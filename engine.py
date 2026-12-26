# -*- coding: utf-8 -*-
"""transfer.it 下載引擎：佇列、續傳、解密、內容驗證、清單保存。

執行緒規則：任務清單與「排入／啟動」只在主執行緒處理；
每個下載各有一條背景執行緒，只改自己那個 Task 的進度與狀態。
"""
import ctypes
import base64
import gc
import json
import os
import re
import shutil
import socket
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx
from PySide6.QtCore import QFile, QObject, QTimer, Signal, Slot, Qt

import extractor
import log
import store
from client import EXPIRED, MESSAGES, PASSWORD, PERMANENT, QUOTA, ChangedError, Client, SiteError, decryptor, verify
from extractor import long_path
from lang import tr
from vault import protect, unprotect

WAIT, RUN, PAUSE, DONE, FAIL = "等待中", "下載中", "已暫停", "已完成", "失敗"
GB = 1024**3
RESERVE = GB                # 磁碟至少保留 1 GB，使用者可以在選項調高
GROWTH = 1.5                # 還不知道解開後的大小時，用壓縮檔的 1.5 倍估算
PW_HEAD = 65536             # 驗證密碼時讀取檔案開頭多少
ASSUMED_DAYS = 90           # 到期日未知時，用上傳時間加這個天數推估順序
QUOTA_WAIT = 0              # 網站沒說要等多久
QUOTA_STEPS = (60, 120, 300, 600, 1800)     # 隔這麼久再試；一直不行就越等越久
QUOTA_PAD = 30
UNDO_FOR = 30               # 移除後幾秒內可以復原；暫存檔等這段時間過了才刪
DAY = 86400
BACKUP_EVERY = 600          # 清單備份的間隔
SAVE_EVERY = 3              # 進度變動時，清單最多隔幾秒存一次
KEEP_LOG = 20               # 重開程式後，每個檔案保留最近幾筆訊息
NET_WAIT = (5, 10, 20, 30)   # 斷網時，隔幾秒再試一次；之後固定用最後一個

READERS = 3                     # 同時讀取幾個連結；太多會被網站限制


class Stopped(Exception):
    pass


class SpeedLimit:
    """所有下載共用的速度上限；rate 為 0 表示不限制。"""

    def __init__(self):
        self.rate = 0
        self.next = 0.0
        self.lock = threading.Lock()

    def set_rate(self, rate):
        with self.lock:
            self.rate = rate
            self.next = time.monotonic()        # 重新計算，舊的長等待立即失效

    def take(self, n, stop):
        with self.lock:
            rate = self.rate
            if not rate:
                return
            now = time.monotonic()
            self.next = max(self.next, now) + n / rate
            end = self.next
        while (left := end - time.monotonic()) > 0 and self.rate == rate:
            if stop.wait(min(left, 0.2)):
                raise Stopped


class Conflict(Exception):
    """目的地已有內容不同的檔案，由主執行緒改存到其他資料夾。"""


class Offline(Exception):
    """連不到網站：不算失敗，所有任務一起等網路恢復。when 是確認斷線的時間。"""

    def __init__(self, when):
        super().__init__("offline")
        self.when = when


class Quota(Exception):
    """流量額度用完；wait 是網站說要等的秒數。"""

    def __init__(self, wait):
        super().__init__(tr("流量額度用完"))
        self.wait = wait


class Busy(Quota):
    """網站回應要求太頻繁（HTTP 429，或 503 並指定時間）。"""


def text_of(lock):
    """extractor.rar_lock 的結果存成文字；沒有加密或看不出來是「-」。"""
    return ":".join((str(lock[0]), lock[1].hex(), lock[2].hex())) if lock else "-"


def lock_of(text):
    try:
        power, salt, check = text.split(":")
        lock = int(power), bytes.fromhex(salt), bytes.fromhex(check)
        return lock if 0 <= lock[0] <= 20 and len(lock[1]) == 16 and len(lock[2]) == 8 else None
    except (ValueError, AttributeError):
        return None


class Turns:
    """大量讀寫硬碟的工作輪流做：同一顆硬碟一次只有一件，不同硬碟可以同時。

    清理暫存最先，再來是驗證；這兩種都沒有在做、也沒有在排隊時，才開始解壓縮。已經開始的不會被打斷。
    """
    SWEEP, VERIFY = 0, 1

    def __init__(self):
        self.cond, self.line, self.held, self.n = threading.Condition(), [], [], 0

    def queue(self, disk, rank):
        """排隊；回傳號碼牌，之後交給 wait 和 leave。"""
        with self.cond:
            self.n += 1
            ticket = (rank, self.n, disk)
            self.line.append(ticket)
            return ticket

    def wait(self, ticket, stop):
        """等到輪到為止；中途 stop 時丟出 Stopped。"""
        disk = ticket[2]
        with self.cond:
            while any(disk in h for h in self.held) or min(x for x in self.line if x[2] == disk) != ticket:
                if stop.is_set():
                    raise Stopped
                self.cond.wait(0.2)
            self.line.remove(ticket)
            self.held.append(ticket)

    def grab(self, disks):
        """解壓縮用，不等待：現在就能做才回傳號碼牌，否則 None。"""
        with self.cond:
            if any(d in h for d in disks for h in (*self.held, *self.line)):
                return None
            self.n += 1
            self.held.append(ticket := (2, self.n, *disks))
            return ticket

    def leave(self, ticket):
        with self.cond:
            for x in (self.line, self.held):
                if ticket in x:
                    x.remove(ticket)
            self.cond.notify_all()


def retry_after(value, default=60):
    """Retry-After 標頭：秒數或日期。限制在 10 秒到 1 小時，避免錯誤的值讓下載停太久或太密集。"""
    try:
        sec = int(value) if value.strip().isdigit() else parsedate_to_datetime(value).timestamp() - time.time()
    except (AttributeError, TypeError, ValueError, OverflowError):
        sec = default
    return int(min(3600, max(10, sec)))


def when_text(ts):
    """時間加上看得懂的日期，例如「明天 07:00」。"""
    then, today = datetime.fromtimestamp(ts), date.today()
    days = (then.date() - today).days
    if days == 0:
        return tr("今天 {0:%H:%M}", then)
    if days == 1:
        return tr("明天 {0:%H:%M}", then)
    return f"{then:%m-%d %H:%M}"


def moving(t):
    """搬到儲存資料夾途中的暫存檔。"""
    return t.final.with_name(f"{t.parts[-1]}.{t.handle}.part")


LEFT = re.compile(r".+\.[A-Za-z0-9_-]{8}\.part")      # 下載中的暫存檔：檔名.檔案代碼.part，見 Task.part
FAST_KEEP = 10 * GB               # 比較快的硬碟通常是系統磁碟，至少留這麼多
MAX_CHECKING = 20               # 同時有幾個在等驗證時，先不要再開始新的下載
ROUTES = 3                      # 有幾種下載方式，見 Client.source


KEEP_FILES = 4_000_000          # 下載紀錄裡，壓縮檔內容最多保留多少字元；超過時先捨棄最舊的


def row_of(name, size, when, path="", memo="", more=None):
    """下載紀錄的一筆：[檔名, 大小, 完成時間, 位置, 用途, {title, message, files, count}]，後面空的省略。"""
    row = [name, size, when, path, memo, more or {}]
    while len(row) > 3 and not row[-1]:
        row.pop()
    return row


def full_row(row):
    """補齊省略的欄位。舊版的紀錄可能沒有位置或用途。"""
    row = [*row, *("", "", {})[len(row) - 3:]][:6]
    return row if isinstance(row[5], dict) else [*row[:5], {}]


WINDOWS = os.name == "nt"        # 有 DPAPI 可以加密的系統
LOCKED, NOTE = "dpapi:", "\x02"   # 清單存檔時：加密過的留言、訊息裡提到留言的那一行


def note_of(message):
    """寄件人留言顯示成一行。"""
    return tr("寄件人留言：{0}", " ".join(message.split())[:300])


def lock_text(text):
    """加密一段文字；不支援加密的系統維持原樣。Windows 加密失敗時丟出 OSError，不能改存明文。"""
    data = protect(text.encode("utf-8"))
    if data:
        return LOCKED + base64.b64encode(data).decode("ascii")
    if WINDOWS:
        raise OSError("encryption failed")
    return text


def unlock_text(text):
    """還原 lock_text；從別台電腦複製過來時解不開，回傳空字串。"""
    if not text.startswith(LOCKED):
        return text
    try:
        return unprotect(base64.b64decode(text[len(LOCKED):])).decode("utf-8")
    except (ValueError, AttributeError) as e:
        log.error("read message", e)
        return ""


def seal(rows):
    """下載紀錄存檔的格式。代碼就是原始連結，留言可能有密碼，所以加密；不支援加密的系統維持原樣。

    Windows 加密失敗時丟出 OSError，保留原本的檔案，不能改存明文。
    """
    if not rows:
        return rows
    full = [full_row(r) for r in rows.values()]
    notes = {i: r[5]["message"] for i, r in enumerate(full) if r[5].get("message")}
    data = protect(json.dumps({"keys": list(rows), "messages": notes}).encode("utf-8"))
    if data:
        return {"links": base64.b64encode(data).decode("ascii"),
                "rows": [row_of(*r[:5], {k: v for k, v in r[5].items() if k != "message"}) for r in full]}
    if WINDOWS:
        raise OSError("encryption failed")
    return rows


def unseal(d):
    """還原 seal 的結果。從別台電腦複製過來時解不開，紀錄保留，但沒有連結。"""
    rows = d.get("rows")
    if not isinstance(rows, list):
        return d                                # 舊版的格式，或沒有加密
    try:
        keys, notes = json.loads(unprotect(base64.b64decode(d["links"])).decode("utf-8")), {}
        if isinstance(keys, dict):
            keys, notes = keys["keys"], keys["messages"]
        if len(keys) != len(rows):
            raise ValueError("length")
        for i, text in notes.items():
            r = full_row(rows[int(i)])
            rows[int(i)] = row_of(*r[:5], {**r[5], "message": str(text)})
    except (KeyError, ValueError, TypeError, AttributeError) as e:
        log.error("read links", e)
        keys = [f"?{uuid.uuid4().hex}" for _ in rows]
    return dict(zip(keys, rows))


class Refused(httpx.TransportError):
    """連得上下載伺服器，但每一種下載方式都被切斷。"""


def explain(e):
    """把例外轉成使用者看得懂的中文。"""
    if isinstance(e, httpx.TimeoutException):
        return tr("連線逾時")
    if isinstance(e, Refused):
        return tr("下載伺服器中斷了連線")
    if isinstance(e, httpx.HTTPStatusError):
        return tr("伺服器回應 HTTP {0}", e.response.status_code)
    if isinstance(e, httpx.HTTPError):
        return tr("網路連線中斷")
    if isinstance(e, OSError):
        if e.errno == 28:
            return tr("磁碟空間不足")
        if e.errno == 13:
            return tr("無法寫入檔案，請檢查資料夾權限或檔案是否被其他程式開啟")
    return str(e) or type(e).__name__


def safe_name(name):
    """檔名來自網路，不可信任：去除路徑符號與 Windows 不允許的字元。"""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").rstrip(". ").strip()
    if not name or extractor.RESERVED.match(name):
        name = "_" + name
    if len(name) > 150:
        stem, ext = os.path.splitext(name)
        ext = ext[:20]
        name = stem[: 150 - len(ext)] + ext
    return name


def there(path):
    """路徑上有沒有東西（檔案、資料夾或連結）。"""
    return os.path.lexists(long_path(path))


def sane_time(x):
    """可以顯示的時間；其他一律當成不知道。Windows 能處理的範圍比較小，用年份限制。"""
    return x if type(x) in (int, float) and 0 < x < 32503680000 else None      # 1970 到 3000 年


def blocked(path):
    """上層某個資料夾的名稱已經被「檔案」占用，建不出資料夾。例如標題是 a.zip，而那裡已經有 a.zip 這個檔案。"""
    up = next((p for p in Path(path).parents if there(p)), None)
    return up is not None and not os.path.isdir(long_path(up))


def size_of(path):
    try:
        return os.path.getsize(long_path(path))
    except OSError:
        return None


def trash(path):
    """移到資源回收筒；做不到時丟出 OSError，不會直接刪除。"""
    r = QFile.moveToTrash(str(path))
    if not (r[0] if isinstance(r, tuple) else r):
        raise OSError(tr("無法移到資源回收筒"))


HOPELESS = {"連結已失效", *(MESSAGES[c] for c in PERMANENT if c in MESSAGES)}


@dataclass(eq=False)
class Task:
    link: str
    xh: str
    handle: str
    key: list
    size: int
    folder: str                      # 使用者選的儲存資料夾
    parts: list                      # 資料夾底下的相對路徑
    token: str | None = None         # 由密碼算出的存取代碼
    expiry: float | None = None
    uploaded: float | None = None
    state: str = PAUSE
    done: int = 0
    speed: float = 0.0
    note: str = ""
    log: list = field(default_factory=list)
    stop: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    mark: tuple = (0.0, 0)
    exists: bool = False             # 目的地已有同大小的檔案，要先驗證內容才能算完成
    kept: bool = False               # 沿用既有檔案，不是這次下載的
    held: bool = False               # 使用者自己暫停，或選擇手動開始
    start_at: float | None = None    # 定時開始的時間
    join: str = ""                   # 使用者同意合併的跨連結分割檔，同組相同
    title: str = ""                  # 連結的標題，已去除不能當檔名的字元
    bare: bool = False               # 直接存在儲存資料夾，沒有另外建立這個連結的資料夾
    batch: str = ""                  # 同一次、同一個連結加入的任務相同，用來分組
    log_seq: int = 0
    route: int = 0                   # 目前使用的下載方式，見 Client.source
    sock: object = None              # 下載中的連線，電腦喚醒後用來中斷已經失效的連線
    lock: str = ""                   # 連結需要下載密碼，還沒讀到檔案：need（還沒輸入）、wrong（輸入錯誤）
    fail: str = ""                   # 失敗原因，顯示在狀態欄
    ended: float | None = None       # 完成的時間；有解壓縮的，是解壓縮完成的時間
    warned: int = 0                  # 已提醒過「幾天內到期」；0 表示還沒
    memo: str = ""                   # 使用者寫的用途
    message: str = ""                # 寄件人的留言
    x_tried: int = 0                 # 缺分割檔時，上次嘗試時有幾個
    swap: bool = False               # 重新下載：新檔案驗證後才換掉同一個位置的舊檔案
    old: str = ""                    # 換下來的舊檔案，等主執行緒移到資源回收筒
    pw_bad: str = ""                 # 下載途中先驗證密碼的結果：wrong（不對）、none（需要密碼但沒有）、ok，空字串是還沒驗證或無法判斷
    x_want: str = ""                 # 重新下載時選的：yes（完成後解壓縮）、no（不要）；空字串照選項
    home: str = ""                   # 使用者選的儲存資料夾；有值時，目前先放在比較快的硬碟（folder），完成後才搬過去
    haul: str = ""                   # 搬到儲存資料夾：wait、run、space（空間不足）、error，空字串是不用搬或還沒輪到
    h_pct: int = 0
    h_why: str = ""                  # 不能搬的原因
    h_next: float = 0.0              # 最早什麼時候再試
    rar: str = ""                    # 從開頭讀到的加密資料，見 text_of；空字串是還沒讀過
    # 解壓縮狀態：空字串、parts（等分割檔）、wait、run、ok、skip、hold（等空間）、fail
    x: str = ""
    x_note: str = ""
    x_why: str = ""                  # 解壓縮沒有成功的完整說明
    x_dir: str = ""
    x_own: bool = False              # x_dir 整個都是這次解出來的，沒有併入原有的資料夾
    x_unsure: bool = False           # 無法確認用到哪些分割檔，清理壓縮檔時要略過
    x_need: int = 0
    x_pct: int = 0
    x_kind: str = ""                 # 正在用哪一種程式解；WinRAR 視窗版不會回報進度
    checking: bool = False           # 下載好了，正在驗證或等著驗證；不占用下載名額
    v_pct: int = 0
    pw_tries: int = 0
    pw_told: bool = False            # 已經跳出視窗提醒過，使用者選了之後再說
    peeks: int = 0                   # 先抓開頭失敗了幾次
    toil: float = 0.0                # 這次驗證或解壓縮已經做了幾秒，不含暫停；用來估計還要多久
    rush: bool = False               # 使用者按了「立即下載」，比清單順序優先
    fresh: bool = False              # 剛完成，還沒在「已完成」看過

    SAVED = ("link", "xh", "handle", "key", "size", "folder", "parts", "token", "expiry", "uploaded", "state",
             "x", "x_note", "x_dir", "x_need", "held", "start_at", "join",
             "title", "bare", "batch", "lock", "fail", "warned", "x_why", "memo", "message", "x_own", "swap", "x_want", "ended", "x_unsure", "fresh", "rar", "home")
    X_TEXT = {"parts": "等其他分割檔", "wait": "等待解壓縮", "ok": "已解壓縮", "skip": "未解壓縮", "hold": "等待空間"}

    @property
    def id(self):
        return f"{self.xh}:{self.handle}"

    @property
    def status(self):
        if self.alarm:
            return tr("密碼不對") if self.pw_bad == "wrong" else tr("需要解壓縮密碼")
        return self.plain_status

    @property
    def plain_status(self):
        if self.state == DONE and self.haul:
            return tr("搬移中 {0}%", self.h_pct) if self.haul == "run" else tr({"wait": "等待搬移", "space": "等待空間"}.get(self.haul, "無法搬移"))
        if self.state == DONE and self.x:
            if self.x == "run":             # 還不知道用哪個程式，或用不會回報進度的 WinRAR 時，不能顯示 0%
                return tr("解壓縮 {0}%", self.x_pct) if self.x_pct or self.x_kind not in ("", extractor.WINRAR) else tr("解壓縮中")
            return tr(self.x_note if self.x == "fail" else self.X_TEXT[self.x])
        if self.lock and self.state != FAIL:
            return tr("下載密碼錯誤") if self.lock == "wrong" else tr("需要下載密碼")
        if self.state == PAUSE and self.start_at:
            return tr("定時 {0}", when_text(self.start_at))
        if self.state == FAIL:
            return tr(self.fail or self.note or FAIL)
        if self.note == "驗證中":
            return tr("驗證中 {0}%", self.v_pct)
        return tr(self.note or self.state)

    @property
    def hopeless(self):
        """連結已經失效或沒有權限，重試也沒用。"""
        return self.state == FAIL and any(self.fail in (x, tr(x)) for x in HOPELESS)

    @property
    def needy(self):
        """要使用者處理才會繼續：失敗、缺密碼或密碼不對、空間不足。"""
        return bool(self.state == FAIL or self.lock or self.alarm or self.note == "等待空間" or self.state == DONE and (self.x in ("fail", "hold") or self.haul in ("space", "error")))

    @property
    def alarm(self):
        """還沒解壓縮就知道密碼不行：狀態要改成紅字。"""
        return self.pw_bad in ("wrong", "none") and not self.lock and (
            self.state in (RUN, WAIT, PAUSE) or self.state == DONE and self.x in ("parts", "wait", "hold"))

    @property
    def work_left(self):
        """驗證或解壓縮大約還要幾秒；太早還看不準時是 None。"""
        pct = self.x_pct if self.x == "run" else self.v_pct if self.note in ("驗證中", "驗證暫停") else 0
        return self.toil * (100 - pct) / pct if pct >= 2 and self.toil >= 3 else None

    @property
    def why(self):
        """需要處理的完整原因；沒有問題時是空字串。"""
        return tr(self.fail) if self.state == FAIL else self.h_why if self.state == DONE and self.haul in ("space", "error") else self.x_why if self.state == DONE and self.x in ("fail", "skip", "hold", "parts") else ""

    @property
    def name(self):
        return self.link.split("//")[-1] if self.lock else self.parts[-1]

    @property
    def inside(self):
        """檔案在連結裡的資料夾路徑，不含程式為這個連結建立的資料夾。"""
        return self.parts[:-1] if self.bare else self.parts[1:-1]

    @property
    def path(self):
        return Path(self.folder).joinpath(*self.parts)

    @property
    def goal(self):
        """使用者選的儲存資料夾；先放在比較快的硬碟時，和 folder 不同。"""
        return self.home or self.folder

    @property
    def final(self):
        """最後的位置。"""
        return Path(self.goal).joinpath(*self.parts)

    @property
    def part(self):
        return self.path.with_name(f"{self.parts[-1]}.{self.handle}.part")      # 不能用 name：需要密碼的連結，名稱是網址

    @property
    def order(self):
        return self.expiry or (self.uploaded or time.time()) + ASSUMED_DAYS * 86400

    @property
    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    @property
    def eta(self):
        return (self.size - self.done) / self.speed if self.speed > 0 else None

    def say(self, text):
        self.log.append((time.time(), text))
        del self.log[:-200]
        self.log_seq += 1

    def look_at_disk(self):
        """依磁碟上的檔案更新進度。大小相同不代表內容正確，只標記起來等待驗證。"""
        if self.state == DONE:
            self.state = PAUSE
        self.exists = not self.swap and os.path.isfile(long_path(self.path)) and size_of(self.path) == self.size
        self.done = self.size if self.exists else min(size_of(self.part) or 0, self.size)


class Engine(QObject):
    links_checked = Signal(dict)     # {連結: (結果, 說明)}，結果為 ok／gone／unknown
    check_progress = Signal(int, int, int, int)     # 檢查連結的進度：(檢查完幾個, 共幾個, 已失效, 無法確認)
    doubt = Signal()                 # 第一次要直接刪除壓縮檔，等使用者決定
    bad_password = Signal(object)    # 下載途中先驗證，發現密碼不對或沒有密碼的任務
    site_changed = Signal()          # 網站回應格式和預期不同
    analyzed = Signal(list, list)    # (任務清單, [(連結, 原因, 種類)]，種類為 password／gone／retry)
    arrived = Signal(str, list, str)  # 讀完一個連結：(連結, 任務清單, 失敗種類)，整批讀完後 analyzed 仍會給完整的結果
    reading = Signal(int, int, int)  # 讀取連結的進度：(讀完幾個連結, 找到幾個檔案, 幾個正在等待重試)
    changed = Signal()
    _progress = Signal(int, int, int, int)     # (批次, 同 reading)
    _arrived = Signal(int, str, list, str)     # (批次, 同 arrived)
    _analysis_ready = Signal(int, list, list)  # 背景結果先在主執行緒再次確認批次
    _finished = Signal(object, object, str)     # (任務, 停止旗標, 結果狀態)
    _x_finished = Signal(object)
    _hauled = Signal(object, object)            # (任務, 新的檔名或例外)
    _checked = Signal(dict)
    _online = Signal()
    _answer = Signal(object, object)            # (要呼叫的函式, 背景工作的結果)

    def __init__(self, state_file=None, parent=None, api=None):
        super().__init__(parent)
        self.tasks: list[Task] = []
        self.jobs = 3
        self.max_retry = 5           # 連續幾次毫無進展才算失敗
        self.limit = SpeedLimit()
        self.allowed = True          # 目前是否在允許下載的時段
        self.hold_why = ""           # 先不下載的原因，見 hold()
        self.keep_awake = False      # 有定時任務時由介面設定
        self.client = Client(api)
        self.sweep = 0.0                        # 什麼時候回收睡眠前的舊連線；0 表示沒有
        self.checking, self.check_stop = False, threading.Event()
        self.pw_busy = False                    # 正在背景驗證密碼
        self.http = self._new_http()
        self.state_file = Path(state_file) if state_file else None
        extractor.journal = self.state_file.with_name("stages.json") if self.state_file else None
        self._saved = None
        self._scan = 0               # 讀取連結的批次編號，取消時加一
        self._awake = None
        self.unzip = {"on": False, "tool": "", "scope": "all", "folder": "", "after": "keep", "clash": "rename"}
        self.fast = ""               # 先下載到這個比較快的硬碟，完成後再放到儲存資料夾；空字串是不使用
        self.h_task, self.h_turn, self.h_thread, self.h_stop = None, None, None, threading.Event()     # 正在搬到儲存資料夾的任務
        self.carry = []              # 已經從清單移除，但還沒搬到儲存資料夾的
        self.passwords_for = lambda t: ([], [])     # 由介面提供：(這個檔案的密碼, 常用密碼)
        self.lock = threading.Lock() # 保護任務的 stop 與 note，暫停後背景執行緒不能再改
        self.worked = False          # 上次檢查之後有沒有處理過任務
        self.leaving = []            # 已移除、但背景執行緒還沒結束的任務
        self.purge = []              # 移除後要刪除暫存檔：[(任務, 最早可以刪的時間)]
        self.online_at = 0.0         # 最近一次恢復連線的時間，更早的斷線回報不算
        self.wall = time.time()      # 上次檢查的時間，用來發現電腦睡眠過
        self.next_save = 0.0
        self.offline = False         # 連不到網站，正在等網路恢復
        self.closing = threading.Event()
        self.hold_busy = False       # 等待的原因是要求太頻繁，不是額度用完
        self.load_problem = ""       # 讀取清單時的問題，由介面顯示
        self.next_backup = 0.0
        self.quota_until = 0.0       # 流量額度恢復的時間；0 表示沒有在等
        self.probe = []              # 額度等待後開始的任務：[(任務, 開始時的進度)]
        self.ticked = time.monotonic()
        self.probing, self.quota_tries = False, 0       # probing：已經再試，還不確定能不能下載
        self.quota_site = 0.0        # 網站說的恢復時間；0 表示沒說
        self.naming = "title"        # 資料夾名稱：code（標題_代碼）、title（只用標題）、none（不建立）
        self.reserve = RESERVE       # 磁碟要保留多少不使用
        self.space_short = 0         # 因空間不足而等待時，還差多少
        self.x_stop = threading.Event()
        self.x_thread = None
        self.x_group = []
        self.x_cfg = self.unzip
        self.x_info = {}             # 和 extractor.extract 交換的資訊，見那裡的說明
        self.x_cancel = False        # 使用者按了「停止解壓縮」
        self.x_begin = self.x_ended = 0.0       # 最近一組開始、結束的時間，用來計算休息
        self._free, self._asking = {}, set()    # 可用空間的快取，和正在背景更新的磁碟
        self.turns, self.x_turn = Turns(), None
        self.peeked = 0
        self.peeking, self.peek_at = False, 0.0     # 正在先抓檔案開頭；最早什麼時候可以再抓
        self.pw_turn = 0                        # 密碼有變動就加一，見 early_passwords
        self.last_lap = False                   # 做完目前的驗證和解壓縮就要結束，不再開始新的
        self.unwanted, self.keep_unwanted = set(), lambda: None      # 使用者刪掉、不再建議的用途，和存檔的方法（由主視窗提供）
        self.history_file = self.state_file.with_name("history.json") if self.state_file else None
        self.stats_file = self.state_file.with_name("stats.json") if self.state_file else None
        self.stats_dirty, self.last_tick, self.next_stats = False, 0.0, 0.0
        self.stats = {}              # 每日總量，不含檔名：{「2026-12-22」: [檔案數, 位元組, 下載秒數, 最快速度, 傳輸的位元組]}
        self.locked = {}             # {留言: 加密後的內容}，不用每次存檔都重新加密
        self.on_save_fail = lambda: None     # 下載紀錄存檔失敗時呼叫，由介面設定
        self.unread = set()          # 開啟時讀不到的資料檔：tasks、history、stats
        self.history = {}            # {檔案代碼: [檔名, 大小, 完成時間]}
        self._analysis_ready.connect(self._deliver_analysis, Qt.QueuedConnection)
        self._progress.connect(self._deliver_progress)
        self._arrived.connect(self._deliver_arrived)
        self._finished.connect(self._on_finished); self._hauled.connect(self._on_hauled)
        self._x_finished.connect(self._on_extracted)
        self._checked.connect(self._on_checked)
        self._online.connect(self._on_online)
        self._answer.connect(self._on_answer)
        self._load()
        self.timer = QTimer(self, interval=500, timeout=self._tick)
        self.timer.start()

    # ---------- 讀取連結 ----------
    def allocate(self, batch, taken=()):
        """整批換到新的資料夾：所有檔案都不能和磁碟、其他任務或 taken 裡的路徑衝突。只在主執行緒呼叫。"""
        used = {str(p).lower() for t in self.tasks if t not in batch for p in (t.path, t.final)} | set(taken)
        first = batch[0]
        base = first.title or "transfer" if first.bare else re.sub(r" \(\d+\)$", "", first.parts[0])
        inner = [t.parts if t.bare else t.parts[1:] for t in batch]
        for n in range(2, 10000):
            paths = [Path(t.folder).joinpath(f"{base} ({n})", *parts) for t, parts in zip(batch, inner)]
            if not any(str(p).lower() in used or there(p) or blocked(p) or any(str(q).lower() in used for q in p.parents) or there(p.with_name(f"{p.name}.{t.handle}.part"))
                       for p, t in zip(paths, batch)):
                for t, parts in zip(batch, inner):
                    t.parts, t.bare = [f"{base} ({n})", *parts], False
                return
        raise RuntimeError(tr("找不到可用的資料夾名稱"))

    def _move_aside(self, t):
        """目的地有不同內容的檔案：保留原檔，新檔案連同已下載的部分搬到新資料夾。"""
        old = t.part
        self.allocate([t])
        t.say(tr("已有同名但內容不同的檔案。保留原檔，新檔案改存到「{0}」", t.parts[0]))
        try:
            if there(old):
                os.makedirs(long_path(t.part.parent), exist_ok=True)
                os.replace(long_path(old), long_path(t.part))
        except OSError:
            pass                                # 搬不動就重新下載
        t.exists, t.done = False, min(size_of(t.part) or 0, t.size)

    def analyze(self, items, expiry, folder):
        """items：[(連結, 下載密碼)]，密碼可以是空字串。同時讀取幾個，結果仍照原本的順序。"""
        self._scan += 1
        scan, items = self._scan, list(items)
        found, errors = [[] for _ in items], [None] * len(items)
        todo, lock, state = list(range(len(items)))[::-1], threading.Lock(), {"done": 0, "files": 0, "wait": 0}

        def report(**more):
            with lock:
                for k, n in more.items():
                    state[k] += n
                if scan == self._scan:
                    self._progress.emit(scan, state["done"], state["files"], state["wait"])

        def read():
            while scan == self._scan:
                with lock:
                    if not todo:
                        return
                    i = todo.pop()
                link, password = items[i]
                try:
                    found[i] = self._list(link, password, expiry, folder, scan, report)
                except Exception as e:
                    code = getattr(e, "code", None)
                    kind = "password" if code == PASSWORD else "gone" if code in PERMANENT else "retry"
                    errors[i] = (link, explain(e), kind)
                    self._report(e)
                if scan == self._scan:
                    self._arrived.emit(scan, link, found[i], errors[i][2] if errors[i] else "")
                report(done=1, files=len(found[i]))

        def work():
            helpers = [threading.Thread(target=read, daemon=True) for _ in range(min(READERS, len(items)) - 1)]
            for h in helpers:
                h.start()
            read()
            for h in helpers:
                h.join()
            if scan == self._scan:
                self._analysis_ready.emit(scan, [t for ts in found for t in ts], [e for e in errors if e])
        threading.Thread(target=work, daemon=True).start()

    @Slot(int, int, int, int)
    def _deliver_progress(self, scan, *state):
        if scan == self._scan and not self.closing.is_set():
            self.reading.emit(*state)

    @Slot(int, str, list, str)
    def _deliver_arrived(self, scan, *result):
        if scan == self._scan and not self.closing.is_set():
            self.arrived.emit(*result)

    @Slot(int, list, list)
    def _deliver_analysis(self, scan, tasks, errors):
        # emit 後、Qt 事件送達前也可能取消或開始另一批。
        if scan == self._scan and not self.closing.is_set():
            self.analyzed.emit(tasks, errors)

    def cancel_analyze(self):
        self._scan += 1

    def _list(self, link, password, expiry, folder, scan=None, report=lambda **_: None):
        scan = self._scan if scan is None else scan
        xh = Client.parse(link)
        pw = None
        for attempt in range(4):
            try:
                files, token = self.client.files(xh, pw)
                break
            except (httpx.HTTPError, SiteError) as e:
                code = getattr(e, "code", None)
                if code == PASSWORD and password and pw is None:
                    pw = password       # 真的需要密碼時才送出
                    continue
                if code in PERMANENT or attempt == 3:
                    raise
                report(wait=1)
                try:
                    for _ in range(10 * 2 * 2**attempt):
                        if scan != self._scan:
                            raise Stopped
                        time.sleep(0.1)
                finally:
                    report(wait=-1)
        info = self.client.info(xh)
        now, e = time.time(), info.get("e")
        if not expiry and isinstance(e, (int, float)) and now < e < now + 11 * 365 * 86400:
            expiry = e                  # 沒有公開文件的欄位，只接受合理的未來時間
        message = info.get("message")
        message = message.strip()[:2000] if isinstance(message, str) else ""
        title = info.get("title")
        title = safe_name((title if isinstance(title, str) and title else "transfer")[:80])
        naming = self.naming
        base = {"title": [title], "none": []}.get(naming, [safe_name(f"{title}_{xh}")])
        out, used, batch = [], set(), uuid.uuid4().hex[:12]
        for f in files:
            parts = [*base, *map(safe_name, f["dirs"]), safe_name(f["name"])]
            (stem, ext), n = os.path.splitext(parts[-1]), 1
            while "/".join(parts).lower() in used:      # 加上代碼後還是可能和別的檔案同名，所以一直換到不重複
                parts[-1] = f"{stem}_{f['handle']}{f'_{n}' if n > 1 else ''}{ext}"
                n += 1
            used.add("/".join(parts).lower())
            t = Task(link, xh, f["handle"], f["key"], f["size"], folder, parts, token, expiry, f["time"], batch=batch,
                     title=title, bare=naming == "none", message=message)
            t.uploaded = sane_time(t.uploaded)
            t.look_at_disk()
            t.say(tr("已讀取檔案資訊"))
            if message:
                t.say(note_of(message))
            out.append(t)
        if not out:
            raise RuntimeError(tr("連結裡沒有可下載的檔案"))
        return out

    def _report(self, e):
        if isinstance(e, ChangedError):
            try:
                self.site_changed.emit()
            except RuntimeError:
                pass

    # ---------- 檢查連結 ----------
    def check_links(self, tasks):
        """在背景逐一確認連結是否還有效；回傳要檢查幾個連結，0 表示不用檢查或正在檢查。"""
        todo = {t.link: (t.xh, t.token) for t in tasks if t.state in (PAUSE, WAIT, FAIL) and not t.lock}
        if self.checking or not todo:
            return 0
        self.checking = True
        stop = self.check_stop = threading.Event()

        def work():
            out = {}
            for i, (link, (xh, token)) in enumerate(todo.items()):
                if i and stop.wait(0.3):                # 放慢一點，避免被網站限制
                    break                               # 使用者取消：檢查過的照樣算數
                if self.closing.is_set():
                    return
                try:
                    out[link] = ("ok", self.client.alive(xh, token))
                except SiteError as e:
                    bad = e.code in PERMANENT and e.code != PASSWORD
                    out[link] = ("gone" if bad else "unknown", e)
                    self._report(e)
                except Exception as e:
                    out[link] = ("unknown", e)
                try:
                    kinds = [k for k, _ in out.values()]
                    self.check_progress.emit(len(out), len(todo), kinds.count("gone"), kinds.count("unknown"))
                except RuntimeError:
                    return
            if self.closing.is_set():
                return
            try:
                self._checked.emit(out)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()
        return len(todo)

    def _on_checked(self, results):
        self.checking = False
        summary = {}
        for link, (kind, value) in results.items():
            lost = 0
            for t in [t for t in self.tasks if t.link == link and t.state in (PAUSE, WAIT, FAIL) and not t.lock]:
                if kind == "gone" or kind == "ok" and t.handle not in value:
                    lost += 1
                    text = str(value) if kind == "gone" else tr("檔案已從連結中移除")
                    t.state, t.start_at, t.held = FAIL, None, False
                    t.note, t.fail = "", "連結已過期" if kind == "gone" and value.code == EXPIRED else "連結已失效"
                    t.say(tr("檢查連結：{0}", text))
                elif kind == "ok":
                    t.say(tr("檢查連結：仍有效"))
                else:
                    t.say(tr("檢查連結：無法確認，{0}", explain(value)))
            summary[link] = ("gone" if lost else kind, "")
        self._fill()
        self.links_checked.emit(summary)

    # ---------- 佇列操作（主執行緒） ----------
    def relocate(self, tasks, folder):
        for t in tasks:
            t.folder = folder
            t.look_at_disk()

    def add_locked(self, link, folder, expiry, held, start_at):
        """需要下載密碼的連結先列在清單上，等使用者輸入密碼。已經列過的不重複。"""
        if any(t.lock and t.link == link for t in self.tasks):
            return None
        xh = Client.parse(link)
        t = Task(link, xh, "", [], 0, folder, [f"transfer.it_{xh}"], expiry=expiry, uploaded=time.time(),
                 held=held, start_at=start_at, lock="need")
        t.say(tr("這個連結需要下載密碼"))
        self.tasks.append(t)
        return t

    def admit(self, tasks, start):
        """任務已放進 self.tasks 並排好順序後呼叫。"""
        for t in tasks:
            if t.state != DONE:
                t.state, t.held = (WAIT, False) if start else (PAUSE, not t.start_at)
                t.say(tr("已加入清單") if start else tr("已加入，等待開始"))
        self.next_save = 0.0
        self._fill()

    def start(self, tasks):
        for t in tasks:
            if t.state in (PAUSE, FAIL) and not t.lock:
                t.state, t.note, t.fail, t.held, t.start_at = WAIT, "", "", False, None
                t.say(tr("排隊等待下載"))
        self._fill()

    def pause(self, tasks):
        for t in tasks:
            if t.state in (WAIT, RUN):
                with self.lock:
                    t.stop.set()
                    t.state, t.speed, t.note, t.held, t.rush = PAUSE, 0, "", True, False
                t.say(tr("已暫停，下次會從中斷處繼續"))
        self._fill()

    def remove(self, tasks, purge=False):
        """purge：同時刪除未完成的暫存檔（等背景執行緒放開檔案後才刪）。"""
        for t in tasks:
            t.stop.set()
        if purge:
            self.purge += [(t, time.monotonic() + UNDO_FOR) for t in tasks if t.state != DONE]
        self.leaving += [t for t in tasks if t.busy]
        if any(t in self.x_group for t in tasks):
            self.x_stop.set()
        if purge and self.h_task in tasks:
            self.h_stop.set()                   # 要刪除檔案，不用再搬
        if not purge:
            self.carry += [t for t in tasks if t.state == DONE and t.home]
        self.tasks = [t for t in self.tasks if t not in tasks]
        self.next_save = 0.0                    # 重要的變動馬上存，不等下一輪
        self._fill()

    def restore(self, places):
        """復原移除。places：[(原本的位置, 任務)]；回傳實際放回幾個。"""
        here, n = {t.id for t in self.tasks}, 0
        for i, t in places:
            if t.id in here:
                continue                        # 已經重新加入
            self.tasks.insert(min(i, len(self.tasks)), t)
            n += 1
            for held in (self.leaving, self.carry):
                if t in held:
                    held.remove(t)
            self.purge = [p for p in self.purge if p[0] is not t]
            if t.state == RUN:
                t.state, t.note, t.speed = WAIT, "", 0
            if t.state != DONE and not t.busy and not t.lock:
                t.look_at_disk()
            t.say(tr("已復原"))
        self._fill()
        return n

    def set_jobs(self, n):
        self.jobs = n
        self._fill()

    def hold(self, why):
        """因為 why（window：不在下載時段、paused：使用者暫停一段時間、battery：使用電池）先不下載；空字串表示可以下載。"""
        if why != self.hold_why:
            self.hold_why = why
            ok = not why
            if ok == self.allowed:
                self._fill()                    # 只是原因改變，更新顯示
            self.set_allowed(ok)

    def set_allowed(self, ok):
        """可以下載或先停下。停下時把進行中的改回等待，之後自動續傳。"""
        if ok == self.allowed:
            return
        self.allowed = ok
        for t in self.tasks:
            if t.state == RUN and not ok:
                with self.lock:
                    t.stop.set()
                    t.state, t.speed, t.note = WAIT, 0, ""
                t.say(tr("暫停一段時間，時間到自動繼續") if self.hold_why == "paused" else
                      tr("使用電池，插上電源後自動繼續") if self.hold_why == "battery" else tr("已到下載時段的結束時間，下個時段自動繼續"))
        self._fill()

    def shutdown(self):
        if self.closing.is_set():
            return
        self.timer.stop()
        self.closing.set(); self.check_stop.set()
        self.cancel_analyze()
        self._save()
        if self.stats_dirty:
            self.save_stats()
        busy = [t.thread for t in (*self.tasks, *self.leaving) if t.busy]        # 剛移除的可能還沒停下來
        for t in (*self.tasks, *self.leaving):
            t.stop.set()
        self.x_stop.set(); self.h_stop.set()
        extractor.pause.clear()
        if self.h_thread:
            busy.append(self.h_thread)
        if self.x_thread:
            busy.append(self.x_thread)
        end = time.monotonic() + 3
        for th in busy:
            th.join(max(0, end - time.monotonic()))
        self._save()                            # 停下來之前可能又有變動，再存一次；沒有變動就不會寫入
        self._purge(force=True)
        self.http.close()
        self.client.close()

    def wind_down(self, on):
        """準備結束：下載先停，只把已經在做的驗證和解壓縮做完。on 為 False 時恢復。"""
        self.last_lap = on
        if on:
            for t in self.tasks:
                if t.state == RUN and t.note not in ("驗證中", "驗證暫停"):
                    self._put_back(t)
        self._fill()

    def working(self):
        """正在驗證或解壓縮的，中斷就要從頭來。"""
        return [t for t in self.tasks if t.state == RUN and t.note in ("驗證中", "驗證暫停") or t in self.x_group or t is self.h_task]

    def _put_back(self, t):
        """停下來，改回等待中；之後會從中斷處繼續。"""
        with self.lock:
            t.stop.set()
            t.state, t.speed, t.note = WAIT, 0, ""

    def hurry(self, tasks):
        """立即下載：排到最先。名額滿了，就讓清單最後面的先等一下。"""
        tasks = [t for t in tasks if not t.lock and t.state in (WAIT, PAUSE, FAIL)]
        for t in tasks:
            t.state, t.note, t.fail, t.held, t.start_at, t.rush = WAIT, "", "", False, None, True
            t.say(tr("立即下載"))
        running = [t for t in self.tasks if t.state == RUN and not t.checking]
        over = min(len(tasks), self.jobs) - max(0, self.jobs - len(running))
        for t in [t for t in reversed(running) if not t.rush][:max(0, over)]:
            self._put_back(t)
            t.say(tr("先讓「立即下載」的檔案下載，之後從中斷處繼續"))
        self._fill()
        return tasks

    def _fill(self):
        for t in self.tasks:
            if t.state == WAIT and t.note not in ("等待空間", "等前面的處理完"):
                t.note = "" if self.allowed else "暫時停止" if self.hold_why == "paused" else "等待接電源" if self.hold_why == "battery" else "等待時段"
        self.space_short = 0
        if not self.allowed or self.last_lap:
            self.changed.emit()
            return
        if self.offline:
            for t in self.tasks:
                if t.state == WAIT:
                    t.note = "等待網路"
            self.changed.emit()
            return
        if self.quota_until > time.time() and not self.hold_busy and self.receiving():
            self.quota_until = min(self.quota_until, time.time() + QUOTA_STEPS[1])     # 還有檔案在下載，不用等太久
        if self.quota_until > time.time():      # 額度是整條網路共用的，大家一起等
            for t in self.tasks:
                if t.state == WAIT:
                    t.note = "等待重試" if self.hold_busy else "等待額度"
            self.changed.emit()
            return
        if self.quota_until:
            self.quota_until, self.probing, self.probe = 0.0, True, []
        self.leaving = [t for t in self.leaving if t.busy]
        parts = {str(t.part).lower() for t in self.leaving}     # 舊執行緒還握著的暫存檔
        checking = sum(t.checking for t in self.tasks)          # 驗證不用網路，不占用下載名額；排太多時才停下來等
        room = self.jobs - sum((t.state == RUN or t.busy) and not t.checking for t in self.tasks) - len(self.leaving) - max(0, checking - MAX_CHECKING)
        if self.probing:
            # 檔案可能從頭下載，進度變少時從新的位置開始算
            self.probe = [(t, min(begin, t.done) if t.state == RUN else begin) for t, begin in self.probe]
            if any(t.state == DONE and not t.kept or t.state == RUN and t.done > begin for t, begin in self.probe):
                self.probing, self.probe, self.quota_tries = False, [], 0       # 有資料進來，真的可以下載了
                log.event("quota is back")
        for t in sorted(self.tasks, key=lambda t: not t.rush):
            if room <= 0:
                break
            if t.state == WAIT and not t.busy and str(t.part).lower() not in parts:     # 剛暫停的要等舊執行緒結束
                if not self._stage(t):
                    if t.note != "等前面的處理完":
                        t.note = "等前面的處理完"
                        t.say(tr("比較快的硬碟快滿了，等前面的檔案處理完再開始"))
                    continue
                if short := self._short_for(t):
                    if t.note != "等待空間":
                        t.note = "等待空間"
                        t.say(tr("磁碟空間不足，還差 {0:.2f} GB，清出空間後自動開始", short / GB))
                    self.space_short = max(self.space_short, short)
                    continue
                t.stop = threading.Event()
                t.state, t.note = RUN, ""
                t.mark = (time.monotonic(), t.done)
                self.worked = True
                if self.probing:
                    self.probe.append((t, t.done))
                t.thread = threading.Thread(target=self._work, args=(t, t.stop), daemon=True)
                t.thread.start()
                room -= 1
        self.changed.emit()

    def _tick(self):
        now, active, got = time.monotonic(), False, 0
        last, self.ticked = self.ticked, now
        wall, self.wall = self.wall, time.time()
        if self.wall - wall > 30:               # 計時器每 0.5 秒執行一次，隔這麼久代表電腦睡眠過
            self._wake_up()
        for t in self.tasks:
            if (t.note == "驗證中" or t.x == "run") and not extractor.pause.is_set() and last < now:
                t.toil += min(now - last, 2)
            if t.state == RUN:
                active = True
                t0, d0 = t.mark
                if now > t0:
                    v = max(0, t.done - d0) / (now - t0)
                    got += max(0, t.done - d0)
                    t.speed = t.speed * 0.75 + v * 0.25 if t.speed else v
                    if t.speed < 1024 and not v:
                        t.speed = 0
                t.mark = (now, t.done)
        if got:
            self.measure(now, got, sum(t.speed for t in self.tasks if t.state == RUN))
        elif not active:
            self.last_tick = 0.0
        if active or self.x_group or any(t.state == WAIT for t in self.tasks):
            self._fill()
        if self.sweep and now >= self.sweep:
            self.sweep = 0.0
            gc.collect()                        # 沒有人使用的舊連線在這時關閉；還在用的不受影響
        self._extract_next()
        self._purge()
        if now >= self.next_save:
            self.next_save = now + SAVE_EVERY
            self._save()
        if self.stats_dirty and now >= self.next_stats:
            self.next_stats = now + 60
            self.save_stats()
        awake = active or bool(self.x_group) or bool(self.h_task) or self.keep_awake
        if os.name == "nt" and awake != self._awake:    # 下載期間不自動睡眠
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if awake else 0x80000000)
            self._awake = awake

    def _purge(self, force=False):
        now = time.monotonic()
        for item in [p for p in self.purge if not p[0].busy and (force or now >= p[1])]:
            t = item[0]
            self.purge.remove(item)
            if any(str(o.part).lower() == str(t.part).lower() for o in self.tasks):
                continue                        # 已重新加入，暫存檔由新任務接手
            try:
                os.remove(long_path(t.part))
            except FileNotFoundError:
                pass
            except OSError as e:
                log.error("delete partial file", e)

    @staticmethod
    def _new_http():
        return httpx.Client(timeout=httpx.Timeout(60, connect=30), follow_redirects=True)

    def _wake_up(self):
        """電腦剛從睡眠醒來：原本的連線多半已經失效，中斷後重新連線，不用等到逾時。"""
        log.event("computer woke up")
        self._awake = None                      # 重新要求 Windows 不要自動睡眠
        self.http = self._new_http()            # 閒置的舊連線也已失效，換一組新的
        self.client.renew()
        self.sweep = time.monotonic() + 90      # 舊的不能直接關閉，可能還有執行緒在用；等它們都結束再回收
        for t in self.tasks:
            if t.state == RUN:
                with self.lock:
                    t.stop.set()
                    t.state, t.speed, t.note = WAIT, 0, ""
                    sock = t.sock
                t.say(tr("電腦從睡眠醒來，重新連線"))
                if sock is not None:
                    try:
                        socket.socket.shutdown(sock, socket.SHUT_RDWR)
                    except (OSError, TypeError, ValueError):
                        pass                    # 已經關閉，或不是一般的連線；讓它自己逾時

    # ---------- 磁碟空間 ----------
    def free(self, path):
        """可用空間；兩秒內重複查詢用快取。

        硬碟很忙時，查詢可能要等，所以舊一點的先回傳，同時在背景更新；完全沒有或太舊的才直接查。
        """
        p = Path(path)
        key, now, cache = p.anchor.lower(), time.monotonic(), self._free

        def ask(p=p):
            while not p.exists() and p != p.parent:
                p = p.parent
            return shutil.disk_usage(p).free

        def later():
            try:
                cache_now = ask(), time.monotonic()
                if self._free.get(key) is old:      # 期間有檔案增減，快取已經清掉的，不能放回舊的
                    self._free[key] = cache_now
            except OSError:
                if self._free.get(key) is old:
                    self._free.pop(key, None)
            finally:
                self._asking.discard(key)
        old = cache.get(key)
        if not old or now - old[1] > 30:
            try:
                cache[key] = old = ask(), now
            except OSError:
                return 0
        elif now - old[1] > 2 and key not in self._asking:
            self._asking.add(key)
            threading.Thread(target=later, daemon=True).start()
        return old[0]

    @staticmethod
    def drive(path):
        return Path(path).anchor.lower()

    def x_parent(self, t):
        return self.unzip["folder"] or str(t.final.parent)

    def sweep_stages(self):
        """開啟程式後，在背景清掉上次解壓縮到一半留下的暫存資料夾。"""
        disks = {}
        for p in extractor.unfinished():
            disks.setdefault(self.drive(p), []).append(p)
        line = [(self.turns.queue(d, Turns.SWEEP), ps) for d, ps in disks.items()]      # 先排好，解壓縮才不會搶先

        def work():
            try:
                for ticket, ps in line:
                    self.turns.wait(ticket, self.closing)
                    if n := extractor.sweep(ps):
                        log.event(f"removed {n} unfinished extraction folder(s)")
                    self.turns.leave(ticket)
            except Stopped:
                pass
            except Exception as e:
                log.error("sweep", e)
            finally:
                for ticket, _ in line:
                    self.turns.leave(ticket)
        if line:
            threading.Thread(target=work, daemon=True).start()

    def _short_for(self, t):
        """開始下載 t 之前還差多少空間；0 表示足夠。"""
        d = self.drive(t.folder)
        need = t.size - t.done
        need += sum(o.size - o.done for o in self.tasks if o.state == RUN and self.drive(o.folder) == d)
        for g in self.groups(self.tasks):       # 先保留等待解壓縮的空間：先解完再下載下一個
            if g[0].x in ("wait", "run") and self.drive(self.x_parent(g[0])) == d:
                need += g[0].x_need or int(sum(o.size for o in g) * GROWTH)
        return max(0, need + self.reserve - self.free(t.folder))

    # ---------- 先下載到比較快的硬碟 ----------
    def can_fast(self, t):
        """t 還沒開始，可以先下載到比較快的硬碟：兩邊是不同的硬碟，而且原本的位置沒有已經下載的部分。"""
        return bool(self.fast and not t.home and not t.lock and not t.done and not t.exists and t.state in (WAIT, PAUSE)
                    and self.drive(self.fast) != self.drive(t.folder) and not there(t.path) and not there(t.part))

    def via_fast(self, g):
        return bool(g[0].home) or all(self.can_fast(t) for t in g)

    def _stage(self, t):
        """要開始下載 t：決定先放到比較快的硬碟，還是直接下載到儲存資料夾。回傳 False 表示先等一下。

        分割檔要整套放得下才放過去，否則每一套都只下載一部分，誰也不能解壓縮，就會卡住。
        """
        if t.home:
            if t.done or there(Path(t.folder).anchor):
                return True
            t.folder, t.home = t.home, ""       # 那顆硬碟不見了
            t.look_at_disk()
            return True
        if not self.can_fast(t):
            return True
        g = self.group_of(t)
        if not all(self.can_fast(o) for o in g):
            return True
        here, need = [o for o in (*self.tasks, *self.carry) if o.home], sum(o.size for o in g)
        free = self.free(self.fast) - max(self.reserve, FAST_KEEP)
        left = free - sum(o.size - o.done for o in here if o.state != DONE)
        if need <= left:
            for o in g:
                o.home, o.folder = o.folder, str(Path(self.fast) / o.xh)
            t.say(tr("先下載到 {0}，完成後再放到 {1}", self.fast, t.home))
            return True
        moving_on = any(o.state in (RUN, WAIT) or o.x in ("wait", "run") or o.haul not in ("space", "error") and self._settled(o) for o in here)
        if moving_on and need <= free + sum(min(o.done, o.size) for o in here):
            return False                        # 前面的處理完就放得下
        t.say(tr("比較快的硬碟放不下，直接下載到儲存資料夾"))
        return True

    def _settled(self, t):
        """已經不用留在比較快的硬碟：不用解壓縮、解好了，或解不了要等使用者處理。"""
        if not t.home or t.state != DONE or t.busy or t in self.x_group or t.x_note == "ask":
            return False
        g = self.group_of(t) if t in self.tasks else [t]
        if t.x == "wait":
            return not all(o.home for o in g)       # 同一套有的已經搬走了：全部搬到一起才能解
        if t.x != "parts":
            return t.x in ("", "ok", "skip", "fail")
        return all(o.state == DONE for o in g) and (not self.complete(g) or all(o.x_tried == len(g) for o in g))      # 缺少的分割檔不在清單裡

    def _haul_next(self):
        """把處理好的檔案從比較快的硬碟搬到儲存資料夾，一次一個。"""
        ready = [t for t in (*self.tasks, *self.carry) if t.home]
        for t in ready:
            if t is not self.h_task:
                t.haul = "" if not self._settled(t) else t.haul or "wait"
        if self.h_task or self.last_lap or extractor.pause.is_set() or self.hold_why in ("paused", "battery"):
            return
        for t in ready:
            if not t.haul or time.monotonic() < t.h_next:
                continue
            if not there(t.path):               # 解壓縮後已經刪除，沒有東西要搬
                self._settle(t)
                continue
            if self.free(t.home) < t.size + self.reserve:
                if t.haul != "space":
                    t.say(tr("儲存資料夾的空間不足，清出空間後自動搬過去"))
                t.haul, t.h_why, t.h_next = "space", tr("檔案已經下載好，暫時放在 {0}。儲存資料夾清出空間後，會自動搬過去。", t.path.parent), time.monotonic() + 5
                continue
            turn = self.turns.grab({self.drive(t.home)})
            if not turn:
                continue
            t.haul, t.h_pct, t.h_why, self.worked = "run", 0, "", True
            self.h_task, self.h_turn, self.h_stop = t, turn, threading.Event()
            self.h_thread = threading.Thread(target=self._haul_work, args=(t, self.h_stop), daemon=True)
            self.h_thread.start()
            break
        self.carry = [t for t in self.carry if t.home]

    def _haul_work(self, t, stop):
        try:
            result = self._haul(t, stop)
        except (Stopped, OSError) as e:
            result = e
        except Exception as e:
            log.error("haul", e)
            result = e
        try:
            self._hauled.emit(t, result)
        except RuntimeError:
            pass                                # 程式正在結束

    def _haul(self, t, stop):
        """複製到儲存資料夾，寫完才換成正式的名稱，最後刪除原本的。回傳檔名。"""
        src, dst, temp = t.path, t.final, moving(t)

        def check():
            while extractor.pause.is_set() and not stop.wait(0.2):
                pass
            if stop.is_set():
                raise Stopped
        os.makedirs(long_path(dst.parent), exist_ok=True)
        if there(dst):                          # 上次搬好了，還沒刪除原本的就結束程式；或別人放了同名的檔案
            same = size_of(dst) == t.size and os.path.isfile(long_path(dst))
            if same:
                with open(long_path(dst), "rb") as f:
                    same = not t.size or verify(f, t.key, check)
            if not same:
                dst = next(p for n in range(2, 10000) if not there(p := dst.with_name(f"{dst.stem} ({n}){dst.suffix}")))
        if not there(dst):
            try:
                with open(long_path(src), "rb") as a, open(long_path(temp), "wb") as b:
                    n = 0
                    while data := a.read(8 << 20):
                        check()
                        b.write(data)
                        n += len(data)
                        t.h_pct = min(100, n * 100 // max(1, t.size))
                    b.flush(); os.fsync(b.fileno())
                if n != t.size:
                    raise OSError(tr("檔案大小不對"))
                extractor.mark_from_web(temp.parent, [temp.name])
                os.rename(long_path(temp), long_path(dst))
            except BaseException:
                try:
                    os.remove(long_path(temp))
                except OSError:
                    pass
                raise
        for n in range(5):                      # 防毒軟體可能正在掃描
            try:
                os.remove(long_path(src))
                break
            except FileNotFoundError:
                break
            except OSError as e:
                if n == 4:
                    log.error("remove hauled file", e)
                time.sleep(0.4)
        return dst.name

    def _on_hauled(self, t, result):
        self.turns.leave(self.h_turn)
        self.h_task, self.h_turn = None, None
        self._free.clear()
        self.next_save = 0.0
        if isinstance(result, Stopped):
            t.haul = "wait"
        elif isinstance(result, Exception):
            why = getattr(result, "strerror", None) or str(result)
            if t.haul != "error" or t.h_why != why:
                t.say(tr("無法搬到儲存資料夾：{0}。會自動再試", why))
            t.haul, t.h_why, t.h_next = "error", tr("檔案已經下載好，暫時放在 {0}。無法搬到儲存資料夾：{1}。會自動再試。", t.path.parent, why), time.monotonic() + 30
        else:
            old = str(t.path)
            t.parts = [*t.parts[:-1], result]
            row = self.history.get(t.id)
            self._settle(t)
            if row and len(row) > 3 and row[3] == old:
                row[3] = str(t.path)
                self.save_history()
            t.say(tr("已搬到儲存資料夾"))
        self._fill()
        self._extract_next()

    def _settle(self, t):
        """不再使用比較快的硬碟，空的資料夾一起收掉。"""
        up, top = t.path.parent, Path(t.folder)
        t.folder, t.home, t.haul, t.h_why, t.h_next = t.home, "", "", "", 0.0
        self.next_save = 0.0
        while up == top or top in up.parents:
            try:
                os.rmdir(long_path(up))         # 不是空的，系統不會刪
            except OSError:
                break
            up = up.parent

    def pause_extract(self, on):
        """有人在用電腦時先停住解壓縮，離開後從原處繼續。"""
        if on == extractor.pause.is_set():
            return
        if on:
            extractor.pause.set()
        else:
            extractor.pause.clear()
            self._extract_next()

    def one_set(self, tasks):
        """是不是剛好一整套分割檔：少選一個就解不開，不用問要下載哪些。"""
        return len(tasks) > 1 and all(extractor.volume_of(t.name) for t in tasks) and len(self.groups(tasks)) == 1

    def will_extract(self, t):
        return (self.unzip["on"] and extractor.volume_of(t.name) is not None
                and (self.unzip["scope"] == "all" or bool(self.passwords_for(t)[0])))

    def forget_checks(self):
        """密碼可能換過了，全部重新驗證。讀過的加密資料還留著，所以很快。"""
        self.pw_turn += 1
        for t in self.tasks:
            t.pw_tries, t.pw_bad = 0, ""

    def early_passwords(self):
        """RAR5 不用等下載完就能驗證密碼。每秒執行一次，一次處理一個。

        加入清單後就先抓開頭的 64 KB 來看，使用者還在電腦前就知道密碼對不對；抓不到的，等開始下載後再從暫存檔讀。
        """
        if not self.unzip["on"]:
            return
        for t in self.tasks:
            if self.pw_busy and self.peeking:
                return
            if t.pw_bad or t.lock or t.state not in (RUN, WAIT, PAUSE, DONE) or t.state == DONE and t.x != "parts" or not extractor.is_rar(t.name):
                continue
            v = extractor.volume_of(t.name)
            if not v or (v[1] or 1) != 1 or not self.will_extract(t):
                continue
            here = t.done >= min(t.size, PW_HEAD) and t.size
            if t.rar or here:
                if not self.pw_busy:
                    self._check_password(t)
            elif t.state in (WAIT, PAUSE) and not self.peeking and t.peeks < 3 and time.monotonic() >= self.peek_at and not self.offline and self.quota_until <= time.time():
                self._look_ahead(t)

    def _check_password(self, t):
        own, common = self.passwords_for(t)
        own = [p for o in self.group_of(t) for p in self.passwords_for(o)[0]] or own
        tries, path, known = list(dict.fromkeys([*own, *common])), t.path if t.state == DONE else t.part, t.rar

        def work():
            lock = lock_of(known) if known else None
            if not known:
                with open(long_path(path), "rb") as f:
                    lock = extractor.rar_lock(f.read(PW_HEAD))
            if not lock:
                return "ok", text_of(lock)          # 沒有加密，或看不出來：等解壓縮時再說
            every = [*tries, *(p.split()[0] for p in own if len(p.split()) > 1)]       # 解壓縮時也會試第一段
            return "ok" if any(extractor.rar_opens(lock, p) for p in every) else "wrong" if own else "none", text_of(lock)

        def then(result):
            self.pw_busy = False
            if t not in self.tasks or turn != self.pw_turn:     # 檢查途中移除了，或換了密碼：這次的結果不算
                return
            if not isinstance(result, tuple):                   # 剛好在改名，或被防毒軟體占用：再試幾次就好
                t.pw_tries += 1
                t.pw_bad = "ok" if t.pw_tries >= 5 else ""
                return
            t.pw_bad, t.rar = result
            if t.pw_bad in ("wrong", "none"):
                t.say(tr("先檢查了密碼：不對，請重新輸入") if own else tr("先檢查了壓縮檔：需要解壓縮密碼，請輸入"))
                self.bad_password.emit(t)
        self.pw_busy, turn = True, self.pw_turn
        self.ask(work, then)

    def _look_ahead(self, t):
        """還沒開始下載的，先抓開頭一小段。"""
        def then(result):
            self.peeking = False
            self.peeked += 1
            self.peek_at = time.monotonic() + (1 if self.peeked < 20 else 3)       # 清單很長時慢一點，不要太頻繁
            if isinstance(result, bytes):
                t.rar = text_of(extractor.rar_lock(result))
            elif isinstance(result, Quota):
                self.peek_at = time.monotonic() + 600           # 額度用完：晚一點再試，不算失敗
            else:
                t.peeks += 1                                    # 抓不到也沒關係，開始下載後還會再檢查
                self.peek_at = time.monotonic() + 30
        self.peeking = True
        self.ask(lambda: self._head(t), then)

    def _head(self, t):
        """檔案開頭的 PW_HEAD 位元組，已解密。下載方式和 _open 相同。"""
        want, quota, error = min(t.size, PW_HEAD), None, None
        for n in range(ROUTES):
            try:
                url, plain = self.client.source(t.xh, t.handle, t.token, (t.route + n) % ROUTES, t.parts[-1])
                with self.http.stream("GET", url, headers={"Accept-Encoding": "identity", "Range": f"bytes=0-{want - 1}"}) as r:
                    if r.status_code == 509:
                        quota = Quota(QUOTA_WAIT)
                        continue
                    if r.status_code == 429:
                        raise Quota(QUOTA_WAIT)
                    r.raise_for_status()
                    data = bytearray()
                    for chunk in r.iter_raw(16 * 1024):
                        data += chunk
                        if len(data) >= want or self.closing.is_set():
                            break
            except SiteError as e:
                if e.code == QUOTA:
                    quota = Quota(QUOTA_WAIT)
                error = e
                continue
            except httpx.HTTPError as e:
                error = e
                continue
            if len(data) >= want:
                data = bytes(data[:want])
                return data if plain else decryptor(t.key, 0).decrypt(data)
        raise quota or error or OSError("no data")

    def room_for_all(self):
        """整份清單放不放得下：(磁碟, 需要, 可用, 照順序放得下幾個檔案, 共幾個檔案)；都放得下就是 None。"""
        todo = [t for t in self.tasks if t.state != DONE or t.x in ("wait", "parts", "hold", "run")]
        bad = lambda ts: next(((w, free, full) for w, free, _, full in self._plan(ts) if full and full + self.reserve > free), None)
        if not (hit := bad(todo)):
            return None
        groups = self.groups(todo)
        low, high = 0, len(groups)                  # 放得下的組數
        while high - low > 1:
            mid = (low + high) // 2
            low, high = (low, mid) if bad([t for g in groups[:mid] for t in g]) else (mid, high)
        where, free, full = hit
        return Path(where).anchor, full, free, sum(len(g) for g in groups[:low]), len(todo)

    def space_plan(self, new):
        """加上 new 之後，各磁碟的需求：[(資料夾, 可用, 只下載需要, 含解壓縮需要)]"""
        return self._plan([t for t in [*self.tasks, *new] if t.state != DONE or t.x in ("wait", "parts", "hold", "run")])

    def _plan(self, todo):
        where, down, full, peak = {}, {}, {}, {}
        for g in self.groups(todo):
            if self.via_fast(g):                    # 只算儲存資料夾；比較快的硬碟放不下時會自動等待
                size, home = sum(t.size for t in g), self.drive(g[0].goal)
                where.setdefault(home, g[0].goal)
                zipped = self.will_extract(g[0])
                if zipped:
                    dst = self.drive(self.x_parent(g[0]))
                    where.setdefault(dst, self.x_parent(g[0]))
                    full[dst] = full.get(dst, 0) + (g[0].x_need or int(size * GROWTH))
                else:
                    down[home] = down.get(home, 0) + size
                if not zipped or self.unzip["after"] != "delete" or self.unzip.get("ask"):
                    full[home] = full.get(home, 0) + size
                continue
            src = self.drive(g[0].folder)
            where.setdefault(src, g[0].folder)
            size, left = sum(t.size for t in g), sum(t.size - t.done for t in g)
            down[src] = down.get(src, 0) + left
            full[src] = full.get(src, 0) + left
            if not self.will_extract(g[0]):
                continue
            out = g[0].x_need or int(size * GROWTH)
            dst = self.drive(self.x_parent(g[0]))
            where.setdefault(dst, self.x_parent(g[0]))
            if dst == src and self.unzip["after"] == "delete" and not self.unzip.get("ask"):
                full[src] += max(0, out - size)                 # 解完就刪，只留較大的那一份
                peak[src] = max(peak.get(src, 0), min(out, size))   # 正在解的那一組，兩份同時存在
            else:
                full[dst] = full.get(dst, 0) + out
        return [(where[d], self.free(where[d]), down.get(d, 0), full.get(d, 0) + peak.get(d, 0)) for d in where]

    # ---------- 解壓縮 ----------
    @staticmethod
    def groups(tasks):
        """把分割檔收成一組並依編號排序；其他檔案各自一組。

        只有同一個連結、同一個資料夾的才算同組；跨連結要使用者同意合併（join）。
        """
        by = {}
        for t in tasks:
            v = extractor.volume_of(t.name)
            home = (t.goal.lower(), t.join) if t.join else (t.xh, t.goal.lower(), *t.inside)
            key = (home, v[0]) if v else id(t)
            by.setdefault(key, []).append((v[1] or 1 if v else 1, t))
        out = []
        for g in by.values():
            sub = {None: g}
            if len({i for i, _ in g}) < len(g):     # 編號重複：同一個連結下載了不只一次，依批次分開
                sub = {}
                for i, t in g:
                    sub.setdefault((t.batch, t.bare or t.parts[0]), []).append((i, t))
            out += [[t for _, t in sorted(x, key=lambda p: p[0])] for x in sub.values()]
        return out

    @staticmethod
    def complete(g):
        """編號從 1 開始且連續，沒有重複。最後面缺少的要解壓縮時才知道。"""
        return [(extractor.volume_of(t.name) or (0, 1))[1] or 1 for t in g] == list(range(1, len(g) + 1))

    def group_of(self, t):
        return next(g for g in self.groups(self.tasks) if t in g)

    def join_candidates(self):
        """可能屬於同一套、但來自不同連結的分割檔。"""
        by = {}
        for g in self.groups(self.tasks):
            if all(t.x == "parts" and t.state == DONE for t in g):
                if kind := extractor.volume_of(g[0].name):
                    by.setdefault((g[0].goal.lower(), kind[0]), []).append(g)
        out = []
        for gs in by.values():
            merged = sorted((t for g in gs for t in g), key=lambda t: extractor.volume_of(t.name)[1] or 1)
            if len(gs) > 1 and self.complete(merged):
                out.append(merged)
        return out

    def join_group(self, g):
        for t in g:
            t.join = "+".join(sorted({o.xh for o in g}))
        self.extract(g[:1])
        self._extract_next()

    def _on_finished(self, t, stop, state):
        with self.lock:
            finished = state == DONE and t.stop is stop and t in self.tasks      # 暫停的瞬間剛好下載完，仍算完成
            if (stop.is_set() or t.stop is not stop) and not finished:
                return self._fill()             # 期間已被暫停或移除
            t.held = t.held and state != DONE
            quota = state.startswith(("quota:", "busy:"))
            t.state, t.note, t.speed = WAIT if state == "conflict" or state.startswith("offline:") or quota else state, "", 0
        if state.startswith("offline:") and float(state[8:]) > self.online_at:
            self._go_offline()
        if quota:
            self._hold_for_quota(t, int(state.split(":")[1]), state.startswith("busy:"))
        self._free.clear()
        self.next_save = 0.0
        if state == "conflict":
            self._move_aside(t)
        if state == DONE:
            t.ended, t.rush, t.fresh = time.time(), False, True
            old = self.history.get(t.id)        # 重新下載時沒有寫用途，沿用以前的
            more = {k: v for k, v in (("title", t.title if t.title != "transfer" else ""), ("message", t.message)) if v}
            self.history[t.id] = row_of(t.name, t.size, int(time.time()), str(t.path), t.memo or (full_row(old)[4] if old else ""), more)
            self.save_history()
            if not t.kept:                      # 沿用原有檔案的沒有下載，不計入統計
                self.count(t.size)
            self._drop_old(t)
            want, t.x_want = t.x_want, ""
            if (want == "yes" and extractor.volume_of(t.name) or not want and self.will_extract(t)) and not t.kept:
                self.extract([t])
        self._fill()
        self._extract_next()

    def _drop_old(self, t):
        """重新下載完成後，把換下來的舊檔案移到資源回收筒。"""
        old, t.old = t.old, ""
        if not old:
            return
        try:
            trash(old)
            t.say(tr("舊檔案已移到資源回收筒"))
        except OSError as e:
            log.error("trash old file", e)
            t.say(tr("舊檔案無法移到資源回收筒，已改名為「{0}」保留", Path(old).name))

    def _go_offline(self):
        """停止開始新的下載，在背景定期確認，連得到網站就全部繼續。"""
        if self.offline:
            return
        self.offline = True
        log.event("offline")

        def work():
            n = 0
            while not self.closing.wait(NET_WAIT[min(n, len(NET_WAIT) - 1)]):
                n += 1
                idle = not any(t.state == WAIT for t in self.tasks)     # 沒有任務在等，就不用一直測
                if idle or self.client.reachable():
                    try:
                        self._online.emit()
                    except RuntimeError:
                        pass
                    return
        threading.Thread(target=work, daemon=True).start()

    def _on_online(self):
        self.offline, self.online_at = False, time.monotonic()
        log.event("online")
        for t in self.tasks:
            if t.state == WAIT and t.note == "等待網路":
                t.say(tr("網路已恢復"))
        self._fill()

    def _hold_for_quota(self, t, wait, busy=False):
        """額度用完或要求太頻繁：所有等待中的任務一起等到同一個時間。

        額度的部分不會照網站說的時間（或猜的時間）等到底：實際上常常提早就能下載，
        所以先等一分鐘就再試，不行再越等越久。
        """
        now = time.time()
        wait = min(max(wait, 0), DAY)           # 網站給的數字不合理時，最多等一天
        self.probing, self.probe = False, []
        if busy:
            until = now + wait
            if until > self.quota_until:
                self.quota_until, self.hold_busy = until, True
            log.event(f"too many requests, wait {wait}s")
            t.say(tr("網站要求放慢，預計 {0} 自動繼續", when_text(self.quota_until)))
            return
        site = now + wait + QUOTA_PAD if wait else 0.0
        if self.quota_until <= now:             # 同時下載的好幾個一起遇到，只算一次
            step = QUOTA_STEPS[min(self.quota_tries, len(QUOTA_STEPS) - 1)]
            self.quota_tries += 1
            self.quota_until, self.hold_busy = min(now + step, site or now + step), False
        self.quota_site = site
        log.event(f"quota refused, site says {wait}s, next try in {self.quota_until - now:.0f}s")
        t.say(self.quota_text())

    def receiving(self):
        """有沒有檔案正在接收資料。"""
        return any(t.state == RUN and t.sock is not None for t in self.tasks)

    def quota_text(self):
        """額度等待中的說明，清單的紀錄和視窗下方共用。"""
        until = when_text(self.quota_until)
        if self.receiving():
            return tr("網站暫時不讓更多檔案同時下載，預計 {0} 自動再試", until)
        if self.quota_site > self.quota_until + 1:
            return tr("流量額度用完，網站說 {0} 恢復，會提早在 {1} 先試", when_text(self.quota_site), until)
        return tr("流量額度用完，預計 {0} 自動再試", until)

    def retry_quota(self):
        """使用者按「立即重試」或「開始」：不再等，馬上開始到設定的數量。"""
        if self.quota_until and not self.hold_busy:
            self.quota_until, self.quota_tries, self.probing, self.probe = 0.0, 0, True, []
            self._fill()

    # ---------- 重新下載 ----------
    def ask(self, work, then):
        """在背景執行 work，完成後在主執行緒呼叫 then(結果)；出錯時結果是那個例外。"""
        def run():
            try:
                result = work()
            except Exception as e:
                result = e
            try:
                if not self.closing.is_set():
                    self._answer.emit(then, result)
            except RuntimeError:
                pass                            # 程式正在結束
        threading.Thread(target=run, daemon=True).start()

    @Slot(object, object)
    def _on_answer(self, then, result):
        if not self.closing.is_set():
            then(result)

    def can_again(self, t):
        """可以重新下載：已經下載完，而且沒有在解壓縮。"""
        return t.state == DONE and not t.lock and not t.busy and not t.home and t.x not in ("run", "wait") and t not in self.x_group

    def whole_sets(self, tasks):
        """tasks 有沒有包含每一套分割檔的全部；只有一部分時，新檔案不能改名或換資料夾，否則無法解壓縮。"""
        return all(o in tasks for g in self.groups(self.tasks) if len(g) > 1 and any(t in g for t in tasks) for o in g)

    def again(self, tasks, keep=False, unzip=True):
        """從頭下載已完成的檔案。keep：舊檔案留著，新檔案另外命名；否則新檔案驗證後才換掉舊的。回傳實際開始幾個。"""
        tasks = [t for t in tasks if t in self.tasks and self.can_again(t)]
        if keep and tasks and self.whole_sets(tasks):
            for g in self.groups(tasks):
                if len(g) > 1:                  # 分割檔改名就認不出來，所以整套放進新資料夾
                    self.allocate(g)
                elif there(g[0].path):
                    self._number(g[0])
        for t in tasks:
            t.swap, t.x_want = True, "yes" if unzip else "no"
            t.rar, t.peeks = "", 0
            t.x = t.x_note = t.x_why = t.x_dir = t.fail = t.note = t.old = t.pw_bad = ""
            t.x_own, t.x_need, t.x_pct, t.x_tried, t.kept, t.held, t.start_at = False, 0, 0, 0, False, False, None
            try:
                if there(t.part):
                    os.remove(long_path(t.part))        # 從頭下載，不沿用以前留下的暫存檔
            except OSError as e:
                log.error("old part", e)
            t.state, t.stop, t.route = WAIT, threading.Event(), 0
            t.look_at_disk()
            t.say(tr("重新下載"))
        self.next_save = 0.0
        self._fill()
        return len(tasks)

    def _number(self, t):
        """改成「檔名 (2).zip」這種沒有人用的名稱。"""
        stem, ext = os.path.splitext(re.sub(r" \(\d+\)(?=(\.[^.]*)?$)", "", t.parts[-1]))
        used = {str(p).lower() for o in self.tasks if o is not t for p in (o.path, o.final)}
        for n in range(2, 10000):
            p = t.path.with_name(f"{stem} ({n}){ext}")
            if not there(p) and str(p).lower() not in used and not there(p.with_name(f"{p.name}.{t.handle}.part")):
                t.parts = [*t.parts[:-1], p.name]
                return
        raise RuntimeError(tr("找不到可用的檔案名稱"))

    def look_up(self, link, password, folder):
        """讀取一個連結的檔案，不影響正在讀取的其他連結。在背景執行緒呼叫。"""
        try:
            return self._list(link, password, None, folder)
        except Stopped:
            raise RuntimeError(tr("讀取中斷，請再試一次")) from None

    def extract(self, tasks):
        """排入解壓縮；分割檔會連同整組。"""
        for t in tasks:
            if t.state != DONE or extractor.volume_of(t.name) is None or t.x == "run":
                continue
            g = self.group_of(t)
            ready = all(o.state == DONE for o in g) and self.complete(g)
            for o in g:
                if o.state == DONE:
                    o.x, o.x_note, o.x_why, o.x_tried = "wait" if ready else "parts", "", "", 0
        self.changed.emit()

    def rest_until(self):
        """每組解壓縮之間讓硬碟降溫：回傳休息到什麼時候，0 表示不用休息。"""
        until = self.x_ended + self.unzip.get("rest", 0) * 60
        return until if self.x_ended <= time.time() < until else 0      # 時鐘往回調時不要一直等

    def skip_rest(self):
        self.x_ended = 0.0
        self._extract_next()

    def _extract_next(self):
        self._haul_next()
        if self.x_group:
            return
        resting = self.rest_until()
        for g in self.groups(self.tasks):
            t = g[0]
            if t.x == "hold" and self.free(self.x_parent(t)) >= t.x_need + self.reserve:
                self.extract([t])
            if any(o.x == "parts" and o.x_tried != len(g) for o in g) and all(o.state == DONE for o in g) and self.complete(g):
                self.extract([o for o in g if o.x == "parts"][:1])
            if t.x != "wait" or resting or self.last_lap or extractor.pause.is_set() or self.hold_why in ("paused", "battery"):
                continue
            if any(o.haul for o in g):
                continue                        # 正在搬，搬完再解
            turn = self.turns.grab({self.drive(self.x_parent(t)), *(self.drive(o.folder) for o in g if not o.home)})      # 比較快的硬碟可以同時下載和驗證，不用輪流
            if not turn:
                continue                        # 硬碟正在驗證或清理，等它做完
            own, common = self.passwords_for(t)
            own = [p for o in g for p in self.passwords_for(o)[0]] or own
            u = self.x_cfg = dict(self.unzip)       # 記住開始時的設定，途中改選項不影響這一組
            self.worked, self.x_cancel = True, False
            self.x_group, self.x_stop, self.x_begin = g, threading.Event(), time.time()
            for o in g:
                o.x, o.x_pct, o.toil, o.x_kind = "run", 0, 0.0, ""
            args = (u["tool"], [str(o.path) for o in g], self.x_parent(t), [*own, *common], u["clash"], self.x_stop)
            def using(kind, name, g=g):         # 會在解壓縮的執行緒裡呼叫
                for o in g:
                    o.x_kind = kind
                g[0].say(tr("開始解壓縮（{0}）", name) + (tr("（{0} 個分割檔）", len(g)) if len(g) > 1 else ""))
            self.x_info = {"guard": lambda g=g: self._neighbours(g), "using": using}
            self.x_turn = turn
            self.x_thread = threading.Thread(target=self._x_work, args=(g, args), daemon=True)
            self.x_thread.start()
            self.changed.emit()
            return

    def _neighbours(self, g):
        """解壓縮目的地裡，屬於其他任務的檔案或資料夾名稱（小寫），覆蓋時不能碰。"""
        root, out = Path(self.x_parent(g[0])), set()
        for t in list(self.tasks):              # 會在解壓縮的執行緒裡呼叫
            if t not in g and not t.lock:
                for p in (t.path, t.part, t.final):
                    if root in p.parents:
                        out.add(p.relative_to(root).parts[0].lower())
        return out

    def _x_work(self, g, args):
        turn = self.x_turn
        def progress(pct):
            for o in g:
                o.x_pct = pct
        try:
            result = extractor.extract(*args, progress, self.reserve, self.x_cfg.get("level", "normal"), self.x_cfg.get("flat", False), self.x_info)
        except extractor.Cancelled:
            result = None
        except extractor.ExtractError as e:
            result = e
        except Exception as e:
            log.error("extract", e)
            result = extractor.ExtractError("broken", tr("解壓縮失敗：{0}", e))
        finally:
            self.turns.leave(turn)
        try:
            self._x_finished.emit(result)
        except RuntimeError:
            pass

    def _on_extracted(self, result):
        g, self.x_group = self.x_group, []
        self.turns.leave(self.x_turn)
        now = time.time()
        if isinstance(result, tuple) or result is not None and now - self.x_begin >= 30:
            self.x_ended = now                  # 密碼錯誤等很快就結束的不算，不用休息
        self._free.clear()
        self.next_save = 0.0
        if g and "instead" in self.x_info:
            g[0].say(tr("選項裡的程式不適用這個檔案，已改用 {0}", self.x_info["instead"]))
        if isinstance(result, tuple):
            dest, used = result
            for t in g[:used]:
                t.x, t.x_dir, t.x_note, t.x_why, t.x_own = "ok", dest, "", "", self.x_info.get("own", False)
                t.ended, t.x_unsure, t.fresh = now, used is None, True
                if t.id in self.history:        # 壓縮檔可能會刪除，下載紀錄改指向解開後的資料夾
                    name, size, when, _, memo, more = full_row(self.history[t.id])
                    if t is g[0] and self.x_info.get("files", ([], 0))[0]:     # 分割檔只記在第一個
                        more = {**more, "files": self.x_info["files"][0], "count": self.x_info["files"][1]}
                    self.history[t.id] = row_of(name, size, when, dest, memo, more)
            self.save_history()
            for t in g[len(g) if used is None else used:]:
                t.x, t.x_note = "skip", "unused"
                t.say(tr("這個分割檔不屬於同一套，沒有用到，已保留"))
            g[0].say(tr("解壓縮完成：{0}", dest))
            if used is not None:
                self._discard(g[:used])         # 只處理實際用到的分割檔
            elif self.x_cfg["after"] != "keep":
                g[0].say(tr("無法確認用到哪些分割檔，已保留壓縮檔"))
        elif result is None:                    # 取消（移除任務或結束程式）
            left = [t for t in g if t in self.tasks]
            for t in left:
                t.x, t.x_note = ("skip", "stop") if self.x_cancel else ("wait", "")
            if left and not self.x_cancel:
                self.extract(left[:1])          # 有分割檔被移除時，會改成等待分割檔
        else:
            state = {"space": "hold", "tool": "skip", "exists": "skip", "missing": "parts"}.get(result.kind, "fail")
            for t in g:
                t.x_why = str(result)
                t.x, t.x_need = state, result.need or int(sum(o.size for o in g) * GROWTH)
                t.x_note = "解壓密碼錯誤" if result.kind == "password" else result.kind if state == "skip" else "解壓縮失敗"
                t.x_tried = len(g)
                t.say(str(result))
            log.event(f"extract failed: {result.kind}")
        self._fill()
        self._extract_next()

    def stop_extract(self):
        if self.x_group:
            self.x_cancel = True
            self.x_stop.set()

    def _discard(self, g):
        """解壓縮確定成功後處理壓縮檔。"""
        how = self.x_cfg["after"]
        if how == "keep":
            return
        if how == "delete" and self.unzip.get("ask"):       # 第一次直接刪除前先問；還沒回答就先留著
            for t in g:
                t.x_note = "ask"
                t.say(tr("還沒刪除壓縮檔，等你決定"))
            return self.doubt.emit()
        for t in g:
            try:
                if how == "delete":
                    os.remove(long_path(t.path))
                    t.say(tr("已刪除壓縮檔"))
                else:
                    trash(t.path)
                    t.say(tr("壓縮檔已移到資源回收筒"))
            except OSError as e:
                t.say(tr("壓縮檔沒有刪除：{0}", e.strerror or e))
        self._free.clear()

    def doubtful(self):
        """已經解壓縮成功，等使用者決定要不要直接刪除的壓縮檔。"""
        return [t for t in (*self.tasks, *self.leaving) if t.state == DONE and t.x == "ok" and t.x_note == "ask"]

    def spent(self):
        """已經解壓縮成功、解開的檔案也還在，可以清理的壓縮檔；回傳 (任務, 因為無法確認而略過幾個)。"""
        ok = [t for t in self.tasks if t.state == DONE and t.x == "ok" and extractor.volume_of(t.name) and t not in self.x_group and there(t.path)]
        sure = [t for t in ok if not t.x_unsure and t.x_dir and there(t.x_dir)]
        return sure, len(ok) - len(sure)

    def leftovers(self, folders, keep=()):
        """不在清單裡的暫存檔：[(路徑, 大小, 修改時間)]，大的在前面。

        folders：要找的儲存資料夾，連同裡面幾層；keep：剛移除、還能復原的任務，不算沒有用。
        """
        def parts():
            return {os.path.normcase(str(p)) for t in (*self.tasks, *self.leaving, *self.carry, *(p[0] for p in self.purge), *keep) if not t.lock for p in (t.part, moving(t))}
        used, out, seen = parts(), {}, set()
        line = [(Path(f), 1 if Path(f) == Path(Path(f).anchor) else 4) for f in folders if f]         # 磁碟機根目錄只看第一層，不要掃描整顆硬碟
        line += [(Path(str(r[3])).parent, 1) for r in list(self.history.values()) if len(r) > 3 and r[3]]
        line += [(p.parent, 1) for t in list(self.tasks) if not t.lock for p in (t.path, t.final)]
        while line and len(seen) < 20000 and not self.closing.is_set():
            folder, depth = line.pop()
            if (key := os.path.normcase(str(folder)), depth) in seen:
                continue
            seen.add((key, depth))
            try:
                with os.scandir(long_path(folder)) as items:
                    for x in items:
                        if extractor._is_link(x.path):
                            continue
                        if x.is_dir(follow_symlinks=False):
                            if depth > 1:
                                line.append((folder / x.name, depth - 1))
                        elif LEFT.fullmatch(x.name) and (path := os.path.normcase(str(folder / x.name))) not in used:
                            st = x.stat(follow_symlinks=False)
                            out[path] = folder / x.name, st.st_size, st.st_mtime
            except OSError:
                continue
        used = parts()                          # 找的途中可能有新的加入
        return sorted((v for k, v in out.items() if k not in used), key=lambda v: -v[1])

    # ---------- 統計 ----------
    def count(self, size):
        """計入今天的總量。和下載紀錄分開存，刪除紀錄或紀錄太多時數字仍然正確。"""
        day = self.today()
        day[0] += 1
        day[1] += size
        self.save_stats()

    def today(self):
        day = self.stats.setdefault(f"{date.today()}", [])
        day += [0] * (5 - len(day))             # 較早的紀錄只有前兩項
        return day

    def measure(self, now, got, speed):
        """下載期間每半秒記一次，用來算平均和最快速度。got 是這段時間收到的位元組。"""
        passed, self.last_tick = now - self.last_tick, now
        if 0 < passed < 5:                      # 剛開始或電腦睡眠過的不算
            day = self.today()
            day[2] = round(day[2] + passed, 1)
            day[3] = max(day[3], int(speed))
            day[4] += got
            self.stats_dirty = True

    def speeds(self, part):
        """(平均速度, 最快速度)；part 是日期開頭，例如「2026-12」。沒有資料時是 0。"""
        days = [v for d, v in self.stats.items() if d.startswith(part) and len(v) > 4]
        seconds = sum(v[2] for v in days)
        return (sum(v[4] for v in days) / seconds if seconds else 0, max((v[3] for v in days), default=0))

    def save_stats(self):
        if not self.stats_file:
            self.stats_dirty = False
        else:
            try:
                if "stats" in self.unread:      # 開啟時讀不到，現在補讀並加上之後的數字
                    for day, old in self._read_stats(1).items():
                        new = self.stats.get(day, [])
                        a, b = ([*x, *[0] * (5 - len(x))] for x in (old, new))
                        self.stats[day] = [max(x, y) if i == 3 else x + y for i, (x, y) in enumerate(zip(a, b))]
                    self.unread.discard("stats")
                self.stats_file.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.stats_file.with_suffix(".tmp")
                tmp.write_text(json.dumps(self.stats), encoding="utf-8")
                os.replace(tmp, self.stats_file)
                self.stats_dirty = False        # 存成功才算，失敗的話下一輪再存
            except OSError as e:
                log.error("save stats", e)

    def _read_stats(self, tries=5):
        """讀取每日總量；沒有檔案或內容損壞時，用下載紀錄補算。讀不到檔案時丟出 OSError。"""
        out = {}
        try:
            for day, row in json.loads(store.read(self.stats_file, tries).decode("utf-8")).items():
                if len(row) not in (2, 5):
                    raise ValueError("bad stats")
                out[f"{date.fromisoformat(day)}"] = [max(0, float(x) if i == 2 else int(x)) for i, x in enumerate(row)]
            return out
        except FileNotFoundError:
            pass
        except (ValueError, TypeError, AttributeError, OverflowError) as e:
            log.error("load stats", e)
            store.set_aside(self.stats_file)
        out = {}
        for _, size, when, *_ in self.history.values():
            try:
                day = out.setdefault(f"{date.fromtimestamp(when)}", [0, 0])
                day[0] += 1
                day[1] += int(size)
            except (OSError, OverflowError, ValueError, TypeError):
                continue
        self.stats_dirty = bool(out)            # 補算出來的，要存檔
        return out

    def load_stats(self):
        try:
            self.stats = self._read_stats()
        except OSError as e:
            log.error("load stats", e)
            self.unread.add("stats")
            return
        if self.stats_dirty:
            self.save_stats()

    def totals(self):
        """[(檔案數, 位元組)]：今天、本月、全部。"""
        today = f"{date.today()}"
        return [tuple(sum(v[i] for d, v in self.stats.items() if d.startswith(part)) for i in (0, 1)) for part in (today, today[:7], "")]

    def _read_history(self, tries=5):
        """讀取下載紀錄；損壞時先保留原檔。讀不到檔案時丟出 OSError。"""
        try:
            d = json.loads(store.read(self.history_file, tries).decode("utf-8"))
            if not isinstance(d, dict):
                raise ValueError("not a dict")
            d = unseal(d)
        except FileNotFoundError:
            return {}
        except ValueError as e:
            log.error("load history", e)
            store.set_aside(self.history_file)
            return {}
        return {k: v for k, v in d.items() if isinstance(v, list) and len(v) >= 3 and isinstance(v[1], (int, float)) and sane_time(v[2])}

    def _trim_files(self):
        """壓縮檔內容占太多空間時，捨棄最舊的內容，紀錄本身保留。"""
        left = KEEP_FILES
        for k, row in sorted(self.history.items(), key=lambda kv: kv[1][2], reverse=True):
            if len(row) > 5 and row[5].get("files"):
                left -= sum(map(len, row[5]["files"]))
                if left < 0:
                    self.history[k] = row_of(*row[:5], {a: b for a, b in row[5].items() if a not in ("files", "count")})

    def purposes(self, most=20):
        """用過的用途，最近的在前面。直接從清單和下載紀錄整理，刪除紀錄後就不會再出現。"""
        rows = sorted((r for r in self.history.values() if len(r) > 4 and r[4]), key=lambda r: r[2], reverse=True)
        used = dict.fromkeys([*(t.memo for t in reversed(self.tasks) if t.memo), *(str(r[4]) for r in rows)])
        return [x for x in used if x not in self.unwanted][:most]

    def forget_purpose(self, *texts):
        """不再建議這些用途；已經寫在檔案上的不變。"""
        self.unwanted |= set(texts)
        self.keep_unwanted()

    def use_purpose(self, text):
        """使用者又輸入了，之後重新建議。"""
        if text in self.unwanted:
            self.unwanted.discard(text)
            self.keep_unwanted()

    def set_purpose(self, ids, text):
        """修改用途，清單和下載紀錄一起改。"""
        self.use_purpose(text)
        ids = set(ids)
        for t in self.tasks:
            if t.id in ids:
                t.memo = text
        for k in ids & self.history.keys():
            row = full_row(self.history[k])
            self.history[k] = row_of(*row[:4], text, row[5])
        self.save_history()
        self._save()
        self.changed.emit()

    def save_history(self):
        if not self.history_file:
            return
        if "history" in self.unread:            # 開啟時讀不到，現在補讀並合併
            try:
                self.history = {**self._read_history(1), **self.history}
                self.unread.discard("history")
            except OSError as e:
                log.error("save history", e)
                return
        if len(self.history) > 5000:
            self.history = dict(sorted(self.history.items(), key=lambda kv: kv[1][2])[-4000:])
        self._trim_files()
        try:
            self.history_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.history_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(seal(self.history), ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.history_file)
        except OSError as e:
            log.error("save history", e)
            self.on_save_fail()

    # ---------- 清單保存 ----------
    def _late_list(self):
        """開啟時讀不到清單：再試一次，讀到就和之後新增的合併。還是讀不到時回傳 False，不能存檔蓋掉原本的。"""
        try:
            old, bad = self._read_list(self.state_file)
        except FileNotFoundError:
            old, bad = [], 0
        except OSError:
            return False
        except ValueError as e:
            log.error("load list", e)
            old, bad = [], 1
        if bad:
            try:
                store.set_aside(self.state_file)
            except OSError as e:
                log.error("keep bad list", e)
                return False
        self.unread.discard("tasks")
        have = {t.id for t in self.tasks}
        self.tasks = [t for t in old if t.id not in have] + self.tasks
        log.event(f"list loaded late: {len(old)}")
        self.changed.emit()
        return True

    def _packed(self, t):
        """一個任務存檔的內容。留言可能有密碼，所以加密；加密失敗時寧可不存留言。"""
        d, rows = {k: getattr(t, k) for k in Task.SAVED}, t.log[-KEEP_LOG:]
        if t.message:
            try:
                if t.message not in self.locked:
                    self.locked[t.message] = lock_text(t.message)
                d["message"] = self.locked[t.message]
            except OSError as e:
                log.error("lock message", e)
                d["message"] = ""
            if d["message"] != t.message:
                note = note_of(t.message)
                rows = [(ts, NOTE if text == note else text) for ts, text in rows]
        return {**d, "log": rows}

    def _save(self):
        # 呼叫端只有在確認清單已落盤後才能清除待加入草稿。
        if not self.state_file:
            return True
        if "tasks" in self.unread and not self._late_list():
            return False
        text = json.dumps([self._packed(t) for t in self.tasks], ensure_ascii=False)
        if text == self._saved and self.state_file.exists():
            return True
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            if self._saved is not None and time.monotonic() >= self.next_backup and self.state_file.exists():
                shutil.copy2(self.state_file, self.backup_file)         # 上一份確定是完整的
                self.next_backup = time.monotonic() + BACKUP_EVERY
            os.replace(tmp, self.state_file)
            self._saved = text
            return True
        except OSError as e:
            log.error("save list", e)   # 下次再存
            return False

    @property
    def backup_file(self):
        return self.state_file.with_name(self.state_file.stem + ".backup.json")

    def _read_list(self, path):
        """讀取一份清單；回傳 (任務, 幾筆無法讀取)。整份壞掉時丟出 ValueError 或 OSError。"""
        rows = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            raise ValueError("not a list")
        out, bad = [], 0
        for d in rows:
            try:
                out.append(self._revive(d))
            except (TypeError, ValueError, AttributeError, KeyError, OSError, OverflowError) as e:
                log.error("load one task", e)
                bad += 1
        return out, bad

    @staticmethod
    def _revive(d):
        t = Task(**{k: v for k, v in d.items() if k in Task.SAVED})
        names = isinstance(t.parts, list) and t.parts and all(
            isinstance(p, str) and p not in ("", ".", "..") and not re.search(r"[\\/]", p) for p in t.parts)
        numbers = isinstance(t.size, int) and t.size >= 0 and isinstance(t.key, list) and (
            bool(t.lock) or len(t.key) == 8 and all(isinstance(x, int) for x in t.key))
        for key in ("expiry", "uploaded", "start_at", "ended"):      # 日期壞了只清掉日期，任務要留著
            setattr(t, key, sane_time(getattr(t, key)))
        if not (names and numbers and t.state in (WAIT, RUN, PAUSE, DONE, FAIL)
                and all(isinstance(x, str) for x in (t.link, t.xh, t.handle, t.folder, t.home, t.x, t.memo, t.message))):
            raise ValueError("bad fields")
        t.message = unlock_text(t.message)
        if t.rar != "-" and not lock_of(t.rar):
            t.rar = ""
        t.log = [(float(ts), note_of(t.message) if text == NOTE else str(text)) for ts, text in d.get("log", [])
                 if text != NOTE or t.message][-KEEP_LOG:]
        if "held" not in d and t.state == PAUSE:
            t.held = True                       # 早期的清單沒有這個欄位，當成使用者自己暫停的
        if t.x == "run":
            t.x = "wait"
        was_done = t.state == DONE
        if t.state in (RUN, WAIT):
            t.state = PAUSE
        if t.lock:
            pass                                # 還沒讀到檔案，磁碟上沒有對應的東西
        elif not was_done:
            t.look_at_disk()
        else:
            t.done = t.size                     # 完成後檔案可能被移走，仍保留紀錄
        if not t.log or t.log[-1][1] != tr("已從上次的清單載入"):
            t.say(tr("已從上次的清單載入"))
        return t

    def _load(self):
        if self.history_file:
            try:
                self.history = self._read_history()
            except OSError as e:
                log.error("load history", e)
                self.unread.add("history")      # 之後存檔前要先讀到原本的，不能直接蓋掉
        if self.stats_file:
            self.load_stats()
        if not self.state_file:
            return
        self._load_tasks()
        for t in self.tasks:                    # 舊的清單沒有完成時間，從下載紀錄找
            if t.state == DONE and not t.ended and t.id in self.history:
                t.ended = sane_time(self.history[t.id][2])

    def _load_tasks(self):
        if not self.state_file.exists():
            return                              # 第一次使用，或使用者自己刪除來清空清單
        bad, whole = 0, False
        for left in range(4, -1, -1):
            try:
                self.tasks, bad = self._read_list(self.state_file)
                break
            except OSError as e:                # 防毒軟體等可能暫時鎖住檔案，稍後再試
                if left:
                    time.sleep(0.2)
                    continue
                log.error("load list", e)
                self.unread.add("tasks")        # 檔案是好的，只是現在讀不到；見 _late_list
                self.load_problem = tr("清單檔正被其他程式占用，暫時讀不到。讀得到之後會自動加回來，不會遺失。")
                return
            except ValueError as e:
                log.error("load list", e)
            whole = True
            break
        if not (bad or whole):
            try:
                shutil.copy2(self.state_file, self.backup_file)     # 確定完整，留作備份
            except OSError as e:
                log.error("back up list", e)
            return
        kept = self.state_file
        try:                                    # 原檔留著，之後的存檔才不會蓋掉救得回來的內容
            if self.state_file.exists():
                kept = store.set_aside(self.state_file)
        except OSError as e:
            log.error("keep bad list", e)
            # 無法保存原始損壞檔時，阻止後續 _save() 覆蓋。
            self.unread.add("tasks")
        if whole:
            try:
                self.tasks, _ = self._read_list(self.backup_file)
                self.load_problem = tr("下載清單損壞，已改用備份，最近幾分鐘的變動可能遺失。")
            except (OSError, ValueError):
                self.load_problem = tr("下載清單損壞，而且沒有可用的備份，請重新加入連結。已下載一半的檔案可以接著下載。")
        else:
            self.load_problem = tr("下載清單有 {0} 筆資料無法讀取，已略過，其他的都還在。", bad)
        if kept != self.state_file:
            self.load_problem += "\n" + tr("原本的檔案保留為 {0}", kept.name)

    # ---------- 下載（背景執行緒） ----------
    def _work(self, t, stop):
        state = DONE
        try:
            t.say(tr("驗證既有的檔案") if t.exists else tr("從中斷處繼續下載") if t.done else tr("開始下載"))
            self._download(t, stop)
            t.say(tr("既有檔案的內容正確，不需要重新下載") if t.kept else tr("下載完成，內容驗證通過"))
        except Stopped:
            return                      # 狀態已由主執行緒設定
        except Conflict:
            state = "conflict"
        except Quota as q:
            state = f"{'busy' if isinstance(q, Busy) else 'quota'}:{q.wait}"
        except Offline as e:
            state = f"offline:{e.when}"
            t.say(tr("連不到 transfer.it，網路恢復後自動繼續"))
        except Exception as e:
            if stop.is_set():
                return                      # 暫停、移除或喚醒時主動中斷的連線，不算失敗
            full = isinstance(e, OSError) and e.errno == 28     # 寫到一半磁碟滿了：等空間，不算失敗
            state = WAIT if full else FAIL
            t.say(("" if full else tr("失敗：")) + explain(e))
            log.error("download", e)
            with self.lock:
                if not full and not stop.is_set():
                    t.fail = explain(e)
            self._report(e)
        try:
            self._finished.emit(t, stop, state)
        except RuntimeError:
            pass                        # 程式正在結束

    def _note(self, t, stop, text):
        with self.lock:
            if not stop.is_set():
                t.note = text

    def _pause(self, stop, sec):
        if stop.wait(sec):
            raise Stopped

    def _download(self, t, stop):
        if t.swap and there(t.path) and not os.path.isfile(long_path(t.path)):
            t.swap = False              # 同名的是資料夾，不能換掉
        if there(t.path) and not t.swap:        # 不論大小，已有檔案就不能直接覆蓋
            if size_of(t.path) != t.size or not os.path.isfile(long_path(t.path)):
                raise Conflict
            t.done = t.size
            if not self._verify(t, stop, t.path):
                raise Conflict
            t.kept, t.exists = t.exists, False
            return
        if blocked(t.path):
            raise Conflict
        os.makedirs(long_path(t.path.parent), exist_ok=True)
        fails = bad = 0
        while True:
            before = size_of(t.part) or 0
            try:
                self._fetch(t, stop)
                if self._verify(t, stop, t.part):
                    if there(t.path) and not t.swap:        # 下載期間出現的同名檔案也要保留
                        raise Conflict
                    extractor.mark_from_web(t.path.parent, [t.part.name])
                    with self.lock:             # 和暫停、移除互斥：不會在取消之後才出現完成的檔案
                        if stop.is_set():
                            raise Stopped
                        aside = self._step_aside(t) if t.swap and there(t.path) else None
                        try:
                            os.rename(long_path(t.part), long_path(t.path))     # Windows 上目的地存在時會失敗，不會覆蓋
                        except OSError as e:
                            if aside:                   # 換不成就把舊檔案放回原位
                                try:
                                    os.rename(long_path(aside), long_path(t.path))
                                except OSError as back:         # 放不回去也不能蓋掉真正的原因；舊檔案還在，只是換了名稱
                                    log.error("put old file back", back)
                                    t.say(tr("舊檔案無法移到資源回收筒，已改名為「{0}」保留", Path(aside).name))
                            if isinstance(e, FileExistsError):
                                raise Conflict from None
                            raise
                        t.swap, t.old = False, str(aside or "")
                    return
                os.remove(long_path(t.part))
                t.done = 0
                bad += 1
                if bad >= 2:
                    raise RuntimeError(tr("內容驗證連續失敗"))
                t.say(tr("內容驗證不符，重新下載"))
                self._note(t, stop, "")
            except SiteError as e:
                if e.code in PERMANENT:
                    raise
                fails += 1
                if fails > self.max_retry:
                    raise
                self._retry(t, stop, e, fails)
            except (httpx.HTTPError, OSError) as e:
                if stop.is_set():
                    raise Stopped from e            # 主動中斷的連線
                if getattr(e, "errno", None) in (13, 28):
                    raise
                if not self.client.reachable():
                    raise Offline(self.client.checked[0]) from e
                fails = 1 if t.done > before else fails + 1
                if fails > self.max_retry:
                    raise
                self._retry(t, stop, e, fails)

    @staticmethod
    def _step_aside(t):
        """舊檔案先改名讓出位置，新檔案放好後才移到資源回收筒。"""
        stem, ext = os.path.splitext(t.path.name)
        aside = next(p for n in range(1, 10000) if not there(p := t.path.with_name(f"{stem} ({tr('舊')}{n if n > 1 else ''}){ext}")))
        try:
            os.rename(long_path(t.path), long_path(aside))
        except OSError as e:
            log.error("old file is busy", e)
            raise RuntimeError(tr("舊檔案正被其他程式使用，關閉那個程式後再按「開始」，不用重新下載")) from e
        return aside

    def _retry(self, t, stop, e, fails):
        wait = min(300, 5 * 2 ** (fails - 1))
        self._note(t, stop, "等待重試")
        t.say(tr("{0}，{1} 秒後自動重試", explain(e), wait))
        self._pause(stop, wait)
        self._note(t, stop, "")

    @contextmanager
    def _open(self, t, stop, have):
        """開始接收檔案；產生 (回應, 內容是否已解密)。

        連線一開始就被切斷，或這種方式的額度用完時，依序改用其他下載方式（和瀏覽器開啟 transfer.it 網頁時相同）。
        每一種都說額度用完才真的等待。
        """
        error = quota = None                    # quota：網站說要等的秒數，0 表示沒說
        for _ in range(ROUTES):
            try:
                url, plain = self.client.source(t.xh, t.handle, t.token, t.route, t.parts[-1])
            except SiteError as e:
                if e.code == QUOTA:
                    quota = quota or QUOTA_WAIT
                    log.event(f"download route {t.route}: quota (api)")
                elif error is None and quota is None:
                    raise
                t.route = (t.route + 1) % ROUTES        # 備用的方式不能用，換下一種
                continue
            if stop.is_set():
                raise Stopped
            head = {"Accept-Encoding": "identity", **({"Range": f"bytes={have}-"} if have else {})}
            cm = self.http.stream("GET", url, headers=head)
            try:
                r = cm.__enter__()
            except (httpx.NetworkError, httpx.RemoteProtocolError) as e:
                if stop.is_set():
                    raise Stopped from e
                error = e
                log.event(f"download route {t.route} refused: {type(e).__name__}")
                t.route = (t.route + 1) % ROUTES
                continue
            try:
                if r.status_code == 509:
                    left = r.headers.get("X-MEGA-Time-Left", "")
                    quota = max(quota or 0, int(left) if left.isdigit() else QUOTA_WAIT)
                elif quota is None and error is None or r.status_code == 416 or r.status_code < 400 and not self._not_file(r, plain, t, have):
                    if quota is not None or error is not None:
                        log.event(f"download route {t.route} works")
                        t.say(tr("一般下載的額度用完，已改用網頁的下載方式") if quota is not None else tr("下載伺服器中斷連線，已改用網頁的下載方式"))
                    yield r, plain
                    return
                log.event(f"download route {t.route}: HTTP {r.status_code}")
                t.route = (t.route + 1) % ROUTES
            finally:
                cm.__exit__(None, None, None)
        if quota is not None:
            raise Quota(quota)
        raise Refused(str(error)) from error

    @staticmethod
    def _not_file(r, plain, t, have):
        """網頁的下載方式回傳的不是檔案，例如錯誤代碼。"""
        size = r.headers.get("content-length", "")
        page = r.headers.get("content-type", "").startswith(("text/", "application/json"))
        return plain and r.status_code < 300 and (page if not size else size != str(t.size - (have if r.status_code == 206 else 0)))

    def _fetch(self, t, stop):
        part = long_path(t.part)
        have = size_of(t.part) or 0
        if have > t.size:
            os.remove(part)
            have = 0
        if have == t.size:
            if not os.path.exists(part):
                open(part, "wb").close()        # 0 byte 檔案
            t.done = have
            return
        have -= have % 16
        t.done = have
        with self._open(t, stop, have) as (r, plain):
            if r.status_code == 429 or r.status_code == 503 and r.headers.get("Retry-After"):
                raise Busy(retry_after(r.headers.get("Retry-After")))
            if have and (r.status_code == 416 or r.status_code == 206 and not self._range_ok(r, have, t.size)):
                os.remove(part)                 # 續傳資訊對不上，重新下載比較安全
                t.done = 0
                raise OSError(tr("伺服器回傳的續傳位置不正確，重新下載"))
            if r.status_code >= 400:
                t.route = (t.route + 1) % ROUTES
            r.raise_for_status()
            if self._not_file(r, plain, t, have):
                t.route = (t.route + 1) % ROUTES        # 回傳的不是檔案，例如錯誤代碼
                raise Refused("unexpected size")
            if have and r.status_code != 206:
                have = t.done = 0               # 伺服器不支援續傳，從頭來
            decrypt = (lambda x: x) if plain else decryptor(t.key, have).decrypt
            stream = r.extensions.get("network_stream")
            with self.lock:                     # 和暫停、喚醒互斥：剛好在這之前停止的，就不要再等資料
                if stop.is_set():
                    raise Stopped
                t.sock = stream.get_extra_info("socket") if stream else None
            try:
                with open(part, "r+b" if have else "wb") as f:
                    f.seek(have)
                    f.truncate()
                    for chunk in r.iter_raw(64 * 1024):
                        if stop.is_set():
                            raise Stopped
                        if t.done + len(chunk) > t.size:
                            raise OSError(tr("伺服器回傳的資料超過檔案大小"))
                        f.write(decrypt(chunk))
                        t.done += len(chunk)
                        self.limit.take(len(chunk), stop)
            finally:
                with self.lock:
                    t.sock = None
        if t.done != t.size:
            raise OSError(tr("連線提早中斷"))

    @staticmethod
    def _range_ok(r, have, size):
        """核對續傳範圍。沒有這個標頭時先接受，最後的內容驗證仍會擋下錯誤。"""
        head = r.headers.get("Content-Range")
        if head is None:
            return True
        m = re.fullmatch(r"\s*bytes\s+(\d+)-(\d+)/(\d+|\*)\s*", head, re.I)
        return bool(m) and int(m[1]) == have and int(m[2]) < size and m[3] in ("*", str(size))

    def _verify(self, t, stop, path):
        if not t.size:                          # 空檔案沒有內容可以損壞；有些舊的上傳工具給的驗證碼是錯的
            return size_of(path) == 0
        t.v_pct, t.checking, t.toil = 0, True, 0.0
        ticket = self.turns.queue(self.drive(t.folder), Turns.VERIFY)
        try:
            self._note(t, stop, "等待驗證")
            self.turns.wait(ticket, stop)
            self._note(t, stop, "驗證中")
            with open(long_path(path), "rb") as f:
                def check():
                    if extractor.pause.is_set():        # 有人在用電腦：先停住，離開後從原處繼續
                        self._note(t, stop, "驗證暫停")
                        while extractor.pause.is_set() and not stop.wait(0.2):
                            pass
                        self._note(t, stop, "驗證中")
                    if stop.is_set():
                        raise Stopped
                    t.v_pct = min(100, f.tell() * 100 // t.size)
                return verify(f, t.key, check)
        finally:
            t.checking = False
            self.turns.leave(ticket)
