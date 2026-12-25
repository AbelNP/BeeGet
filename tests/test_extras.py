# -*- coding: utf-8 -*-
"""完成時間、通知、全部重試、暫停一段時間、備註、電池、手機流量、磁碟格式。"""
import time

from pathlib import Path

import pytest

import engine as E
import lang
import main as M
from test_ui import fill, pick, window  # noqa: F401


def states(w, *want):
    for t, s in zip(w.engine.tasks, want):
        t.state = s
    w.engine.changed.emit()


@pytest.fixture
def press(monkeypatch):
    """指定對話框要按哪個按鈕，並記下出現過的文字。"""
    seen = []

    def use(label):
        def run(box):
            seen.append(box.text() + box.informativeText())
            box.clickedButton = lambda: next(b for b in box.buttons() if b.text() == label)
        monkeypatch.setattr(M.QMessageBox, "exec", run)
        return seen
    return use


# ---------- 完成時間 ----------
def test_finish_time(window):
    fill(window, "a1")
    t = window.engine.tasks[0]
    t.state, t.size, t.speed = E.RUN, 3600 * 100, 100
    window.refresh()
    assert E.when_text(time.time() + 3600) + " 完成" in window.s_left.text()
    window.settings.setValue("window", True)        # 下載時段結束前做不完，就不要給不準的時間
    window.settings.setValue("w_end", M.QTime.currentTime().addSecs(600).toString("HH:mm"))
    window.refresh()
    assert "完成" not in window.s_left.text()


# ---------- 全部重試 ----------
def test_retry_all_skips_dead_links(window):
    fill(window, "a1 b1 c1")
    a, b, c = window.engine.tasks
    states(window, E.FAIL, E.FAIL, E.PAUSE)
    a.fail, b.fail = "網路連線中斷", "連結已過期"
    window.refresh()
    assert "2 個失敗" in window.s_fail.text() and "全部重試" in window.s_fail.text()
    window.engine._fill = lambda: None
    window.s_fail.linkActivated.emit("#")
    assert (a.state, b.state, c.state) == (E.WAIT, E.FAIL, E.PAUSE)
    window.refresh()
    assert "1 個失敗" in window.s_fail.text() and "重試" not in window.s_fail.text()
    lang.use("en")
    try:
        b.fail = lang.tr("連結已過期")              # 英文介面存的是英文
        assert b.hopeless
    finally:
        lang.use("zh")


# ---------- 點通知 ----------
def test_notification_opens_result(window, monkeypatch, tmp_path):
    opened, shown = [], []
    monkeypatch.setattr(M.QDesktopServices, "openUrl", lambda u: opened.append(u.toLocalFile()))
    monkeypatch.setattr(M, "reveal", lambda p: shown.append(str(p)) or p.exists())
    fill(window, "a1 b1")
    a, b = window.engine.tasks
    states(window, E.DONE, E.DONE)
    f = tmp_path / "x.mp4"; f.write_text("1"); d = tmp_path / "解開"; d.mkdir()
    window.engine.history = {"1": ["x", 1, 10, str(f)], "2": ["old", 1, 5]}
    window.show_result()
    assert shown == [str(f)] and not opened
    window.engine.history["3"] = ["y", 1, 20, str(d)]
    window.show_result()
    assert [Path(x) for x in opened] == [d]
    window.engine.history["4"] = ["z", 1, 30, str(tmp_path / "已刪除.zip")]
    window.show_result()
    assert Path(opened[-1]) == tmp_path
    b.state = E.FAIL
    window.engine.changed.emit()
    window.show_result()
    assert window.selected() == [b] and len(opened) == 2


# ---------- 暫停一段時間 ----------
def test_pause_for_an_hour(window, monkeypatch):
    fill(window, "a1")
    e, t = window.engine, window.engine.tasks[0]
    monkeypatch.setattr(e, "_short_for", lambda t: 1)       # 不要真的開始下載
    t.state = E.RUN
    window.for_a_while("paused")
    assert not e.allowed and t.state == E.WAIT and t.note == "暫時停止" and "暫停到" in window.s_hold.text() and window.a_normal.isEnabled()
    now = time.time()
    monkeypatch.setattr(M.time, "time", lambda: now + 3601)
    window.on_second()
    assert e.allowed and not window.s_hold.text() and not window.a_normal.isEnabled()


def test_slow_for_an_hour(window):
    window.settings.setValue("limit", 20.0)
    window.for_a_while("slow")
    assert window.engine.limit.rate == 5 * 1024**2 and window.engine.allowed and "5 MB/s" in window.s_hold.text()
    window.s_hold.linkActivated.emit("#")
    assert window.engine.limit.rate == 20 * 1024**2 and not window.s_hold.text()
    window.settings.setValue("limit", 2.0)          # 原本就更慢時，不要變快
    window.for_a_while("slow")
    assert window.engine.limit.rate == 2 * 1024**2


def test_no_extraction_while_paused(window, monkeypatch):
    fill(window, "a1")
    e, t = window.engine, window.engine.tasks[0]
    begun = []
    monkeypatch.setattr(e, "_x_work", lambda g, a: begun.append(1))
    t.state, t.x = E.DONE, "wait"
    window.for_a_while("paused"); e._extract_next()
    assert not e.x_group
    window.for_a_while(""); e._extract_next(); e.x_thread.join()
    assert begun


