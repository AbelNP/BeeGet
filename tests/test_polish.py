# -*- coding: utf-8 -*-
"""重畫速度、換外觀、搜尋與睡眠後的連線。"""
import time
import weakref

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QSettings, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox

import engine as E
import main as M
import theme

A, B = "https://transfer.it/t/" + "a" * 12, "https://transfer.it/t/" + "b" * 12


@pytest.fixture
def window(tmp_path):
    M.make_app()
    s = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    s.setValue("folder", str(tmp_path)); s.setValue("theme", "light")
    w = M.MainWindow(E.Engine(), s)
    w.timer.stop(); w.engine.timer.stop(); w.use_theme(); M.link_keys.clear()
    yield w
    M.link_keys.clear()
    s.setValue("theme", "light"); w.use_theme()
    w.quitting = True
    w.close()
    w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def task(name, **more):
    t = E.Task(A, "a" * 12, name, [0] * 8, 2048, "x", ["t", name])
    for k, v in more.items():
        setattr(t, k, v)
    return t


def test_every_column(window):
    m = window.model
    window.engine.tasks = [task("a.zip", state=E.RUN, done=1024, speed=1024, memo="客戶"), task("b.zip", lock="need", expiry=time.time() + 9.5 * 86400)]
    m.grouped = False; m.refresh()
    cell = lambda r: [m.data(m.index(r, c)) for c in range(7)]
    a, b = window.engine.tasks
    assert cell(0) == ["【客戶】a.zip", M.human(2048), "", "", M.human(1024) + "/s，0:01", M.expiry_text(a), a.status]
    assert cell(1) == [b.name, "", "", "", "", M.expiry_text(b), b.status] and b.status and M.expiry_text(b)


def test_only_wanted_column_is_computed(window, monkeypatch):
    m = window.model
    window.engine.tasks = [task("a.zip")]; m.refresh()
    monkeypatch.setattr(M, "expiry_text", lambda t: 1 / 0)
    assert m.data(m.index(0, 0)) == "a.zip"


def test_only_changed_rows_are_painted(window):
    e, v, painted = window.engine, window.view, set()
    e.tasks = [task(f"f{i}.zip", state=E.RUN if i < 2 else E.WAIT, done=100) for i in range(8)]
    window.model.grouped = False; window.show(); e.changed.emit(); QApplication.processEvents(); e.changed.emit(); QApplication.processEvents()

    class Spy(QObject):                                     # 記下實際重畫了哪幾列
        def eventFilter(self, _, ev):
            if ev.type() == QEvent.Paint:
                painted.update(r for r in range(8) if ev.region().intersects(v.visualRect(window.model.index(r, 2)).adjusted(2, 2, -2, -2)))
            return False
    spy = Spy(); v.viewport().installEventFilter(spy)

    def rows(change):
        painted.clear(); v.skips = 0; change(); e.changed.emit(); QApplication.processEvents()
        return set(painted)
    a, b = e.tasks[0], e.tasks[5]
    assert rows(lambda: None) == set()
    assert rows(lambda: setattr(a, "done", 1500)) == {0}
    # 每一種看得到的變化都要重畫
    for key, value in (("speed", 5000), ("state", E.FAIL), ("lock", "need"), ("lock", ""), ("memo", "客戶"), ("expiry", time.time() + 86400), ("x_pct", 5), ("state", E.PAUSE)):
        assert 5 in rows(lambda: setattr(b, key, value)), key
    v.skips = 9; painted.clear(); e.changed.emit(); QApplication.processEvents()
    assert painted == set(range(8))                         # 定期全部重畫一次


def test_icons_are_kept_until_theme_changes(window):
    first = theme.icon("eye")
    assert theme.icon("eye").cacheKey() == first.cacheKey() != theme.icon("eye", "blue").cacheKey()
    theme.apply(QApplication.instance(), "dark")
    assert theme.icon("eye").cacheKey() != first.cacheKey()
    shot = theme.icon("eye").pixmap(48, 48).toImage()
    assert theme.DARK["icon"] in {shot.pixelColor(x, y).name() for x in range(48) for y in range(48)}


def test_open_dialogs_follow_theme(window):
    s = window.settings
    window.engine.tasks = [task("a.zip")]
    o, p, wl = M.OptionsDialog(window, s, window.vault), M.PickDialog(window, window.engine.tasks, lambda t: (0, 0, ""), 0), M.Welcome(s)
    labels = [o.tool_state, p.space, wl.tool]
    tones = [theme.follow[x][theme.tint][0] for x in labels]
    assert all(tones)
    before = o.b_more.icon().cacheKey()
    s.setValue("theme", "dark"); window.use_theme()
    assert [x.styleSheet() for x in labels] == [f"color:{theme.DARK[t]}" for t in tones]
    assert o.b_more.icon().cacheKey() not in (before, 0)
    for d in (o, p, wl):
        d.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    s.setValue("theme", "light"); window.use_theme()        # 視窗已經刪除，不能再碰
    assert not any(x in theme.follow for x in labels)


