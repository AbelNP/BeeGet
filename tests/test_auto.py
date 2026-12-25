# -*- coding: utf-8 -*-
"""不用確認的自動下載、背景讀取、有人用電腦時放慢、下載密碼、留言裡的密碼、安裝 7-Zip。"""
import os
import subprocess
import threading
import time

import pytest
from PySide6.QtCore import QEvent, QSettings
from PySide6.QtWidgets import QApplication

import engine as E
import extractor as X
import main as M
import vault as V

A, B, C = ("https://transfer.it/t/" + c * 12 for c in "ABC")
TOOL = os.environ.get("BEEGET_7Z")


def task(link=A, name="a.zip", handle="h", **k):
    return E.Task(link, link[-12:], handle, [0] * 8, 100, "x", ["t", name], title="標題", **k)


@pytest.fixture
def w(tmp_path, monkeypatch):
    M.make_app()
    s = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    s.setValue("folder", str(tmp_path)); s.setValue("auto", True)
    w = M.MainWindow(E.Engine(tmp_path / "tasks.json"), s, V.Vault())
    w.timer.stop(); w.engine.timer.stop(); w.toast.timer.setInterval(10**6)
    w.calls = []
    w.engine.analyze = lambda items, expiry, folder: w.calls.append(items)
    w.engine._fill = lambda: None
    M.link_keys.clear()
    yield w
    w.quitting = True; w.close(); X.pause.clear(); M.link_keys.clear()
    for x in [x for x in QApplication.topLevelWidgets() if not x.inherits("QListView")]:     # 輸入建議的清單由輸入框自己刪除
        x.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def count(w, n=M.AUTO_WAIT):
    for _ in range(n):
        w.toast.tick()


# ---------- 自動下載 ----------
def test_auto_download(w, monkeypatch):
    said = []
    monkeypatch.setattr(w, "notice", lambda *a: said.append(a)); monkeypatch.setattr(w, "to_front", lambda: said.append("front"))
    w.on_copied(A)
    assert w.toast.isVisible() and not w.adder.isVisible() and not w.calls and w.vault.pending == [(A, "")]
    count(w, 4); w.on_copied(B)                             # 又複製一個：重新倒數
    assert w.toast.left == M.AUTO_WAIT and "2" in w.toast.title.text()
    w.on_copied("two words"); assert dict(w.adder.pairs()) == {A: "", B: "two words"}
    count(w)
    assert not w.toast.isVisible() and w.calls == [[(A, ""), (B, "")]] and w.vault.reading and not w.adder.isVisible()
    monkeypatch.setattr(w, "check_space", lambda t: t); monkeypatch.setattr(M, "PickDialog", None)     # 不能跳出選檔視窗
    w.on_analyzed([task(A), task(A, "b.mp4", "i"), task(B, "c.zip")], [])
    assert len(w.engine.tasks) == 3 and not w.vault.reading and not w.adder.isVisible() and "front" not in said and "3" in said[-1][1]
    assert w.vault.archive == {B: "two words"}


def test_auto_can_be_cancelled_or_edited(w):
    w.on_copied(A); w.toast.b_cancel.click()
    assert not w.toast.isVisible() and w.adder.pairs() == [] and not w.vault.pending and not w.calls
    w.on_copied(A); w.toast.b_edit.click()
    assert not w.toast.isVisible() and w.adder.isVisible() and w.adder.pairs() == [(A, "")]
    w.on_copied(B); assert not w.toast.isVisible()          # 視窗開著時，照一般方式加入
    assert len(w.adder.pairs()) == 2
    w.adder.reject(); w.on_copied(A); w.toast.b_go.click(); w.toast.stop()
    assert w.calls == [[(A, "")]]


def test_auto_asks_when_needed(w):
    w.engine.history = {f"{'A' * 12}:h": ["a", 1, 1]}
    w.on_copied(A); assert w.adder.isVisible() and not w.toast.isVisible() and "以前下載過的連結，所以" in w.adder.notice.text()
    w.adder.reject()
    w.on_copied(B); w.on_copied(A)
    assert not w.toast.isVisible() and w.adder.isVisible() and dict(w.adder.pairs()).keys() == {A, B}
    w.adder.keep(); w.on_copied(C); assert w.adder.isVisible() and not w.toast.isVisible() and "草稿" in w.adder.notice.text()
    w.adder.reject()
    w.settings.setValue("folder", "abc"); w.on_copied(C); count(w)
    assert w.adder.isVisible() and not w.calls and w.adder.pairs() == [(C, "")]                 # 資料夾無效
    w.adder.reject(); w.settings.setValue("auto", False); w.on_copied(C)
    assert w.adder.isVisible() and not w.toast.isVisible()


def test_countdown_stops_under_the_mouse(w, monkeypatch):
    w.on_copied(A); monkeypatch.setattr(w.toast, "underMouse", lambda: True)
    w.toast.mouse = M.QPoint(-5, -5)            # 滑鼠移動過
    count(w, 20); assert w.toast.left == M.AUTO_WAIT and not w.calls


