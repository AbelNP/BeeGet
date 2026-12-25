# -*- coding: utf-8 -*-
"""呼叫 7-Zip 或 WinRAR 解壓縮。這個檔案不碰介面，可以單獨測試。

流程：讀取內容清單 → 檢查路徑與空間 → 解到暫存資料夾 → 全部成功才搬到正式位置。
因此密碼錯誤、檔案損壞或中途取消，都不會留下半套檔案，也不會動到原本的壓縮檔。
"""
import ctypes
import hashlib
import json
import os
import queue
import re
import shutil
import signal
import stat
import subprocess
import threading
import uuid
import zipfile
from pathlib import Path

import log
from lang import tr

RESERVE = 1024**3              # 磁碟至少保留 1 GB
DOWNLOAD_7ZIP = "https://www.7-zip.org/"
# (樣式, 是否為分割檔)；第一組是主檔名，第二組是編號
VOLUMES = [re.compile(r"^(.+)\.part0*(\d+)\.rar$", re.I), re.compile(r"^(.+\.(?:7z|zip|rar))\.0*(\d+)$", re.I)]
OLD_RAR = re.compile(r"^(.+)\.r(\d\d)$", re.I)
OLD_ZIP = re.compile(r"^(.+)\.z(\d\d)$", re.I)
SINGLE = re.compile(r"^(.+)\.(zip|7z|rar)$", re.I)
SEVEN, RAR, WINRAR = "7-Zip", "UnRAR", "WinRAR"
SAFE_WINRAR = (7, 13)          # 更早的版本有可寫入任意資料夾的漏洞（CVE-2025-8088），已遭利用
SAFE_SEVEN = (25, 1)            # 更早的版本處理壓縮檔裡的連結有漏洞（CVE-2025-11001），已遭利用
KNOWN = {"7z.exe": SEVEN, "7za.exe": SEVEN, "7zz.exe": SEVEN, "7zz": SEVEN, "7z": SEVEN,
         "unrar.exe": RAR, "rar.exe": RAR, "winrar.exe": WINRAR}
CONSOLE = {"7zfm.exe": "7z.exe", "7zg.exe": "7z.exe"}   # 選到視窗版時改用命令列版


class ExtractError(Exception):
    """kind：password／space／tool／broken／exists／missing；need 是解開後需要的位元組"""

    def __init__(self, kind, text, need=0):
        super().__init__(text)
        self.kind, self.need = kind, need


class Cancelled(Exception):
    pass


def volume_of(name):
    """(群組名稱, 編號)；單一壓縮檔編號為 None；不是壓縮檔回傳 None。"""
    for rx in VOLUMES:
        if m := rx.match(name):
            return m[1].lower(), int(m[2])
    if m := OLD_RAR.match(name):
        return m[1].lower() + ".rar", int(m[2]) + 2      # .rar 是第 1 個，.r00 是第 2 個
    if m := OLD_ZIP.match(name):
        return m[1].lower() + ".zip", int(m[2]) + 1      # 7-Zip 從 .zip 開始讀
    if SINGLE.match(name):
        return name.lower(), None
    return None


def stem_of(name):
    for rx in VOLUMES:
        if m := rx.match(name):
            name = m[1]
            break
    m = SINGLE.match(name)
    return (m[1] if m else name).rstrip(". ") or tr("解壓縮")


def resolve_tool(path):
    """把使用者指定的路徑轉成可用的命令列程式；回傳 (路徑, 種類) 或 None。"""
    if not path:
        return None
    p = Path(path)
    if p.name.lower() in CONSOLE:
        p = p.with_name(CONSOLE[p.name.lower()])
    kind = KNOWN.get(p.name.lower())
    return (str(p), kind) if kind and p.is_file() else None


def file_version(path):
    """Windows 執行檔的版本 (主, 次)；讀不到回傳 None。"""
    if os.name != "nt":
        return None
    dll = ctypes.WinDLL("version")
    dll.GetFileVersionInfoSizeW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
    dll.GetFileVersionInfoW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    dll.VerQueryValueW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p),
                                   ctypes.POINTER(ctypes.c_uint32)]
    size = dll.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return None
    buf = ctypes.create_string_buffer(size)
    ptr, length = ctypes.c_void_p(), ctypes.c_uint32()
    if not (dll.GetFileVersionInfoW(str(path), 0, size, buf)
            and dll.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)) and length.value >= 12):
        return None
    ms = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint32))[2]
    return ms >> 16, ms & 0xFFFF


def too_old(path, kind):
    """WinRAR 系列版本過舊時回傳版本文字，否則回傳空字串。"""
    v = file_version(path) if kind != SEVEN else None
    return f"{v[0]}.{v[1]:02d}" if v and v < SAFE_WINRAR else ""


def outdated(path, kind):
    """7-Zip 版本較舊、建議更新時回傳版本文字。程式會先拒絕含有連結的壓縮檔，所以仍可使用。"""
    v = file_version(path) if kind == SEVEN else None
    return f"{v[0]}.{v[1]:02d}" if v and v < SAFE_SEVEN else ""