# ---------- 電池 ----------
def test_battery(window, monkeypatch):
    fill(window, "a1")
    e, t = window.engine, window.engine.tasks[0]
    monkeypatch.setattr(e, "_short_for", lambda t: 1)
    battery = [True]
    monkeypatch.setattr(M.system, "on_battery", lambda: battery[0])
    t.state = E.WAIT
    window.on_second()
    assert e.allowed                                # 預設不啟用
    window.settings.setValue("battery", True)
    window.on_second()
    assert e.hold_why == "battery" and t.note == "等待接電源" and "仍要下載" in window.s_hold.text() and not e.keep_awake
    window.s_hold.linkActivated.emit("#")
    assert e.allowed
    battery[0] = False; window.on_second()
    battery[0] = True; window.on_second()
    assert not e.allowed                            # 再次拔掉電源，重新暫停
    battery[0] = False; window.on_second()
    assert e.allowed and not window.s_hold.text()


def test_reason_changes_while_stopped(window, monkeypatch):
    fill(window, "a1")
    t = window.engine.tasks[0]
    t.state = E.WAIT
    window.settings.setValue("window", True)
    window.settings.setValue("w_start", M.QTime.currentTime().addSecs(7200).toString("HH:mm"))
    window.settings.setValue("w_end", M.QTime.currentTime().addSecs(10800).toString("HH:mm"))
    window.on_second()
    assert t.note == "等待時段"
    window.for_a_while("paused")
    assert t.note == "暫時停止"
    window.for_a_while("")
    assert t.note == "等待時段" and not window.engine.allowed


# ---------- 手機流量 ----------
def test_metered_asks_first(window, monkeypatch, press):
    fill(window, "a1 b1")
    tasks = window.engine.tasks
    window.mode = "now"
    monkeypatch.setattr(window, "metered", lambda: True)
    seen = press("先不下載")
    assert window.check_metered(tasks) == tasks and not seen        # 檔案很小就不問
    tasks[0].size = E.GB
    assert window.check_metered(tasks) == tasks and window.mode == "manual" and "手機流量" in seen[0]
    window.mode = "now"; press("取消")
    assert window.check_metered(tasks) == []
    press("仍要下載")
    assert window.check_metered(tasks) == tasks and window.mode == "now" and window.metered_told
    window.mode = "later"; n = len(seen)
    assert window.check_metered(tasks) == tasks and len(seen) == n


def test_metered_notice_once(window, monkeypatch):
    fill(window, "a1")
    window.engine.tasks[0].state = E.RUN
    on, told = [True], []
    monkeypatch.setattr(window, "metered", lambda: on[0])
    monkeypatch.setattr(window, "notice", lambda *a: told.append(a))
    window.check_holds(); window.check_holds()
    assert len(told) == 1 and "手機流量" in window.s_hold.text()
    on[0] = False; window.check_holds()
    assert not window.s_hold.text()
    on[0] = True; window.check_holds()
    assert len(told) == 2


# ---------- 磁碟格式 ----------
def test_fat32_is_reported_before_download(window, monkeypatch, press, tmp_path):
    fill(window, "a1 b1")
    a, b = window.engine.tasks
    a.size, b.size = 4 * E.GB, 4 * E.GB - 1
    monkeypatch.setattr(M, "file_system", lambda f: "FAT32" if f == "usb" else "NTFS")
    a.folder = b.folder = "ok"
    seen = press("略過這些")
    assert window.check_big([a, b]) == [a, b] and not seen
    a.folder = b.folder = "usb"
    assert window.check_big([a, b]) == [b] and "a1" in seen[0] and "b1" not in seen[0]
    press("取消")
    assert window.check_big([a, b]) == []
    press("換資料夾…")
    monkeypatch.setattr(M.QFileDialog, "getExistingDirectory", lambda *x: str(tmp_path))
    assert window.check_big([a, b]) == [a, b] and a.folder == str(tmp_path)


def test_file_system_of_missing_folder(tmp_path):
    assert M.file_system(tmp_path / "還沒" / "建立") == M.file_system(tmp_path) != ""


# ---------- 備註 ----------
def names(w):
    return [w.model.index(i, 0).data() for i in range(w.model.rowCount())]


def test_memo(window, tmp_path):
    e = window.engine
    fill(window, "a1 a2 b1")
    a1, a2, b1 = e.tasks
    e.history = {b1.id: ["b1", 1, 100, "p"]}
    window.set_memo([a1, a2], "客戶 A"); window.set_memo([b1], "會議")
    assert [n.startswith("【客戶 A】") for n in names(window)] == [True, False, False, False] and names(window)[3] == "【會議】b1"
    window.set_memo([a2], "客戶 B")                 # 組內不同時，各自顯示
    assert not names(window)[0].startswith("【") and names(window)[1:3] == ["【客戶 A】a1", "【客戶 B】a2"]
    d = M.HistoryDialog(window, e)
    d.find.setText("會議")
    assert d.table.rowCount() == 1 and [d.table.item(0, c).text() for c in (0, 1)] == ["b1", "會議"]
    window.set_memo([b1], "")
    assert e.history[b1.id] == ["b1", 1, 100, "p"] and names(window)[3] == "b1"
    e.state_file = tmp_path / "t.json"; e._save()
    again = E.Engine(tmp_path / "t.json")
    assert [t.memo for t in again.tasks] == ["客戶 A", "客戶 B", ""]
    again.shutdown()


def test_memo_dialog(window, monkeypatch):
    fill(window, "a1")
    pick(window, "a1")

    def run(d):
        d.edit.setMaxLength(1000); d.edit.setText("  第一行 　第二行 " + "x" * 200)
        return M.QDialog.Accepted
    monkeypatch.setattr(M.PurposeDialog, "exec", run)
    window.a_memo.trigger()
    memo = window.engine.tasks[0].memo
    assert memo.startswith("第一行 第二行 x") and len(memo) == 100


# ---------- 空清單 ----------
def test_empty_hint(window):
    assert "就會開始" in window.e_title.text()
    window.settings.setValue("watch", False); window.apply_options()
    assert "就會開始" not in window.e_title.text() and "Ctrl+V" in window.e_hint.text()