def test_quit_during_countdown_keeps_the_links(w):
    w.on_copied(A); w.quitting = True; w.close()
    assert w.vault.pending == [(A, "")]


# ---------- 背景讀取 ----------
def put(w, link, folder=None, purpose=""):
    d = w.open_adder(); d.add_pairs([(link, "")]); d.purpose.setText(purpose)
    w.submit()


def test_batches_are_read_one_after_another(w, monkeypatch):
    monkeypatch.setattr(w, "check_space", lambda t: t)
    put(w, A, purpose="甲"); put(w, B, purpose="乙"); put(w, C, purpose="丙")
    assert len(w.calls) == 1 and "0 / 3" in w.s_scan.text() and [x for x, _ in w.vault.reading] == [A, B, C] and w.blocking()
    w.on_analyzed([task(A)], []); QApplication.processEvents()
    assert len(w.calls) == 2 and "1 / 3" in w.s_scan.text() and [x for x, _ in w.vault.reading] == [B, C]
    w.on_analyzed([], [(B, "x", "password")]); QApplication.processEvents()
    w.on_analyzed([task(C)], []); QApplication.processEvents()
    assert {t.link: (t.memo, bool(t.lock)) for t in w.engine.tasks} == {A: ("甲", False), B: ("乙", True), C: ("丙", False)} and not w.s_scan.text() and not w.scanning
    assert not w.vault.reading and not w.settings.contains("draft")


def test_cancel_returns_every_batch(w):
    put(w, A); put(w, B)
    w.reading.stops[1].click()
    assert [x for x, _ in w.adder.pairs()] == [A, B] and w.adder.isVisible() and not w.scanning and not w.queue and not w.s_scan.text()
    w.on_analyzed([task(A)], []); assert not w.engine.tasks     # 取消後才送達的結果不算


def test_unlock_waits_for_its_turn(w, monkeypatch):
    monkeypatch.setattr(w, "check_space", lambda t: t); monkeypatch.setattr(M, "ask_secret", lambda *a: "pw")
    t = w.engine.add_locked(A, "x", None, False, None); t.memo = "用途"
    put(w, B)
    w.arrange(); w.engine.changed.emit(); w.select_tasks([t])
    w.enter_password(); w.enter_password()                      # 按兩次也只讀一次
    assert len(w.queue) == 1
    w.on_analyzed([task(B)], []); QApplication.processEvents()
    assert w.calls[1:] == [[(A, "pw")]]
    w.on_analyzed([task(A, "new.zip")], [])
    assert sorted(x.name for x in w.engine.tasks) == ["a.zip", "new.zip"] and any(x.memo == "用途" for x in w.engine.tasks)
    t = w.engine.add_locked(C, "x", None, False, None); w.arrange(); w.engine.changed.emit(); w.select_tasks([t]); w.enter_password()
    w.engine.remove([t]); w.on_analyzed([task(C)], [])
    assert len(w.engine.tasks) == 2                             # 讀取途中移除，就不要再加回來


# ---------- 密碼 ----------
def test_download_password_in_the_text(w):
    w.settings.setValue("auto", False)
    w.on_copied(f"{A}\n提取碼：d1\n解壓縮密碼：z1\n{B}")
    assert dict(w.adder.pairs()) == {A: "z1", B: ""} and M.link_keys == {A: "d1"}
    w.on_copied("下載密碼：d2"); assert M.link_keys == {A: "d2", B: "d2"} and dict(w.adder.pairs())[B] == ""
    w.adder.ok.click()
    assert w.calls == [[(A, "d2"), (B, "d2")]] and "d2" not in str(w.vault.batches)
    w.on_analyzed([], [(A, "密碼錯誤", "password"), (B, "x", "password")])
    assert [t.lock for t in w.engine.tasks] == ["wrong", "wrong"] and not M.link_keys


@pytest.mark.parametrize("text, want", [("", []), ("檔案請查收", []), ("解壓縮密碼：abc 123", ["abc 123"]), ("提取碼: d1\n密碼：z1", ["z1"]),
                                         ("Password: x1 (keep it)\nzip password: y1", ["x1", "y1"])])
def test_passwords_in_the_message(w, text, want):
    assert sorted(M.message_passwords(text)) == sorted(want)
    w.vault.common = ["common"]; w.vault.archive[A] = "own"
    assert w.passwords_for(task(message=text)) == (["own"], [*M.message_passwords(text), "common"])


# ---------- 選檔與合併 ----------
def test_whole_set_is_not_asked(w, monkeypatch):
    monkeypatch.setattr(M, "PickDialog", lambda *a: pytest.fail("不該詢問"))
    parts = [task(A, f"v.part{i}.rar", str(i)) for i in (1, 2, 3)]
    assert w.choose(parts) == parts
    asked = []

    class Pick:
        def __init__(self, *a): asked.append(1)
        def exec(self): return 0
        def deleteLater(self): pass
        def setWindowModality(self, m): pass
    monkeypatch.setattr(M, "PickDialog", Pick)
    assert w.choose([*parts, task(A, "說明.txt", "9")]) == [] and asked


