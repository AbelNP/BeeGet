# -*- coding: utf-8 -*-
"""分組、排序、額度與更新檢查。"""
import os
import time

import httpx
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QSettings, QSize, Qt

import engine as E
import main as M
from PySide6.QtTest import QTest
import updates


@pytest.fixture
def window(tmp_path):
    M.make_app()
    s = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    s.setValue("folder", str(tmp_path))
    w = M.MainWindow(E.Engine(), s)
    w.timer.stop(); w.engine.timer.stop()
    yield w
    w.quitting = True
    w.close()
    w.deleteLater()                         # 不清掉的話，視窗越積越多，後面的測試會變慢
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def fill(w, names):
    """「a1」表示連結 a 的第 1 個檔案。"""
    w.engine.tasks = [E.Task("https://transfer.it/t/" + n[0] * 12, n[0] * 12, n, [0] * 8, 100, "x", ["t", n]) for n in names.split()]
    w.arrange()
    w.engine.changed.emit()


def order(w):
    return " ".join(t.name for t in w.engine.tasks)


def pick(w, name):
    w.view.selectRow(next(i for i, r in enumerate(w.model.rows) if r.name.startswith(name)))


def test_group_and_collapse(window):
    fill(window, "a1 b1 a2")
    assert order(window) == "a1 a2 b1" and len(window.model.rows) == 4
    window.model.toggle(window.model.rows[0])
    assert len(window.model.rows) == 2
    window.view.selectRow(0)
    assert [t.name for t in window.selected()] == ["a1", "a2"]
    window.move(1)
    assert order(window) == "b1 a1 a2"


def test_drag(window):
    fill(window, "a1 a2 b1 c1")
    pick(window, "c1"); window.drop_rows(0)
    assert order(window) == "c1 a1 a2 b1"
    pick(window, "a2"); window.drop_rows(2)
    assert order(window) == "c1 a2 a1 b1"
    assert window.settings.value("manual", False, bool)


def test_quota_holds_everyone(window):
    e = window.engine
    fill(window, "a1 b1")
    for t in e.tasks:
        t.state = E.WAIT
    e._hold_for_quota(e.tasks[0], 600)
    e._fill()
    assert {t.note for t in e.tasks} == {"等待額度"} and e.quota_until > time.time() + 50


@pytest.mark.parametrize("tag, want", [("v1.10.0", "1.10.0"), ("v1.2.0", ""), ("v1.1.9", ""), ("nightly", "")])
def test_newer(tag, want):
    assert updates.newer("1.2.0", httpx.MockTransport(lambda r: httpx.Response(200, json={"tag_name": tag}))) == want


def test_themes_have_same_colors():
    assert M.theme.LIGHT.keys() == M.theme.DARK.keys()


def test_settings_move_from_registry(tmp_path):
    def stored(name):
        return QSettings(str(tmp_path / f"reg-{name}.ini"), QSettings.IniFormat)
    data = tmp_path / "BeeGet"
    data.mkdir()
    old = stored("BeeGet")
    values = {"jobs": 4, "limit": 2.5, "window": True, "folder": r"D:\下載, 測試\a", "w_start": "23:00", "closed": ["a", "b"]}
    for k, v in values.items():
        old.setValue(k, v)
    old.sync()
    M.migrate(data, M.open_settings(data), stored)
    new = M.open_settings(data)
    assert (data / "settings.ini").is_file() and not stored("BeeGet").allKeys()
    assert new.value("jobs", 3, int) == 4 and new.value("limit", 0.0, float) == 2.5 and new.value("window", False, bool)
    assert new.value("folder") == values["folder"] and new.value("w_start") == "23:00" and new.value("closed") == ["a", "b"]
    old = stored("BeeGet"); old.setValue("jobs", 9); old.sync()      # 已經有 ini 時不能被蓋掉
    M.migrate(data, new, stored)
    assert new.value("jobs", 3, int) == 4


def test_offline_holds_everyone_then_continues(window):
    e = window.engine
    fill(window, "a1 b1")
    for t in e.tasks:
        t.state = E.WAIT
    e.offline = True
    e._fill()
    assert {t.note for t in e.tasks} == {"等待網路"}
    for t in e.tasks:
        t.state = E.PAUSE                   # 只確認狀態會解除，不真的下載
    e._on_online()
    assert not e.offline


def test_undo_remove(window):
    fill(window, "a1 a2 b1 c1")
    pick(window, "a2"); window.remove()
    assert order(window) == "a1 b1 c1"
    window.undo()
    assert order(window) == "a1 a2 b1 c1"
    window.undo()                           # 沒有可以復原的
    assert order(window) == "a1 a2 b1 c1"


def test_remind_once_per_level(window):
    fill(window, "a1 b1")
    a = window.engine.tasks[0]
    a.expiry = time.time() + 2 * 86400
    window.next_remind = 0; window.last_notice = ""; window.auto_remind()
    assert "a1" in window.last_notice
    window.next_remind = 0; window.last_notice = ""; window.auto_remind()
    assert not window.last_notice
    a.expiry = time.time() + 3600
    window.next_remind = 0; window.auto_remind()
    assert "a1" in window.last_notice


def test_history_search_and_delete(window):
    h = window.engine.history = {"1": ["Alpha.zip", 10, 1000], "2": ["報告.pdf", 20, 2000, "/x/報告.pdf"]}
    d = M.HistoryDialog(window, window.engine)
    assert d.table.rowCount() == 2 and d.table.item(0, 0).text() == "報告.pdf"
    d.find.setText("alpha")
    assert d.table.rowCount() == 1
    d.table.selectRow(0); d.delete()
    assert list(h) == ["2"]


