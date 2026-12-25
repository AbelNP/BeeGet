"""解壓縮途中結束程式：詢問的內容，以及下次開啟時清掉暫存資料夾。"""
import os
import stat
import time

import engine as E
import extractor as X
import main as M
from test_ui import fill, window  # noqa: F401


def test_sweep_removes_only_unfinished_folders(tmp_path):
    keep = [".解壓縮中-", ".解壓縮中-1234567", ".解壓縮中-1234abcd-2", ".解壓縮中-1234ABCZ", ".備份-1234abcd", "解壓縮中-1234abcd", "照片", ".解壓縮中-99999999"]
    for name in [*keep, ".解壓縮中-1234abcd"]:
        (tmp_path / name).mkdir()
        (tmp_path / name / "a.txt").write_text("x")
    os.chmod(tmp_path / ".解壓縮中-1234abcd" / "a.txt", stat.S_IREAD)      # 唯讀的也要能刪
    (tmp_path / ".解壓縮中-00000000").write_text("這是檔案，不是資料夾")
    (tmp_path / "照片" / ".解壓縮中-11111111").mkdir()                       # 只看第一層
    X.stages.add(".解壓縮中-99999999")                                      # 這次正在用的
    try:
        assert X.sweep([str(tmp_path), str(tmp_path / "gone")]) == 1
    finally:
        X.stages.discard(".解壓縮中-99999999")
    assert {p.name for p in tmp_path.iterdir()} == {*keep, ".解壓縮中-00000000"}
    assert (tmp_path / "照片" / ".解壓縮中-11111111").exists()


def test_sweep_looks_where_archives_are_extracted(window, tmp_path):  # noqa: F811
    fill(window, "a1")
    e, other = window.engine, tmp_path / "other"
    t = e.tasks[0]
    t.folder = str(tmp_path / "dl")
    e.unzip["folder"] = str(other)
    left = [t.path.parent / ".解壓縮中-1234abcd", other / ".解壓縮中-abcd1234"]
    for p in left:
        p.mkdir(parents=True)
    e.sweep_stages()
    end = time.time() + 5
    while any(p.exists() for p in left) and time.time() < end:
        time.sleep(0.01)
    assert not any(p.exists() for p in left)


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