def find_tools():
    """在常見位置尋找可用的程式，7-Zip 優先。"""
    found = []
    if os.name == "nt":
        import winreg
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for value in ("Path64", "Path"):
                try:
                    with winreg.OpenKey(root, r"SOFTWARE\7-Zip") as k:
                        found.append(Path(winreg.QueryValueEx(k, value)[0]) / "7z.exe")
                except OSError:
                    pass
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for value in ("exe64", "exe32"):
                try:
                    with winreg.OpenKey(root, r"SOFTWARE\WinRAR") as k:
                        found.append(Path(winreg.QueryValueEx(k, value)[0]))
                except OSError:
                    pass
    bases = [os.environ.get(k) for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")]
    for sub in ("7-Zip/7z.exe", "WinRAR/WinRAR.exe"):
        found += [Path(b) / sub for b in bases if b]
    out = {}
    for p in found:
        if tool := resolve_tool(p):
            out.setdefault(tool[0].lower(), tool[0])
    return sorted(out.values(), key=lambda p: resolve_tool(p)[1] != SEVEN)


def find_tool():
    return next(iter(find_tools()), "")


def rar_lock(data):
    """RAR5 檔案開頭的加密資料 (次方, 鹽, 驗證碼)。空的 () 是沒有加密；看不出來（舊格式、資料不足、不是 rar）就是 None。
    有了它，下載一開始就能判斷密碼對不對，不用等全部的分割檔。"""
    if not data.startswith(b"Rar!\x1a\x07\x01\x00"):
        return None

    def number(at, end):
        n = shift = 0
        while at < end and shift < 63:
            b = data[at]; at += 1
            n |= (b & 127) << shift; shift += 7
            if not b & 128:
                return n, at
        raise ValueError

    def lock(at, end, iv):
        _, at = number(at, end)
        flags, at = number(at, end)
        power, salt, check = data[at], data[at + 1:at + 17], data[at + 17 + iv:at + 29 + iv]
        good = flags & 1 and power <= 20 and at + 29 + iv <= end and hashlib.sha256(check[:8]).digest()[:4] == check[8:]
        return (power, salt, check[:8]) if good else None
    try:
        at = 8
        for _ in range(50):
            size, p = number(at + 4, len(data))
            end = p + size
            if end > len(data):
                return None
            kind, p = number(p, end)
            flags, p = number(p, end)
            extra, p = number(p, end) if flags & 1 else (0, p)
            body, p = number(p, end) if flags & 2 else (0, p)
            if kind == 4:                       # 連檔名都加密
                return lock(p, end, 0)
            if kind == 2:                       # 第一個檔案
                e = end - extra
                while e < end:
                    n, p = number(e, end)
                    what, q = number(p, end)
                    if what == 1:
                        return lock(q, end, 16)
                    e = p + n
                return ()
            at = end + body
    except (ValueError, IndexError):
        pass
    return None


def rar_opens(lock, password):
    """密碼能不能打開 rar_lock 讀到的壓縮檔。"""
    power, salt, check = lock
    out = [0] * 8
    for i, b in enumerate(hashlib.pbkdf2_hmac("sha256", password.encode("utf-8", "replace"), salt, (1 << power) + 32)):
        out[i % 8] ^= b
    return bytes(out) == check


def is_rar(name):
    return ".rar" in name.lower() or bool(OLD_RAR.match(name))


def _fit(path, kind, name):
    """用 (path, kind) 解 name 時實際要執行的程式 (路徑, 種類)；不能解時是 None。"""
    if kind == SEVEN:                           # 7za 是精簡版，不支援 rar
        return None if is_rar(name) and Path(path).stem.lower() == "7za" else (path, kind)
    if kind == RAR:
        return (path, kind) if is_rar(name) else None
    if is_rar(name):                            # WinRAR 視窗版不能列出內容，用同資料夾的命令列版，才有進度和內容檢查
        console = next((p for n in ("UnRAR.exe", "Rar.exe") if (p := Path(path).with_name(n)).is_file()), None)
        return (str(console), RAR) if console else None
    return (path, kind) if name.lower().endswith(".zip") else None


def choose(tool, name):
    """挑選解 name 的程式，回傳 (路徑, 種類)。優先用使用者選的 tool；它不能解、版本太舊或已經移除時，改用這台電腦上其他能用的。"""
    own = resolve_tool(tool)
    others = [r for p in find_tools() if (r := resolve_tool(p)) and r != own]
    for path, kind in ([own] if own else []) + others:
        if (use := _fit(path, kind, name)) and not too_old(path, kind):
            return use
    if not own:
        raise ExtractError("tool", tr("找不到解壓縮程式。請安裝 7-Zip（{0}），再到「選項」設定", DOWNLOAD_7ZIP))
    if old := too_old(*own):
        raise ExtractError("tool", tr("WinRAR {0} 有已被利用的安全漏洞，請更新到 7.13 以上，或改用 7-Zip", old))
    if own[1] == RAR:
        raise ExtractError("tool", tr("UnRAR 只能解 rar。請在「選項」改選 WinRAR.exe 或 7-Zip"))
    if own[1] == SEVEN:
        raise ExtractError("tool", tr("7za.exe 是精簡版，不能解 rar。請安裝完整的 7-Zip（{0}）", DOWNLOAD_7ZIP))
    raise ExtractError("tool", tr("WinRAR 無法先列出這個檔案的內容，為了安全沒有解壓縮。請安裝 7-Zip（{0}）", DOWNLOAD_7ZIP))


def plan(tool):
    """選擇 tool 時，三種格式各由哪個程式解：{格式: (路徑, 種類)}，不能解的是 None。"""
    out = {}
    for kind in ("zip", "7z", "rar"):
        try:
            out[kind] = choose(tool, "a." + kind)
        except ExtractError:
            out[kind] = None
    return out


def format_of(name):
    """檔名對應 plan 的哪一種格式。.zip.001 這種分割檔和 7z 一樣，WinRAR 無法先檢查。"""
    return "rar" if is_rar(name) else "zip" if name.lower().endswith(".zip") or OLD_ZIP.match(name) else "7z"


def threads(level):
    """解壓縮強度對應的執行緒數；0 表示不限制。"""
    n = os.cpu_count() or 1
    return {"quiet": min(64, max(1, n // 4)), "normal": min(64, max(1, n // 2))}.get(level, 0)


def _limit(kind, level):
    n = threads(level)
    return [] if not n else [f"-mmt={n}"] if kind == SEVEN else [f"-mt{n}"]


def _low_io(p):
    """降低硬碟存取的優先權，讓其他程式先用。做不到時不影響解壓縮。"""
    try:
        low = ctypes.c_ulong(1)                 # ProcessIoPriority = 33，1 是低
        ctypes.windll.ntdll.NtSetInformationProcess(ctypes.c_void_p(int(p._handle)), 33, ctypes.byref(low), ctypes.sizeof(low))
    except (AttributeError, OSError, ValueError):
        pass


def _popen(args, quiet=False):
    flags = 0
    if os.name == "nt":
        flags = subprocess.CREATE_NO_WINDOW | (subprocess.IDLE_PRIORITY_CLASS if quiet else subprocess.BELOW_NORMAL_PRIORITY_CLASS)
    try:
        p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, creationflags=flags)
        if quiet and os.name == "nt":
            _low_io(p)
        return p
    except OSError as e:
        raise ExtractError("tool", tr("無法執行解壓縮程式：{0}", e)) from e


pause = threading.Event()       # 設定後，正在執行的解壓縮程式會先停住，清除後從原處繼續


def _freeze(p, on):
    """暫停或繼續外部程式。做不到時就讓它繼續執行。"""
    try:
        if os.name == "nt":
            ntdll = ctypes.windll.ntdll
            return (ntdll.NtSuspendProcess if on else ntdll.NtResumeProcess)(ctypes.c_void_p(int(p._handle))) == 0
        os.kill(p.pid, signal.SIGSTOP if on else signal.SIGCONT)
        return True
    except (AttributeError, OSError, ValueError):
        return False


MOST_TEXT = 64 * 1024**2        # 外部程式的輸出最多留多少；大約是十幾萬個檔案的清單


def _run(args, stop, progress=None, quiet=False):
    """執行並回傳 (結束代碼, 輸出文字)。輸出由另一條執行緒讀取，沒有輸出時也能立即取消。"""
    p = _popen(args, quiet)
    q, over = queue.Queue(64), threading.Event()      # 有上限：外部程式輸出太快時讓它等，不要一直占用記憶體

    def put(x):
        while not over.is_set():
            try:
                return q.put(x, timeout=0.2)
            except queue.Full:
                pass

    def read():
        try:
            while (chunk := p.stdout.read1(65536)) and not over.is_set():
                put(chunk)
        except (OSError, ValueError):           # 取消時管線可能先關閉
            pass
        put(None)
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    out, frozen = bytearray(), False

    def obey():
        """依 pause 暫停或繼續。只在狀態改變時動作，暫停和繼續的次數才會相同。"""
        nonlocal frozen
        if pause.is_set() != frozen and p.poll() is None and _freeze(p, not frozen):
            frozen = not frozen
    try:
        while True:
            if stop.is_set():
                raise Cancelled
            obey()
            try:
                chunk = q.get(timeout=0.2)
            except queue.Empty:
                if p.poll() is not None and not reader.is_alive() and q.empty():
                    break
                continue
            if chunk is None:
                break
            out += chunk
            if progress and (hit := re.findall(rb"(\d{1,3})%", chunk)):
                progress(min(100, int(hit[-1])))
                del out[:-200000]
            if len(out) > MOST_TEXT:
                if not progress:                # 清單不完整就不能確認安全，寧可不解
                    raise ExtractError("broken", tr("壓縮檔裡的檔案太多，無法確認內容，沒有解壓縮"))
                del out[:-200000]
        while p.poll() is None:                 # 視窗版 WinRAR 沒有輸出，要等它結束
            obey()
            if stop.wait(0.1):
                raise Cancelled
        try:
            text = out.decode("utf-8")
        except UnicodeDecodeError:              # UnRAR 使用系統編碼
            text = out.decode("oem" if os.name == "nt" else "utf-8", "replace")
        return p.returncode, text
    finally:
        over.set()
        if p.poll() is None:
            p.kill()
            p.wait()
        reader.join(2)
        p.stdout.close()


def _bad_password(kind, code, text):
    if kind != SEVEN:
        return code in (3, 11)      # 舊格式 rar 密碼錯誤時回報 3（校驗錯誤）
    return code != 0 and "wrong password" in text.lower()


NUMBERED = re.compile(r"\.(\d{3}|z\d\d|r\d\d|part\d+\.(rar|exe))$", re.I)       # 看檔名就知道是分割檔的


def _explain(kind, code, text, name):
    """把解壓縮程式的錯誤換成看得懂的原因和做法。name 是壓縮檔的檔名。"""
    low = text.lower()
    has = lambda *words: any(w in low for w in words)
    broken = lambda text: ExtractError("broken", text)
    if has("missing volume", "cannot find volume"):
        return ExtractError("missing", tr("缺少分割檔，等其他分割檔下載完再解"))
    if has("unexpected end of archive", "unavailable start"):
        if NUMBERED.search(name):
            return ExtractError("missing", tr("缺少分割檔，等其他分割檔下載完再解"))
        return broken(tr("壓縮檔不完整，後面缺少一段。可能是寄件人上傳的檔案有問題，請他重新上傳"))
    if has("not enough space", "no space") or (kind != SEVEN and code == 5):
        return ExtractError("space", tr("解壓縮時磁碟空間不足"))
    if has("dangerous link"):
        return broken(tr("壓縮檔包含不安全的連結，已停止解壓縮"))
    if has("unsupported method", "unsupported compression", "unknown method"):
        return broken(tr("{0} 不支援這個壓縮檔的壓縮方式。請把 {0} 更新到最新版再重試", "UnRAR / WinRAR" if kind == RAR else kind))
    if code == 8 or has("not enough memory", "can't allocate", "cannot allocate", "can not allocate"):
        return broken(tr("記憶體不足，無法解壓縮。請關閉其他程式後再重試"))
    if has("being used by another process", "access is denied"):
        return broken(tr("檔案正被其他程式使用，或沒有權限讀寫。請關閉使用它的程式後再重試"))
    if has("data error", "crc failed", "crc error", "checksum error", "headers error", "header is corrupt", "is corrupt"):
        return broken(tr("壓縮檔的內容損壞。請先重新下載；還是一樣的話，是寄件人上傳的檔案有問題，請他重新上傳"))
    if has("cannot open the file as", "is not archive"):
        return broken(tr("檔案不是有效的壓縮檔，或已經損壞。請寄件人確認檔案"))
    # 沒見過的情況：附上解壓縮程式的原文（冒號後面是檔名，不附）
    said = next((x.split(" : ")[0].strip() for x in text.splitlines() if re.match(r"\s*(error|fatal|warning)\w*:?\s*\S", x, re.I) and "errors:" not in x.lower()), "")
    return broken(tr("解壓縮失敗（代碼 {0}：{1}）", code, said[:80]) if said else tr("解壓縮失敗（代碼 {0}），沒有說明原因。請用 {1} 直接開啟這個檔案看看", code, kind))


RESERVED = re.compile(r"^(con|prn|aux|nul|conin\$|conout\$|com[\d¹²³]|lpt[\d¹²³])(\..*)?$", re.I)


def _safe(name):
    """拒絕會寫到資料夾外面，或會被 Windows 當成裝置、替代資料流的路徑。"""
    if name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", name) or re.search(r"[\x00-\x1f]", name):
        return False
    for part in re.split(r"[\\/]", name):
        bare = part.rstrip(". ")
        if part not in ("", ".") and not bare or RESERVED.match(bare) or ":" in part:
            return False
    return True


STAGE = re.compile(r"\.解壓縮中-[0-9a-f]{8}")
stages = set()                                  # 這次開啟後建立的暫存資料夾，清理時不能碰
journal = None                                  # 記錄暫存資料夾完整路徑的檔案，由 Engine 設定；None 表示不記錄
_book = threading.Lock()


def _noted():
    try:
        rows = json.loads(Path(journal).read_text(encoding="utf-8"))
        return [x for x in rows if isinstance(x, str)] if isinstance(rows, list) else []
    except (OSError, ValueError, TypeError):
        return []


def _note(path, on):
    """建立前先記下來，刪除後才劃掉：下次開啟只清這裡有的，不會只看名稱就刪除別人的資料夾。"""
    if not journal:
        return
    with _book:
        rows = [x for x in _noted() if x != str(path)] + ([str(path)] if on else [])
        try:
            tmp = Path(journal).with_suffix(".tmp")
            tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, journal)
        except OSError as e:
            log.error("note stage", e)          # 記不下來只是之後不會自動清掉


def _force(func, path, _):
    """唯讀的檔案刪不掉時，先取消唯讀再試一次。"""
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def _wipe(path):
    """刪除自己建立的暫存資料夾，包括唯讀的檔案；回傳是不是已經沒有了。"""
    if os.path.lexists(long_path(path)):
        shutil.rmtree(long_path(path), onerror=_force)
    return not os.path.lexists(long_path(path))


def unfinished():
    """上次沒有正常結束而留下的暫存資料夾：只算自己記錄過，名稱也符合的。"""
    return [p for x in _noted() if STAGE.fullmatch((p := Path(x)).name) and p.name not in stages]


def sweep(paths):
    """清掉 unfinished 找到的資料夾；回傳清掉幾個。裡面只有解到一半的檔案，壓縮檔還在。連結不處理。"""
    n = 0
    for path in paths:
        real = long_path(path)
        if os.path.lexists(real):
            if _is_link(real) or not os.path.isdir(real):
                _note(path, False)
                continue
            shutil.rmtree(real, onerror=_force)
            if os.path.lexists(real):
                continue                        # 還刪不掉，下次再試
            n += 1
        elif not os.path.isdir(long_path(path.parent)):
            continue                            # 磁碟沒有接上，留著下次再清
        _note(path, False)
    return n


def _is_link(p):
    """符號連結或 NTFS 接合點（Python 3.11 沒有 os.path.isjunction，自己判斷）。"""
    try:
        st = os.lstat(p)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) in (0xA000000C, 0xA0000003)


def _check_tree(root):
    """解壓後再確認一次：不接受符號連結或接合點。"""
    for base, dirs, files in os.walk(root):
        for n in dirs + files:
            if _is_link(os.path.join(base, n)):
                raise ExtractError("broken", tr("壓縮檔包含連結，為了安全已停止解壓縮：{0}", n))


def files_in(names, most=200):
    """壓縮檔裡的檔案（不含資料夾），回傳 (最多 most 個名稱, 總數)。用來記錄壓縮檔裡有什麼。"""
    names = [n.replace("\\", "/").rstrip("/") for n in dict.fromkeys(names) if not n.endswith(("/", "\\"))]
    folders = {n[:i] for n in names for i, c in enumerate(n) if c == "/"}
    files = [n for n in names if n and n not in folders]
    return [n[-150:] for n in files[:most]], len(files)


def _inspect(tool, kind, first, pw, stop):
    """回傳 (檔名清單, 解開後大小或 None, 用到幾個分割檔或 None)；密碼錯誤回傳 None。"""
    if kind == WINRAR:              # 視窗版不能輸出清單；zip 用內建模組檢查路徑
        if SINGLE.match(Path(first).name) and first.lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(first) as z:
                    if any(stat.S_ISLNK(i.external_attr >> 16) for i in z.infolist()):
                        raise ExtractError("broken", tr("壓縮檔包含連結，為了安全已停止解壓縮"))
                    return z.namelist(), sum(i.file_size for i in z.infolist()), None
            except (zipfile.BadZipFile, NotImplementedError, OSError):
                pass
        return None, None, None
    if kind == RAR:
        code, text = _run([tool, "lb", "-p" + pw if pw else "-p-", "-cfg-", "--", first], stop)
        if _bad_password(kind, code, text):
            return None
        if code not in (0, 1, 10):
            raise _explain(kind, code, text, Path(first).name)
        return [x for x in text.splitlines() if x.strip()], None, None
    code, text = _run([tool, "l", "-slt", "-sccUTF-8", "-p" + pw, "--", first], stop)
    if _bad_password(kind, code, text):
        return None
    if code != 0:
        raise _explain(kind, code, text, Path(first).name)
    body = re.split(r"^-{5,}\s*$", text, maxsplit=1, flags=re.M)[-1]
    names = re.findall(r"^Path = (.*?)\r?$", body, re.M)
    size = sum(int(x) for x in re.findall(r"^Size = (\d+)", body, re.M))
    if re.search(r"^Alternate Stream = \+", body, re.M):
        raise ExtractError("broken", tr("壓縮檔包含替代資料流，為了安全已停止解壓縮"))
    if re.search(r"^Symbolic Link = [^\r\n]", body, re.M):
        raise ExtractError("broken", tr("壓縮檔包含連結，為了安全已停止解壓縮"))
    count = re.findall(r"^Volumes = (\d+)", text, re.M)
    return names, size, max(map(int, count)) if count else None


def long_path(p):
    """加上長路徑前綴，超過 260 字元也能存取。"""
    p = os.path.abspath(str(p))
    if os.name != "nt" or p.startswith("\\\\?\\"):
        return p
    return "\\\\?\\UNC\\" + p[2:] if p.startswith("\\\\") else "\\\\?\\" + p


def _arg(p):
    """交給外部程式的路徑：太長才用長路徑格式，相容性較好。"""
    return long_path(p) if len(str(p)) > 200 else os.path.abspath(str(p))


def _is_dir(p):
    return os.path.isdir(p) and not _is_link(p)


# 會執行程式或指令的檔案，和可能帶有巨集的 Office 文件
RISKY = {".exe", ".msi", ".msp", ".msix", ".msixbundle", ".appx", ".appxbundle", ".appinstaller", ".application", ".appref-ms", ".bat", ".cmd", ".com",
         ".scr", ".pif", ".ps1", ".ps1xml", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".wsc", ".hta", ".lnk", ".url", ".reg", ".inf", ".jar",
         ".cpl", ".msc", ".chm", ".py", ".pyw", ".pyz", ".xll", ".settingcontent-ms", ".library-ms", ".search-ms", ".website", ".gadget", ".scf",
         ".iso", ".img", ".vhd", ".vhdx"}
MACRO = {".docm", ".dotm", ".xlsm", ".xltm", ".xlam", ".xlsb", ".pptm", ".potm", ".ppam", ".ppsm", ".sldm", ".doc", ".dot", ".xls", ".xlt", ".xla",
         ".ppt", ".pot", ".pps", ".rtf", ".one", ".mdb", ".accdb", ".accde", ".ade", ".adp", ".mde"}


def _write_zone(path):
    """寫入和瀏覽器相同的「來自網際網路」標記。不寫網址，避免洩漏下載連結。"""
    with open(long_path(path) + ":Zone.Identifier", "w", encoding="ascii", newline="\r\n") as f:
        f.write("[ZoneTransfer]\nZoneId=3\n")


def mark_from_web(root, names=None):
    """讓 Windows 在開啟執行檔和 Office 文件時示警。names 是 root 裡的檔名；None 表示整個資料夾裡有風險的檔案。

    FAT 等格式不支援這種標記，失敗時不影響下載和解壓縮。
    """
    if os.name != "nt":
        return
    files = [os.path.join(root, n) for n in names] if names is not None else [
        os.path.join(base, n) for base, _, ns in os.walk(root) for n in ns if os.path.splitext(n)[1].lower() in RISKY | MACRO]
    for f in files:
        try:
            _write_zone(f)
        except OSError:
            pass


def _merge(src, dst, backup):
    """把 src 的內容搬進 dst，同名檔案覆蓋；中途失敗會全部還原。"""
    moves = []

    def plan(a, b):
        for item in sorted(os.scandir(a), key=lambda i: i.name):
            target = os.path.join(b, item.name)
            if item.is_dir(follow_symlinks=False) and _is_dir(target):
                plan(item.path, target)
            elif os.path.lexists(target) and (item.is_dir(follow_symlinks=False) or _is_dir(target)):
                raise ExtractError("exists", tr("同名的檔案和資料夾互相衝突，沒有更動任何檔案：{0}", item.name))
            else:
                moves.append((item.path, target))
    if not _is_dir(dst):
        raise ExtractError("exists", tr("目的地已有同名檔案，沒有更動任何檔案"))
    plan(src, dst)
    os.mkdir(backup)
    done = []
    try:
        for a, b in moves:
            old = None
            if os.path.lexists(b):              # 備份保留原本的資料夾結構，萬一中斷也能手動找回
                old = os.path.join(backup, os.path.relpath(b, dst))
                os.makedirs(os.path.dirname(old), exist_ok=True)
                os.replace(b, old)
            done.append((a, b, old))
            os.replace(a, b)
    except OSError as e:
        lost = 0
        for a, b, old in reversed(done):        # 逐一還原，其中一個失敗也繼續處理其他的
            try:
                if os.path.lexists(b):
                    os.replace(b, a)
                if old:
                    os.replace(old, b)
            except OSError:
                lost += 1
        if lost:
            raise ExtractError("broken", tr("覆蓋失敗，有 {0} 個檔案無法還原。原檔保留在：{1}", lost, backup)) from e
        shutil.rmtree(backup, ignore_errors=True)
        raise
    shutil.rmtree(backup, ignore_errors=True)


def _new_name(parent, stem):
    """還沒有被使用的資料夾名稱：「名稱」、「名稱 (2)」…"""
    path, n = parent / stem, 2
    while os.path.lexists(long_path(path)):
        path, n = parent / f"{stem} ({n})", n + 1
    return path


def _place(src, dest, clash, backup, stem, info=None):
    """把解開的內容放到正式位置，回傳實際位置。

    解壓縮可能花很久，期間目的地也許被別的程式建立了。這裡要重新確認，
    而且只有使用者選擇覆蓋時才能合併。stem 是沒有編號的資料夾名稱。
    """
    for _ in range(100):
        if clash == "rename":
            if os.path.lexists(long_path(dest)):
                dest = _new_name(dest.parent, stem)
        elif os.path.lexists(long_path(dest)):
            if clash == "skip":
                raise ExtractError("exists", tr("資料夾已存在，未解壓縮：{0}", dest.name))
            if info is not None:
                info["own"] = False
            _merge(src, long_path(dest), long_path(backup))
            return dest
        try:
            os.rename(src, long_path(dest))         # 目的地已存在時會失敗，不會覆蓋
            return dest
        except OSError:
            if not os.path.lexists(long_path(dest)):
                raise                               # 不是因為同名，例如權限不足
    raise ExtractError("exists", tr("資料夾已存在，未解壓縮：{0}", dest.name))


def _spread(src, parent, clash, backup, keep, info=None):
    """把解開的內容直接放進 parent，不另外建立資料夾。回傳要開啟的位置。

    keep 是壓縮檔本身和其他任務的檔名：就算選擇覆蓋，也不能蓋掉。
    中途失敗時，已經搬過去的會全部搬回來。
    """
    names = sorted(os.listdir(src))
    taken = {n.lower() for n in names}

    def fresh(name):
        stem, ext = (name, "") if _is_dir(os.path.join(src, name)) else os.path.splitext(name)
        n = 2
        while f"{stem} ({n}){ext}".lower() in taken or os.path.lexists(long_path(parent / f"{stem} ({n}){ext}")):
            n += 1
        taken.add(f"{stem} ({n}){ext}".lower())
        return f"{stem} ({n}){ext}"

    if clash == "overwrite":
        for i, name in enumerate(names):
            if name.lower() in keep:
                names[i] = fresh(name)
                os.rename(os.path.join(src, name), os.path.join(src, names[i]))
        if info is not None and any(os.path.lexists(long_path(parent / n)) for n in names):
            info["own"] = False
        _merge(src, long_path(parent), long_path(backup))
        if info is not None and len(names) != 1:
            info["own"] = False                 # 回傳的是共用的資料夾
        return parent / names[0] if len(names) == 1 else parent
    done = []
    try:
        for name in names:
            a, target = os.path.join(src, name), parent / name
            for tries in range(100):
                if os.path.lexists(long_path(target)):
                    if clash == "skip":
                        raise ExtractError("exists", tr("目的地已有同名檔案，未解壓縮：{0}", name))
                    target = parent / fresh(name)
                try:
                    os.rename(a, long_path(target))
                    break
                except OSError:                     # 剛好被別的程式建立了同名檔案，換一個名稱再試
                    if tries == 99 or not os.path.lexists(long_path(target)):
                        raise
            done.append((a, target))
    except (OSError, ExtractError):
        for a, target in reversed(done):
            try:
                os.rename(long_path(target), a)
            except OSError:
                pass
        raise
    if info is not None and len(done) != 1:
        info["own"] = False
    return done[0][1] if len(done) == 1 else parent


def zip_disks(path):
    """分割的 zip 共有幾個檔案（.zip 加上 .z01、.z02…），記錄在 .zip 的最後面；讀不到時為 None。"""
    try:
        with open(long_path(path), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 65557))            # 結尾記錄 22 個位元組，加上最長的註解
            tail = f.read()
    except OSError as e:
        log.error("read zip end", e)
        return None
    i = tail.rfind(b"PK\5\6")
    disk = int.from_bytes(tail[i + 4:i + 6], "little") if 0 <= i <= len(tail) - 22 else 0xFFFF
    return disk + 1 if disk != 0xFFFF else None