def test_works_without_mark_images(window, monkeypatch, tmp_path):
    def nowhere():
        raise FileNotFoundError("no temp folder")
    (tmp_path / "file").write_text("x")
    monkeypatch.setattr(theme.QStandardPaths, "writableLocation", lambda *a: str(tmp_path / "file"))
    monkeypatch.setattr(theme.tempfile, "gettempdir", nowhere)
    theme.apply(QApplication.instance(), "light")
    css = QApplication.instance().styleSheet()
    assert "url(" not in css and "::indicator:checked { background" not in css and "QRadioButton::indicator" in css and "@" not in css
    box = QCheckBox(); box.resize(30, 30)
    off = box.grab().toImage(); box.setChecked(True)
    assert box.grab().toImage() != off                      # 仍然看得出有沒有勾選


def history(window, n):
    window.engine.history = {f"{'a' * 12}:{i}": [f"檔案{i}.zip", 10, time.time() - i] for i in range(n)}
    return M.HistoryDialog(window, window.engine)


def test_search_waits_for_typing(window):
    d = history(window, M.HistoryDialog.QUICK + 1); runs = []
    d.table.model().rowsAboutToBeRemoved.connect(lambda *_: runs.append(1))
    QTest.keyClicks(d.find, "zip"); d.find.setText("檔案7.zip")
    assert not runs and d.table.rowCount() > 1
    QTest.qWait(400)
    assert len(runs) == 1 and [d.table.item(r, 0).text() for r in range(d.table.rowCount())] == ["檔案7.zip"]


def test_export_uses_latest_search(window, tmp_path, monkeypatch):
    f = tmp_path / "x.csv"
    monkeypatch.setattr(M.QFileDialog, "getSaveFileName", lambda *a: (str(f), "")); monkeypatch.setattr(M, "reveal", lambda p: True)
    d = history(window, M.HistoryDialog.QUICK + 1)
    d.find.setText("檔案7.zip"); d.write_csv()
    assert len(f.read_text(encoding="utf-8-sig").splitlines()) == 2 and not d.typing.isActive()


def test_cancel_forgets_download_passwords(window):
    d = window.open_adder()
    M.take_links(A + "\n下載密碼：one"); M.take_links(B + "\n下載密碼：two")
    window.vault.reading = [(B, "")]                        # B 還在讀取，之後要用
    d.reject()
    assert M.link_keys == {B: "two"}
    window.vault.reading = []


def test_old_connections_close_after_wake(window):
    e = window.engine
    old, busy = weakref.ref(e.http), e.http                 # busy：有執行緒還在用
    e._wake_up()
    assert e.sweep > time.monotonic() and not busy.is_closed
    e.sweep = time.monotonic() - 1; e._tick()
    assert e.sweep == 0 and old() is busy and not busy.is_closed
    del busy
    e.sweep = time.monotonic() - 1; e._tick()
    assert old() is None


def test_status_text_is_readable():
    def light(c):
        return sum(k * (v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4) for k, v in zip((.2126, .7152, .0722), c))

    def rgb(name):
        return QColor(name).getRgbF()[:3]
    for look in (theme.LIGHT, theme.DARK):
        for name in ("blue", "green", "amber", "red", "gray"):
            for back, tone in (("select", "deep" + name), ("card", name if look is theme.DARK else "deep" + name), ("group", name if look is theme.DARK else "deep" + name)):
                front, under = rgb(look[tone]), rgb(look[back])
                tag = [b + (f - b) * 30 / 255 for f, b in zip(front, under)]            # 標籤底色
                for area in (tag, under):
                    a, b = sorted((light(front), light(area)), reverse=True)
                    assert (a + .05) / (b + .05) >= 4.5, (name, back)


def test_expiry_is_short_but_never_ambiguous(window):
    now = time.time()
    soon, far, gone = (task("a", expiry=now + d * 86400 + 60) for d in (9, 400, -400))
    for t in (soon, far, gone):                                 # 清單上只寫還剩幾天，提示才有日期
        assert M.expiry_text(t, True).startswith(time.strftime("%Y-%m-%d", time.localtime(t.expiry)) + "（")
    assert [M.expiry_text(t) for t in (soon, far, gone)] == [time.strftime("%m-%d", time.localtime(soon.expiry)) + "（剩 9 天）", time.strftime("%Y-%m-%d", time.localtime(far.expiry)), time.strftime("%m-%d", time.localtime(gone.expiry)) + "（已過期）"]
    up = task("u", uploaded=now); assert M.expiry_text(up) == time.strftime("%m-%d", time.localtime(now)) + " 上傳" and "上傳" in M.expiry_text(up, True)
    assert [M.brief(x) for x in (None, 7, 224, 3723, 40000)] == ["", "0:07", "3:44", "1:02:03", "11:06:40"]
    window.engine.tasks = [far, task("b")]; m = window.model; m.grouped = False; m.refresh()
    tips = [m.data(m.index(r, 5), Qt.ToolTipRole) for r in (0, 1)]
    assert "剩 400 天" in tips[0] and tips[1] == "未知\n按兩下可修改到期日"


