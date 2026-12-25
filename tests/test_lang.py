# -*- coding: utf-8 -*-
"""英文介面不能漏翻：每一段介面文字都要在對照表裡，而且參數一致。"""
import ast
import re
import string
from pathlib import Path

import client
import engine
import lang
import main

ROOT = Path(__file__).parent.parent
CJK = re.compile(r"[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")


def used():
    for name in ("main", "engine", "client", "extractor", "sound"):
        for n in ast.walk(ast.parse((ROOT / f"{name}.py").read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "tr" and isinstance(n.args[0], ast.Constant):
                yield n.args[0].value
    yield from main.TaskModel.HEAD
    yield from (name for name, _, _ in main.MainWindow.FILTERS)
    yield from engine.Task.X_TEXT.values()
    yield from client.MESSAGES.values()
    source = (ROOT / "engine.py").read_text(encoding="utf-8")       # 畫面上直接顯示的備註
    yield from re.findall(r'_note\(t, stop, "([^"]+)"\)', source)
    yield from (x for m in re.findall(r"\.(?:x_)?note = (.+)", source) for x in re.findall(r'"([^"]+)"', m) if CJK.search(x))


def fields(text):
    return sorted((name, spec) for _, name, spec, _ in string.Formatter().parse(text) if name is not None)


def test_every_text_has_english():
    missing = sorted({t for t in used() if CJK.search(t) and t not in lang.EN})
    assert not missing


def test_no_unused_or_untranslated():
    keep = {"繁體中文", "語言（Language）：", "語言（Language）", "重新開啟程式後，會改用新的語言。\nRestart BeeGet to apply the new language."}
    bad = [k for k, v in lang.EN.items() if CJK.search(v) and k not in keep]
    assert not bad
    source = "".join((ROOT / f"{n}.py").read_text(encoding="utf-8") for n in ("main", "engine", "client", "extractor", "sound"))
    have = set(used())
    assert not [k for k in lang.EN if k not in have and f'"{k}"' not in source]


def test_same_parameters():
    for zh, en in lang.EN.items():
        a, b = fields(zh), fields(en)
        assert {n for n, _ in a} == {n for n, _ in b}, zh


def test_switch():
    lang.use("en")
    try:
        assert lang.tr("{0}（{1} 個檔案）", "A", 1) == "A (1 file)"
        assert lang.tr("{0}（{1} 個檔案）", "A", 21) == "A (21 files)"
    finally:
        lang.use("zh")
    assert lang.tr("新增") == "新增"
