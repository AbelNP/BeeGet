# -*- coding: utf-8 -*-
"""紀錄檔。出錯時才查得到原因；不記連結、檔名、路徑與密碼。

訊息用固定的英文短語，使用者用哪種語言，回報內容都看得懂。
"""
import logging
import re
import sys
import threading
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

_log = logging.getLogger("beeget")
_log.propagate = False
_log.setLevel(logging.INFO)
_log.addHandler(logging.NullHandler())
folder = None                   # 紀錄檔所在的資料夾；None 表示沒有啟用
on_crash = None                 # 主執行緒發生未預期的錯誤時呼叫，由介面設定


def clean(text):
    """去除可能洩漏隱私的內容：網址、路徑、引號裡的文字與連結代碼。"""
    text = re.sub(r"https?://\S+", "<url>", str(text))
    text = re.sub(r"transfer\.it\S*", "<link>", text)
    text = re.sub(r"'[^'\n]*'|\"[^\"\n]*\"|「[^」\n]*」", "<text>", text)
    text = re.sub(r"(?:(?<![A-Za-z])[A-Za-z]:[\\/]|\\\\)[^\n]*", "<path>", text)     # 路徑可能有空白，整行後半都遮掉
    text = re.sub(r"(?<![\w<])/[^\s:/]+/[^\n]*", "<path>", text)
    return text.replace("\n", " ")[:300]


def start(where):
    """開始寫入紀錄檔：每個最多 1 MB，保留 3 份舊的。資料夾不能寫入時不影響程式。"""
    global folder
    try:
        where.mkdir(parents=True, exist_ok=True)
        h = RotatingFileHandler(where / "beeget.log", maxBytes=1024**2, backupCount=3, encoding="utf-8")
    except OSError:
        return
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    _log.addHandler(h)
    folder = where


def event(text):
    _log.info(clean(text))


def error(action, e):
    """記錄例外的種類與程式位置；內容先去識別化。"""
    where = " < ".join(f"{Path(f.filename).name}:{f.lineno}" for f in reversed(traceback.extract_tb(e.__traceback__)[-6:]))
    code = getattr(e, "errno", None) or getattr(e, "code", None)
    _log.error("%s: %s%s %s | %s", action, type(e).__name__, f" {code}" if code is not None else "", clean(e), where)


def tail(count=40):
    """最近幾行，附在診斷資訊裡。"""
    try:
        return "\n".join((folder / "beeget.log").read_text(encoding="utf-8", errors="replace").splitlines()[-count:]) if folder else ""
    except OSError:
        return ""


def catch():
    """攔截沒有處理到的例外。打包後沒有黑色視窗，不記下來就會完全看不到。"""
    def main(kind, e, tb):
        if issubclass(kind, KeyboardInterrupt):
            return sys.__excepthook__(kind, e, tb)
        error("unexpected", e.with_traceback(tb))
        if sys.stderr:
            sys.__excepthook__(kind, e, tb)
        if on_crash:
            on_crash()

    def thread(args):
        if args.exc_value is not None:
            error("unexpected in thread", args.exc_value)
    sys.excepthook, threading.excepthook = main, thread
