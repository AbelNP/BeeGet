# -*- coding: utf-8 -*-
"""用途、寄件人留言、下載紀錄的詳細內容、最近用過的資料夾。"""
import csv
import json
import os
import time

import pytest
from PySide6.QtCore import QEvent, QSettings
from PySide6.QtWidgets import QApplication, QLineEdit

import engine as E
import extractor as X
import main as M

XA, XB = "A" * 12, "B" * 12
LINK = "https://transfer.it/t/" + XA


@pytest.fixture
def window(tmp_path):
    M.make_app()
    s = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    s.setValue("folder", str(tmp_path))
    w = M.MainWindow(E.Engine(tmp_path / "tasks.json"), s, M.Vault())
    w.engine.timer.stop(); w.timer.stop()
    yield w
    w.quitting = True
    w.close()
    for x in [x for x in QApplication.topLevelWidgets() if not x.inherits("QListView")]:     # 輸入建議的清單由輸入框自己刪除
        x.deleteLater()                 # 留著的視窗會拖慢後面的測試
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def task(name, link=LINK, handle="h", **k):
    return E.Task(link, link[-12:], handle, [0] * 8, 100, "x", ["t", name], **k)


def test_row_keeps_old_format():
    assert E.row_of("a", 1, 2) == ["a", 1, 2] and E.row_of("a", 1, 2, "p") == ["a", 1, 2, "p"]
    assert E.row_of("a", 1, 2, "", "", {"title": "T"}) == ["a", 1, 2, "", "", {"title": "T"}]
    assert E.full_row(["a", 1, 2]) == ["a", 1, 2, "", "", {}] and E.full_row(["a", 1, 2, "p", "m"]) == ["a", 1, 2, "p", "m", {}]
    assert E.full_row(["a", 1, 2, "p", "m", "壞"])[5] == {}


def test_links_are_encrypted_on_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "protect", lambda b: bytes(x ^ 90 for x in b)); monkeypatch.setattr(E, "unprotect", lambda b: bytes(x ^ 90 for x in b))
    f = tmp_path / "history.json"
    f.write_text(json.dumps({f"{XA}:h": ["舊", 1, 5, "p"]}), encoding="utf-8")            # 舊格式讀得到
    e = E.Engine(tmp_path / "tasks.json")
    assert list(e.history) == [f"{XA}:h"]
    e.save_history()
    assert XA not in f.read_text(encoding="utf-8") and "舊" in f.read_text(encoding="utf-8")
    e.shutdown()
    again = E.Engine(tmp_path / "tasks.json"); assert again.history == {f"{XA}:h": ["舊", 1, 5, "p"]}; again.shutdown()
    monkeypatch.setattr(E, "unprotect", lambda b: None)                                   # 換電腦：紀錄還在，只是沒有連結
    other = E.Engine(tmp_path / "tasks.json")
    assert list(other.history.values()) == [["舊", 1, 5, "p"]] and M.HistoryDialog.links(other.history) == []
    other.save_history(); other.shutdown()


def test_archive_contents():
    names = ["資料/", "資料/a.txt", "資料\\b.txt", "c", "空", "空/x/y.bin", "空/x"]
    assert X.files_in(names) == (["資料/a.txt", "資料/b.txt", "c", "空/x/y.bin"], 4)
    assert X.files_in([f"{i}" for i in range(500)], 3) == (["0", "1", "2"], 500)


def test_contents_are_trimmed(window, monkeypatch):
    e = window.engine
    e.history = {f"{i}": ["n", 1, i, "p", "用途", {"title": "T", "files": ["x" * 10], "count": 1}] for i in range(3)}
    monkeypatch.setattr(E, "KEEP_FILES", 25)
    e.save_history()
    assert [("files" in v[5]) for v in e.history.values()] == [False, True, True] and e.history["0"][5] == {"title": "T"}


def test_message_is_kept(tmp_path):
    e = E.Engine(tmp_path / "tasks.json")
    f = {"handle": "HANDLE00", "key": [0] * 8, "size": 1, "time": 1, "name": "a.txt", "dirs": []}
    e.client.files = lambda *a: ([f], None)
    for info, want in (({"title": "T", "message": " 第一行\n第二行 "}, "第一行\n第二行"), ({"title": "T", "message": 5}, ""), ({}, "")):
        e.client.info = lambda xh: info
        t, = e._list(LINK, "", None, str(tmp_path))
        assert t.message == want and any("寄件人留言" in x for _, x in t.log) is bool(want)
    t, = e._list(LINK, "", None, str(tmp_path)); t.message, t.memo = "哈囉", "用途 A"
    e.tasks = [t]; e._save(); e.shutdown()
    again = E.Engine(tmp_path / "tasks.json")
    assert (again.tasks[0].message, again.tasks[0].memo) == ("哈囉", "用途 A"); again.shutdown()


