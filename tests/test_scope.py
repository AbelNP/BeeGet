"""搜尋時按鈕的範圍、搜尋時排序、搜尋不到、「待處理」，以及第一次直接刪除壓縮檔前先問。"""
import time

import engine as E
import main as M
from test_ui import fill, window  # noqa: F401


def wait_for(ok):
    end = time.time() + 5
    while not ok() and time.time() < end:
        M.QApplication.processEvents(); time.sleep(0.01)
    assert ok()


def look(w, text):
    w.find.show(); w.find.setText(text); w.refresh()


def ready(w, names, state):
    fill(w, names)
    w.engine._fill = lambda: None
    for t in w.engine.tasks:
        t.state, t.held, t.note = state, state == E.PAUSE, ""
    w.view.clearSelection(); w.refresh()
    return w.engine.tasks


def test_buttons_only_touch_what_the_search_found(window):  # noqa: F811
    a, b, c = ready(window, "alpha1 alpha2 beta1", E.WAIT)
    look(window, "alpha")
    assert window.a_pause.text() == "暫停找到的 2 個"
    window.a_pause.trigger(); window.refresh()
    assert [t.state for t in (a, b, c)] == [E.PAUSE, E.PAUSE, E.WAIT]
    assert window.a_pause.text() == "暫停" and not window.a_pause.isEnabled() and window.a_start.text() == "開始找到的 2 個"
    c.state = E.PAUSE
    window.a_start.trigger()
    assert [t.state for t in (a, b, c)] == [E.WAIT, E.WAIT, E.PAUSE]
    look(window, ""); window.a_pause.trigger()                      # 沒有搜尋時仍然是全部
    assert all(t.state == E.PAUSE for t in (a, b, c)) and window.a_start.text() == "開始"


def test_start_is_off_when_it_would_do_nothing(window):  # noqa: F811
    a, b = ready(window, "a1 b1", E.PAUSE)
    a.start_at = b.start_at = time.time() + 3600; window.refresh()
    assert not window.a_start.isEnabled()                           # 只剩定時的
    window.view.selectAll(); window.refresh()
    assert window.a_start.isEnabled()                               # 選取了就可以提前開始
    window.view.clearSelection()
    a.start_at = b.start_at = None
    a.state, a.fail = E.FAIL, "連結已失效"; window.refresh()
    window.a_start.trigger()
    assert a.state == E.FAIL and b.state == E.WAIT
    window.refresh(); assert not window.a_start.isEnabled()


def test_sorting_a_search_keeps_the_queue(window):  # noqa: F811
    ts = ready(window, "alpha1 alpha2 beta1", E.PAUSE)
    ts[0].size, ts[1].size = 10, 20
    order, saved = list(window.engine.tasks), window.settings.value("sort")
    look(window, "alpha")
    window.sort_column(1); window.sort_column(1)
    assert window.model.rows == [ts[1], ts[0]] and window.engine.tasks == order and window.settings.value("sort") == saved
    assert "↓" in window.model.headerData(1, M.Qt.Horizontal)
    window.view.selectAll(); window.refresh(); assert not window.a_up.isEnabled()
    window.drop_rows(0); assert window.engine.tasks == order
    look(window, "")
    assert window.model.peek is None and "↓" not in window.model.headerData(1, M.Qt.Horizontal)


def test_nothing_found_page(window, monkeypatch):  # noqa: F811
    ready(window, "a1 b1", E.PAUSE); asked = []
    monkeypatch.setattr(window, "show_history", lambda *a: asked.append(a))
    look(window, "zzz")
    assert window.stack.currentIndex() == 3 and "zzz" in window.n_title.text()
    window.b_past.click(); assert asked == [(1, "zzz")]
    window.b_clear.click(); window.refresh()
    assert window.stack.currentIndex() == 1 and not window.model.words


def test_history_opens_with_the_search(window, monkeypatch):  # noqa: F811
    seen = []
    monkeypatch.setattr(M, "run_beside", lambda d: seen.append((d.find.text(), d.tabs.currentIndex())))
    window.show_history(1, "abc"); assert seen == [("abc", 1)]


