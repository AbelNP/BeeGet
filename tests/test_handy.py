"""狀態說明、剩餘時間、做完再結束、立即下載、「新」標示、右下角圖示與快速鍵。"""
import time

import pytest
from PySide6.QtCore import Qt

import engine as E
import extractor as X
import main as M
from test_contention import Rig, rig  # noqa: F401
from test_ui import fill, pick, window  # noqa: F401


@pytest.fixture
def still(monkeypatch):
    monkeypatch.setattr(E.threading.Thread, "start", lambda self: None)


# ---------- 1 狀態說明 ----------
def test_every_waiting_note_is_explained(window):  # noqa: F811
    fill(window, "a1")
    t = window.engine.tasks[0]
    for note in ("驗證中", "等待驗證", "驗證暫停", "等待額度", "等待重試", "等待網路", "等待空間", "等待時段", "等待接電源", "暫時停止"):
        t.state, t.note = E.RUN if "驗證" in note else E.WAIT, note
        assert M.meaning(t) == M.MEANING[note]
    t.note = ""
    for state in (E.RUN, E.WAIT, E.PAUSE):
        t.state = state
        assert M.meaning(t) == M.MEANING[state]
    t.state, t.x, t.x_dir = E.DONE, "ok", r"D:\out"
    assert r"D:\out" in M.meaning(t)
    t.state = E.PAUSE; t.x = ""
    window.model.set_state(None)
    row = next(i for i, x in enumerate(window.model.rows) if x is t)
    tip = window.model.data(window.model.index(row, 6), Qt.ToolTipRole)
    assert tip.startswith("不會自動開始") and t.link in tip         # 原本的檔名、連結和位置仍然在


# ---------- 2 剩餘時間 ----------
def test_time_left_for_verify_and_extract(window):  # noqa: F811
    fill(window, "a1")
    t = window.engine.tasks[0]
    t.state, t.note, t.v_pct, t.toil = E.RUN, "驗證中", 25, 60.0
    assert round(t.work_left) == 180
    window.model.refresh()
    assert window.model.data(window.model.index(0, 4)) == "約 3:00"
    t.v_pct, t.toil = 1, 60.0
    assert t.work_left is None and window.model.data(window.model.index(0, 4)) == ""        # 太早，還看不準
    t.state, t.note, t.x, t.x_pct = E.DONE, "", "run", 50
    assert round(t.work_left) == 60


def test_paused_time_does_not_count(window):  # noqa: F811
    fill(window, "a1")
    e, t = window.engine, window.engine.tasks[0]
    e.last_lap = True
    t.state, t.note = E.RUN, "驗證中"
    e.ticked -= 1; e._tick()
    first = t.toil
    X.pause.set()
    try:
        e.ticked -= 1; e._tick()
    finally:
        X.pause.clear()
    assert first >= 1 and t.toil == first


# ---------- 3 做完再結束 ----------
def test_finish_then_exit(rig):  # noqa: F811
    a, b, c = rig.add("a.bin", ready=True), rig.add("b.bin", ready=True), rig.add("c.bin")
    rig.slow["下載"] = 5
    rig.e._fill()
    rig.run(lambda: {a.note, b.note} == {"驗證中", "等待驗證"} and c.state == E.RUN)
    now, later = (a, b) if a.note == "驗證中" else (b, a)
    rig.e.wind_down(True)
    assert rig.e.working() == [now] and later.state == c.state == E.WAIT        # 還沒輪到的和下載中的先停
    rig.run(lambda: not rig.e.working() and not any(t.busy for t in rig.e.tasks))
    assert now.state == E.DONE and later.state == E.WAIT
    rig.e.wind_down(False)                                                       # 取消後全部繼續
    rig.slow["下載"] = 0.01
    rig.run(rig.finished)


