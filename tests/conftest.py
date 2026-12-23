import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import updates

updates.REPO = ""             # 測試時不要連到 GitHub 查新版本