def test_layout_is_remembered(window):
    window.resize(1160, 700)
    window.view.setColumnWidth(1, 123)
    window.save_layout()
    window.view.setColumnWidth(1, 70)
    window.load_layout()
    assert window.view.columnWidth(1) == 123
    window.settings.setValue("columns", ["x"])      # 壞掉的資料不能讓程式打不開
    window.load_layout()


def test_old_download_passwords_become_archive_passwords(tmp_path, monkeypatch):
    import json
    import vault
    monkeypatch.setattr(vault, "unprotect", lambda b: b)
    monkeypatch.setattr(vault, "protect", lambda b: b)
    f = tmp_path / "p.dat"
    f.write_text(json.dumps({"pending": [["l1", "d1", "z1"], ["l2", "d2", ""], ["l3", "", ""]],
                             "passwords": {"a": "da", "b": "db"}, "archive": {"b": "zb"}}), encoding="utf-8")
    v = vault.Vault(f)
    assert v.pending == [("l1", "z1"), ("l2", "d2"), ("l3", "")] and v.archive == {"a": "da", "b": "zb"}
    v.save()
    assert "passwords" not in json.loads(f.read_text(encoding="utf-8"))


def test_locked_link_waits_in_list(window):
    e = window.engine
    t = e.add_locked("https://transfer.it/t/" + "p" * 12, "x", None, False, None)
    assert t.status == "需要下載密碼" and e.add_locked(t.link, "x", None, False, None) is None
    e.start([t])
    assert t.state == E.PAUSE and window.blocking() == "有連結需要下載密碼" and not e.check_links([t])
    e.changed.emit(); window.view.selectRow(0)
    assert window.a_key.isEnabled() and not window.a_start.isEnabled()


def test_reserve_space(window):
    e = window.engine
    fill(window, "a1")
    e.free = lambda p: 5 * E.GB
    window.settings.setValue("reserve", 5); window.apply_options()
    assert e.reserve == 5 * E.GB and e._short_for(e.tasks[0]) == 100
    window.settings.setValue("reserve", 0); window.apply_options()      # 最少 1 GB
    assert e.reserve == E.GB and e._short_for(e.tasks[0]) == 0


LINK_A = "https://transfer.it/t/" + "A" * 12


@pytest.mark.parametrize("how", ["偵測", "貼上", "輸入", "重開"])
def test_copied_password_is_filled(window, how):
    w = window
    if how == "偵測":
        w.on_copied(LINK_A)
    elif how == "貼上":
        w.add(LINK_A)
    elif how == "輸入":
        w.add(""); w.adder.table.setItem(0, 0, M.QTableWidgetItem(LINK_A))
    else:
        w.on_copied(LINK_A); w.adder.keep(); w.add("")
    w.on_copied("pw1")
    w.on_copied("後來複製的文字")
    assert w.adder.pairs() == [(LINK_A, "pw1")]
    w.adder.reject()


@pytest.mark.parametrize("text, want", [("abc", "abc"), ("解壓密碼：1234", "1234"), ("password: x y", "x y"), ("密碼=99", "99"),
                                        ("password1", "password1"), ("下載密碼：1", ""), ("a\nb", ""), ("https://a.b", "")])
def test_copied_password(text, want):
    assert M.copied_password(text) == want


def test_link_already_in_list(window):
    w = window
    fill(w, "a1 a2 b1")
    a, b = w.engine.tasks[0].link, w.engine.tasks[2].link
    w.model.closed = {a}; w.model.refresh()
    w.on_copied(a)
    box = w.known_box
    assert box.isVisible() and "a1" not in box.text() and "2 個檔案" in box.informativeText() and w.adder is None
    w.on_copied(a)                              # Windows 重複通知，不會再跳一個
    assert w.known_box is box
    w.show_links([a])
    assert [t.name for t in w.selected()] == ["a1", "a2"]
    w.on_copied(b)                              # 換另一個連結時，更新提示內容
    assert w.known_box is not box and "b1" in w.known_box.informativeText()
    w.known_box.close()
    assert w.known_box is None
    w.on_copied(a + " " + LINK_A)               # 有新有舊：開新增視窗，並說明略過幾個
    assert w.known_box is None and w.adder.pairs() == [(LINK_A, "")] and "1 個連結沒有放進來" in w.adder.notice.text()
    w.adder.reject()


def test_link_downloaded_before(window):
    window.engine.history = {"A" * 12 + ":h": ["x.zip", 1, 1_700_000_000]}
    window.on_copied(LINK_A)
    assert "以前下載過" in window.adder.notice.text() and "現在去複製" in window.adder.said[0]
    window.adder.reject()


def test_default_start(window):
    w, s = window, window.settings
    w.add(""); assert w.adder.now.isChecked()
    d = M.OptionsDialog(w, s, w.vault)
    assert d.begin_at.isHidden()
    d.begin.setCurrentIndex(2); d.begin_at.setTime(M.QTime(6, 30))
    assert not d.begin_at.isHidden()
    d.save()
    w.adder.reject(); w.add("")
    assert w.adder.later.isChecked() and w.adder.at.time() == M.QTime(6, 30) and "06:30" in w.adder.when.text()
    w.adder.now.setChecked(True)                # 只改這一次，下次回到預設
    w.adder.reject(); w.add("")
    assert w.adder.later.isChecked()
    w.adder.reject()


def test_show_settings_file(window, monkeypatch):
    got = []
    monkeypatch.setattr(M, "reveal", lambda p: got.append(p) or True)
    window.show_settings()
    assert got and got[0].endswith("s.ini") and M.os.path.isfile(got[0])