def _used(kind, count, volumes, text, first, pw, stop):
    """實際用到前面幾個分割檔；無法確認時為 None，不屬於同一套的檔案才不會被刪除。"""
    if len(volumes) == 1:
        return 1
    if any(OLD_ZIP.match(Path(v).name) for v in volumes):
        count = zip_disks(first) or count
    if not count and kind != SEVEN:             # WinRAR 和 UnRAR 不列出數量：先問 7-Zip，沒有安裝就看解壓縮時開啟過哪些檔案
        for p in find_tools():
            if (found := resolve_tool(p)) and found[1] == SEVEN:
                try:
                    count = (_inspect(*found, first, pw, stop) or (0, 0, None))[2]
                except (ExtractError, OSError):
                    pass
                break
        if not count:
            low = text.lower()
            count = max((i for i, v in enumerate(volumes, 1) if re.search(r"(?:^|[\\/\s])" + re.escape(Path(v).name.lower()) + r"\s*$", low, re.M)), default=None)
    return min(count, len(volumes)) if count else None


def extract(tool, volumes, dest_parent, passwords, clash, stop, progress=None, reserve=RESERVE, level="normal", flat=False, info=None):
    """解壓縮一組檔案，回傳 (最後的資料夾路徑, 實際用到幾個分割檔；無法確認時為 None)。

    volumes：依順序排好的檔案路徑，第一個是起始檔
    clash：資料夾已存在時 rename（另建）／overwrite（覆蓋同名檔）／skip（不解）
    reserve：磁碟要保留多少位元組不使用
    level：解壓縮強度 quiet（安靜）／normal（一般）／full（全速）
    flat：直接解到 dest_parent，不另外建立同名資料夾；clash 改為逐一套用在同名的檔案和資料夾
    info：可以傳入 using（函式，選好程式時呼叫，參數是種類、名稱和版本）、guard（函式，回傳目的地裡屬於其他任務的名稱，小寫，不能覆蓋）；解完後寫入 own（結果沒有併入原有的資料夾）、files（見 files_in）
          和 instead（改用了哪一種程式，沒有改就沒有）
    """
    first = Path(volumes[0])
    mine = resolve_tool(tool)
    tool, kind = choose(tool, first.name)
    if kind == WINRAR and _inspect(tool, kind, _arg(first), "", stop)[0] is None:     # 這個 zip 讀不出清單，交給 7-Zip
        tool, kind = next((r for p in find_tools() if (r := resolve_tool(p)) and r[1] == SEVEN), (tool, kind))
    dest_parent = Path(dest_parent)
    dest = dest_parent / stem_of(first.name)
    info = {} if info is None else info
    if not mine or Path(tool).parent != Path(mine[0]).parent:
        info["instead"] = kind                  # 沒有用使用者選的那個程式
    if "using" in info:
        v = file_version(tool)
        info["using"](kind, f"{kind} {v[0]}.{v[1]:02d}" if v else kind)
    guard = info.get("guard", set)              # 函式：放到正式位置前要再問一次，解壓縮途中可能有新加入的任務
    if clash == "overwrite" and not flat and dest.name.lower() in guard():
        clash = "rename"                        # 那個資料夾裡有其他任務的檔案
    if not flat and os.path.lexists(long_path(dest)):
        if clash == "skip":
            raise ExtractError("exists", tr("資料夾已存在，未解壓縮：{0}", dest.name))
        if clash == "rename":
            dest = _new_name(dest_parent, stem_of(first.name))
        elif not _is_dir(long_path(dest)):
            raise ExtractError("exists", tr("目的地已有同名檔案，未解壓縮：{0}", dest.name))
    os.makedirs(long_path(dest_parent), exist_ok=True)
    tag = uuid.uuid4().hex[:8]
    stage, links = dest_parent / f".解壓縮中-{tag}", first.parent / f".分割檔-{tag}"
    stages.add(stage.name)
    _note(stage, True)
    try:
        if len({Path(v).parent for v in volumes}) > 1:      # 分割檔在不同資料夾：用硬連結集中，不占空間
            os.mkdir(long_path(links))
            try:
                for v in volumes:
                    os.link(long_path(v), long_path(links / Path(v).name))
            except OSError as e:
                raise ExtractError("broken", tr("分割檔放在不同資料夾，而且無法集中處理，請手動放在一起再解")) from e
            first = links / first.name

        given = [p for p in passwords if p]     # 有空格的，最後再試第一段：後面可能是說明文字
        tried = list(dict.fromkeys([*given, *(p.split()[0] for p in given if len(p.split()) > 1), ""]))
        crc = False
        for pw in tried:
            seen = _inspect(tool, kind, _arg(first), pw, stop)
            if seen is None:
                continue
            names, size, count = seen
            if names is not None and not names:
                raise ExtractError("broken", tr("壓縮檔是空的"))
            if not names:
                raise ExtractError("tool", tr("無法列出壓縮檔的內容，為了安全沒有解壓縮。請改用 7-Zip"))
            if bad := next((n for n in names if not _safe(n)), None):
                raise ExtractError("broken", tr("壓縮檔包含不安全的路徑，已停止：{0}", bad[:60]))
            if flat and clash == "skip":            # 先確認，不要解完才發現不能放
                tops = {next((x for x in re.split(r"[\\/]", n) if x not in ("", ".")), "") for n in names}
                if hit := next((n for n in sorted(tops) if n and os.path.lexists(long_path(dest_parent / n))), None):
                    raise ExtractError("exists", tr("目的地已有同名檔案，未解壓縮：{0}", hit))
            need = size if size is not None else int(sum(os.path.getsize(long_path(v)) for v in volumes) * 1.5)
            free = shutil.disk_usage(dest_parent).free
            if need + reserve > free:
                gb = 1024**3
                raise ExtractError("space", tr("解壓縮需要 {0:.2f} GB，磁碟可用 {1:.2f} GB（保留 {3} GB），還差 {2:.2f} GB", need / gb, free / gb, (need + reserve - free) / gb, reserve // gb), need)
            _wipe(stage)
            os.mkdir(long_path(stage))
            if kind == WINRAR:                  # -ibck 在背景執行，-inul 不顯示錯誤視窗，-p- 不詢問密碼
                args = [tool, "x", "-ibck", "-inul", "-y", "-cfg-", *_limit(kind, level), "-p" + pw if pw else "-p-", "--",
                        _arg(first), _arg(stage) + os.sep]
            elif kind == RAR:
                args = [tool, "x", "-y", "-cfg-", *_limit(kind, level), "-p" + pw if pw else "-p-", "--", _arg(first), _arg(stage) + os.sep]
            else:
                args = [tool, "x", "-y", "-bsp1", "-sccUTF-8", *_limit(kind, level), "-p" + pw, "-o" + _arg(stage), "--", _arg(first)]
            code, text = _run(args, stop, progress, level == "quiet")
            if _bad_password(kind, code, text):
                crc = code == 3
                continue
            if code != 0:                       # 包含警告：不確定完整就不算成功
                raise _explain(kind, code, text, first.name)
            _check_tree(long_path(stage))
            top = list(os.scandir(long_path(stage)))
            if not top:
                raise ExtractError("broken", tr("壓縮檔是空的"))
            mark_from_web(long_path(stage))
            # 先確認用到幾個分割檔，這一步還可以取消；之後開始放到正式位置就一定做完，不會放好了卻當成取消
            used = _used(kind, count, volumes, text, _arg(first), pw, stop)
            if stop.is_set():
                raise Cancelled
            src, backup = long_path(stage), dest_parent / f".備份-{tag}"
            info["own"], info["files"] = True, files_in(names)
            if flat:
                dest = _spread(src, dest_parent, clash, backup, guard() | {Path(v).name.lower() for v in volumes}, info)
                return str(dest), used
            if len(top) == 1 and top[0].is_dir(follow_symlinks=False) and top[0].name.lower() == stem_of(Path(volumes[0]).name).lower():
                src = top[0].path               # 避免 A\\A\\ 這種重複的資料夾
            if clash == "overwrite" and dest.name.lower() in guard():
                clash = "rename"
            dest = _place(src, dest, clash, backup, stem_of(Path(volumes[0]).name), info)
            return str(dest), used
        if crc and tried == [""]:
            raise ExtractError("broken", tr("解壓縮失敗，檔案可能損壞，或需要密碼"))
        raise ExtractError("password", tr("解壓縮密碼錯誤，或檔案損壞") if crc else tr("解壓縮密碼錯誤") if any(passwords) else tr("這個壓縮檔需要密碼"))
    except OSError as e:
        raise ExtractError("space" if e.errno == 28 else "broken", tr("無法寫入檔案：{0}", e.strerror or e)) from e
    finally:
        if _wipe(stage):
            _note(stage, False)
            stages.discard(stage.name)
        _wipe(links)
