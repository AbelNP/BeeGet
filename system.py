# -*- coding: utf-8 -*-
"""Windows 的電源操作、開機自動啟動、有沒有人在用電腦，以及安裝 7-Zip。"""
import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "BeeGet"


# ---------- 電源 ----------
def allowed(action):
    """這台電腦能不能執行：shutdown（關機）、sleep（睡眠）、hibernate（休眠）。"""
    if action == "shutdown" or os.name != "nt":
        return True
    try:
        check = ctypes.WinDLL("powrprof").__getattr__("IsPwrHibernateAllowed" if action == "hibernate" else "IsPwrSuspendAllowed")
        check.restype = ctypes.c_ubyte
        return bool(check())
    except (OSError, AttributeError):
        return False


def _shutdown_exe(*args):
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "shutdown.exe")
    return subprocess.run([exe, *args], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=30,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def _enable_privilege():
    """讓電腦睡眠需要先啟用「關閉系統」權限。"""
    class Luid(ctypes.Structure):
        _fields_ = [("low", ctypes.c_uint32), ("high", ctypes.c_int32)]

    class Privileges(ctypes.Structure):
        _fields_ = [("count", ctypes.c_uint32), ("luid", Luid), ("attributes", ctypes.c_uint32)]
    advapi, kernel = ctypes.WinDLL("advapi32"), ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    advapi.OpenProcessToken.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
    advapi.LookupPrivilegeValueW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.POINTER(Luid)]
    advapi.AdjustTokenPrivileges.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(Privileges), ctypes.c_uint32,
                                             ctypes.c_void_p, ctypes.c_void_p]
    token = ctypes.c_void_p()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x28, ctypes.byref(token)):      # ADJUST_PRIVILEGES | QUERY
        return
    try:
        p = Privileges(1, Luid(), 2)                                                            # 2 = 啟用
        if advapi.LookupPrivilegeValueW(None, "SeShutdownPrivilege", ctypes.byref(p.luid)):
            advapi.AdjustTokenPrivileges(token, 0, ctypes.byref(p), 0, None, None)
    finally:
        kernel.CloseHandle(token)


def run(action):
    """執行電源操作；睡眠時會等到電腦醒來才返回。失敗回傳 False。"""
    try:
        if action == "shutdown":
            return _shutdown_exe("/s", "/t", "0")
        if action == "hibernate":
            return _shutdown_exe("/h")
        if action != "sleep":                   # 不認得的動作不要當成睡眠
            return False
        _enable_privilege()
        suspend = ctypes.WinDLL("powrprof").SetSuspendState
        suspend.argtypes, suspend.restype = [ctypes.c_ubyte] * 3, ctypes.c_ubyte
        return bool(suspend(0, 0, 0))
    except (OSError, AttributeError, subprocess.SubprocessError):
        return False


def on_battery():
    """筆電正在使用電池。桌機、讀不到或不是 Windows 時都是 False。"""
    if os.name != "nt":
        return False

    class Status(ctypes.Structure):
        _fields_ = [("line", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte), ("saver", ctypes.c_ubyte),
                    ("left", ctypes.c_uint32), ("full", ctypes.c_uint32)]
    s = Status()
    try:
        return bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s))) and s.line == 0
    except (OSError, AttributeError):
        return False


def full_screen():
    """正在全螢幕看影片、玩遊戲或簡報。讀不到或不是 Windows 時是 False。"""
    if os.name != "nt":
        return False
    state = ctypes.c_int(0)
    try:
        return ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0 and state.value in (2, 3, 4)
    except (OSError, AttributeError):
        return False


def idle_seconds():
    """多久沒有動鍵盤和滑鼠。讀不到或不是 Windows 時回傳 None。只取時間，不知道按了什麼。"""
    if os.name != "nt":
        return None

    class Last(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("tick", ctypes.c_uint32)]
    s = Last(ctypes.sizeof(Last), 0)
    try:
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(s)):
            return None
        return ((ctypes.windll.kernel32.GetTickCount() - s.tick) & 0xFFFFFFFF) / 1000     # 計時器約 49 天歸零一次
    except (OSError, AttributeError):
        return None


# ---------- 安裝 7-Zip ----------
def winget():
    """Windows 內建的安裝程式；沒有時是空字串。"""
    return shutil.which("winget") or "" if os.name == "nt" else ""


def install_7zip():
    """用 winget 從官方來源安裝 7-Zip，完成才返回。要在背景執行緒呼叫；有沒有裝好由呼叫的人再檢查。"""
    args = [winget(), "install", "--id", "7zip.7zip", "--exact", "--source", "winget", "--silent",
            "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"]
    try:
        return subprocess.run(args, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=900, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    except (OSError, subprocess.SubprocessError):
        return -1


# ---------- 開機自動啟動 ----------
def command():
    """開機時要執行的指令。用 run.bat 開啟的版本，直接執行同一個 Python，不會出現黑色視窗。"""
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        return f'"{exe}" --startup'
    quiet = exe.with_name("pythonw.exe")
    main = Path(__file__).resolve().with_name("main.py")
    return f'"{quiet if quiet.is_file() else exe}" "{main}" --startup'


def _registry(write=False):
    import winreg
    return winreg, winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE if write else winreg.KEY_QUERY_VALUE)


def startup_command():
    """目前登記的指令；沒有登記時是空字串。"""
    if os.name != "nt":
        return ""
    try:
        reg, key = _registry()
        with key:
            return str(reg.QueryValueEx(key, RUN_NAME)[0])
    except OSError:
        return ""


def set_startup(on):
    """登記或取消開機自動啟動，只影響目前的 Windows 帳號。成功回傳 True。"""
    if os.name != "nt":
        return False
    try:
        reg, key = _registry(write=True)
        with key:
            if on:
                reg.SetValueEx(key, RUN_NAME, 0, reg.REG_SZ, command())
            else:
                try:
                    reg.DeleteValue(key, RUN_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


def refresh_startup():
    """程式搬到別的資料夾後，更新登記的位置。"""
    now = startup_command()
    if now and now != command():
        set_startup(True)
