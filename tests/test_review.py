# -*- coding: utf-8 -*-
"""自我審查發現的問題：資料檔被鎖住或損壞、覆蓋與刪除的範圍、來自網路標記。"""
import json
import threading
import time
from pathlib import Path

import pytest

import engine as E
import extractor as X
import main as M
import store
import vault
from test_core import TOOL, make, needs_7z
from test_tools import answer, bin, finished  # noqa: F401
from test_ui import window  # noqa: F401


@pytest.fixture
def locked(monkeypatch):
    """讓指定檔名的檔案暫時讀不到；times 次之後恢復。"""
    left = {}
    real = Path.read_bytes

    def read(self):
        if left.get(self.name, 0) > 0:
            left[self.name] -= 1
            raise PermissionError(13, "locked")
        return real(self)
    monkeypatch.setattr(Path, "read_bytes", read)
    monkeypatch.setattr(store.time, "sleep", lambda s: None)
    return left


TODAY = f"{E.date.today()}"


@pytest.mark.parametrize("times", [1, 5, 6])        # 一下子就好、開啟時一直讀不到、第一次存檔時還是讀不到
def test_locked_files_are_never_replaced(tmp_path, locked, times):
    (tmp_path / "history.json").write_text(json.dumps({"a:b": ["舊", 5, 1700000000, "p"]}), encoding="utf-8")
    (tmp_path / "stats.json").write_text(json.dumps({"2025-01-01": [900, 9000], TODAY: [1, 10, 2.0, 50, 100]}), encoding="utf-8")
    locked.update({"history.json": times, "stats.json": times})
    e = E.Engine(tmp_path / "tasks.json")
    for i in range(3):
        e.history[f"x:{i}"] = ["新", 1, int(time.time()), "q"]
        e.save_history()
        e.count(5)
    e.shutdown()
    again = E.Engine(tmp_path / "tasks.json")
    assert set(again.history) == {"a:b", "x:0", "x:1", "x:2"}
    assert again.stats["2025-01-01"][:2] == [900, 9000] and again.stats[TODAY] == [4, 25, 2.0, 50, 100]
    again.shutdown()


def test_damaged_history_is_kept(tmp_path):
    (tmp_path / "history.json").write_text('{"a:b": ["x", 5,', encoding="utf-8")
    e = E.Engine(tmp_path / "tasks.json")
    e.history["x:y"] = ["新", 1, 1, "q"]; e.save_history(); e.shutdown()
    kept, = tmp_path.glob("history.bad-*.json")
    assert '"a:b"' in kept.read_text(encoding="utf-8")


def test_only_a_few_damaged_copies_are_kept(tmp_path, monkeypatch):
    f = tmp_path / "history.json"; f.write_text("壞", encoding="utf-8")
    for i in range(8):
        monkeypatch.setattr(store.time, "strftime", lambda fmt, i=i: f"2026010{i}-000000")
        store.set_aside(f)
    assert [p.stem[-8] for p in sorted(tmp_path.glob("history.bad-*"))] == list("34567")


@pytest.fixture
def plain(monkeypatch):
    monkeypatch.setattr(vault, "protect", lambda b: b)
    monkeypatch.setattr(vault, "unprotect", lambda b: None if b.startswith(b"other") else b)


@pytest.mark.parametrize("times", [1, 5, 6])
def test_locked_passwords_survive(tmp_path, locked, plain, times):
    f = tmp_path / "passwords.dat"
    v = vault.Vault(f); v.common, v.archive = ["常用"], {"L1": "p1", "L2": "p2"}; v.save()
    locked["passwords.dat"] = times
    v = vault.Vault(f)
    v.archive["L2"] = "新的"
    v.save(); v.save()
    v = vault.Vault(f)
    assert v.common == ["常用"] and v.archive == {"L1": "p1", "L2": "新的"}


def test_clearing_passwords_really_clears(tmp_path, locked, plain):
    f = tmp_path / "passwords.dat"
    v = vault.Vault(f); v.archive = {"L1": "p1"}; v.save()
    (tmp_path / "passwords.bad-20260101-000000.dat").write_bytes(b"x")
    locked["passwords.dat"] = 5
    v = vault.Vault(f)
    v.forget()
    assert not list(tmp_path.glob("passwords*"))        # 讀不到時要求清除，也不能把舊密碼救回來


def test_unreadable_passwords_are_kept(tmp_path, plain, monkeypatch):
    f = tmp_path / "passwords.dat"; f.write_bytes(b"other account")
    v = vault.Vault(None)
    v.path = f                                      # 先建好路徑再假裝是 Windows，pathlib 才不會換成 Windows 的路徑
    monkeypatch.setattr(vault.log, "error", lambda *a: None)
    monkeypatch.setattr(vault.os, "name", "nt")
    v._load()
    monkeypatch.undo()
    assert v.unreadable
    kept, = tmp_path.glob("passwords.bad-*.dat")
    assert kept.read_bytes() == b"other account"