def test_data_follows_program_folder(tmp_path):
    state, one, two = tmp_path / "state", tmp_path / "v1", tmp_path / "v2"
    for p in (state, one, two):
        p.mkdir()
    (state / "settings.ini").write_text("[General]\njobs=7\n"); (state / "tasks.json").write_text("[]")
    assert M.adopt(one, state) == state                         # 從舊位置搬過來
    assert (one / "tasks.json").is_file() and not (state / "tasks.json").exists() and not (state / "settings.ini").exists()
    (one / "settings.ini").write_text("[General]\njobs=9\n")
    assert M.adopt(one, state) is None                          # 已經有資料就不動
    assert M.adopt(two, state) == one                           # 換到新資料夾：沿用，原本的保留
    assert M.open_settings(two).value("jobs", 3, int) == 9 and (one / "tasks.json").is_file()
    assert M.adopt(one, state) is None and M.open_settings(one).value("jobs", 3, int) == 9


def test_adopt_without_anything(tmp_path):
    state, data = tmp_path / "s", tmp_path / "d"
    state.mkdir(); data.mkdir()
    (state / "location.txt").write_text(str(tmp_path / "gone"), encoding="utf-8")
    assert M.adopt(data, state) is None and M.adopt(state, state) is None and not list(data.iterdir())


def test_user_data_is_not_committed():
    from pathlib import Path
    rules = (Path(M.__file__).parent / ".gitignore").read_text(encoding="utf-8")
    assert all(f.split(".")[0] in rules for f in M.DATA_FILES)


def test_kept_links_survive_without_saving_passwords(tmp_path, monkeypatch):
    import vault
    monkeypatch.setattr(vault, "unprotect", lambda b: b)
    monkeypatch.setattr(vault, "protect", lambda b: b)
    v = vault.Vault(tmp_path / "p.dat", persist=False)
    v.pending, v.archive = [("link", "secret")], {"x": "secret"}
    v.save()
    assert b"secret" not in (tmp_path / "p.dat").read_bytes()
    assert vault.Vault(tmp_path / "p.dat").pending == [("link", "")]


# ---------- 選項 ----------
def test_every_option_is_saved_and_reloaded(window):
    """每個選項改成非預設值，存檔後重開視窗都要還在。"""
    s = window.settings
    d = M.OptionsDialog(window, s, window.vault)
    boxes = {k: v for k, v in vars(d).items() if isinstance(v, M.QCheckBox) and v.isEnabled() and k not in ("news", "startup", "watch")}
    combos = {k: v for k, v in vars(d).items() if isinstance(v, M.QComboBox) and k != "tool"}
    for w in boxes.values():
        w.setChecked(not w.isChecked())
    for w in combos.values():
        w.setCurrentIndex(w.count() - 1)
    d.x_folder.setText(d.folder.text())
    want = {k: v.isChecked() for k, v in boxes.items()} | {k: v.currentData() for k, v in combos.items()}
    d.save()
    again = M.OptionsDialog(window, s, window.vault)
    got = {k: getattr(again, k).isChecked() if k in boxes else getattr(again, k).currentData() for k in want}
    assert got == want and len(want) >= 20


@pytest.mark.parametrize("action, word, quits", [("shutdown", "關機", True), ("sleep", "睡眠", False), ("hibernate", "休眠", False)])
def test_action_when_done(window, action, word, quits):
    window.settings.setValue("off_action", action); window.apply_options()
    assert window.a_off.text() == f"完成後{word}"
    done = []
    window.power_off = lambda a: done.append((a, window.quitting)) or True
    fill(window, "a1"); window.engine.tasks[0].state = E.DONE
    window.countdown_off(0)
    assert done == [(action, quits)]                # 睡眠和休眠不結束程式


def test_slow_hours(window):
    s, rate = window.settings, lambda: window.engine.limit.rate / 1024**2
    s.setValue("slow", True); s.setValue("slow_limit", 5.0); s.setValue("s_start", "00:00"); s.setValue("s_end", "00:00")   # 全天
    window.on_second(); assert rate() == 5
    s.setValue("limit", 2.0); window.on_second(); assert rate() == 2        # 取較低的
    s.setValue("limit", 8.0); window.on_second(); assert rate() == 5
    s.setValue("slow", False); window.on_second(); assert rate() == 8


def test_clear_when_done(window, monkeypatch):
    monkeypatch.setattr(M, "CLEAR_AFTER", 0)
    fill(window, "a1 b1 c1 d1")
    for t, x in zip(window.engine.tasks, ("", "ok", "fail", "skip")):
        t.state, t.x = E.DONE, x
    window.clear_finished()
    assert order(window) == "a1 b1 c1 d1"           # 預設不移除
    window.settings.setValue("clear_done", True)
    window.clear_finished()
    assert order(window) == "c1 d1"


def named(link, title, file, bare, folder):
    code = link * 12
    return E.Task("https://transfer.it/t/" + code, code, link + file, [0] * 8, 100, folder, [file] if bare else [title, file], title=title, bare=bare)


@pytest.mark.parametrize("bare", [True, False])
def test_same_path_from_two_links(window, tmp_path, bare):
    e = window.engine
    first = [named("a", "會議", "x.zip", bare, str(tmp_path))]
    e.tasks = first
    second = [named("b", "會議", "x.zip", bare, str(tmp_path)), named("b", "會議", "y.zip", bare, str(tmp_path))]
    window.separate(second)
    assert [t.parts for t in second] == [["會議 (2)", "x.zip"], ["會議 (2)", "y.zip"]] and not second[0].bare
    assert M.group_title(second[0]) == "會議 (2)" and M.group_title(first[0]) == "會議"
    third = [named("c", "會議", "x.zip", bare, str(tmp_path)), named("d", "會議", "x.zip", bare, str(tmp_path))]
    e.tasks += second
    window.separate(third)                          # 同一次加入的不同連結也不能互相衝突
    assert len({t.path for t in [*e.tasks, *third]}) == 5


def test_volumes_group_without_folder(window):
    vols = [named("a", "t", f"v.part{i}.rar", True, "x") for i in (2, 1)]
    assert [[t.name for t in g] for g in window.engine.groups(vols)] == [["v.part1.rar", "v.part2.rar"]]


