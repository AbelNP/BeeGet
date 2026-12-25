# -*- coding: utf-8 -*-
"""搜尋、移到最前面與最後面、開啟與刪除檔案、匯入匯出、速度統計。"""
import csv
import json
import time
from pathlib import Path

import pytest

import engine as E
import lang
import main as M
from test_ui import fill, order, pick, window  # noqa: F401


def rows(w):
    return [r.name for r in w.model.rows]


# ---------- 搜尋 ----------
def test_find(window):
    fill(window, "a1 a2 b1 c1")
    a1, a2, b1, c1 = window.engine.tasks
    b1.state, c1.memo, a1.title = E.DONE, "客戶 A 的影片", "會議"
    window.engine.changed.emit()
    window.a_find.trigger()
    assert not window.find.isHidden()
    window.find.setText("B1")
    assert rows(window) == ["b1"]                   # 在「未完成」搜尋，已完成的也找得到
    window.find.setText("客戶 影片")
    assert rows(window) == ["c1"]
    window.find.setText("會議")
    assert rows(window) == ["a1"]
    window.find.setText("aaaa")                     # 連結的一部分
    assert rows(window) == ["a1", "a2"]
    window.find.setText("沒有這個")
    window.show(); window.grab()
    assert rows(window) == []
    window.end_find()
    assert window.find.isHidden() and rows(window)[1:] == ["a1", "a2", "c1"]
    window.find.setText("a1"); window.select_tasks([c1])     # 要顯示的任務被搜尋擋住時，先結束搜尋
    assert window.selected() == [c1]


# ---------- 移到最前面、最後面 ----------
def test_move_to_ends(window):
    fill(window, "a1 b1 b2 c1")
    pick(window, "c1"); window.a_top.trigger()
    assert order(window) == "c1 a1 b1 b2" and window.selected()[0].name == "c1"
    window.view.clearSelection(); pick(window, "b2"); window.a_top.trigger()
    assert order(window) == "b2 b1 c1 a1"           # 整組一起到最前面，選的那個排組內第一
    window.view.clearSelection(); pick(window, "b2"); window.a_bottom.trigger()
    assert order(window) == "c1 a1 b1 b2"
    window.settings.setValue("group", False); window.apply_options()
    window.view.clearSelection(); pick(window, "b2"); window.a_top.trigger()
    assert order(window) == "b2 c1 a1 b1"


# ---------- 開啟檔案 ----------
def finished(w, tmp_path, names):
    fill(w, names)
    for t in w.engine.tasks:
        t.folder, t.state = str(tmp_path), E.DONE
        t.path.parent.mkdir(parents=True, exist_ok=True); t.path.write_text("x")
    w.engine.changed.emit()
    w.tree.setCurrentItem(w.tree.topLevelItem(5))
    return w.engine.tasks


def test_open_file(window, tmp_path, monkeypatch):
    t, = finished(window, tmp_path, "a1")
    opened, asked, info = [], [], []
    monkeypatch.setattr(M.QDesktopServices, "openUrl", lambda u: opened.append(Path(u.toLocalFile())) or True)
    monkeypatch.setattr(M.QMessageBox, "warning", lambda *a: asked.append(a) or M.QMessageBox.No)
    monkeypatch.setattr(M.QMessageBox, "information", lambda *a: info.append(a))
    window.view.selectRow(0); window.a_run.trigger()
    assert opened == [t.path] and not asked
    t.path.unlink(); window.open_file()
    assert len(info) == 1 and len(opened) == 1
    out = tmp_path / "解開.exe"; out.mkdir(); t.x_dir = str(out)
    window.open_file()                              # 壓縮檔刪掉了就開解開的資料夾
    assert opened[-1] == out and not asked
    t.parts[-1] = "setup.EXE"; t.path.write_text("x"); window.open_file()
    assert len(asked) == 1 and len(opened) == 2     # 執行檔要先確認，預設不開