# ---------- 覆蓋與刪除 ----------
@needs_7z
@pytest.mark.parametrize("flat", [False, True])
@pytest.mark.parametrize("clash, there, own", [("rename", True, True), ("overwrite", True, False), ("overwrite", False, True)])
def test_merged_output_is_not_ours(tmp_path, flat, clash, there, own):
    make(tmp_path, "a.7z")
    out = tmp_path / "out"; out.mkdir()
    if there:
        if flat:
            (out / "說明.txt").write_text("我的", encoding="utf-8")
        else:
            (out / "a").mkdir()
    info = {}
    X.extract(TOOL, [tmp_path / "a.7z"], out, [], clash, threading.Event(), flat=flat, info=info)
    assert info["own"] is (own and not flat)        # 解到同一層時回傳的是共用的資料夾，不能整個刪除


@needs_7z
@pytest.mark.parametrize("flat", [False, True])
def test_overwrite_spares_other_downloads(tmp_path, flat):
    make(tmp_path, "a.7z")
    mine = tmp_path / "說明.txt" if flat else tmp_path / "a" / "說明.txt"
    mine.parent.mkdir(exist_ok=True); mine.write_text("另一個下載", encoding="utf-8")
    dest, _ = X.extract(TOOL, [tmp_path / "a.7z"], tmp_path, [], "overwrite", threading.Event(), flat=flat, info={"guard": {"說明.txt" if flat else "a"}})
    assert mine.read_text(encoding="utf-8") == "另一個下載"
    assert (tmp_path / "說明 (2).txt" if flat else tmp_path / "a (2)" / "說明.txt").exists()


def test_neighbours(window, tmp_path):
    a, b, c = finished(window, tmp_path, "a1 b1 c1")
    b.parts, c.folder = ["T", "子", "x.zip"], str(tmp_path / "別處")
    a.parts = ["T", "a.zip"]
    assert {n for n in window.engine._neighbours([a]) if not n.endswith(".part")} == {"子"}


def test_erase_checks_again_after_the_question(window, tmp_path, monkeypatch, bin):
    a, b = finished(window, tmp_path, "a1 b1")
    told = []
    monkeypatch.setattr(M.QMessageBox, "warning", lambda *x: told.append(x[2]))

    def run(box):
        a.x = "run"                                 # 對話框開著時開始解壓縮
        box.clickedButton = lambda: next(x for x in box.buttons() if x.text() == "移除並刪除")
    monkeypatch.setattr(M.QMessageBox, "exec", run)
    window.view.selectAll(); window.erase()
    assert bin == [b.path] and window.engine.tasks == [a] and "正在解壓縮" in told[0]


def test_undo_does_not_bring_back_trashed_files(window, tmp_path, monkeypatch, bin):
    a, b = finished(window, tmp_path, "a1 b1")
    b.state = E.PAUSE; b.part.write_text("x")
    window.tree.setCurrentItem(window.tree.topLevelItem(0))
    window.model.search("t"); window.engine.changed.emit()
    answer(monkeypatch, "移除並刪除")
    window.view.selectAll(); window.erase()
    assert "資源回收筒" in window.s_undo.text() and "復原" in window.s_undo.text()
    window.undo()
    assert window.engine.tasks == [b]               # 只復原還沒下載完的
    window.model.search(""); a2, = finished(window, tmp_path, "a1")
    window.view.selectRow(0); window.erase()
    assert "復原" not in window.s_undo.text() and not window.removed
    window.undo_until = 0; window.on_second()
    assert not window.s_undo.text()


# ---------- 來自網路標記 ----------
def test_mark_from_web(tmp_path, monkeypatch):
    (tmp_path / "子").mkdir()
    for n in ("a.EXE", "b.txt", "子/c.docm", "子/d.jpg"):
        (tmp_path / n).write_text("x")
    done = []
    X.mark_from_web(str(tmp_path))                  # 不是 Windows 時什麼都不做
    monkeypatch.setattr(X, "_write_zone", lambda p: done.append(p.replace("\\", "/").rsplit("/", 1)[-1]) or (_ for _ in ()).throw(OSError("FAT 不支援")))
    monkeypatch.setattr(X.os, "name", "nt")
    try:
        X.mark_from_web(str(tmp_path))
        X.mark_from_web(str(tmp_path), ["b.txt"])
    finally:
        monkeypatch.undo()
    assert sorted(done) == ["a.EXE", "b.txt", "c.docm"]


def test_risky_types_are_confirmed():
    assert {".exe", ".chm", ".py", ".msp", ".xll", ".appref-ms", ".inf"} <= X.RISKY and not {".zip", ".mp4", ".pdf", ".docx"} & (X.RISKY | X.MACRO)


def test_folder_name_taken_by_a_file(window, tmp_path):
    from test_ui import named
    a = named("a", "T", "會議.zip", True, str(tmp_path))        # 直接存成檔案「會議.zip」
    window.engine.tasks = [a]
    b = named("b", "會議.zip", "1.mp4", False, str(tmp_path))    # 另一個連結的資料夾也叫「會議.zip」
    window.separate([b])
    assert b.parts[0] == "會議.zip (2)"
    window.engine.tasks = []
    (tmp_path / "會議.zip").write_text("x")
    c = named("c", "會議.zip", "1.mp4", False, str(tmp_path))
    window.separate([c])
    assert c.parts[0] == "會議.zip (2)" and E.blocked(tmp_path / "會議.zip" / "深" / "x") and not E.blocked(tmp_path / "沒有" / "x")