@pytest.mark.skipif(M.os.name != "nt", reason="只在 Windows 執行")
def test_startup_registry(monkeypatch):
    monkeypatch.setattr(M.system, "RUN_NAME", "BeeGet-test")
    assert M.system.startup_command() == ""
    assert M.system.set_startup(True) and M.system.startup_command() == M.system.command()
    assert M.system.set_startup(False) and M.system.startup_command() == ""
    assert all(isinstance(M.system.allowed(a), bool) for a in M.ACTIONS)


# ---------- 新增視窗的大小 ----------
def reopen(w):
    """模擬重新開啟程式：設定存檔後重新讀取。"""
    w.adder.hide()
    w.settings.sync()
    return M.AddDialog(QSettings(w.settings.fileName(), QSettings.IniFormat), w.vault)


def test_add_window_remembers_size(window):
    window.add("")
    d = window.adder
    d.resize(690, 470); d.resize(640, 470); d.move(60, 50)
    d.table.horizontalHeader().resizeSection(0, d.table.viewport().width() - 150)     # 拖曳兩欄中間的線
    assert d.pw_width == 150
    again = reopen(window)
    assert (again.width(), again.height()) == (640, 470) and again.pos() == d.pos() and again.pw_width == 150


def test_more_settings(window):
    window.add(LINK_A)
    d = window.adder
    assert d.compact and d.width() == 500 and d.folder.isVisible() and not d.start_row.isVisible() and not d.brief.text()
    d.resize(700, 420)
    d.b_mode.click()
    assert d.width() == 500 and d.start_row.isVisible() and d.exp_row.isVisible() and not d.when.isVisible()
    d.manual.setChecked(True); d.has_exp.setChecked(True)
    assert not d.brief.text()
    d.resize(740, 560)
    d.b_mode.click()
    assert (d.width(), d.height()) == (700, 420) and d.pairs() == [(LINK_A, "")]        # 兩種模式各自記住
    assert "先加入，不下載" in d.brief.text() and "到期" in d.brief.text()                 # 收起來也看得到改過的設定
    d.later.setChecked(True)
    assert "開始" in d.brief.text() and not d.when.isVisible()
    d.folder.setText("")
    assert "請選擇有效的資料夾" in d.space.text() and d.space.isVisible() and not d.ok.isEnabled()
    d.b_mode.click()
    assert (d.width(), d.height()) == (740, 560)
    assert not reopen(window).compact


def test_options_show_common_first(window):
    s = window.settings
    d = M.OptionsDialog(window, s, window.vault); d.show()
    assert not d.tabs.tabBar().isVisible() and d.folder.isVisible() and not d.changed.text()
    d.b_more.click(); d.tabs.setCurrentIndex(2)
    d.window.setChecked(True); d.level.setCurrentIndex(0)
    assert "2" in d.changed.text() and [i for i in range(d.tabs.count()) if "•" in d.tabs.tabText(i)] == [2, 4]
    d.save(); d.close()
    again = M.OptionsDialog(window, s, window.vault); again.show()
    assert again.tabs.tabBar().isVisible() and "2" in again.changed.text()             # 記得上次展開
    again.b_more.click()
    assert again.tabs.currentIndex() == 0 and "2" in again.changed.text() and "只在每天" in again.changed.toolTip()
    again.window.setChecked(False); again.level.setCurrentIndex(1)
    assert not again.changed.text()


@pytest.mark.parametrize("old", [False, True], ids=["新使用者", "用過舊版"])
def test_toolbar_buttons(tmp_path, old):
    M.make_app()
    s = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    if old:
        s.setValue("geometry", b"x")
    w = M.MainWindow(E.Engine(), s)
    assert w.a_quit in w.bar.actions() and w.a_open not in w.bar.actions() and w.a_off not in w.bar.actions()
    names = lambda w: [a.text() for a in w.bar.actions() if a.text()]
    assert (w.a_stats in w.bar.actions()) is old and not {w.a_up, w.a_down} & set(w.bar.actions()) and w.a_up in w.actions()     # 上移、下移預設不顯示
    w.extras["stats"][0].trigger()
    assert (w.a_stats in w.bar.actions()) is not old and w.a_stats in w.actions()       # 隱藏後快速鍵仍可用
    acts = w.bar.actions()
    assert not any(a.isSeparator() and b.isSeparator() for a, b in zip(acts, acts[1:]))
    s.sync(); w.timer.stop()
    v = M.MainWindow(E.Engine(), s); v.timer.stop()
    assert names(v) == names(w)
    if old:
        assert names(v) == ["新增", "開始", "暫停", "移除", "選項", "結束"]
    else:
        assert names(v) == ["新增", "開始", "暫停", "移除", "統計", "選項", "結束"]
    v.a_off.setChecked(True)
    assert v.a_off in v.bar.actions() and v.settings.value("toolbar") == w.settings.value("toolbar")       # 開啟時一定看得到
    v.a_off.setChecked(False)
    assert v.a_off not in v.bar.actions()


def test_details_open_only_when_needed(window):
    fill(window, "a1 b1")
    good, bad = window.engine.tasks
    bad.state, bad.fail = E.FAIL, "連線提早中斷"
    window.engine.changed.emit(); window.show()
    row = lambda t: window.view.selectRow(next(i for i, x in enumerate(window.model.rows) if x is t))
    row(good); assert window.log.isHidden()
    row(bad); assert not window.log.isHidden()                  # 失敗時自動展開
    row(good); assert window.log.isHidden()
    row(bad); window.b_log.click(); window.engine.changed.emit()
    assert window.log.isHidden()                                # 自己收起來就不再打開
    window.b_log.click(); row(good)
    assert not window.log.isHidden() and window.settings.value("details", False, bool)
    window.vsplit.setSizes([300, 200]); sizes = window.vsplit.sizes()
    window.b_log.click(); window.b_log.click()
    assert window.vsplit.sizes() == sizes


