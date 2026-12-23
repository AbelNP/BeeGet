# -*- coding: utf-8 -*-
"""資料檔的讀取與保護：讀不到或損壞時，不能用空的內容蓋掉原本的檔案。"""
import shutil
import time

import log

KEEP = 5                        # 損壞的原檔最多保留幾份


def read(path, tries=5):
    """讀取整個檔案。防毒軟體等可能暫時鎖住檔案，所以多試幾次；仍讀不到就丟出 OSError。"""
    for left in range(tries - 1, -1, -1):
        try:
            return path.read_bytes()
        except FileNotFoundError:
            raise
        except OSError:
            if not left:
                raise
            time.sleep(0.2)


def set_aside(path):
    """內容損壞時，先把原檔複製成「名稱.bad-時間」再繼續。複製失敗時丟出 OSError，呼叫的人不能覆蓋原檔。"""
    kept = path.with_name(f"{path.stem}.bad-{time.strftime('%Y%m%d-%H%M%S')}{path.suffix}")
    shutil.copy2(path, kept)
    for old in sorted(path.parent.glob(f"{path.stem}.bad-*{path.suffix}"))[:-KEEP]:
        try:
            old.unlink()
        except OSError as e:
            log.error("delete old bad file", e)
    return kept


def drop_aside(path):
    """刪除保留的損壞檔，例如使用者要求清除密碼時。"""
    for old in path.parent.glob(f"{path.stem}.bad-*{path.suffix}"):
        try:
            old.unlink()
        except OSError as e:
            log.error("delete bad file", e)