def test_todo_lists_what_needs_the_user(window):  # noqa: F811
    a, b, c, d, e = ready(window, "a1 b1 c1 d1 e1", E.WAIT)
    item = window.tree.topLevelItem([s for _, s, _ in window.FILTERS].index(M.TODO))
    window.refresh(); assert item.isHidden()
    a.state, a.fail = E.FAIL, "連結已失效"
    b.pw_bad = "wrong"
    c.note = "等待空間"
    d.state, d.x = E.DONE, "fail"
    window.refresh(); assert not item.isHidden() and item.text(1) == "4 "
    window.tree.setCurrentItem(item); assert set(window.model.rows) >= {a, b, c, d} and e not in window.model.rows
    for t in (a, b, c, d):
        t.state, t.x, t.pw_bad, t.note = E.WAIT, "", "", ""
    window.model.refresh(); window.refresh()
    assert window.stack.currentIndex() == 3 and window.b_clear.isHidden()


def zips(w, tmp_path, n=2):
    ts = ready(w, " ".join(f"z{i}" for i in range(n)), E.DONE)
    for i, t in enumerate(ts):
        t.folder, t.parts, t.x, t.x_dir = str(tmp_path), [f"z{i}.zip"], "ok", str(tmp_path)
        (tmp_path / f"z{i}.zip").write_bytes(b"x")
    w.settings.remove("x_delete_ok"); w.settings.setValue("x_after", "delete"); w.apply_options()
    w.engine.x_cfg = dict(w.engine.unzip)
    return ts


def test_first_delete_asks_and_remembers(window, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(M.system, "full_screen", lambda: False)
    a, b = zips(window, tmp_path)
    window.engine._discard([a]); window.engine._discard([b])
    assert M.os.path.exists(a.path) and M.os.path.exists(b.path)    # 還沒回答就先留著
    window.ask_delete(); d = window.zip_box
    assert d.isVisible() and "2" in d.title.text() and not any(x.isDefault() or x.autoDefault() for x in d.buttons.values())
    assert d.focusWidget() is d.buttons["keep"]
    d.buttons["delete"].click()
    wait_for(lambda: not M.os.path.exists(a.path) and not M.os.path.exists(b.path))
    assert not d.isVisible() and not window.engine.unzip["ask"] and not window.engine.doubtful()
    window.settings.remove("x_delete_ok")


def test_closing_the_question_keeps_the_archives(window, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(M.system, "full_screen", lambda: False)
    a, b = zips(window, tmp_path)
    window.engine._discard([a]); window.ask_delete(); window.zip_box.reject(); window.ask_delete()
    assert not window.zip_box.isVisible() and M.os.path.exists(a.path)
    window.engine._discard([b]); window.ask_delete()                # 下次解壓縮完再問，連同上次的
    assert window.zip_box.isVisible() and window.engine.doubtful() == [a, b]
    window.zip_box.buttons["keep"].click()
    assert M.os.path.exists(a.path) and window.settings.value("x_after") == "keep" and not window.engine.doubtful()
    window.settings.remove("x_delete_ok"); window.settings.setValue("x_after", "delete")


def test_failed_count_includes_archives(window):  # noqa: F811
    a, b, c = ready(window, "a1 b1 c1", E.PAUSE)
    a.state, a.fail = E.FAIL, "網路連線中斷"
    b.state, b.x = E.DONE, "fail"; window.refresh(); window.tell_failed()
    assert window.s_fail.text().startswith("1 個解壓縮失敗、1 個失敗　<a")
    a.state = E.PAUSE; window.tell_failed(); assert window.s_fail.text() == "1 個解壓縮失敗"


def test_power_off_can_be_turned_on_in_options(window, monkeypatch):  # noqa: F811
    def answer(change, ok=True):
        def run(d):
            change(d); return M.QDialog.Accepted if ok else M.QDialog.Rejected
        monkeypatch.setattr(M, "run_beside", run); window.options()
    answer(lambda d: d.off_action.activated.emit(0), ok=False); assert not window.a_off.isChecked()      # 取消就不算
    answer(lambda d: None); assert not window.a_off.isChecked()             # 沒有動它
    answer(lambda d: d.off_action.activated.emit(0)); assert window.a_off.isChecked()                    # 選了就是要做
    answer(lambda d: None); assert window.a_off.isChecked()
    answer(lambda d: d.off_now.setChecked(False)); assert not window.a_off.isChecked()


def test_order_items_are_in_a_submenu(window):  # noqa: F811
    ready(window, "a1 b1", E.PAUSE); window.view.selectAll()
    top = window.row_menu().actions()
    order = next(x for x in top if x.menu()).menu().actions()
    assert {window.a_top, window.a_up, window.a_down, window.a_bottom, window.a_sort, window.a_fold, window.a_unfold} <= set(order)
    assert not set(top) & {window.a_top, window.a_sort, window.a_fold}
