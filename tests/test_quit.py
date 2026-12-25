"""解壓縮途中結束程式：詢問的內容，以及下次開啟時清掉暫存資料夾。"""
import json
import os
import stat
import time

import pytest

import engine as E
import extractor as X
import main as M
from test_ui import fill, window  # noqa: F401


@pytest.fixture
def journal(tmp_path, monkeypatch):
    f = tmp_path / "stages.json"
    monkeypatch.setattr(X, "journal", f)
    return lambda *paths: f.write_text(json.dumps([str(p) for p in paths]), encoding="utf-8")


def folder(p, text="x"):
    p.mkdir(parents=True)
    (p / "a.txt").write_text(text)
    return p


def test_sweep_removes_only_what_was_recorded(tmp_path, journal):
    mine, other = folder(tmp_path / ".解壓縮中-1234abcd"), folder(tmp_path / ".解壓縮中-0000abcd")       # other：名稱相同但不是 BeeGet 建立的
    os.chmod(mine / "a.txt", stat.S_IREAD)                      # 唯讀的也要能刪
    now, odd = folder(tmp_path / ".解壓縮中-99999999"), folder(tmp_path / "照片")
    away = tmp_path / "gone" / ".解壓縮中-22222222"             # 外接硬碟沒有接上
    journal(mine, now, odd, away, tmp_path / ".解壓縮中-33333333")
    X.stages.add(now.name)
    try:
        assert X.sweep(X.unfinished()) == 1
    finally:
        X.stages.discard(now.name)
    assert not mine.exists() and other.exists() and now.exists() and odd.exists()
    assert str(away) in X._noted() and str(mine) not in X._noted()


def test_broken_journal_deletes_nothing(tmp_path, journal):
    kept = folder(tmp_path / ".解壓縮中-1234abcd")
    for text in ("", "{", "[1, null]", '{"a": 1}'):
        X.journal.write_text(text)
        assert X.unfinished() == [] and X.sweep(X.unfinished()) == 0
    assert kept.exists()


def test_engine_sweeps_on_start(tmp_path):
    left = folder(tmp_path / "disk" / ".解壓縮中-1234abcd")
    e = E.Engine(tmp_path / "tasks.json"); e.timer.stop()
    X.journal.write_text(json.dumps([str(left)]), encoding="utf-8")
    e.sweep_stages()
    end = time.time() + 5
    while left.exists() and time.time() < end:
        time.sleep(0.01)
    assert not left.exists()
    e.shutdown()


def test_exit_question_mentions_both(window, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(M.QMessageBox, "question", lambda *a: asked.append(a[2]) or M.QMessageBox.No)
    fill(window, "a1 b1")
    a, b = window.engine.tasks
    b.state, b.x = E.DONE, "run"
    a.state = E.RUN
    window.quit()
    a.state = E.DONE
    window.quit()
    a.state, b.x = E.RUN, ""
    window.quit()
    assert [("下載" in q, "解壓縮" in q) for q in asked] == [(True, True), (False, True), (True, False)]
    a.state = E.DONE
