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