@pytest.mark.parametrize("off, option, asks", [(False, False, True), (True, False, False), (False, True, False)])
def test_join_without_asking(w, monkeypatch, off, option, asks):
    asked, joined = [], []
    monkeypatch.setattr(M.QMessageBox, "question", lambda *a: asked.append(1) or M.QMessageBox.No)
    monkeypatch.setattr(w.engine, "join_group", joined.append)
    w.engine.tasks = [task(A, "v.part1.rar"), task(B, "v.part2.rar")]
    for t in w.engine.tasks:
        t.state, t.x = E.DONE, "parts"
    w.a_off.setChecked(off); w.settings.setValue("auto_join", option)
    w.offer_join()
    assert bool(asked) is asks and bool(joined) is not asks and not w.asking


# ---------- 有人用電腦 ----------
def test_slow_down_while_in_use(w, monkeypatch):
    idle = [0.0]
    monkeypatch.setattr(M.system, "idle_seconds", lambda: idle[0])
    w.engine.tasks = [task()]; w.engine.tasks[0].state = E.RUN
    w.on_second(); assert w.engine.limit.rate == 0 and not X.pause.is_set()         # 預設關閉
    w.settings.setValue("busy_slow", True); w.settings.setValue("busy_rate", 3.0); w.settings.setValue("busy_unzip", True)
    w.on_second(); assert w.engine.limit.rate == 3 * 1024**2 and X.pause.is_set() and "放慢下載" in w.busy_strip.title.text()
    w.settings.setValue("limit", 1.0); w.on_second(); assert w.engine.limit.rate == 1024**2        # 取較低的
    w.settings.setValue("limit", 0.0); idle[0] = M.AWAY * 60
    w.on_second(); assert w.engine.limit.rate == 0 and not X.pause.is_set() and "沒有人使用電腦" in w.busy_strip.title.text()
    idle[0] = None; w.on_second(); assert w.engine.limit.rate == 0                  # 判斷不出來就全速
    idle[0] = 1.0; w.on_second(); w.settings.setValue("busy_unzip", False); w.on_second(); assert not X.pause.is_set()


@pytest.mark.skipif(not TOOL, reason="需要 7-Zip")
def test_extraction_freezes_and_continues(tmp_path):
    src = tmp_path / "a.bin"; src.write_bytes(os.urandom(1 << 20) * 60)
    subprocess.run([TOOL, "a", "-mx=0", str(tmp_path / "a.7z"), str(src)], capture_output=True, check=True)
    X.pause.set()
    got, stop = [], threading.Event()
    run = lambda: got.append(X.extract(TOOL, [tmp_path / "a.7z"], tmp_path / "out", [], "rename", stop, reserve=0))
    t = threading.Thread(target=run); t.start(); time.sleep(1.2)
    assert t.is_alive() and not got
    X.pause.clear(); t.join(30)
    assert (tmp_path / "out" / "a" / "a.bin").read_bytes() == src.read_bytes()
    X.pause.set(); bad = []

    def cancelled():
        try:
            X.extract(TOOL, [tmp_path / "a.7z"], tmp_path / "out", [], "rename", stop, reserve=0)
        except X.Cancelled:
            bad.append(1)
    t = threading.Thread(target=cancelled); t.start(); time.sleep(0.8); stop.set(); t.join(10)      # 停住時也要能取消
    X.pause.clear()
    assert bad and not t.is_alive()


# ---------- 安裝 7-Zip ----------
def test_install_button(w, monkeypatch):
    have, runs = [""], []
    monkeypatch.setattr(M.extractor, "find_tools", lambda: [have[0]] if have[0] else [])
    monkeypatch.setattr(M.extractor, "find_tool", lambda: have[0]); monkeypatch.setattr(M.extractor, "resolve_tool", lambda p: (p, X.SEVEN) if p else None)
    monkeypatch.setattr(M.extractor, "too_old", lambda *a: ""); monkeypatch.setattr(M.extractor, "outdated", lambda *a: "")
    d = M.Welcome(w.settings); d.show(); assert d.b_seven.isHidden()                # 沒有 winget 就不顯示
    monkeypatch.setattr(M.system, "winget", lambda: "winget")
    d.check(); assert not d.b_seven.isHidden()
    o = M.OptionsDialog(w, w.settings, w.vault); assert not o.b_seven.isHidden()
    warned = []
    monkeypatch.setattr(M.QMessageBox, "warning", lambda *a: warned.append(a))
    monkeypatch.setattr(M.QMessageBox, "exec", lambda b: 0); monkeypatch.setattr(M.QMessageBox, "clickedButton", lambda b: b.buttons()[0] if b.buttonRole(b.buttons()[0]) == M.QMessageBox.AcceptRole else b.buttons()[1])

    def install(ok):
        have[0] = "7z.exe" if ok else ""
        runs.append(ok)
        return 0
    t = task(); t.state, t.x, t.x_note = E.DONE, "skip", "tool"; w.engine.tasks = [t]
    more = []; monkeypatch.setattr(w.engine, "extract", lambda ts: more.extend(ts))
    told = []; M.seven.done.connect(told.append)            # 最後才收到通知，收到時畫面都更新好了
    for ok in (False, True):
        monkeypatch.setattr(M.system, "install_7zip", lambda ok=ok: install(ok))
        d.b_seven.click(); assert M.seven.busy or runs
        end = time.time() + 5
        while len(told) < 1 + ok and time.time() < end:
            QApplication.processEvents(); time.sleep(0.01)
        QApplication.processEvents()
    assert runs == [False, True] and len(warned) == 1 and more == [t]
    assert d.b_seven.isHidden() and "✓" in d.tool.text() and o.b_seven.isHidden() and o.tool.currentText() == "7z.exe"