def test_verified_archive_is_not_extracted_before_exit(rig):  # noqa: F811
    a = rig.add("a.zip", ready=True)
    rig.e._fill()
    rig.run(lambda: a.note == "驗證中")
    rig.e.wind_down(True)
    rig.run(lambda: a.state == E.DONE)
    time.sleep(0.1); rig.e._tick()
    assert a.x == "wait" and not rig.e.x_group


def test_exit_question(window, monkeypatch, still):  # noqa: F811
    fill(window, "a1 b1")
    a, b = window.engine.tasks
    a.state, a.note, b.state = E.RUN, "驗證中", E.WAIT
    name, closed = ["取消"], []
    monkeypatch.setattr(M.QMessageBox, "exec", lambda box: 0)
    monkeypatch.setattr(M.QMessageBox, "clickedButton", lambda box: next(x for x in box.buttons() if x.text() == name[0]))
    monkeypatch.setattr(window, "close", lambda: closed.append(1))
    window.quit()
    assert not closed and not window.engine.last_lap
    name[0] = "做完再結束"
    window.quit()
    assert not closed and "就會自動結束" in window.s_lap.text() and a.state == E.RUN
    window.s_lap.linkActivated.emit("#")
    assert window.s_lap.text() == "" and not window.engine.last_lap
    window.quit()
    a.state, a.note = E.DONE, ""
    window.on_second(); M.QApplication.processEvents()
    assert closed
    window.quitting = False; closed.clear(); window.engine.last_lap = False
    a.state, a.note, name[0] = E.RUN, "驗證中", "馬上結束"
    window.quit()
    assert closed


# ---------- 4 改成刪除時問舊的 ----------
@pytest.mark.parametrize("before, now, asked", [("keep", "delete", 1), ("keep", "recycle", 1), ("delete", "recycle", 0), ("keep", "keep", 0)])
def test_changing_the_option_offers_old_archives(window, monkeypatch, before, now, asked):  # noqa: F811
    e, seen = window.engine, []
    window.settings.setValue("x_after", before)

    def accept(d):
        d.after.setCurrentIndex(d.after.findData(now))
        return M.QDialog.Accepted
    monkeypatch.setattr(M, "run_beside", accept)
    monkeypatch.setattr(e, "ask", lambda work, then: then(work()))
    monkeypatch.setattr(e, "spent", lambda: (["x"], 0))
    monkeypatch.setattr(window, "ask_spent", lambda *a, **k: seen.append(k))
    window.options()
    assert len(seen) == asked and all(k == {"old": True} for k in seen)
    monkeypatch.setattr(e, "spent", lambda: ([], 0))            # 沒有舊的就不要問
    window.settings.setValue("x_after", before); seen.clear(); window.options()
    assert not seen


# ---------- 6 立即下載 ----------
def test_download_now_takes_a_slot(window, still):  # noqa: F811
    fill(window, "a1 b1 c1 d1 e1")
    e = window.engine
    e.free, e.jobs = lambda p: 10**12, 3
    a, b, c, d, x = e.tasks
    for t in e.tasks:
        t.state = E.WAIT
    e._fill()
    assert [t.state for t in e.tasks] == [E.RUN] * 3 + [E.WAIT] * 2
    x.state = E.PAUSE
    pick(window, "e1"); window.refresh()
    before = list(e.tasks)
    window.a_now.trigger()
    assert [t.state for t in (a, b, x)] == [E.RUN] * 3 and c.state == d.state == E.WAIT        # 排最後的先等
    assert e.tasks == before                                                                    # 清單順序不變
    x.state = E.DONE
    e._fill()
    assert c.state == E.RUN


def test_download_now_with_free_slots_stops_nobody(window, still):  # noqa: F811
    fill(window, "a1 b1 c1")
    e = window.engine
    e.free, e.jobs = lambda p: 10**12, 3
    a, b, c = e.tasks
    a.state, b.state, c.state = E.WAIT, E.PAUSE, E.PAUSE
    e._fill()
    e.hurry([c])
    assert (a.state, b.state, c.state) == (E.RUN, E.PAUSE, E.RUN)