def test_done_keeps_purpose(window):
    e, t = window.engine, task("a.zip", title="標題", message="留言")
    e.unzip = {**e.unzip, "on": False}
    e.history[t.id] = ["a.zip", 1, 1, "p", "以前寫的"]
    e.tasks = [t]; e._on_finished(t, t.stop, E.DONE)
    assert e.history[t.id][4:] == ["以前寫的", {"title": "標題", "message": "留言"}]
    e.set_purpose([t.id], "新的")
    assert t.memo == "新的" and e.history[t.id][4:] == ["新的", {"title": "標題", "message": "留言"}]
    e.set_purpose([t.id], "")
    assert t.memo == "" and e.history[t.id][4] == "" and e.history[t.id][5]["title"] == "標題" and e.purposes() == []


def submit(w, folder, purpose):
    w.add(LINK)
    d = w.adder
    d.folder.setText(str(folder)); d.purpose.setText(purpose); d.check()
    d.ok.click()


def test_purpose_from_add_window(window, tmp_path, monkeypatch):
    monkeypatch.setattr(window.engine, "analyze", lambda *a: None)
    monkeypatch.setattr(window.engine, "_fill", lambda: None)
    a, b = tmp_path / "甲", tmp_path / "乙"; a.mkdir(); b.mkdir()
    submit(window, a, "  客戶 A 的   影片 ")
    assert window.purpose == "客戶 A 的 影片" and window.adder.purpose.text() == ""
    window.on_analyzed([task("x.zip")], [])
    assert window.engine.tasks[0].memo == "客戶 A 的 影片" and window.adder.purposes() == ["客戶 A 的 影片"]
    window.engine.tasks.clear()
    submit(window, b, "會議")
    monkeypatch.setattr(M.QMessageBox, "warning", lambda *a: None)
    window.on_analyzed([], [(LINK, "網路連線中斷", "retry")])                  # 讀取失敗：帶回視窗，用途不能不見
    assert window.adder.purpose.text() == "會議"
    assert window.adder.folders() == [str(a)]
    window.adder.keep()
    fresh = M.AddDialog(window.settings, window.vault)
    assert fresh.purpose.text() == "會議"                                        # 草稿也保留用途
    window.adder.reject()
    assert M.AddDialog(window.settings, window.vault).purpose.text() == ""
    submit(window, b, "要密碼的")
    window.on_analyzed([], [(LINK, "需要密碼", "password")])
    old = window.engine.tasks[0]
    assert old.lock and old.memo == "要密碼的"
    window.unlocking = {LINK: old}
    window.on_unlocked([task("y.zip")], [])
    assert [(t.name, t.memo) for t in window.engine.tasks] == [("y.zip", "要密碼的")]


def test_recent_folders(window, tmp_path):
    window.settings.setValue("folders", "壞掉")
    window.add("")
    d = window.adder
    assert d.folders() == []
    for i in range(9):
        d.use_folder(f"D:\\{i}")
    d.use_folder("D:\\7")
    assert d.folders() == ["D:\\8", "D:\\6", "D:\\5", "D:\\4", "D:\\3"]
    d.arrows[0].trigger()
    menu = next(m for m in d.folder.findChildren(M.QMenu) if m.actions() and m.actions()[0].text() == "D:\\8")
    menu.actions()[1].trigger()
    assert d.folder.text() == "D:\\6"


def fill_history(e):
    now = int(time.time())
    e.history = {f"{XA}:1": ["報告.zip", 10, now, "D:\\r", "客戶 A", {"title": "一月", "message": "請先看 readme", "files": ["裡面/Budget.xlsx", "裡面/b.txt"], "count": 2}],
                 f"{XB}:1": ["影片.mp4", 20, now - 9, "D:\\v", "客戶 B"], f"{XB}:2": ["舊.pdf", 30, now - 20]}


def test_records(window, tmp_path, monkeypatch):
    e = window.engine; fill_history(e)
    d = M.HistoryDialog(window, e); d.show()
    names = lambda: [d.table.item(r, 0).text() for r in range(d.table.rowCount())]
    for word, want in (("budget", ["報告.zip"]), ("readme", ["報告.zip"]), ("一月", ["報告.zip"]), ("客戶", ["報告.zip", "影片.mp4"]), ("沒有這個", [])):
        d.find.setText(word); assert names() == want, word
    d.find.setText("b.txt"); d.table.selectRow(0)
    text = d.about.toPlainText()
    assert text.index("b.txt") < text.index("Budget") and LINK in text and "請先看 readme" in text and "2 個檔案" in text
    d.find.clear(); d.which.setCurrentIndex(d.which.findData("客戶 B")); assert names() == ["影片.mp4"]
    d.which.setCurrentIndex(d.which.findData("")); assert names() == ["舊.pdf"]
    monkeypatch.setattr(M, "ask_purpose", lambda *a: "客戶 C")
    d.table.selectRow(0); d.edit_purpose()
    assert e.history[f"{XB}:2"][4] == "客戶 C" and d.which.findData("客戶 C") > 0
    d.which.setCurrentIndex(0); d.table.selectAll(); d.b_link.click()
    assert QApplication.clipboard().text().split() == [LINK, "https://transfer.it/t/" + XB]
    f = tmp_path / "h.csv"
    monkeypatch.setattr(M.QFileDialog, "getSaveFileName", lambda *a: (str(f), "")); monkeypatch.setattr(M, "reveal", lambda p: True)
    d.write_csv(); assert XA not in f.read_text(encoding="utf-8-sig")               # 預設不含連結
    d.write_csv(True)
    with open(f, encoding="utf-8-sig", newline="") as g:
        got = list(csv.reader(g))
    assert got[0][-1] == "連結" and got[1][-1] == LINK and "Budget.xlsx" in got[1][7] and got[1][5:7] == ["一月", "請先看 readme"]
    d.table.selectRow(0); d.delete(); assert d.which.findData("客戶 A") == -1
    d.close()