def test_sample_when_turned_on(w, monkeypatch):
    w.settings.setValue("auto", False)
    monkeypatch.setattr(M.OptionsDialog, "exec", lambda d: d.auto.setChecked(True) or M.QDialog.Accepted)
    w.options()
    assert w.toast.isVisible() and w.toast.b_go.isHidden() and "直接下載" in w.toast.title.text()
    count(w); assert not w.toast.isVisible() and not w.calls and w.adder is None       # 示範不會加入任何東西
    w.options(); assert not w.toast.isVisible()                                         # 已經開啟，不用再示範
    w.on_copied(A); assert w.toast.isVisible() and not w.toast.b_go.isHidden()


@pytest.mark.parametrize("look", ["light", "dark"])
def test_countdown_has_a_solid_background(w, look):
    M.theme.apply(QApplication.instance(), look)
    try:
        w.on_copied(A); QApplication.processEvents()
        c = w.toast.grab().toImage().pixelColor(10, 30)
        assert c.alpha() == 255 and c.name() == M.QColor(M.color("card")).name()      # 透明的話文字會看不到
    finally:
        M.theme.apply(QApplication.instance(), "light")
    assert "直接下載 有" in w.diagnostics()


def test_countdown_is_centered_and_runs_with_a_still_mouse(w, monkeypatch):
    w.on_copied(A); t = w.toast
    area = (QApplication.screenAt(M.QCursor.pos()) or QApplication.primaryScreen()).availableGeometry()
    gap = t.geometry().center() - area.center()
    assert abs(gap.x()) <= 1 and abs(gap.y()) <= 1
    monkeypatch.setattr(t, "underMouse", lambda: True)      # 滑鼠本來就停在螢幕中間
    left = t.left; t.tick(); assert t.left == left - 1
    t.move(30, 40); w.on_copied("demo-1234")                # 拖開之後，收到密碼不會跳回中間
    assert (t.x(), t.y()) == (30, 40) and t.left == M.AUTO_WAIT


def test_turn_on_from_the_add_window(w):
    w.settings.setValue("auto", False); w.on_copied(A); d = w.adder
    assert d.isVisible() and not d.direct.isHidden() and not d.direct.isChecked()
    d.direct.setChecked(True); d.reject()                               # 按取消不算
    assert not w.settings.value("auto", False, bool)
    w.on_copied(B); assert not d.direct.isChecked()
    d.direct.setChecked(True); d.ok.click()
    assert w.settings.value("auto", False, bool) and w.calls == [[(B, "")]] and not d.isVisible()
    w.on_copied(C); assert w.toast.isVisible() and not d.isVisible()
    w.toast.b_edit.click(); assert d.isVisible() and d.direct.isHidden()  # 已經開啟就不用再問


def test_turn_off_from_the_countdown(w):
    on = lambda: w.settings.value("auto", False, bool)
    w.on_copied(A); w.toast.always.setChecked(True); w.on_copied("demo-1234"); assert on() and w.toast.isVisible() and w.toast.always.isChecked()       # 複製密碼後還記得
    count(w); assert w.calls == [[(A, "")]] and dict(w.vault.reading) == {A: "demo-1234"} and not on() and not w.toast.isVisible()          # 這次照樣下載，下次才先問
    w.on_copied(B); d = w.adder; assert d.isVisible() and not w.toast.isVisible() and not d.direct.isHidden()
    d.reject()
    for button in ("b_edit", "b_cancel"):
        w.settings.setValue("auto", True); w.on_copied(B); assert not w.toast.always.isChecked()
        w.toast.always.setChecked(True); getattr(w.toast, button).click()
        assert not on() and w.adder.isVisible() is (button == "b_edit") and len(w.calls) == 1
        w.adder.reject()
    w.settings.setValue("auto", True); w.on_copied(B); w.toast.always.setChecked(True); w.toast.always.setChecked(False); w.toast.b_cancel.click(); assert on()        # 又取消勾選


@pytest.mark.parametrize("on", [False, True])
def test_first_run_asks_what_to_do(w, on):
    w.settings.remove("auto"); d = M.Welcome(w.settings)
    assert d.confirm.isChecked()
    d.direct.setChecked(on); d.accept()
    assert w.settings.value("auto", False, bool) is on and M.Welcome(w.settings).direct.isChecked() is on


