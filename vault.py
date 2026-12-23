# -*- coding: utf-8 -*-
"""保存待加入的連結與解壓縮密碼。下載密碼不保存。

存檔用 Windows DPAPI 加密，只有同一台電腦的同一個 Windows 帳號能解開。
無法加密時只留在記憶體，不寫入磁碟。使用者關閉「記住解壓縮密碼」時，只保存連結。
"""
import ctypes
import json
import os
from pathlib import Path

import log
import store


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _dpapi(name, data):
    if os.name != "nt":
        return None
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    func = getattr(crypt32, name)
    func.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                     ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_Blob)]
    func.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    buf = ctypes.create_string_buffer(data, len(data))
    src, dst = _Blob(len(data), ctypes.addressof(buf)), _Blob()
    if not func(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):   # 1 = 不顯示系統視窗
        return None
    try:
        return ctypes.string_at(dst.data, dst.size)
    finally:
        kernel32.LocalFree(dst.data)


def protect(data):
    return _dpapi("CryptProtectData", data)


def unprotect(data):
    return _dpapi("CryptUnprotectData", data)


def batch(items, draft="", start_at=None, auto=False):
    """一批連結和它的設定；draft 是 AddDialog.details 的內容。"""
    return {"items": [(link, pw) for link, pw in items], "draft": draft, "start_at": start_at, "auto": auto}


def revive(rows):
    """還原存檔的各批；格式不對的略過。"""
    out = []
    for b in rows if isinstance(rows, list) else []:
        try:
            at = b.get("start_at")
            out.append(batch([(str(link), str(pw)) for link, pw in b["items"]], str(b.get("draft") or ""),
                             float(at) if isinstance(at, (int, float)) and 0 < at < 2**40 else None, bool(b.get("auto"))))
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            log.error("load one batch", e)
    return out


def without_passwords(batches):
    return [{**b, "items": [(link, "") for link, _ in b["items"]]} for b in batches]


class Vault:
    def __init__(self, path=None, persist=True):
        self.path = Path(path) if path else None
        self.persist = persist
        self.on_fail = lambda: None     # 存檔失敗時呼叫，由介面設定
        self.unreadable = False         # 有密碼檔但解不開，例如從別台電腦複製過來
        self.pending = []           # [(連結, 解壓縮密碼)] 還沒按「加入下載」的項目
        self.batches = []           # 已按「加入下載」但還沒加入清單的，每批 {items: [(連結, 解壓縮密碼)], draft, start_at, auto}；下次開啟時繼續
        self.drafts = []            # 被取消、等著放回新增視窗確認的其他批，格式同上
        self.archive = {}           # {連結: 解壓縮密碼}
        self.unzip = {}             # {檔案代碼: 解壓縮密碼} 另外指定的
        self.common = []            # 常用解壓縮密碼（使用者自己設定，不受「記住解壓縮密碼」影響）
        self.unread = False         # 開啟時讀不到檔案（例如被防毒軟體鎖住），存檔前要先補讀
        if self.path:
            try:
                self._load()
            except OSError as e:
                log.error("load passwords", e)
                self.unread = True

    @property
    def reading(self):
        """所有還沒加入清單的 (連結, 解壓縮密碼)，不分批。"""
        return [x for b in self.batches for x in b["items"]]

    @reading.setter
    def reading(self, items):
        self.batches = [batch(items)] if items else []

    def _load(self, tries=5):
        """讀取密碼檔，和目前記憶體裡的合併（以記憶體裡的為準）。讀不到檔案時丟出 OSError。"""
        try:
            data = store.read(self.path, tries)
        except FileNotFoundError:
            return
        raw = unprotect(data)
        if raw is None and os.name != "nt":
            return
        pending, archive, unzip, common = [], {}, {}, []
        batches, drafts = [], []
        try:
            if raw is None:
                raise ValueError("cannot decrypt")
            d = json.loads(raw.decode("utf-8"))
            for link, *pws in [*d.get("reading", []), *d.get("pending", [])]:     # 早期有兩種密碼，解壓縮的那個在後面
                pending.append((str(link), next((str(p) for p in reversed(pws) if p), "")))
            # 舊版的「下載密碼」也用來解壓縮，併入解壓縮密碼，之後不再另外保存
            archive = {str(k): str(v) for k, v in {**d.get("passwords", {}), **d.get("archive", {})}.items() if v}
            unzip = {str(k): str(v) for k, v in d.get("unzip", {}).items()}
            common = [str(x) for x in d.get("common", [])]
            batches, drafts = revive(d.get("batches")), revive(d.get("drafts"))
        except (ValueError, TypeError, AttributeError) as e:
            log.error("read passwords", e)
            store.set_aside(self.path)          # 可能是別的 Windows 帳號的，保留原檔，不要蓋掉
            self.unreadable = True
        have = {link for link, _ in [*self.pending, *self.reading]}
        if self.unread:                         # 開啟一段時間後才讀到：這時不能突然開始下載，改當成草稿
            batches, drafts = [], batches + drafts
        for b in batches + drafts:
            b["items"] = [x for x in b["items"] if x[0] not in have]
        self.batches += [b for b in batches if b["items"]]
        self.drafts += [b for b in drafts if b["items"]]
        self.pending = [x for x in dict(pending).items() if x[0] not in have] + self.pending
        self.archive, self.unzip = {**archive, **self.archive}, {**unzip, **self.unzip}
        self.common = list(dict.fromkeys([*common, *self.common]))

    def forget(self):
        """清除記住的密碼；加密存檔失敗時直接刪除舊檔，不讓舊密碼留在磁碟上。"""
        self.archive.clear(); self.unzip.clear()
        self.pending = [(link, "") for link, _ in self.pending]
        self.batches, self.drafts = without_passwords(self.batches), without_passwords(self.drafts)
        self.unread = False                     # 要求清除，不用再補讀原本的
        if self.path:
            store.drop_aside(self.path)
        if not self.save() and self.path:
            try:
                self.path.unlink(missing_ok=True)
            except OSError as e:
                log.error("delete passwords", e)

    def save(self):
        """存檔；失敗時通知介面並回傳 False。不支援加密的系統只留在記憶體，不算失敗。"""
        ok = self._save()
        if not ok:
            self.on_fail()
        return ok

    def _save(self):
        if not self.path:
            return True
        try:
            if self.unread:
                self._load(1)
                self.unread = False
            d = {"common": self.common}
            if self.persist:
                d |= {"pending": self.pending, "batches": self.batches, "drafts": self.drafts, "archive": self.archive, "unzip": self.unzip}
            else:                           # 不記住密碼時，「存成草稿」的連結仍要保留
                d["pending"] = [(link, "") for link, _ in self.pending]
                d["batches"], d["drafts"] = without_passwords(self.batches), without_passwords(self.drafts)
            if not any(d.values()):
                self.path.unlink(missing_ok=True)
                return True
            raw = json.dumps(d, ensure_ascii=False)
            data = protect(raw.encode("utf-8"))
            if not data:
                if os.name == "nt":
                    log.event("save passwords: encryption failed")
                return os.name != "nt"
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, self.path)
            return True
        except OSError as e:
            log.error("save passwords", e)
            return False
