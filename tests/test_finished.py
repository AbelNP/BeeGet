"""「已完成」的排序、清理已解壓縮的壓縮檔，以及預設值。"""
import time

import pytest
from PySide6.QtCore import Qt

import engine as E
import main as M
from test_ui import fill, window  # noqa: F401

DAY = 86400


@pytest.fixture
def done(window):  # noqa: F811
    fill(window, "a1 b1 c1 c2 d1")
    now = time.time()
    for t, ago in zip(window.engine.tasks, (3, 1, 5, 0, None)):
        t.state, t.done, t.ended = E.DONE, t.size, now - ago * DAY if ago is not None else None
    window.model.set_state(E.DONE)
    return window


def names(w):
    return [t.name for t in w.model.rows]


def test_latest_first_without_touching_the_queue(done):
    w = done
    a, b, c1, c2, d = w.engine.tasks
    before = list(w.engine.tasks)
    assert [t for t in w.model.rows if not isinstance(t, M.Group)] == [c2, c1, b, a, d]        # 整組看最後完成的；不知道時間的在最後
    head = lambda c: w.model.headerData(c, Qt.Horizontal)
    assert head(5) == "完成時間  ↓" and "今天" in w.model.data(w.model.index(1, 5)) and w.model.data(w.model.index(5, 5)) == "未知"
    assert "上傳" in w.model.data(w.model.index(1, 5), Qt.ToolTipRole) or "未知" in w.model.data(w.model.index(1, 5), Qt.ToolTipRole)
    w.sort_column(5)
    assert head(5) == "完成時間  ↑" and [t for t in w.model.rows if not isinstance(t, M.Group)][0] is a
    w.sort_column(0)
    assert head(0).endswith("↑") and names(w)[0] == a.name
    w.view.selectRow(1); w.drop_rows(0); w.refresh()
    assert w.engine.tasks == before and not w.a_up.isEnabled()
    w.model.set_state(None)
    assert head(5).startswith("到期日")


def test_done_time_is_saved_and_found_in_history(tmp_path, window):  # noqa: F811
    fill(window, "a1 b1")
    a, b = window.engine.tasks
    a.state = b.state = E.DONE
    a.ended = 1.7e9
    old = window.engine
    old.state_file, old.history_file = tmp_path / "tasks.json", tmp_path / "history.json"
    old.history = {b.id: E.row_of(b.name, b.size, 1600000000, "x")}
    old._save(); old.save_history()
    e = E.Engine(tmp_path / "tasks.json")
    e.timer.stop()
    assert [t.ended for t in e.tasks] == [1.7e9, 1600000000]


def test_delete_extracted_archives(done, tmp_path, monkeypatch):
    w, e = done, done.engine
    out = tmp_path / "out"
    out.mkdir()
    for i, t in enumerate(e.tasks):
        t.parts, t.folder, t.x, t.x_dir = [f"f{i}.zip"], str(tmp_path), "ok", str(out)
        t.path.write_bytes(b"x")
    a, b, c1, c2, d = e.tasks
    b.x_unsure, c1.x_dir, c2.x = True, str(tmp_path / "gone"), "fail"          # 不確定、解開的已經不在、解壓縮失敗：都要保留
    assert e.spent() == ([a, d], 2)
    gone, picks = [], []
    monkeypatch.setattr(M, "trash", lambda p: gone.append(p))
    monkeypatch.setattr(e, "ask", lambda work, then: then(work()))
    monkeypatch.setattr(M.QMessageBox, "exec", lambda box: picks.append(box) or 0)
    monkeypatch.setattr(M.QMessageBox, "clickedButton", lambda box: next(x for x in box.buttons() if x.text() == pick[0]))
    pick = ["取消"]
    w.clear_spent()
    assert not gone and "2 個" in picks[0].text() and picks[0].defaultButton().text() == "取消"
    pick[0] = "移到資源回收筒"
    w.clear_spent()
    assert gone == [a.path, d.path] and len(e.tasks) == 5 and "資源回收筒" in str(a.log)


def test_defaults(window):  # noqa: F811
    window.apply_options()
    assert window.engine.unzip["on"] and window.engine.unzip["after"] == "delete" and window.a_stats in window.bar.actions()