def test_update_check_after_quit_shows_nothing(w, monkeypatch):
    seen = []
    monkeypatch.setattr(M.QMessageBox, "information", lambda *a: seen.append(a)); monkeypatch.setattr(M.QMessageBox, "show", lambda b: seen.append(b))
    w.on_news("", True); assert len(seen) == 1
    w.quitting = True; w.on_news("", True); w.on_news("9.9.9", True); assert len(seen) == 1
    w.quitting = False; w.on_news("9.9.9", False); assert len(seen) == 2


@pytest.mark.parametrize("button", ["b_go", "b_edit", "b_cancel"])
def test_every_countdown_button_closes_it(w, button):
    w.on_copied(A); w.toast.timer.setInterval(1000); getattr(w.toast, button).click()
    assert not w.toast.isVisible() and not w.toast.timer.isActive()
    assert w.calls == ([[(A, "")]] if button == "b_go" else [])


@pytest.mark.parametrize("now", ["zh", "en"])
def test_help_window_shows_the_picture(w, monkeypatch, now):
    monkeypatch.setattr(M.lang, "now", now)
    w.help(); d = w.how; QApplication.processEvents()
    pics = [x for x in d.findChildren(M.QLabel) if not x.pixmap().isNull()]
    assert d.isVisible() and not d.isModal() and len(pics) == 1
    for x in d.findChildren(M.QLabel):          # 文字沒有被切掉
        assert x.width() >= x.minimumSizeHint().width() and x.height() >= x.heightForWidth(x.width())
    w.help(); assert w.how is d
    d.accept(); assert not d.isVisible()


@pytest.mark.parametrize("key", ["auto", "watch"])
def test_turning_it_off_stops_the_countdown(w, monkeypatch, key):
    w.on_copied(A); w.settings.setValue(key, False); count(w)                               # 沒有經過選項視窗
    assert not w.calls and not w.toast.isVisible() and w.adder.isVisible() and w.adder.pairs() == [(A, "")] and "還在這裡" in w.adder.result.text()
    w.adder.reject(); w.settings.setValue(key, True); w.on_copied(A)
    monkeypatch.setattr(M.OptionsDialog, "exec", lambda d: getattr(d, key).setChecked(False) or M.QDialog.Accepted)
    w.options(); assert not w.toast.isVisible() and not w.calls and w.adder.isVisible() and w.adder.pairs() == [(A, "")]


def test_countdown_blocks_power_off(w, monkeypatch):
    off = []; w.power_off = lambda *a: off.append(a) or True
    assert not w.blocking(); w.on_copied(A); assert "倒數" in w.blocking()
    monkeypatch.setattr(M.QMessageBox, "exec", lambda b: pytest.fail("不應該開始關機倒數"))
    w.a_off.setChecked(True); w.countdown_off(0); assert not off and w.a_off.isChecked()     # 等它完成再說
    w.toast.b_cancel.click(); assert not w.blocking()


def test_encryption_failure_keeps_the_old_history(w, tmp_path, monkeypatch):
    f = tmp_path / "history.json"; e = w.engine; told = []; e.on_save_fail = lambda: told.append(1)
    monkeypatch.setattr(E, "WINDOWS", True); monkeypatch.setattr(E, "protect", lambda b: b[::-1]); monkeypatch.setattr(E, "unprotect", lambda b: b[::-1])
    e.history = {"AbCdEfGhIjKl:h": E.row_of("a.zip", 1, 2, "p", "", {"title": "T", "message": "密碼 s3cret"})}; e.save_history(); old = f.read_bytes()
    assert b"AbCdEf" not in old and "s3cret".encode() not in old and e._read_history() == e.history and not told
    monkeypatch.setattr(E, "protect", lambda b: None); e.history["New123456789:h"] = ["b.zip", 1, 2]; e.save_history()
    assert f.read_bytes() == old and told == [1]


def test_message_is_not_saved_in_plain_text(w, tmp_path, monkeypatch):
    monkeypatch.setattr(E, "WINDOWS", True); monkeypatch.setattr(E, "protect", lambda b: b[::-1]); monkeypatch.setattr(E, "unprotect", lambda b: b[::-1])
    t = task(message="密碼 s3cret"); t.say(E.note_of(t.message)); w.engine.tasks = [t]; assert w.engine._save()
    f = tmp_path / "tasks.json"; assert "s3cret" not in f.read_text(encoding="utf-8")
    t2 = w.engine._read_list(f)[0][0]; assert t2.message == t.message and any("s3cret" in x for _, x in t2.log)
    monkeypatch.setattr(E, "unprotect", lambda b: None); assert w.engine._read_list(f)[0][0].message == ""       # 換電腦：任務還在
    monkeypatch.setattr(E, "protect", lambda b: None); t.message = "密碼 other"; assert w.engine._save() and "other" not in f.read_text(encoding="utf-8")


