# -*- coding: utf-8 -*-
"""transfer.it 的存取層：全程式只有這個檔案接觸 transferit-py 的內部模組。

transfer.it 沒有公開 API。網站改版時，只需要更新套件版本或修改這個檔案。
回應格式和預期不同時一律丟出 ChangedError，並記下不含個人資料的診斷紀錄。
"""
import json
import platform
import re
import sys
import threading
import time
import traceback
from collections import deque
from importlib import metadata
from urllib.parse import quote, urlencode

import httpx
from Cryptodome.Cipher import AES
from Cryptodome.Util import Counter
from transferit._api import MegaAPI, MegaAPIError
from transferit._crypto import (CHUNKMAP, ONE_MB, a32_to_bytes, attr_key,
                                bytes_to_a32, condense_macs)
from transferit._download import compute_folder_paths

import log
from lang import tr

PASSWORD, EXPIRED, GONE, BUSY, QUOTA = -14, -8, -9, -3, -17
MESSAGES = {
    EXPIRED: "連結已過期", GONE: "找不到檔案，連結可能已過期或被刪除", -11: "沒有存取權限",
    -16: "檔案已被網站封鎖", -2: "網站不接受這個要求", QUOTA: "流量額度用完",
    BUSY: "網站忙碌中", -1: "網站內部錯誤", -4: "要求太頻繁", -5: "網站處理失敗", -6: "要求太頻繁",
    -18: "網站暫時無法使用", -19: "連線數太多",
}
PERMANENT = {-2, EXPIRED, GONE, -11, PASSWORD, -16}     # 重試也沒用


HANDLE = re.compile(r"[A-Za-z0-9_-]{1,32}")            # 檔案代碼會用在暫存檔名稱，只接受這些字元


class SiteError(Exception):
    """網站回報的錯誤。code 是網站的錯誤代碼。"""

    def __init__(self, code, text=None):
        super().__init__(text or tr(MESSAGES[code]) if text or code in MESSAGES else tr("網站回應錯誤（{0}）", code))
        self.code = code


class ChangedError(SiteError):
    """回應格式和預期不同，通常是網站改版。"""

    def __init__(self):
        super().__init__(None, tr("網站回應的格式和預期不同，可能是 transfer.it 改版，請更新 BeeGet"))


class Journal:
    """診斷紀錄。只記操作名稱、錯誤類型、代碼與程式位置，不記連結、檔名、路徑、密碼。"""

    def __init__(self):
        self.rows = deque(maxlen=60)
        self.lock = threading.Lock()

    def add(self, action, error, detail=""):
        where = ""
        if error is not None and error.__traceback__:
            f = traceback.extract_tb(error.__traceback__)[-1]
            name = re.split(r"[\\/]", f.filename)[-1]      # Python 3.11 的 f-string 裡不能有反斜線
            where = f"{name}:{f.lineno}"
        code = getattr(error, "code", None)
        if isinstance(error, httpx.HTTPStatusError):
            code = f"HTTP {error.response.status_code}"
        log.event(f"site {type(error).__name__ if error else 'format'} {'' if code is None else code} {where}")
        with self.lock:
            self.rows.append((time.time(), action, type(error).__name__ if error else "-",
                              "" if code is None else str(code), detail, where))

    def text(self):
        with self.lock:
            rows = list(self.rows)
        return "\n".join(f"{time.strftime('%m-%d %H:%M:%S', time.localtime(t))}  " + "  ".join(tr(x) for x in r if x)
                         for t, *r in rows) or tr("（沒有錯誤紀錄）")


def shape(value, depth=0):
    """只描述結構：欄位名稱與型別，不含任何內容。欄位名稱不像欄位時也遮住。"""
    if isinstance(value, dict):
        if depth > 1:
            return "{…}"
        keys = [k if re.fullmatch(r"[A-Za-z_]{1,8}", str(k)) else "?" for k in list(value)[:20]]
        return "{" + ", ".join(f"{k}:{shape(v, depth + 1)}" for k, v in zip(keys, value.values())) + "}"
    if isinstance(value, list):
        return f"[{len(value)}×{shape(value[0], depth + 1)}]" if value else "[]"
    return type(value).__name__


