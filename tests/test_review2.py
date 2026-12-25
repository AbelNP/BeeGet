"""第二份審閱報告（2026-12-26）確認的問題，不能再出現。"""
import json
import os
import re
import stat
import threading
import time

import pytest

import engine as E
import extractor as X
import main as M
import system
import theme
import updates
from test_review import seven
from test_ui import fill, window  # noqa: F401

A, B = ("https://transfer.it/t/" + c * 12 for c in "AB")


# ---------- 1 直接下載時，一次複製多個連結再複製密碼 ----------
@pytest.mark.parametrize("links", [[A], [A, B]], ids=["一個", "兩個"])
def test_password_reaches_every_link_when_auto(window, monkeypatch, links):  # noqa: F811
    window.settings.setValue("auto", True); window.settings.setValue("auto_asked", True)
    monkeypatch.setattr(window, "can_auto", lambda new: True)
    monkeypatch.setattr(window.engine, "analyze", lambda *a, **k: None)
    window.on_copied("\n".join(links))
    assert window.adder.auto
    window.on_copied("demo-pass-1")
    assert dict(window.adder.pairs()) == dict.fromkeys(links, "demo-pass-1")


# ---------- 2 查詢可用空間和合併分割檔互不影響 ----------
def test_slow_disk_does_not_block_other_questions(window, monkeypatch):  # noqa: F811
    waiting = []
    window.s_disk.setText("x"); window.next_disk = 0
    monkeypatch.setattr(window.engine, "ask", lambda work, then: waiting.append(then))
    window.on_second()
    assert window.asking_disk and not window.asking
    window.asking = True                                # 正在問要不要合併
    waiting[0](10**9)
    assert window.asking and not window.asking_disk


# ---------- 3 快停住時不能算出幾萬年後的日期 ----------
def test_absurd_finish_time_is_hidden(window):  # noqa: F811
    fill(window, "a1")
    t = window.engine.tasks[0]
    t.state, t.size, t.done, t.speed = E.RUN, 10 * 1024**3, 0, 1e-3
    window.refresh(); window.tray_text()
    assert window.finish_text(1e13) == "" and window.finish_text(60)


# ---------- 5 結束時存檔 ----------
def test_shutdown_waits_for_just_removed_files(tmp_path):
    e = E.Engine(tmp_path / "tasks.json"); e.timer.stop()
    t = E.Task(A, "A" * 12, "H", [0] * 8, 10, str(tmp_path), ["a.bin"], state=E.RUN)
    e.tasks = [t]
    t.thread = threading.Thread(target=lambda: (t.stop.wait(10), time.sleep(0.2)), daemon=True); t.thread.start()
    e.remove([t])
    assert e.leaving == [t]
    e.shutdown()
    assert not t.busy


def test_changes_while_stopping_are_saved(tmp_path):
    e = E.Engine(tmp_path / "tasks.json"); e.timer.stop()
    t = E.Task(A, "A" * 12, "H", [0] * 8, 10, str(tmp_path), ["a.bin"], state=E.RUN)
    e.tasks = [t]

    def work():
        t.stop.wait(10); t.memo = "停下來時才改的"
    t.thread = threading.Thread(target=work, daemon=True); t.thread.start()
    e.shutdown()
    assert json.loads((tmp_path / "tasks.json").read_text(encoding="utf-8"))[0]["memo"] == "停下來時才改的"


# ---------- 6 需要密碼的連結失效後 ----------
def test_dead_locked_link_is_just_a_failure(window, monkeypatch):  # noqa: F811
    monkeypatch.setattr(M.QMessageBox, "warning", lambda *a, **k: None)
    t = window.engine.add_locked(A, "x", None, False, None)
    assert M.remedy(t) == "password" and window.blocking()
    window.unlocking = {A: t}
    window.on_unlocked([], [(A, "連結已失效", "gone")])
    assert t.state == E.FAIL and M.remedy(t) == "" and M.color_of(t) == "red"
    window.settings.setValue("off_anyway", True)
    assert window.blocking() == ""
    window.engine.start([t]); assert t.state == E.FAIL             # 沒有檔案代碼，不能開始下載
    window.engine.state_file = E.Path(window.settings.fileName()).with_name("t.json")
    window.engine._save()
    assert window.engine._read_list(window.engine.state_file)[1] == 0        # 存檔後仍然讀得回來


@pytest.mark.parametrize("answer, left", [(True, 0), (False, 1)], ids=["全部略過", "按取消"])
def test_unlocked_link_with_nothing_new(window, monkeypatch, answer, left):  # noqa: F811
    old = window.engine.add_locked(A, r"X:\other", None, False, None)
    window.settings.setValue("folder", r"D:\mine")
    monkeypatch.setattr(window, "accept_tasks", lambda new: (window.settings.setValue("folder", new[0].folder), answer)[1])
    window.unlocking = {A: old}
    window.on_unlocked([E.Task(A, "A" * 12, "H", [0] * 8, 10, "x", ["a.bin"])], [])
    assert len(window.engine.tasks) == left and window.settings.value("folder") == r"D:\mine"      # 預設資料夾不變