def test_download_password_with_spaces(w):
    M.take_links(A + "\n下載密碼：two words"); assert M.link_keys[A] == "two words"
    M.take_links(B + "\n下載密碼：d 1 解壓縮密碼：z 9"); assert M.link_keys[B] == "d 1"
    assert M.parse_links(B + "\n下載密碼：d 1 解壓縮密碼：z 9") == [(B, "z 9")] and M.message_passwords("下載密碼：d 1 解壓縮密碼：z 9") == ["z 9"]
    w.on_copied(C); w.on_copied("提取碼：a b"); assert M.link_keys[C] == "a b"


def test_reading_is_visible(w):
    """清單空白時在正中央，有檔案時在上方一列；進度包括排隊中的批次。"""
    w.settings.setValue("auto", False); assert w.stack.currentIndex() == 0
    w.open_adder().add_pairs([(A, ""), (B, "")]); w.submit()
    assert w.stack.currentWidget() is w.reading.page and w.reading.strip.isHidden() and "0 / 2" in w.reading.big.text()
    w.on_reading(1, 4, 1); assert "1 / 2" in w.reading.big.text() and "4" in w.reading.big_note.text() and "重試" in w.reading.big_note.text() and w.reading.bars[0].value() == 1
    w.open_adder().add_pairs([(C, "")]); w.submit(); assert "1 / 3" in w.reading.big.text()
    w.engine.tasks = [task()]; w.engine.changed.emit(); w.refresh()
    assert w.stack.currentIndex() == 1 and not w.reading.strip.isHidden() and "1 / 3" in w.s_scan.text()
    w.engine.tasks = []; w.cancel_scan(); w.refresh()
    assert w.stack.currentIndex() == 0 and w.reading.strip.isHidden() and not w.s_scan.text() and [x for x, _ in w.adder.pairs()] == [A, B, C]
    w.on_reading(2, 9, 0); assert not w.s_scan.text()               # 取消後才到的進度不算


def test_reads_several_links_at_once(monkeypatch):
    e = E.Engine(); e.timer.stop(); now, most, lock, seen, got = [0], [0], threading.Lock(), [], []

    def files(xh, pw=None):
        with lock:
            now[0] += 1; most[0] = max(most[0], now[0])
        time.sleep(.05 if xh[0] != "A" else .2)
        with lock:
            now[0] -= 1
        if xh[0] == "C":
            raise E.SiteError(-9)
        return [{"handle": "h" + xh[0], "key": [0] * 8, "size": 5, "time": 0, "dirs": [], "name": xh[0]}], None
    monkeypatch.setattr(e.client, "files", files); monkeypatch.setattr(e.client, "info", lambda xh: {})
    e.reading.connect(lambda *a: seen.append(a)); e.analyzed.connect(lambda *a: got.append(a))
    links = ["https://transfer.it/t/" + c * 12 for c in "ABCDEFG"]
    e.analyze([(x, "") for x in links], None, "/x")
    end = time.time() + 5
    while not got and time.time() < end:
        QApplication.processEvents(); time.sleep(.01)
    tasks, errors = got[0]
    assert most[0] == E.READERS and [t.link for t in tasks] == [x for x in links if "CCC" not in x]     # 順序不變
    assert [x[0] for x in errors] == [links[2]] and seen[-1] == (7, 6, 0) and [x[0] for x in seen] == list(range(1, 8))
    e.analyze([(links[0], "")], None, "/x"); e.cancel_analyze(); time.sleep(.3); QApplication.processEvents(); assert len(got) == 1
    got.clear(); e.analyze([], None, "/x"); time.sleep(.1); QApplication.processEvents(); assert got == [([], [])]


def test_history_window_is_one_size(w):
    w.settings.setValue("stats_size", M.QSize(700, 460))                # 以前兩頁分開記的大小不再使用
    d = M.HistoryDialog(w, w.engine, 0); d.show(); QApplication.processEvents()
    normal, spot = d.size(), d.pos()
    assert normal == M.QSize(900, 600).boundedTo(d.screen().availableGeometry().size())
    for tab in (1, 0, 1):
        d.tabs.setCurrentIndex(tab); QApplication.processEvents()
        assert d.size() == normal and d.pos() == spot                   # 切換時不跳動
    d.resize(790, 520); size = d.size(); d.reject()
    assert M.HistoryDialog(w, w.engine, 0).size() == M.HistoryDialog(w, w.engine, 1).size() == size
    w.default_sizes(); assert M.HistoryDialog(w, w.engine, 0).size() == normal         # 恢復預設視窗大小


# ---------- 讀取途中先加入 ----------
def come(w, link, *names, kind="", **k):
    """讀完一個連結，過了一秒。"""
    out = [task(link, n, f"h{i}", **k) for i, n in enumerate(names)]
    w.on_arrived(link, out, kind); w.add_ready()
    return out


