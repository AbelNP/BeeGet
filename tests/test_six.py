# -*- coding: utf-8 -*-
"""解壓縮分類、恢復預設值、舊連結檢查、整份清單的空間、重複檔案、先驗證密碼。"""
import os
import random
import shutil
import subprocess
import time

import pytest
from PySide6.QtWidgets import QApplication

import engine as E
import extractor as X
import main as M
from test_ui import fill, window  # noqa: F401

RAR = shutil.which("rar")
A, B = ("https://transfer.it/t/" + x * 12 for x in "ab")


def task(link, name, size=5 * 1024**2, **k):
    return E.Task(link, link[-12:], name + link[-1], [0] * 8, size, k.pop("folder", "x"), ["t" + link[-1], name], title="t", **k)


def spin(ok, sec=10):
    end = time.time() + sec
    while not ok() and time.time() < end:
        QApplication.processEvents(); time.sleep(.01)
    assert ok()


# ---------- 分類 ----------
def test_extracting_has_its_own_category(window):  # noqa: F811
    i = [s for _, s, _ in window.FILTERS].index(M.X_BUSY); row = window.tree.topLevelItem(i); window.refresh(); assert row.isHidden()
    window.engine.tasks = [task(A, f"{x}.zip", state=E.DONE, x=x) for x in ("run", "wait", "hold", "parts", "ok", "fail")]
    window.model.refresh(); window.refresh(); assert not row.isHidden() and row.text(1) == "3 " and row.text(0) == "解壓縮"
    window.tree.setCurrentItem(row); assert [t.name for t in window.model.rows if isinstance(t, E.Task)] == ["run.zip", "wait.zip", "hold.zip"]


# ---------- 恢復預設值 ----------
def test_restore_defaults(window, monkeypatch, tmp_path):  # noqa: F811
    s = window.settings; window.engine.tasks = [task(A, "a.zip")]; window.vault.archive = {A: "pw"}; window.show()
    for k, v in (("jobs", 9), ("limit", 3.0), ("theme", "dark"), ("auto", True), ("snd_all", "ding"), ("draft", "keep"), ("toolbar", "up,down"), ("sort", "1"), ("manual", True)):
        s.setValue(k, v)
    window.apply_options(); window.give_widths({1: 200}); window.hide_columns({5}); assert window.jobs.value() == 9
    monkeypatch.setattr(M, "default_folder", lambda: str(tmp_path / "new"))
    for word, done in (("取消", False), ("恢復預設值", True)):
        monkeypatch.setattr(M.QMessageBox, "exec", lambda b, word=word: setattr(b, "clickedButton", lambda: next(x for x in b.buttons() if x.text() == word)))
        monkeypatch.setattr(M.OptionsDialog, "exec", lambda d: (d.b_reset.click(), M.QDialog.Rejected)[1]); window.options()
        assert (window.jobs.value() == 3) is done
    assert not s.contains("theme") and not s.contains("auto") and s.value("draft") == "keep" and not window.hidden and window.view.columnWidth(1) == window.WIDTHS[1]
    assert [k for k, (c, *_) in window.extras.items() if c.isChecked()] == ["stats"] and window.rule() == (5, False)
    assert len(window.engine.tasks) == 1 and window.vault.archive == {A: "pw"}                          # 清單和密碼還在


# ---------- 排很久的連結 ----------
def test_links_waiting_for_long_are_checked_daily(window, monkeypatch):  # noqa: F811
    now, asked = time.time(), []; day = 86400
    window.engine.tasks = [task(A, "old.zip", uploaded=now - 20 * day), task(B, "new.zip", uploaded=now - 2 * day)]
    monkeypatch.setattr(window.engine, "check_links", lambda ts: asked.append([t.name for t in ts]) or 0)
    for _ in range(3):
        window.next_check = 0; window.auto_check()
    assert asked == [["old.zip"], [], []]                       # 一天只檢查一次
    window.settings.setValue("old_checked", now - 2 * day); window.next_check = 0; window.auto_check(); assert asked[-1] == ["old.zip"]
    window.settings.setValue("recheck", False); window.settings.setValue("old_checked", 0.0); window.next_check = 0; window.auto_check(); assert len(asked) == 4


# ---------- 整份清單的空間 ----------
def test_whole_list_space(window, monkeypatch):  # noqa: F811
    e = window.engine; e.unzip = {**e.unzip, "on": False}; e.reserve = E.GB; e.tasks = [task(A, f"{i}.bin", 10 * E.GB) for i in range(10)]
    monkeypatch.setattr(e, "free", lambda p: 200 * E.GB); assert e.room_for_all() is None
    monkeypatch.setattr(e, "free", lambda p: 45 * E.GB); _, need, free, fit, n = e.room_for_all(); assert (need, free, fit, n) == (100 * E.GB, 45 * E.GB, 4, 10)
    monkeypatch.setattr(e, "free", lambda p: 0); assert e.room_for_all()[3] == 0
    monkeypatch.setattr(e, "free", lambda p: 45 * E.GB); window.next_room = 0; e.space_short = 0; window.on_second(); assert "前 4 個" in window.s_room.text()
    window.hide_room(); window.next_room = 0; window.on_second(); assert not window.s_room.text()       # 按過「知道了」