def versions():
    out = [f"Python {sys.version.split()[0]}", f"{platform.system()} {platform.release()} {platform.version()}"]
    for name in ("transferit-py", "httpx", "pycryptodomex", "PySide6-Essentials"):
        try:
            out.append(f"{name} {metadata.version(name)}")
        except metadata.PackageNotFoundError:
            out.append(f"{name} ?")
    return out


class Client:
    def __init__(self, api=None):
        self.own = api is None
        self.api = api or MegaAPI()
        self.journal = Journal()
        self.net_lock = threading.Lock()
        self.checked = (0.0, True)      # 最近一次確認連線：(時間, 結果)

    def renew(self):
        """換一組新的連線（從睡眠醒來時使用）。"""
        if self.own:
            self.api = MegaAPI()
        self.checked = (0.0, True)

    def close(self):
        self.api.close()

    @staticmethod
    def parse(link):
        return MegaAPI.parse_xh(link)

    def _call(self, action, func, check=lambda r: True):
        """統一轉換錯誤：網路問題照原樣丟出，其他不認得的都視為網站改版。"""
        try:
            result = func()
        except httpx.HTTPError as e:
            self.journal.add(action, e)
            raise
        except MegaAPIError as e:
            self.journal.add(action, e)
            if e.code == PASSWORD:
                raise SiteError(PASSWORD, tr("密碼錯誤") if "wrong" in str(e) else tr("這個連結需要下載密碼")) from None
            if e.code in MESSAGES:
                raise SiteError(e.code) from None
            raise ChangedError from None
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError, AttributeError) as e:
            self.journal.add(action, e)
            raise ChangedError from None
        try:
            ok = check(result)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            ok = False
        if not ok:
            self.journal.add(action, None, tr("格式不符 {0}", shape(result)))
            raise ChangedError
        return result

    def files(self, xh, password=None):
        """回傳 (檔案清單, 存取代碼)。每個檔案：handle, key, size, time, dirs（資料夾名稱）, name。"""
        def named(n):
            return isinstance(n, dict) and isinstance(n.get("h"), str) and bool(HANDLE.fullmatch(n["h"])) and n.get("t") in (0, 1)

        def usable(n):
            s, k = n.get("s"), n.get("k")
            return (type(s) is int and s >= 0 and isinstance(k, (list, tuple)) and len(k) == 8
                    and all(type(x) is int and 0 <= x < 2**32 for x in k))

        def valid(r):                                   # 逐筆檢查：個別檔案損壞可以略過，全部不能用才算改版
            good = [n for n in r[0] if named(n)]
            files = [n for n in good if n["t"] == 0]
            return bool(good) and (not files or any(usable(n) and n.get("name") for n in files))
        nodes, token = self._call("讀取檔案清單", lambda: self.api.fetch_transfer(xh, password=password), valid)
        nodes = [{**n, "p": p if isinstance(p := n.get("p"), str) else ""} for n in nodes if named(n)]
        names = {n["h"]: x if isinstance(x := n.get("name"), str) and x else n["h"] for n in nodes}
        root = next((n["h"] for n in nodes if n["t"] == 1 and not n["p"]), None)
        # 資料夾名稱可能含有斜線，先用代碼組路徑，再換回名稱
        paths = compute_folder_paths([{**n, "name": n["h"]} for n in nodes], root) if root else {}
        files = [n for n in nodes if n["t"] == 0]
        if bad := sum(not usable(n) for n in files):
            self.journal.add("讀取檔案清單", None, tr("略過 {0} 個損壞的項目", bad))
        return [{"handle": n["h"], "key": list(n["k"]), "size": n["s"], "time": n.get("ts"), "name": names[n["h"]],
                 "dirs": [names[h] for h in paths.get(n["p"], "").split("/") if h]} for n in files if usable(n)], token

    def info(self, xh):
        """標題、寄件人的留言與可能的到期時間；這些是附加資訊，拿不到不影響下載。"""
        try:
            return self._call("讀取標題", lambda: self.api.fetch_transfer_info(xh), lambda r: isinstance(r, dict))
        except (httpx.HTTPError, SiteError):
            return {}

    def url(self, xh, handle, token):
        return self._call("取得下載位址", lambda: self.api.get_download_url(xh, handle, pw_token=token),
                          lambda r: r["g"].startswith("http"))["g"]

    def source(self, xh, handle, token, route=0, name=""):
        """取得檔案的下載來源；回傳 (網址, 內容是否已由伺服器解密)。

        route 0 是一般的 MEGA 下載，內容要自己解密。有些檔案所在的伺服器會直接切斷這種連線，
        這時改用 transfer.it 網頁的兩種方式：1 是加上 pt 參數，2 是網頁按「下載」時開啟的連結。
        """
        if route == 1:
            r = self._call("取得下載位址（網頁方式）", lambda: self.api.req({"a": "g", "n": handle, "pt": 1, "g": 1, "ssl": 1}, x=xh, pw=token),
                           lambda r: (r if isinstance(r, dict) else r[0])["g"].startswith("http"))
            return (r if isinstance(r, dict) else r[0])["g"], True
        if route == 2:
            q = {"x": xh, "n": handle, "fn": name, **({"pw": token} if token else {})}
            return f"{self.api.base}cs/g?{urlencode(q, quote_via=quote)}", True
        return self.url(xh, handle, token), False

    def reachable(self):
        """現在連不連得到網站。只有連不上或沒有回應才回傳 False；有連上但出錯，代表網路是通的。

        斷網時很多下載會同時來問：只實際測一次，三秒內共用結果。
        """
        base = getattr(self.api, "base", "")
        if not base:
            return True
        with self.net_lock:
            if time.monotonic() - self.checked[0] > 3:
                ok = True
                try:
                    httpx.get(base, timeout=10)
                except (httpx.ConnectError, httpx.TimeoutException):
                    ok = False
                except httpx.HTTPError:
                    pass
                self.checked = time.monotonic(), ok
            return self.checked[1]

    def alive(self, xh, token):
        """目前仍存在的檔案代碼；連結失效時丟出 SiteError。"""
        r = self._call("檢查連結", lambda: self.api.req({"a": "f", "c": 1, "r": 1}, x=xh, pw=token),
                       lambda r: all(isinstance(n["h"], str) for n in (r if isinstance(r, dict) else r[0])["f"]))
        return {n["h"] for n in (r if isinstance(r, dict) else r[0])["f"]}


def decryptor(key, start):
    """從 start（16 的倍數）開始解密。"""
    ctr = Counter.new(64, prefix=a32_to_bytes(key[4:6]), initial_value=start // 16)
    return AES.new(attr_key(key), AES.MODE_CTR, counter=ctr)


def verify(f, key, check=lambda: None):
    """以 MEGA 的 CBC-MAC 驗證整個檔案；check 會定期呼叫，可丟出例外來中止。"""
    k, nonce = attr_key(key), a32_to_bytes(key[4:6])
    macs, pos = [], 0
    while data := f.read(CHUNKMAP.get(pos, ONE_MB)):
        check()
        pos += len(data)
        data += b"\0" * (-len(data) % 16)
        macs.append(bytes_to_a32(AES.new(k, AES.MODE_CBC, nonce * 2).encrypt(data)[-16:]))
    m = condense_macs(macs, bytes_to_a32(k))
    return [m[0] ^ m[1], m[2] ^ m[3]] == list(key[6:8])