def test_empty_categories_are_hidden(window):
    fill(window, "a1")
    t = window.engine.tasks[0]
    item = {s: window.tree.topLevelItem(i) for i, (_, s, _) in enumerate(window.FILTERS)}
    t.state = E.FAIL; window.engine.changed.emit()
    assert not item[E.FAIL].isHidden() and item[E.PAUSE].isHidden() and not item[E.DONE].isHidden() and not item[E.RUN].isHidden()
    window.tree.setCurrentItem(item[E.FAIL]); t.state = E.DONE; window.engine.changed.emit()
    assert not item[E.FAIL].isHidden()                          # 正在看的分類不會突然消失
    window.tree.setCurrentItem(item[None])
    assert item[E.FAIL].isHidden()


def test_retry_button_in_the_list(window, monkeypatch):
    fill(window, "a1 b1 c1")
    a, b, c = window.engine.tasks
    a.state, a.fail = E.FAIL, "連線提早中斷"
    b.state, b.fail = E.FAIL, "連結已過期"
    c.state, c.x, c.x_note = E.DONE, "fail", "解壓密碼錯誤"
    assert [M.remedy(t) for t in (a, b, c)] == ["retry", "", "password"]
    window.tree.setCurrentItem(window.tree.topLevelItem(6)); window.engine.changed.emit(); window.show(); window.resize(1160, 700)
    M.QApplication.processEvents()
    started, asked = [], []
    monkeypatch.setattr(window.engine, "start", started.append)
    monkeypatch.setattr(window, "unzip_password", lambda: asked.append(window.selected()))
    press = lambda t, right: QTest.mouseClick(window.view.viewport(), M.Qt.LeftButton, pos=(lambda r: M.QPoint(r.right() - 20 if right else r.left() + 15, r.center().y()))(
        window.view.visualRect(window.model.index(next(i for i, x in enumerate(window.model.rows) if x is t), 6))))
    press(a, False); assert not started
    press(a, True); assert started == [[a]]
    press(b, True); assert len(started) == 1
    window.tree.setCurrentItem(window.tree.topLevelItem(7)); press(c, True); M.QApplication.processEvents()
    assert asked == [[c]]


def test_pin_can_be_turned_off(window):
    window.add(LINK_A)
    d = window.adder
    assert d.pinned and d.windowFlags() & M.Qt.WindowStaysOnTopHint
    d.b_pin.click()
    assert d.isVisible() and not d.windowFlags() & M.Qt.WindowStaysOnTopHint and d.pairs() == [(LINK_A, "")]
    again = reopen(window)
    assert not again.pinned and not again.windowFlags() & M.Qt.WindowStaysOnTopHint
    again.b_pin.click()
    assert again.pinned and not again.isVisible()       # 沒開著的時候不要跳出來


def test_add_window_returns_to_screen(window):
    window.add("")
    d, area = window.adder, M.QGuiApplication.primaryScreen().availableGeometry()
    d.hide()
    for x, y in ((9000, 9000), (-5000, 30), (area.right() - 400, area.bottom() - 30)):
        window.settings.setValue("add_pos", M.QPoint(x, y))
        d.place()
        assert area.contains(d.geometry()), (x, y)
    window.settings.setValue("add_pos", "壞掉的內容"); window.settings.setValue("add_size", "x")
    M.AddDialog(window.settings, window.vault)


def test_sizes_can_be_reset(window):
    window.add("")
    d = window.adder
    d.resize(600, 480); d.pw_width = 100; d.hide(); window.resize(900, 500)
    window.default_sizes()
    assert d.width() == 500 and d.pw_width == 170 and not window.settings.contains("add_size")
    assert window.width() == max(440, min(1080, window.screen().availableGeometry().width()))


def test_text_never_overlaps_when_small(window):
    window.add(LINK_A)
    d = window.adder
    for _ in range(2):
        for _ in range(3):                      # 拖曳時會連續縮小
            d.resize(100, 100)
            M.QApplication.processEvents()
        assert d.height() >= d.layout().totalMinimumHeightForWidth(d.width())
        assert d.width() <= 500
        d.b_mode.click()


def test_title_only_is_the_default(tmp_path):
    M.make_app()
    s = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    s.setValue("naming", "code")                    # 舊的預設值被「選項」存下來

    def start():
        w = M.MainWindow(E.Engine(), s)
        w.timer.stop(); w.engine.timer.stop()
        got = w.engine.naming
        w.quitting = True; w.close(); w.deleteLater()
        return got
    assert E.Engine().naming == "title" and start() == "title"
    s.setValue("naming", "code")                    # 之後自己選的要保留
    assert start() == "code"


def test_flat_option(window):
    d = M.OptionsDialog(window, window.settings, window.vault)
    assert d.where.currentData() == "beside" and not window.engine.unzip["flat"]
    d.where.setCurrentIndex(d.where.findData("same")); d.save(); window.apply_options()
    assert window.engine.unzip["flat"] and window.engine.unzip["folder"] == ""


# ---------- 「未完成」不含已完成 ----------
def rows(w):
    return [r.name for r in w.model.rows]


def show(w, state):
    w.tree.setCurrentItem(w.tree.topLevelItem([s for _, s, _ in w.FILTERS].index(state)))


def test_finished_only_in_completed(window):
    fill(window, "a1 b1 c1 d1 e1")
    a, b, c, d, e = window.engine.tasks
    for t, x in ((a, "ok"), (b, "run"), (c, "fail"), (d, "")):
        t.state, t.x = E.DONE, x
    window.engine.changed.emit()
    assert rows(window) == ["b1", "c1", "e1"]           # 正在解壓縮和解壓縮失敗的還沒結束
    assert window.tree.topLevelItem(0).text(1) == "3 " and window.tree.topLevelItem(5).text(1) == "2 "
    show(window, E.DONE)
    assert rows(window) == ["a1", "d1"]