def widths(w):
    return [w.view.columnWidth(c) for c in M.COLUMNS]


def test_file_names_get_the_most_room(window):
    window.engine.tasks = [task("a.zip")]; window.engine.changed.emit()
    window.resize(1080, 640); window.show(); QApplication.processEvents()
    assert window.view.columnWidth(0) >= 230 and not window.view.horizontalScrollBar().maximum()
    window.resize(860, 640); QApplication.processEvents()
    assert window.view.columnWidth(0) >= 150
    window.resize(1080, 640); QApplication.processEvents()
    assert widths(window) == [window.WIDTHS[c] for c in M.COLUMNS]


def test_old_widths_move_to_new_defaults(window):
    window.engine.tasks = [task("a.zip")]; window.engine.changed.emit()
    window.resize(1080, 640); window.show(); QApplication.processEvents()
    s, new = window.settings, [window.WIDTHS[c] for c in M.COLUMNS]
    s.remove("columns_merged"); s.setValue("columns", ["84", "200", "78", "74", "140", "186", "150"])
    window.load_layout(); QApplication.processEvents()
    assert widths(window) == [new[0], 200, *new[2:]]            # 自己調過的進度欄保留
    s.remove("columns_dates"); s.setValue("columns", ["78", "100", "78", "136", "80", "180", "130"])
    window.load_layout(); QApplication.processEvents(); assert widths(window) == new        # 上一版的到期日欄放不下上傳日期
    window.view.setColumnWidth(1, 84); side = window.split.sizes()[0]
    for _ in range(5):                                          # 換過之後，設成舊的數字也要記得；反覆開關不會越變越窄
        window.save_layout(); window.load_layout(); QApplication.processEvents()
    assert widths(window)[0] == 84 and abs(window.split.sizes()[0] - side) <= 5


def test_passwords_lose_blanks_at_both_ends(window):
    for x in (" pw 1 ", "pw 1\r\n", "\n\tpw 1\n", "\u3000pw 1\xa0", "\u200bpw 1\ufeff", "\u202apw 1\u202c", "\u2060 \u200b pw 1 \u200b \n", "密碼： \u200bpw 1\u200b "):
        assert M.copied_password(x) == "pw 1", repr(x)              # 中間的空格保留
    for x in ("", " \n", "\u200b\ufeff"):
        assert M.copied_password(x) == ""
    link = "https://transfer.it/t/" + "a" * 12
    for x in (f"{link}\n密碼：\u200babc\u200b\n", f"{link} | \ufeffabc \u200b"):
        assert M.parse_links(x) == [(link, "abc")], repr(x)
    d = window.open_adder(); d.add_pairs([(link, "")]); d.table.item(0, 1).setText("\u200b abc \n")
    assert d.pairs() == [(link, "abc")]


def test_typed_passwords_lose_blanks_too(monkeypatch):
    M.make_app()
    monkeypatch.setattr(M.QInputDialog, "exec", lambda self: M.QDialog.Accepted)
    monkeypatch.setattr(M.QInputDialog, "textValue", lambda self: " abc\u200b ")
    assert M.ask_secret(None, "", "") == "abc"


def test_group_row_tells_about_extraction(window):
    link = "https://transfer.it/t/" + "g" * 12
    ts = [E.Task(link, "g" * 12, f"{i}", [0] * 8, 100, "x", ["t", f"v.part{i}.rar"], state=E.DONE, done=100, x="wait") for i in range(3)]
    g = M.Group(link); g.tasks = g.whole = ts
    assert g.status == "等待解壓縮" and M.X_COLOR["wait"] == g.color
    for t in ts:
        t.x = "run"
    assert g.status == "解壓縮中" and g.x_pct == 0 and g.color == "blue"
    for t in ts:
        t.x_pct = 58
    assert g.status == "解壓縮 58%" and g.x_pct == 58
    for x, text in (("parts", "等其他分割檔"), ("hold", "等待空間")):
        ts[0].x = x; ts[1].x = ts[2].x = "ok"; assert g.status == text
    ts[0].x = "ok"; assert g.status == "已完成" and g.x == "" and g.color == "green"
    ts[1].x = "fail"; assert g.status == "1 個失敗" and g.color == "red"
    ts[1].x, ts[2].x, ts[2].state = "wait", "", E.WAIT; assert g.status == "完成 2/3" and g.x == ""          # 還有沒下載完的，先看下載
    window.engine.tasks = ts; ts[2].state = E.DONE; window.model.refresh(); m = window.model; window.show()
    assert m.data(m.index(0, 6), Qt.DisplayRole) == "等待解壓縮"; window.view.grab()
