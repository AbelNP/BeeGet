import gc
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if os.name == "nt":             # 沒有真的螢幕時，Qt 不會自己找到 Windows 的字型
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ["SystemRoot"], "Fonts"))

import pytest

import system
import updates

updates.REPO = ""             # 測試時不要連到 GitHub 查新版本


@pytest.fixture(autouse=True)
def same_computer(monkeypatch, request):
    """不同電腦的測試結果要一樣：當成支援睡眠與休眠，而且沒有 winget。"""
    if "registry" not in request.node.name:
        monkeypatch.setattr(system, "allowed", lambda action: True)
    monkeypatch.setattr(system, "winget", lambda: "")
    import engine
    if "look_ahead" not in request.node.name:       # 其他測試不要為了先檢查密碼而連線
        monkeypatch.setattr(engine.Engine, "_look_ahead", lambda self, t: None)


@pytest.fixture(autouse=True)
def close_windows():
    """每項測試結束就關掉留下的視窗，並在這裡回收記憶體。
    平常不自動回收：在背景工作途中回收前面測試的視窗，Windows 上偶爾會整個當掉。"""
    gc.disable()
    yield
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    if isinstance(QApplication.instance(), QApplication):
        for w in [x for x in QApplication.topLevelWidgets() if not x.inherits("QListView")]:     # 輸入建議的清單由輸入框自己刪除
            w.hide(); w.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    gc.collect()