# ---------- 刪除檔案 ----------
@pytest.fixture
def bin(monkeypatch):
    """假的資源回收筒，記下丟了什麼。"""
    gone = []

    def trash(p):
        p = Path(p)
        if "鎖住" in p.name:
            raise OSError(13, "使用中")
        gone.append(p)
        p.rename(p.with_name(p.name + ".trash")) if p.is_dir() else p.unlink()
    monkeypatch.setattr(M, "trash", trash)
    return gone


def answer(monkeypatch, label, tick=False):
    def run(box):
        if box.checkBox():
            box.checkBox().setChecked(tick)
        box.clickedButton = lambda: next(b for b in box.buttons() if b.text() == label)
    monkeypatch.setattr(M.QMessageBox, "exec", run)


def test_erase(window, tmp_path, monkeypatch, bin):
    a, b = finished(window, tmp_path, "a1 b1")
    window.view.selectRow(0)
    answer(monkeypatch, "取消"); window.a_erase.trigger()
    assert a.path.exists() and len(window.engine.tasks) == 2
    answer(monkeypatch, "移除並刪除"); window.a_erase.trigger()
    assert bin == [a.path] and window.engine.tasks == [b] and b.path.exists() and tmp_path.exists()


def test_erase_keeps_failed_ones(window, tmp_path, monkeypatch, bin):
    a, b = finished(window, tmp_path, "a1 b1")
    a.path.unlink(); a.parts[-1] = "鎖住.bin"; a.path.write_text("x")
    told = []
    monkeypatch.setattr(M.QMessageBox, "warning", lambda *x: told.append(x[2]))
    answer(monkeypatch, "移除並刪除")
    window.view.selectAll(); window.erase()
    assert window.engine.tasks == [a] and a.path.exists() and "鎖住.bin" in told[0]


def test_erase_extracted_folder(window, tmp_path, monkeypatch, bin):
    a, b = finished(window, tmp_path, "a1 b1")
    out = a.path.parent / "解開"; out.mkdir(); a.x, a.x_dir, a.x_own = "ok", str(out), True
    window.view.selectRow(0)
    answer(monkeypatch, "移除並刪除", tick=False); window.erase()
    assert out.exists()                             # 沒勾選就保留
    window.engine.tasks = [a, b]; window.engine.changed.emit(); a.path.write_text("x"); window.view.clearSelection(); window.view.selectRow(0)
    answer(monkeypatch, "移除並刪除", tick=True); window.erase()
    assert not out.exists() and out in bin


def test_never_erases_shared_folders(window, tmp_path):
    a, b = finished(window, tmp_path, "a1 b1")
    a.x = b.x = "ok"; a.x_own = b.x_own = True
    for bad in (tmp_path, a.path.parent, tmp_path.parent, Path.home(), Path("/")):      # 解到同一層時，位置就是下載資料夾
        a.x_dir = str(bad)
        assert window.own_output(a, [a]) is None, bad
    out = tmp_path / "共用"; out.mkdir()
    a.x_dir, b.x_dir = str(out), str(out / "子")
    assert window.own_output(a, [a]) is None and window.own_output(a, [a, b]) == out
    a.x_own = False
    assert window.own_output(a, [a, b]) is None     # 併入原有資料夾的，裡面有使用者自己的檔案
    a.x_own, b.x_dir = True, ""; window.engine.unzip["folder"] = str(out)
    assert window.own_output(a, [a]) is None


# ---------- 匯入匯出 ----------
@pytest.mark.parametrize("language", ["zh", "en"])
def test_links_round_trip(window, tmp_path, monkeypatch, language):
    fill(window, "a1 a2 b1 c1")
    a1, a2, b1, c1 = window.engine.tasks
    a1.title, a1.memo, c1.title = "密碼：騙人的", "客戶 A", "https 標題"
    window.vault.archive = {a1.link: "p#w1", b1.link: "two words"}
    f = tmp_path / "out.txt"
    monkeypatch.setattr(M.QFileDialog, "getSaveFileName", lambda *a: (str(f), ""))
    monkeypatch.setattr(M, "reveal", lambda p: True)
    lang.use(language)
    try:
        for tick, want in ((False, ["", "", ""]), (True, ["p#w1", "two words", ""])):
            answer(monkeypatch, lang.tr("匯出…"), tick)
            window.export_links()
            assert M.parse_links(M.read_text(f)) == list(zip([a1.link, b1.link, c1.link], want))
            assert ("p#w1" in f.read_text(encoding="utf-8")) is tick
    finally:
        lang.use("zh")