@pytest.fixture
def many(w, monkeypatch):
    """手動加入 A、B、C 三個連結，正在讀取；出現任何詢問視窗都算失敗。"""
    def no(*a, **k):
        raise AssertionError("不能跳出視窗")
    for name in ("PickDialog", "ask_secret"):
        monkeypatch.setattr(M, name, no)
    for name in ("exec", "question", "warning"):
        monkeypatch.setattr(M.QMessageBox, name, no)
    monkeypatch.setattr(w, "shortage", lambda tasks: (0, 0, "")); monkeypatch.setattr(w, "metered", lambda: False)
    w.settings.setValue("auto", False)
    w.open_adder().add_pairs([(A, "pw a"), (B, ""), (C, "")]); w.submit()
    return w


def links_of(w):
    return [t.link for t in w.engine.tasks]


def test_links_join_while_reading(many):
    w = many; saved = []; save = w.engine._save
    w.engine._save = lambda: saved.append([x for x, _ in w.vault.reading]) or save()
    a = come(w, A, "a.zip"); w.on_reading(1, 1, 0)
    assert links_of(w) == [A] and a[0].state == E.WAIT and w.scanning and w.analyzing and w.vault.archive == {A: "pw a"}
    assert saved == [[A, B, C]] and [x for x, _ in w.vault.reading] == [B, C]       # 清單先存檔，才清除保留的連結
    assert "1 / 3" in w.s_scan.text() and w.reading.note.text() == "已加入 1 個檔案"
    w.add_ready(); assert len(saved) == 1                               # 沒有新的就不動作
    b = come(w, B, "s.part1.rar", "s.part2.rar"); assert links_of(w) == [A, B, B]       # 整套分割檔不用選
    w.engine.remove(b)                                                  # 讀取途中移除的，讀完不能又加回來
    c = [task(C, "c.zip")]; w.on_arrived(C, c, ""); w.on_analyzed([*a, *b, *c], []); QApplication.processEvents()
    assert links_of(w) == [A, C] and not w.vault.reading and not w.scanning and not w.s_scan.text() and w.read_before == [0, 0, 0]


def test_questions_wait_until_the_end(many, monkeypatch):
    w = many; asked = []
    w.engine.history = {f"{'B' * 12}:h0": ["b", 1, 1]}
    a, b = come(w, A, "a.mp4", "b.mp4"), come(w, B, "b.zip")
    assert not w.engine.tasks and w.held == {A, B} and "2 個連結讀完後需要你確認" in w.reading.big_note.text() and [x for x, _ in w.vault.reading] == [A, B, C]
    c = come(w, C, "c.zip"); assert links_of(w) == [C]
    monkeypatch.setattr(w, "choose", lambda t: asked.append([x.link for x in t]) or t); monkeypatch.setattr(w, "duplicates", lambda t: t)
    w.on_analyzed([*a, *b, *c], []); QApplication.processEvents()
    assert asked == [[A, A, B]] and sorted(links_of(w)) == [A, A, B, C] and not w.vault.reading


def test_big_file_on_fat_waits(many, monkeypatch):
    w = many; monkeypatch.setattr(M, "file_system", lambda f: "FAT32")
    t = task(A); t.size = 5 * M.GB
    w.on_arrived(A, [t], ""); w.add_ready(); assert w.held == {A} and not w.engine.tasks


def test_only_what_fits_joins(many, monkeypatch):
    w = many; monkeypatch.setattr(w, "shortage", lambda tasks: (1 if any(t.link == A for t in tasks) else 0, 0, ""))
    w.on_arrived(A, [task(A)], ""); w.on_arrived(B, [task(B)], ""); w.add_ready()
    assert links_of(w) == [B] and w.held == {A}


def test_metered_and_open_dialogs_wait(many, monkeypatch):
    w = many
    monkeypatch.setattr(w, "metered", lambda: True); a = come(w, A, "a.zip")
    assert not w.engine.tasks and w.arrived and "讀完就會" in (w.show_scan() or w.reading.big_note.text())
    monkeypatch.setattr(w, "metered", lambda: False); monkeypatch.setattr(M.QApplication, "activeModalWidget", lambda: w)
    w.add_ready(); assert not w.engine.tasks and w.arrived
    monkeypatch.setattr(M.QApplication, "activeModalWidget", lambda: None); w.add_ready(); assert w.engine.tasks == a


def test_password_link_is_listed_at_once(many):
    w = many; M.link_keys[A] = "bad"; come(w, A, kind="password"); come(w, B, kind="password"); come(w, C, kind="retry")
    assert [(t.link, t.lock) for t in w.engine.tasks] == [(A, "wrong"), (B, "need")] and [x for x, _ in w.vault.reading] == [C] and A not in M.link_keys
    c = [task(C)]; w.on_analyzed(c, [(A, "x", "password"), (B, "x", "password")])
    assert sorted(links_of(w)) == [A, B, C] and {t.link for t in w.selected()} == {A, B}