# ---------- 7 「新」 ----------
def test_new_mark_goes_away_after_looking(window):  # noqa: F811
    fill(window, "a1")
    e, t = window.engine, window.engine.tasks[0]
    e.timer.stop()
    t.state = E.RUN
    e._on_finished(t, t.stop, E.DONE)
    assert t.fresh
    item = lambda s: window.tree.topLevelItem([x[1] for x in window.FILTERS].index(s))
    window.tree.setCurrentItem(item(E.DONE))
    assert t.fresh                                              # 正在看，還留著
    window.show(); window.resize(1000, 500); M.QApplication.processEvents(); window.grab()
    window.tree.setCurrentItem(item(None))
    assert not t.fresh


# ---------- 8 右鍵選單 ----------
def test_copy_name_and_open_in_browser(window, monkeypatch):  # noqa: F811
    fill(window, "a1 a2 b1")
    opened = []
    monkeypatch.setattr(M.QDesktopServices, "openUrl", lambda u: opened.append(u.toString()))
    monkeypatch.setattr(window, "selected", lambda: list(window.engine.tasks))
    window.refresh()
    window.a_name.trigger()
    assert M.QGuiApplication.clipboard().text().splitlines() == [t.name for t in window.engine.tasks]
    window.a_web.trigger()
    assert opened == list(dict.fromkeys(t.link for t in window.engine.tasks)) and len(opened) == 2


# ---------- 9 右下角圖示、10 快速鍵 ----------
def test_tray_text(window):  # noqa: F811
    fill(window, "a1 b1 c1")
    a, b, c = window.engine.tasks
    for t in (a, b, c):
        t.state, t.size, t.done = E.PAUSE, 10**9, 0
    window.refresh()
    assert window.tray_text() == "BeeGet\n已暫停，還有 3 個檔案"
    a.state, a.speed, b.state, b.checking, b.note = E.RUN, 5e6, E.RUN, True, "驗證中"
    window.refresh()
    text = window.tray_text()
    assert "下載 1 個" in text and "/s" in text and "驗證 1 個" in text and "完成" in text and len(text) <= 127
    for t in (a, b, c):
        t.state, t.checking, t.speed = E.DONE, False, 0
    window.refresh()
    assert window.tray_text() == "BeeGet\n全部完成"


def test_shortcut_list_is_correct(window):  # noqa: F811
    d = M.KeysDialog(window)
    shown = {k.replace("↑", "Up").replace("↓", "Down") for x in d.findChildren(M.QLabel) if x.objectName() == "key" for k in [x.text()]}
    real = {a.shortcut().toString() for a in window.actions() if not a.shortcut().isEmpty()}
    assert {x.replace("Del", "Delete") if x.endswith("Del") else x for x in real} <= shown, real - shown
    assert window.a_keys.shortcut().toString() == "F1"


# ---------- 搜尋時提示其他分類 ----------
def test_search_tells_about_other_categories(window):  # noqa: F811
    fill(window, "a1 a2 b1")
    for t in window.engine.tasks[:1]:
        t.state, t.done = E.DONE, t.size
    word = window.engine.tasks[0].name[0]
    item = lambda s: window.tree.topLevelItem([x[1] for x in window.FILTERS].index(s))
    window.tree.setCurrentItem(item(E.DONE))
    window.begin_find(); window.find.setText(word)
    window.model.words = [word.lower()]
    more = sum(window.model.hits(t) for t in window.engine.tasks[1:])
    assert more and f"{more} 個符合" in window.s_else.text() and not window.s_else.isHidden()
    window.s_else.linkActivated.emit("#")
    assert window.model.state is None and window.find.text() == word and window.s_else.isHidden()
    assert len([t for t in window.model.rows if not isinstance(t, M.Group)]) == more + 1        # 已完成的也一起列出
    window.end_find()
    assert window.s_else.isHidden()