def test_notice_names_the_purpose(window):
    fill_history(window.engine)
    window.round_at = int(time.time()) - 12
    assert window.with_purposes("2 個檔案已完成") == "2 個檔案已完成（客戶 B、客戶 A）"
    assert window.with_purposes("0 個") == "0 個"                                # 同一批不會再算一次


@pytest.mark.skipif(not os.environ.get("BEEGET_7Z"), reason="需要 7-Zip")
def test_extraction_records_contents(window, tmp_path):
    import subprocess
    (tmp_path / "資料").mkdir(); (tmp_path / "資料" / "內容.txt").write_text("x")
    z = tmp_path / "t" / "a.7z"; z.parent.mkdir()
    subprocess.run([os.environ["BEEGET_7Z"], "a", str(z), str(tmp_path / "資料")], capture_output=True, check=True)
    info = {}
    X.extract(os.environ["BEEGET_7Z"], [z], z.parent, [], "rename", __import__("threading").Event(), reserve=0, info=info)
    assert info["files"] == (["資料/內容.txt"], 1)
    e, t = window.engine, task("a.7z"); e.history[t.id] = E.row_of("a.7z", 1, 1, "p", "用途", {"title": "T"})
    e.tasks = [t]; e.x_group, e.x_begin, e.x_info, e.x_cfg = [t], time.time(), info, {"after": "keep"}
    e._on_extracted((str(tmp_path), 1))
    assert e.history[t.id][3:] == [str(tmp_path), "用途", {"title": "T", "files": ["資料/內容.txt"], "count": 1}]


# ---------- 刪除建議 ----------
def cross(view, row):
    from PySide6.QtCore import QPoint
    r = view.visualRect(view.model().index(row, 0))
    return QPoint(view.viewport().width() - 8, r.center().y())


def test_remove_one_suggestion(window):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    e = window.engine
    e.tasks = [task("a.zip"), task("b.zip"), task("c.zip")]
    for t, m in zip(e.tasks, ("test only", "test only2", "客戶 A")):
        t.memo = m
    d = window.open_adder()
    d.purpose.setFocus()
    QTest.keyClicks(d.purpose, "test")
    v = d.hints.popup()
    rows = lambda: [v.model().index(i, 0).data() for i in range(v.model().rowCount())]
    assert v.isVisible() and sorted(rows()) == ["test only", "test only2"]
    first = rows()[0]
    QTest.mouseClick(v.viewport(), Qt.LeftButton, pos=cross(v, 0))
    assert v.isVisible() and len(rows()) == 1 and first not in rows() and d.purpose.text() == "test"        # 沒有被當成選了它
    v.setCurrentIndex(v.model().index(0, 0))
    QTest.keyClick(v, Qt.Key_Delete)
    assert not v.isVisible() and e.purposes() == ["客戶 A"]
    assert [t.memo for t in e.tasks] == ["test only", "test only2", "客戶 A"]                                 # 寫在檔案上的不變
    d.hints.show_all()
    assert rows() == ["客戶 A"]
    QTest.mouseClick(v.viewport(), Qt.LeftButton, pos=v.visualRect(v.model().index(0, 0)).center())
    assert d.purpose.text() == "客戶 A"                                                                       # 按文字仍然是選它
    again = M.MainWindow(E.Engine(), window.settings); again.timer.stop()
    assert again.engine.unwanted == {"test only", "test only2"}                                             # 重開後仍然記得
    window.set_memo(e.tasks[2:], "test only")
    assert "test only" in e.purposes()                                                                      # 又輸入了，重新建議


def test_clear_all_suggestions(window, monkeypatch):
    e = window.engine
    e.tasks = [task("a.zip"), task("b.zip")]
    e.tasks[0].memo, e.tasks[1].memo = "甲", "乙"
    d = M.OptionsDialog(window, window.settings, window.vault)
    monkeypatch.setattr(M.QMessageBox, "exec", lambda b: 0)
    monkeypatch.setattr(M.QMessageBox, "clickedButton", lambda b: next(x for x in b.buttons() if x.text() == name[0]))
    name = ["取消"]
    d.b_purposes.click()
    assert len(e.purposes()) == 2
    name[0] = "清除"
    d.b_purposes.click()
    assert e.purposes() == [] and not d.b_purposes.isEnabled() and e.tasks[0].memo == "甲"