def test_cancel_keeps_what_was_read(many):
    w = many; w.on_arrived(B, [task(B)], ""); w.on_arrived(A, [task(A), task(A, "z", "i")], "")
    w.cancel_scan()                                                     # 剛讀到、還不到一秒的也先加入
    assert links_of(w) == [B] and [x for x, _ in w.adder.pairs()] == [A, C] and not w.scanning and not w.adding.isActive() and not w.vault.batches
    w.on_arrived(C, [task(C)], ""); w.add_ready(True); assert links_of(w) == [B]


def test_failed_save_keeps_the_links(many, monkeypatch):
    w = many; monkeypatch.setattr(w.engine, "_save", lambda: False)
    a = come(w, A, "a.zip"); assert links_of(w) == [A] and [x for x, _ in w.vault.reading] == [A, B, C]
    w.on_analyzed([*a, task(B), task(C)][:1], []); assert links_of(w) == [A] and [x for x, _ in w.adder.pairs()] == [A, B, C]


def test_pasted_order_is_kept(many):
    """自己排過順序時，同一批照貼上的順序排在後面，不管哪個先讀完；使用者移動過的不受影響。"""
    w = many; w.settings.setValue("manual", True); old = task("https://transfer.it/t/" + "Z" * 12); w.engine.tasks = [old]
    come(w, C, "c"); come(w, A, "a"); assert links_of(w) == [old.link, A, C]
    w.engine.tasks.insert(0, w.engine.tasks.pop()); come(w, B, "b"); assert links_of(w) == [C, old.link, A, B]


def test_manual_and_timed_batches_do_not_start(many):
    w = many; w.mode = "manual"; assert come(w, A, "a")[0].state == E.PAUSE and w.engine.tasks[0].held
    w.mode, w.start_at = "later", time.time() + 999; t = come(w, B, "b")[0]
    assert t.state == E.PAUSE and t.start_at == w.start_at


def test_list_view_is_not_pulled_back(many, monkeypatch):
    w = many; seen = []; monkeypatch.setattr(w.model, "shows", lambda t: False); monkeypatch.setattr(w, "select_tasks", lambda t: seen.append(t))
    come(w, A, "a"); come(w, B, "b"); assert len(seen) == 1             # 同一批只切換一次，不會每秒把使用者拉回來


def test_auto_batch_tells_the_total(many, monkeypatch):
    w = many; said = []; monkeypatch.setattr(w, "notice", lambda *a: said.append(a[1])); w.auto = True
    a = come(w, A, "a.mp4", "b.mp4"); b = come(w, B, "b"); assert not said and len(w.engine.tasks) == 3      # 自動加入的不用選檔案
    w.on_analyzed([*a, *b, task(C)], []); assert len(said) == 1 and "3 個連結" in said[0] and "4 個檔案" in said[0]


def test_not_finished_while_reading(many, monkeypatch):
    """讀到的先下載完了，其他還在讀：不能說「下載結束」，也不能錯過完成後關機。"""
    w = many; off = []; monkeypatch.setattr(w, "countdown_off", lambda *a: off.append(1)); w.a_off.setChecked(True); w.last_notice = ""
    t, = come(w, A, "a"); w.check_finished(); t.state = E.DONE; t.x = "ok"
    w.check_finished(); w.check_finished(); QApplication.processEvents(); assert not w.last_notice and not off
    w.engine.tasks, w.cleared = [], 1                                   # 已經自動從清單移除
    w.check_finished(); w.on_analyzed([t], []); QApplication.processEvents(); w.check_finished(); QApplication.processEvents()
    assert "1 個檔案已完成" in w.last_notice and off == [1]
    w.last_notice = ""; w.cleared = 1; w.was_active = True; w.check_finished(); assert not w.last_notice      # 平常自己移除的不算


def test_join_question_waits(many, monkeypatch):
    w = many; seen = []; w.engine.tasks = [task(x="parts")]; monkeypatch.setattr(w.engine, "join_candidates", lambda: seen.append(1) or [])
    w.offer_join(); assert not seen
    w.scanning = False; w.offer_join(); assert seen


def test_slow_link_does_not_hold_the_others(many, monkeypatch):
    """用真的讀取流程：一個連結卡住，其他的先加入。"""
    w, gate = many, threading.Event()

    def files(xh, pw=None):
        if xh[0] == "B":
            gate.wait(20)
        return [{"handle": "h" + xh[0], "key": [0] * 8, "size": 5, "time": 0, "dirs": [], "name": xh[0]}], None
    monkeypatch.setattr(w.engine.client, "files", files); monkeypatch.setattr(w.engine.client, "info", lambda xh: {})
    w.adding.setInterval(50); E.Engine.analyze(w.engine, [(A, ""), (B, ""), (C, "")], None, "x")

    def until(ok):
        end = time.time() + 10
        while not ok() and time.time() < end:
            QApplication.processEvents(); time.sleep(.01)
        assert ok()
    until(lambda: len(w.engine.tasks) == 2); assert set(links_of(w)) == {A, C} and w.analyzing and [x for x, _ in w.vault.reading] == [B]
    gate.set(); until(lambda: not w.scanning); assert set(links_of(w)) == {A, B, C} and len(w.engine.tasks) == 3 and not w.vault.reading