# ---------- 7 先驗證密碼 ----------
def test_early_check_ignores_stale_and_retries_errors(window, monkeypatch, tmp_path):  # noqa: F811
    fill(window, "a1")
    e, t, waiting, told = window.engine, window.engine.tasks[0], [], []
    t.parts, t.state, t.done, t.size, t.folder = ["a.rar"], E.RUN, 10**6, 10**7, str(tmp_path)
    e.unzip.update(on=True, tool="7z")
    monkeypatch.setattr(e, "will_extract", lambda t: True)
    monkeypatch.setattr(e, "ask", lambda work, then: waiting.append(then))
    e.bad_password.connect(told.append)
    for _ in range(4):
        e.early_passwords(); waiting.pop()(OSError("占用"))
        assert t.pw_bad == ""                           # 暫時讀不到，還要再試
    e.early_passwords(); waiting.pop()(OSError("占用"))
    assert t.pw_bad == "ok"                             # 一直讀不到就算了，等解壓縮時再說
    t.pw_bad = ""
    e.early_passwords(); e.forget_checks(); waiting.pop()(("wrong", "-"))
    assert t.pw_bad == "" and not told                  # 途中換了密碼，舊的結果不算
    e.early_passwords(); e.tasks = []; waiting.pop()(("wrong", "-"))
    assert not told and not e.pw_busy


# ---------- 8、9 統計和紀錄 ----------
def test_failed_stats_save_is_retried(tmp_path, monkeypatch):
    e = E.Engine(); e.timer.stop()
    e.stats_file, e.stats_dirty, real = tmp_path / "stats.json", True, os.replace
    monkeypatch.setattr(E.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("占用")))
    e.save_stats(); assert e.stats_dirty
    monkeypatch.setattr(E.os, "replace", real)
    e.save_stats(); assert not e.stats_dirty and e.stats_file.exists()


def test_strange_dates_in_history_are_left_out(tmp_path):
    (tmp_path / "history.json").write_text('{"a:1": ["ok", 5, 1700000000], "a:2": ["x", 5, -5], "a:3": ["x", 5, NaN], "a:4": ["x", 5, 1e18]}')
    e = E.Engine(tmp_path / "tasks.json"); e.timer.stop()
    assert [v[0] for v in e.history.values()] == ["ok"]


# ---------- 11 解壓縮 ----------
def test_read_only_files_do_not_leave_folders(tmp_path, monkeypatch):
    def busy():
        for f in (tmp_path / "out").glob(".*/a.txt"):
            os.chmod(f, stat.S_IREAD)
        raise X.ExtractError("broken", "x")
    volumes = seven(monkeypatch, tmp_path, busy)
    with pytest.raises(X.ExtractError):
        X.extract("7z", volumes, tmp_path / "out", [], "rename", threading.Event())
    assert not list((tmp_path / "out").iterdir()) and not X.stages


def test_empty_archive_does_not_blame_the_program(tmp_path, monkeypatch):
    volumes = seven(monkeypatch, tmp_path, lambda: None)
    monkeypatch.setattr(X, "_inspect", lambda *a: ([], 0, 2))
    with pytest.raises(X.ExtractError, match="空的"):
        X.extract("7z", volumes, tmp_path / "out", [], "rename", threading.Event())


# ---------- 14 外觀 ----------
def test_user_name_with_at_sign_keeps_the_icons(monkeypatch):
    app = M.make_app()
    path = "C:/Users/@red@line/check.png"
    monkeypatch.setattr(theme, "_marks", lambda: dict.fromkeys(("check", "part", "down", "up"), path))
    theme.apply(app, "light")
    css = app.styleSheet()
    assert path in css and not re.search(r"@(red|line|text|back)\b", css.replace(path, ""))
    monkeypatch.undo(); theme.apply(app, "light")


# ---------- 16、18、19 ----------
def test_reset_keeps_the_default_toolbar(window):  # noqa: F811
    window.extras["stats"][0].trigger()
    assert window.a_stats not in window.bar.actions()
    window.reset_options()
    assert window.a_stats in window.bar.actions() and window.a_up not in window.bar.actions()


def test_closed_questions_are_released(window):  # noqa: F811
    from PySide6.QtCore import QEvent
    for _ in range(3):
        M.QMessageBox(window)
    window.drop_boxes(); M.QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not window.findChildren(M.QMessageBox)


def test_small_guards(monkeypatch):
    monkeypatch.setattr(updates, "REPO", "")
    assert updates.newer("1.0.0") == ""
    monkeypatch.setattr(system, "_enable_privilege", lambda: pytest.fail("不認得的動作不能變成睡眠"))
    assert system.run("什麼") is False


# ---------- 15 重新下載的下載密碼要遮住 ----------
def test_download_password_is_hidden(window, monkeypatch):  # noqa: F811
    monkeypatch.setattr(window.engine, "ask", lambda *a: None)
    d = M.AgainDialog(window, [], [("A" * 12 + ":H", E.full_row(E.row_of("a.zip", 5, 1700000000, "x")))])
    d.key.setText("demo")
    assert d.key.echoMode() == M.QLineEdit.Password and d.key.displayText() != "demo"
    d.eye.setChecked(True); assert d.key.displayText() == "demo"
    d.eye.setChecked(False); assert d.key.displayText() != "demo" and d.key.text() == "demo"
    d.deleteLater()


# ---------- 19 開啟含巨集的檔案前先問 ----------
@pytest.mark.parametrize("name, word", [("a.xlsm", "巨集"), ("a.DOCM", "巨集"), ("a.exe", "執行程式或指令"), ("a.xlsx", ""), ("a.txt", "")])
def test_opening_macro_files_asks_first(window, monkeypatch, tmp_path, name, word):  # noqa: F811
    fill(window, "a1")
    t, asked, opened = window.engine.tasks[0], [], []
    t.parts, t.folder, t.state = [name], str(tmp_path), E.DONE
    t.path.write_bytes(b"1")
    monkeypatch.setattr(window, "selected", lambda: [t])
    monkeypatch.setattr(M.QMessageBox, "warning", lambda *a: asked.append(a[2]) or M.QMessageBox.No)
    monkeypatch.setattr(M.QDesktopServices, "openUrl", lambda u: opened.append(u) or True)
    window.open_file()
    assert (bool(asked), bool(opened)) == (bool(word), not word) and all(word in q for q in asked)