def test_group_hides_finished_but_counts_them(window):
    fill(window, "a1 a2 a3 b1")
    a1, a2, a3, b1 = window.engine.tasks
    a1.state, a1.done = E.DONE, 100
    window.engine.changed.emit()
    g = window.model.rows[0]
    assert rows(window)[1:] == ["a2", "a3", "b1"] and "3 個檔案" in g.name and g.status == "完成 1/3" and g.done == 100
    window.view.selectRow(0)
    assert window.selected() == [a2, a3]                # 移除整組時，不會連看不到的一起移除
    window.drop_rows(len(window.model.rows))
    assert order(window) == "b1 a1 a2 a3"
    window.view.selectRow(rows(window).index("b1"))
    window.drop_rows(len(window.model.rows))
    assert order(window) == "a1 a2 a3 b1"
    window.view.selectRow(rows(window).index("b1"))
    window.drop_rows(0)
    assert order(window) == "b1 a1 a2 a3"
    a2.state = a3.state = E.DONE
    window.engine.changed.emit()
    assert rows(window) == ["b1"]                       # 整組完成就整組收走


def test_known_link_opens_the_right_list(window):
    fill(window, "a1 b1")
    window.engine.tasks[0].state = E.DONE
    window.engine.changed.emit()
    window.show_links([window.engine.tasks[0].link])
    assert window.model.state == E.DONE and window.selected() == [window.engine.tasks[0]]
    window.show_links([window.engine.tasks[1].link])
    assert window.model.state is None and window.selected() == [window.engine.tasks[1]]


def test_empty_list_explains(window):
    fill(window, "a1")
    window.engine.tasks[0].state = E.DONE
    window.engine.changed.emit()
    window.show()
    window.grab()                                       # 沒有列時會畫提示文字，不能出錯
    assert not window.model.rows and window.stack.currentIndex() == 1


@pytest.mark.parametrize("width", [860, 1000, 1060, 1160, 1400])
def test_toolbar_always_fits(window, width):
    window.resize(width, 600)
    window.show()
    M.QApplication.processEvents()
    assert window.bar.sizeHint().width() <= width
    assert window.graph.isVisible() is window.graph_fits
    assert window.graph_fits or width < 1000                    # 放得下就要顯示，不看固定的寬度


def test_stats_button_and_menu(window, monkeypatch):
    window.extras["stats"][0].trigger()
    acts = window.bar.actions()
    assert acts[acts.index(window.a_opt) - 1] is window.a_stats         # 工具列：在「選項」前面
    assert any(window.a_stats in m.menu().actions() for m in window.menuBar().actions())
    seen = []
    monkeypatch.setattr(M.HistoryDialog, "exec", lambda d: seen.append(d.numbers[0].text()))
    window.a_stats.trigger()
    assert len(seen) == 1


