# -*- coding: utf-8 -*-
"""到 GitHub 查有沒有新版本。只讀取公開資訊，不傳送任何使用者資料，也不會自動安裝。"""
import re

import httpx

REPO = "AbelNP/BeeGet"         # 檢查新版本的來源；空白時停用
WEB = f"https://github.com/{REPO}" if REPO else ""


def number(text):
    """「v1.2.0」轉成 (1, 2, 0)，忽略「-rc1」這類後綴；看不懂時回傳 None。"""
    m = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?(?:[-+].*)?", (text or "").strip())
    return tuple(int(x or 0) for x in m.groups()) if m else None


def newer(current, transport=None):
    """有新版時回傳版本文字，已是最新回傳空字串；連不上時丟出 httpx.HTTPError。"""
    if not REPO and transport is None:
        return ""
    with httpx.Client(timeout=15, follow_redirects=True, transport=transport) as http:
        r = http.get(f"https://api.github.com/repos/{REPO}/releases/latest", headers={"Accept": "application/vnd.github+json"})
    if r.status_code == 404:        # 還沒有發佈任何版本
        return ""
    r.raise_for_status()
    try:
        tag = r.json()["tag_name"]
    except (ValueError, KeyError, TypeError):
        return ""
    found = number(tag)
    return tag.lstrip("v") if found and found > (number(current) or (0, 0, 0)) else ""