# ---------- 清理暫存檔 ----------
def test_leftovers_never_lists_files_in_use(window, tmp_path):  # noqa: F811
    fill(window, "a1 b1")
    e = window.engine
    base = tmp_path / "dl"
    for t, h in zip(e.tasks, ("AAAAAAAA", "BBBBBBBB")):
        t.folder, t.parts, t.handle = str(base), ["組", f"{h}.zip"], h
        t.part.parent.mkdir(parents=True, exist_ok=True); t.part.write_bytes(b"12")
    gone = e.tasks[1]
    e.tasks = e.tasks[:1]
    old = base / "組" / "深" / "movie.rar.PLxRBb6A.part"
    old.parent.mkdir(); old.write_bytes(b"12345")
    for name in ("a.part", "movie.part1.rar", "x.zip.toolongcode.part", "movie.rar"):       # 不是 BeeGet 的暫存檔
        (base / name).write_bytes(b"1")
    find = lambda keep=(): [p.name for p, *_ in e.leftovers({str(base)}, keep)]
    assert find() == [old.name, gone.part.name]
    assert find([gone]) == [old.name]                       # 剛移除、還能復原的不列
    e.tasks.append(gone)
    assert find() == [old.name]


def test_clean_up_only_what_was_picked(window, tmp_path, monkeypatch):  # noqa: F811
    from pathlib import Path
    e, gone = window.engine, []
    window.settings.setValue("folder", str(tmp_path))
    for n in "ab":
        Path(tmp_path / f"{n}.rar.PLxRBb6{n}.part").write_bytes(b"1")
    monkeypatch.setattr(e, "ask", lambda work, then: then(work()))
    monkeypatch.setattr(M, "trash", lambda p: gone.append(p.name))

    def run(d):
        assert not d.picked() and not d.ok.isEnabled()      # 預設都不勾
        d.rows[0][0].setCheckState(0, Qt.Checked)
        assert d.ok.isEnabled() and "已選 1 個" in d.total.text()
        return M.QDialog.Accepted
    monkeypatch.setattr(M, "run_beside", run)
    window.clear_left()
    assert len(gone) == 1
    monkeypatch.setattr(M, "run_beside", lambda d: M.QDialog.Rejected)
    window.clear_left()
    assert len(gone) == 1


# ---------- 解壓縮剛開始就顯示 0%，並寫出用哪個程式 ----------
@pytest.mark.parametrize("kind, status", [(X.SEVEN, "解壓縮 0%"), (X.RAR, "解壓縮 0%"), (X.WINRAR, "解壓縮中"), ("", "解壓縮中")])
def test_extraction_starts_at_zero(window, kind, status):  # noqa: F811
    fill(window, "a1")
    t = window.engine.tasks[0]
    t.state, t.x, t.x_kind = E.DONE, "run", kind
    assert t.status == status
    t.x_pct = 7
    assert t.status == "解壓縮 7%"


def test_log_names_the_program(tmp_path, window, monkeypatch):  # noqa: F811
    from test_review import seven
    volumes = seven(monkeypatch, tmp_path, lambda: None)
    monkeypatch.setattr(X, "file_version", lambda p: (25, 1))
    fill(window, "a1 a2")
    e = window.engine
    e.timer.stop(); e.unzip.update(on=True, tool="7z", folder=str(tmp_path / "out"))
    for t, f in zip(e.tasks, volumes):
        t.folder, t.parts, t.state, t.size, t.done, t.x = str(tmp_path), [X.Path(f).name], E.DONE, 1, 1, "wait"
        t.bare = True
    e._extract_next()
    end = time.time() + 5
    while e.x_group and time.time() < end:
        M.QApplication.processEvents(); time.sleep(0.01)
    assert e.tasks[0].x == "ok" and any(x == "開始解壓縮（7-Zip 25.01）（2 個分割檔）" for _, x in e.tasks[0].log), e.tasks[0].log