def test_guide_opens_from_help_menu(window, monkeypatch):
    opened = []
    monkeypatch.setattr(M.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    next(a for m in window.menuBar().actions() for a in m.menu().actions() if a.text() == "疑難排解").trigger()
    d = window.guide
    M.QApplication.processEvents()
    assert d.isVisible() and not d.isModal() and d.toc.count() == 10 and d.toc.item(0).text() == "快速檢查"
    d.toc.setCurrentRow(4)
    assert d.text.verticalScrollBar().value() > 500
    d.follow(M.QUrl("TROUBLESHOOTING.en.md"))
    assert d.toc.count() == 10 and d.toc.item(0).text() == "Quick checks"
    d.follow(M.QUrl("https://www.7-zip.org/")); d.follow(M.QUrl("file:///c:/x.exe"))
    assert opened == ["https://www.7-zip.org/"]     # 只開網頁，不開檔案
    window.show_guide()
    assert window.guide is d                        # 不重複開新視窗


def test_guide_missing_file(window, monkeypatch):
    monkeypatch.setattr(M, "__file__", "/nowhere/main.py")
    assert "找不到指南" in M.GuideDialog(window).text.toPlainText()


def test_new_tasks_are_shown(window, monkeypatch):
    for step in ("choose", "duplicates", "check_big", "check_space", "check_metered"):
        monkeypatch.setattr(window, step, lambda t: t)
    monkeypatch.setattr(window.engine, "_fill", lambda: None)
    window.mode, window.start_at = "manual", None
    make = lambda n: E.Task("https://transfer.it/t/" + n * 12, n * 12, "h", [0] * 8, 1, "x", ["t", n])
    states = [s for _, s, _ in window.FILTERS]
    show = lambda s: window.tree.setCurrentItem(window.tree.topLevelItem(states.index(s)))
    now = lambda: states[window.tree.indexOfTopLevelItem(window.tree.currentItem())]
    show(E.DONE); window.accept_tasks([make("a")])
    assert now() is None and [t.name for t in window.selected()] == ["a"]
    window.begin_find(); window.find.setText("zzz"); window.accept_tasks([make("b")])
    assert not window.find.text() and [t.name for t in window.selected()] == ["b"]
    show(E.PAUSE); window.accept_tasks([make("c")])
    assert now() == E.PAUSE                                     # 本來就看得到，不要亂跳
    show(E.DONE); window.items, window.place, window.scanning, window.analyzing = {LINK_A: ""}, ("x", None), True, True
    window.adder = None; window.on_analyzed([], [(LINK_A, "x", "password")])
    assert now() is None and window.selected()[0].lock


def test_options_say_why_ok_is_off(window):
    d = M.OptionsDialog(window, window.settings, window.vault)
    d.folder.setText("abc"); assert not d.ok.isEnabled() and "儲存資料夾" in d.changed.text()
    d.folder.setText(os.path.abspath("x")); assert d.ok.isEnabled() and not d.changed.text()
    d.where.setCurrentIndex(d.where.findData("fixed")); d.x_folder.setText("abc")
    assert not d.ok.isEnabled() and "解壓縮" in d.changed.text()


def test_welcome_names_old_winrar(window, monkeypatch):
    monkeypatch.setattr(M.extractor, "find_tool", lambda: "x"); monkeypatch.setattr(M.extractor, "resolve_tool", lambda p: ("x", M.extractor.WINRAR))
    monkeypatch.setattr(M.extractor, "too_old", lambda *a: "6.0"); monkeypatch.setattr(M.extractor, "outdated", lambda *a: "")
    w = M.Welcome(window.settings)
    assert "WinRAR 6.0" in w.tool.text()


def test_left_out_links_are_explained(window):
    links = ["https://transfer.it/t/" + c * 12 for c in "abcdef"]
    fill(window, "a1 b1 c1 d1")
    window.engine.tasks[0].parts[-1] = "<b>x.zip"; window.engine.tasks[0].state = E.DONE
    window.engine.history = {window.engine.tasks[0].id: ["x", 1, 1700000000]}
    window.on_copied("\n".join(links))
    d = window.adder
    text = d.notice.text()
    assert d.notice.isVisible() and "4 個連結沒有放進來" in text and "&lt;b&gt;x.zip" in text and "已完成" in text and "還有 1 個" in text and "d1" in d.notice.toolTip()
    d.table.item(0, 1).setText("pw"); d.capture_password("x")
    assert d.notice.text() == text                              # 其他訊息不會把它蓋掉
    d.notice.linkActivated.emit("#")
    assert [x for x, _ in d.pairs()] == links[4:] + links[:4] and not d.notice.isVisible()
    d.keep(); window.on_copied(links[0] + "\n" + "https://transfer.it/t/" + "g" * 12)
    assert "1 個連結沒有放進來" in d.notice.text()
    d.reject(); window.add(""); assert not d.notice.isVisible()
    h = d.height()
    for _ in range(3):                                          # 記住的大小不能越來越高
        window.on_copied("\n".join(links)); assert d.height() > h
        d.b_mode.click(); d.b_mode.click(); d.reject(); window.add("")
        assert d.height() == h


def test_toggle_text(window):
    window.add("")
    b = window.adder.b_mode
    assert b.text() == "更多設定"; b.click(); assert b.text() == "精簡設定"; b.click(); assert b.text() == "更多設定"
    b = M.OptionsDialog(window, window.settings, window.vault).b_more
    assert b.text() == "進階設定"; b.click(); assert b.text() == "精簡設定"


def test_locked_link_can_be_removed(window, monkeypatch):
    """需要下載密碼的連結，名稱是網址：以前按「移除」會出錯，永遠拿不掉。"""
    monkeypatch.setattr(M.QMessageBox, "exec", lambda b: 0)
    for act in (window.remove, window.erase):
        t = window.engine.add_locked(LINK_A, "x", None, False, None)
        window.arrange(); window.engine.changed.emit(); window.select_tasks([t])
        assert t.part.name.endswith(".part")
        act()
        if t in window.engine.tasks:                # 刪除檔案會先詢問，這裡等於按了取消
            window.engine.remove([t])
        window.engine.changed.emit()
        assert not window.engine.tasks


def test_odd_extraction_state_does_not_stop_the_app(window):
    fill(window, "a1 b1")
    for t in window.engine.tasks:
        t.state, t.x = E.DONE, "parts"              # 不是壓縮檔，卻標示等分割檔
    window.on_second()


def test_deleting_settings_really_resets_them(tmp_path):
    """已經用過的人刪除 settings.ini，不會把舊名稱的選項搬回來；第一次使用才會沿用。"""
    def stored(name):
        s = QSettings(str(tmp_path / f"{name}.reg"), QSettings.IniFormat)
        if name == M.OLD_NAMES[0]:
            s.setValue("jobs", 7)
        return s
    for used in (False, True):
        data = tmp_path / str(used); data.mkdir()
        if used:
            (data / "tasks.json").write_text("[]")
        s = M.open_settings(data); M.migrate(data, s, stored)
        assert s.contains("jobs") is not used


def test_speed_graph_outlives_the_jobs_box(window):
    window.show()
    for width in range(1160, 439, -20):
        window.resize(width, 480); M.QApplication.processEvents()
        assert window.graph.isVisible() and window.graph.x() + window.graph.width() <= window.bar.width() and window.graph.width() >= 120
    assert not window.jobs.isVisible()
    window.resize(1160, 640); M.QApplication.processEvents(); assert window.jobs.isVisible() and window.graph.width() == 190


def test_speed_graph_words(window):
    g = window.graph; g.points.extend([0.0] * 60)
    assert g.words() == ("0", "MB/s", "沒有下載")
    for v in (52, 32):
        g.push(v * 1024**2)
    assert g.words() == ("32", "MB/s", "最高 52 MB/s") and not g.slow
    g.push(300 * 1024); assert g.words()[:2] == ("300", "KB/s")
    g.push(1.5 * 1024**3, True); assert g.words()[:2] == ("1.50", "GB/s") and "橘色" in g.toolTip()
    window.settings.setValue("busy_slow", True); window.busy_now = True; assert window.slowed()
    window.settings.setValue("busy_slow", False); assert not window.slowed()
    window.quick = "slow"; assert window.slowed(); window.quick = ""


def test_old_wide_add_window_shrinks_once(window):
    s = window.settings; s.remove("add_slim"); s.setValue("add_size_compact", QSize(700, 480)); s.setValue("add_pw_width", 260)
    d = M.AddDialog(s, window.vault); assert (d.width(), d.pw_width) == (500, 170)
    d.show(); d.resize(640, 520); d.hide()
    again = M.AddDialog(s, window.vault); assert (again.width(), again.height()) == (640, 520)          # 之後自己拉的照樣記住


def test_links_fit_in_the_add_window(window):
    window.add(LINK_A); d = window.adder
    d.add_pairs([("https://transfer.it/t/WmMwWQMmWWQM", "")] + [("https://transfer.it/t/" + c * 12, "") for c in "bcdefgh"]); M.QApplication.processEvents()
    link = d.table.fontMetrics().horizontalAdvance("https://transfer.it/t/WmMwWQMmWWQM")
    assert link + 16 <= d.table.columnWidth(0) <= link * 1.4 and d.hint.isVisible() and d.eye.text()


def test_options_that_cannot_be_used_look_unchecked(window, monkeypatch):
    monkeypatch.setattr(M.system, "startup_command", lambda: ""); s = window.settings; s.setValue("auto", True)
    d = M.OptionsDialog(window, s, window.vault)
    assert not d.startup.isChecked() and not d.start_hidden.isEnabled() and not d.start_hidden.isChecked()
    d.startup.setChecked(True); assert d.start_hidden.isEnabled() and d.start_hidden.isChecked()        # 開啟後恢復原本的選擇（預設有勾）
    d.start_hidden.setChecked(False); d.startup.setChecked(False); d.startup.setChecked(True); assert not d.start_hidden.isChecked()
    d.start_hidden.setChecked(True); d.startup.setChecked(False)
    assert d.auto.isChecked() and d.next_pw.isChecked(); d.watch.setChecked(False)
    for x in (d.auto, d.next_pw):
        assert not x.isChecked() and not x.isEnabled() and d.wanted(x)
    monkeypatch.setattr(M.system, "set_startup", lambda on: True); d.save()
    assert not s.value("watch", True, bool) and s.value("start_hidden", False, bool) and s.value("auto", False, bool) and s.value("next_pw", False, bool)       # 選擇還記得
    d = M.OptionsDialog(window, s, window.vault); assert not d.auto.isChecked(); d.watch.setChecked(True); assert d.auto.isChecked() and d.next_pw.isChecked()


def press(button):
    """像真的滑鼠一樣按：被別的視窗擋住時不會有反應。"""
    t = button.window(); QTest.mouseClick(t.windowHandle(), Qt.LeftButton, Qt.NoModifier, button.mapTo(t, button.rect().center())); M.QApplication.processEvents()


@pytest.mark.parametrize("name", ["options", "show_history"])
@pytest.mark.parametrize("auto", [False, True])
def test_add_window_works_beside_long_dialogs(window, name, auto):
    window.settings.setValue("auto", auto); window.show(); seen = []; window.engine.analyze = lambda *a, **k: None

    def go():
        box = M.QApplication.activeModalWidget()
        try:
            window.on_copied(LINK_A); M.QApplication.processEvents()
            if auto:
                press(window.toast.b_edit)
            d = window.adder; assert d.isVisible(); old = d.compact; press(d.b_mode); seen.append(d.compact != old)
            press(window.b_log); seen.append(window.log.isHidden())                      # 主視窗仍然擋住
        finally:
            box.reject()
    M.QTimer.singleShot(100, go); getattr(window, name)(); assert seen == [True, True] and window.adder.isVisible()


def test_copies_wait_for_short_questions(window):
    window.show(); seen = []

    def go():
        window.on_copied(LINK_A); window.on_copied("demo-1234"); window.add(""); M.QApplication.processEvents()
        seen.append(window.adder is not None and window.adder.isVisible()); M.QApplication.activeModalWidget().reject()
    M.QTimer.singleShot(100, go); M.QMessageBox.question(window, "x", "y")
    assert seen == [False]
    end = time.time() + 3
    while not (window.adder and window.adder.isVisible()) and time.time() < end:
        M.QApplication.processEvents(); time.sleep(.01)
    assert window.adder.pairs() == [(LINK_A, "demo-1234")] and not window.copies


@pytest.mark.parametrize("cancel", [False, True])
def test_checking_links_shows_progress(window, monkeypatch, cancel):
    fill(window, "a1 b1 c1 d1"); e = window.engine; window.show(); strip, seen, said = window.check_strip, [], []
    for t in e.tasks:
        t.state = E.PAUSE

    def alive(xh, token):
        if xh[0] == "b":
            raise E.SiteError(-9)
        if xh[0] == "c":
            raise OSError("x")
        return [t.handle for t in e.tasks]
    monkeypatch.setattr(e.client, "alive", alive); monkeypatch.setattr(M.QMessageBox, "open", lambda b: said.append((b.text(), b.informativeText())))
    e.check_progress.connect(lambda *a: (seen.append((strip.title.text(), strip.note.text(), strip.bar.value())), cancel and len(seen) == 2 and strip.stop.click()))
    window.check_links(); assert strip.isVisible() and "0 / 4" in strip.title.text()
    end = time.time() + 10
    while e.checking and time.time() < end:
        M.QApplication.processEvents(); time.sleep(.01)
    assert strip.isHidden() and len(said) == 1 and seen[1] == ("正在檢查連結　2 / 4", "有效 1 個，已失效 1 個", 2)
    assert len(seen) == (2 if cancel else 4) and ("還有 2 個沒有檢查" in said[0][1]) is cancel and "已失效 1 個" in said[0][0]


def test_automatic_check_stays_quiet(window, monkeypatch):
    fill(window, "a1"); e = window.engine; window.show(); t = e.tasks[0]; t.state, t.start_at = E.PAUSE, time.time() + 9999
    monkeypatch.setattr(e.client, "alive", lambda *a: [t.handle]); window.next_check = 0; window.auto_check(); assert e.checking and window.check_strip.isHidden()
    end = time.time() + 5
    while e.checking and time.time() < end:
        M.QApplication.processEvents(); time.sleep(.01)