@pytest.mark.parametrize("code", ["utf-8", "utf-8-sig", "utf-16", "cp950"])
def test_import(window, tmp_path, monkeypatch, code):
    fill(window, "a1")
    f = tmp_path / "in.txt"
    f.write_text("客戶 https://transfer.it/t/" + "a" * 12 + "\n# 註解\nhttps://transfer.it/t/" + "B" * 12 + " 解壓縮密碼：秘密", encoding=code)
    monkeypatch.setattr(M.QFileDialog, "getOpenFileName", lambda *a: (str(f), ""))
    window.import_links()
    assert window.adder.pairs() == [("https://transfer.it/t/" + "B" * 12, "秘密")]      # 已在清單裡的不重複帶入
    window.adder.reject()


def test_csv(window, tmp_path, monkeypatch):
    now = int(time.time())
    window.engine.history = {"1": ["=cmd|x", 3 * 1024**2, now, "D:\\a", "備,註"], "2": ["舊.zip", 1024**2, now - 9]}
    f = tmp_path / "h.csv"
    monkeypatch.setattr(M.QFileDialog, "getSaveFileName", lambda *a: (str(f), ""))
    monkeypatch.setattr(M, "reveal", lambda p: True)
    d = M.HistoryDialog(window, window.engine)
    d.write_csv()
    assert f.read_bytes()[:3] == b"\xef\xbb\xbf"
    with open(f, encoding="utf-8-sig", newline="") as g:
        got = list(csv.reader(g))
    assert got[1][:3] == ["'=cmd|x", "備,註", "3.0"] and "連結" not in got[0] and got[2][0] == "舊.zip" and len(got) == 3
    d.find.setText("舊"); d.write_csv()
    assert "cmd" not in f.read_text(encoding="utf-8")


# ---------- 速度 ----------
def test_speeds(tmp_path):
    e = E.Engine(tmp_path / "tasks.json")
    today = f"{E.date.today()}"
    e.stats = {today: [2, 100]}                     # 舊格式的一天
    e.last_tick = 100.0
    e.measure(101.0, 1000, 900); e.measure(103.0, 5000, 2600)
    e.measure(900.0, 9999, 9999)                    # 中間睡眠過，不算
    assert e.speeds(today[:7]) == (2000, 2600) and e.totals()[0] == (2, 100)
    e.shutdown()
    e = E.Engine(tmp_path / "tasks.json")
    assert e.speeds(today[:7]) == (2000, 2600) and e.speeds("1999") == (0, 0)
    d = M.DayChart(e.stats)
    assert "2 個檔案" in d.tip(29)
    e.shutdown()


def test_old_stats_file_still_loads(tmp_path):
    (tmp_path / "stats.json").write_text(json.dumps({"2026-12-01": [3, 300]}), encoding="utf-8")
    e = E.Engine(tmp_path / "tasks.json")
    assert e.totals()[2] == (3, 300) and e.speeds("2026-12") == (0, 0)
    e.shutdown()


# ---------- 統計畫面 ----------
@pytest.mark.parametrize("value, want", [(1, "1 KB"), (E.GB, "1 GB"), (E.GB + 1, "2 GB"), (37 * E.GB, "40 GB"), (900 * E.GB, "1000 GB"),
                                         (1.5 * 1024**4, "2 TB"), (5 * 1024**2, "6 MB")])
def test_axis_is_readable(value, want):
    top, unit, name = M.nice_top(value)
    assert f"{top / unit:g} {name}" == want and top >= value


