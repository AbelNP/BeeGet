# -*- coding: utf-8 -*-
"""Windows 工作列圖示上的進度。只是輔助顯示，任何一步失敗就停用，不影響下載。"""
import ctypes
import os
import uuid

NONE, NORMAL, PAUSED = 0, 2, 8


def _guid(text):
    return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


class Taskbar:
    """透過 ITaskbarList3。只能在主執行緒使用。"""

    def __init__(self):
        self.ptr, self.last = None, None
        if os.name != "nt":
            return
        try:
            ptr = ctypes.c_void_p()
            clsid, iid = _guid("56fdf344-fd6d-11d0-958a-006097c9a090"), _guid("ea1afb91-9e28-4b86-90e9-9e9f8a5eefaf")
            create = ctypes.windll.ole32.CoCreateInstance
            create.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p]
            create.restype = ctypes.c_long
            if create(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(ptr)) < 0 or not ptr.value:
                return
            table = ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
            call = ctypes.WINFUNCTYPE
            start = call(ctypes.c_long, ctypes.c_void_p)(table[3])                                      # HrInit
            self._value = call(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulonglong, ctypes.c_ulonglong)(table[9])
            self._state = call(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int)(table[10])
            if start(ptr) >= 0:
                self.ptr = ptr
        except (OSError, AttributeError, ValueError):
            self.ptr = None

    def show(self, window, percent, state=NORMAL):
        """percent 為 None 時清除。"""
        now = (window, percent, state)
        if self.ptr is None or now == self.last:
            return
        self.last = now
        try:
            if percent is None:
                self._state(self.ptr, window, NONE)
            else:
                self._value(self.ptr, window, max(1, percent), 100)     # 0% 時也看得出正在下載
                self._state(self.ptr, window, state)
        except OSError:
            self.ptr = None