# ---------- 重複的檔案 ----------
def test_same_file_from_another_link(window, monkeypatch):  # noqa: F811
    e = window.engine; e.tasks = [task(A, "movie.zip"), task(A, "v.part1.rar"), task(A, "readme.txt", 10)]; e.history = {"c" * 12 + ":x": ["Old.zip", 7 * 1024**2, 1, "", "", {}]}
    new = [task(B, "MOVIE.zip"), task(B, "old.zip", 7 * 1024**2), task(B, "other.zip"), task(B, "readme.txt", 10), task(B, "v.part1.rar"), task(B, "v.part2.rar")]
    assert [t.name for t in window.twins(new)] == ["MOVIE.zip", "old.zip"]                              # 大小不同、太小、只有一部分相同的分割檔都不算
    assert window.twins([task(B, "movie.zip", 9 * 1024**2)]) == []
    assert not window.no_question(new[:1]) and window.twins([task(A, "movie.zip")]) == []
    for word, left in (("略過這些", 4), ("仍要下載", 6), ("取消", None)):
        monkeypatch.setattr(M.QMessageBox, "exec", lambda b, word=word: setattr(b, "clickedButton", lambda: next(x for x in b.buttons() if x.text() == word)))
        got = window.skip_twins(new); assert (got and len(got)) == left
    assert window.skip_twins(new[2:3]) == new[2:3]


# ---------- 先驗證密碼 ----------
def test_rar_lock_survives_garbage():
    head = b"Rar!\x1a\x07\x01\x00"; rnd = random.Random(1)
    for data in (b"", b"x", head, head + b"\xff" * 500, b"Rar!\x1a\x07\x00" + b"a" * 99, b"PK\3\4" + b"a" * 99, *(head + rnd.randbytes(rnd.randrange(300)) for _ in range(2000))):
        assert X.rar_lock(data) in (None, ()) or len(X.rar_lock(data)) == 3


@pytest.fixture(scope="module")
def rars(tmp_path_factory):
    if not RAR:
        pytest.skip("需要 rar")
    d = tmp_path_factory.mktemp("rar"); (d / "a.bin").write_bytes(os.urandom(5_000_000)); env = {**os.environ, "LC_ALL": "C.UTF-8"}
    for name, args in (("names", ["-hppw 1"]), ("data", ["-ppw 1"]), ("open", []), ("zh", ["-p密碼，測試"])):
        subprocess.run([RAR, "a", "-m0", "-v2m", *args, f"{name}.rar", "a.bin"], cwd=d, env=env, check=True, stdout=subprocess.DEVNULL)
    return d


def test_real_rar_passwords(rars):
    for name, good in (("names", "pw 1"), ("data", "pw 1"), ("zh", "密碼，測試")):
        lock = X.rar_lock((rars / f"{name}.part1.rar").read_bytes()[:E.PW_HEAD])
        assert X.rar_opens(lock, good) and not X.rar_opens(lock, good + "x") and not X.rar_opens(lock, "")
    assert X.rar_lock((rars / "open.part1.rar").read_bytes()[:E.PW_HEAD]) == ()


def test_wrong_password_is_found_while_downloading(window, monkeypatch, rars, tmp_path):  # noqa: F811
    e = window.engine; e.unzip = {**e.unzip, "on": True, "scope": "all"}; said = []; monkeypatch.setattr(window, "notice", lambda *a: said.append(a)); window.vault.common = []
    ts = [task(A, f"names.part{i}.rar", (rars / f"names.part{i}.rar").stat().st_size, folder=str(tmp_path), state=E.WAIT) for i in (1, 2, 3)]
    for i, t in enumerate(ts):
        t.handle += str(i)
    e.tasks = ts; t = ts[0]; t.path.parent.mkdir(parents=True); t.part.write_bytes((rars / "names.part1.rar").read_bytes()[:300_000]); t.state, t.done = E.RUN, 300_000
    e.early_passwords(); spin(lambda: t.pw_bad); assert t.pw_bad == "none" and len(said) == 1 and "需要" in said[0][0]
    window.vault.archive[A] = "bad"; e.forget_checks(); e.early_passwords(); spin(lambda: t.pw_bad); assert t.pw_bad == "wrong" and "不對" in said[1][0]
    window.on_second(); assert "names.part1.rar" in window.s_pw.text()
    window.fix_password(); box = window.pw_box; assert box.isVisible(); box.rows[t][2].setText("bad2"); box.ok.click(); assert t.pw_bad == "wrong" and "還是不對" in box.rows[t][3].text()
    box.rows[t][2].setText(" pw 1 "); box.ok.click(); assert t.pw_bad == "ok" and window.vault.unzip[t.id] == "pw 1" and len(said) == 2; window.on_second(); assert not window.s_pw.text()
    t.pw_bad = ""; window.vault.unzip.clear(); window.vault.archive.clear(); window.vault.common = ["x", "pw 1"]; e.early_passwords(); spin(lambda: t.pw_bad); assert t.pw_bad == "ok"     # 常用密碼也會試
    t.pw_bad = t.rar = ""; t.part.unlink(); spin(lambda: e.early_passwords() or t.pw_bad); assert t.pw_bad == "ok" and not e.pw_busy          # 讀不到就不判斷，不能誤報