def test_chart_spans(window):
    today = E.date.today()
    year = today.year - 1 if today.month < 12 else today.year
    old = f"{year}-{today.month % 12 + 1:02d}-01"      # 12 個月範圍的第一個月
    window.engine.stats = {f"{today}": [1, 100, 0, 0, 0], old: [2, 50], "2001-01-01": [9, 9999]}
    d = M.HistoryDialog(window, window.engine, 0)
    assert d.tabs.currentIndex() == 0 and len(d.chart.keys) == 30 and d.chart.total == 100
    d.spans[12].click()
    assert len(d.chart.keys) == 12 and d.chart.total == 150 and d.chart.keys[0] == old[:7] and "2 個檔案" in d.chart.tip(0)
    assert d.chart.marks[11] == f"{today}"[:7]
    d.show(); d.grab()
    again = M.HistoryDialog(window, window.engine)      # 記住上次選的範圍；Ctrl+H 直接看紀錄
    assert again.tabs.currentIndex() == 1 and again.chart.span == 12
    again.spans[7].click()
    assert again.chart.marks[6] == "今天" and len(again.chart.marks) == 7


ODD = ["abc123", "two words", "a b c d e", "a  b", "p@ss!#$%^&*()", "#abc", "a|b", "a | b", "pw：1", "中文密碼", "abc，def", "abc。", "（abc）", "http://x.y/z", "password",
       "下載密碼123", "到期 2026", '"q"', "a\tb", "a（b", "pw 123 456 789", "解壓縮密碼：1", "=1+1", "x" * 200]


@pytest.mark.parametrize("language", ["zh", "en"])
def test_exported_passwords_come_back_unchanged(window, tmp_path, monkeypatch, language):
    links = ["https://transfer.it/t/" + f"{i:02d}" * 6 for i in range(len(ODD))]
    window.engine.tasks = [E.Task(x, x[-12:], "f", [0] * 8, 1, "x", ["t", "f"]) for x in links]
    window.vault.archive = dict(zip(links, ODD)); f = tmp_path / "out.txt"
    monkeypatch.setattr(M.QFileDialog, "getSaveFileName", lambda *a: (str(f), "")); monkeypatch.setattr(M.QFileDialog, "getOpenFileName", lambda *a: (str(f), ""))
    monkeypatch.setattr(M, "reveal", lambda p: True); lang.use(language)
    try:
        seen = []
        def run(box):
            seen.append(box.checkBox().isChecked()); box.clickedButton = lambda: next(b for b in box.buttons() if b.text() == lang.tr("匯出…"))
        monkeypatch.setattr(M.QMessageBox, "exec", run); window.export_links(); assert seen == [True]          # 預設包含密碼
        assert M.read_links(M.read_text(f)) == list(zip(links, ODD))
        window.engine.tasks, window.vault.archive = [], {}; window.import_links()
        assert window.adder.pairs() == list(zip(links, ODD)); window.adder.reject()
    finally:
        lang.use("zh")


def test_import_fills_missing_passwords(window, tmp_path, monkeypatch):
    fill(window, "a1 b1 c1"); a, b, c = window.engine.tasks; window.vault.archive = {b.link: "mine"}; f = tmp_path / "in.txt"
    f.write_text(f"# BeeGet\n{a.link}\n解壓縮密碼：new，1\n{b.link}\n解壓縮密碼：other\n{c.link}\n", encoding="utf-8")
    monkeypatch.setattr(M.QFileDialog, "getOpenFileName", lambda *x: (str(f), "")); window.import_links()
    assert window.vault.archive == {a.link: "new，1", b.link: "mine"} and window.adder.pairs() == []       # 已經有密碼的不改
    window.adder.reject()


def test_older_exports_still_import():
    a, b = ("https://transfer.it/t/" + x * 12 for x in "ab")
    assert M.read_links(f"# BeeGet 匯出的連結，2026-12-24。\n\n# t\n{a} | two words\n\n#\n{b}\n解壓縮密碼：x\n") == [(a, "two words"), (b, "x")]
