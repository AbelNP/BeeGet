# -*- coding: utf-8 -*-
"""草稿不能遺失；從文字找密碼不能抓錯。"""
import time

import pytest
from PySide6.QtCore import QEvent, QSettings
from PySide6.QtWidgets import QApplication

import engine as E
import main as M
import vault as V

A, B = ("https://transfer.it/t/" + c * 12 for c in "AB")


@pytest.fixture
def make(tmp_path, monkeypatch):
    M.make_app()
    for name in ("protect", "unprotect"):
        monkeypatch.setattr(V, name, lambda b: bytes(x ^ 90 for x in b))
    made = []

    def new():
        s = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
        s.setValue("folder", str(tmp_path))
        w = M.MainWindow(E.Engine(), s, V.Vault(tmp_path / "p.dat"))
        w.timer.stop(); w.engine.timer.stop()
        w.engine.analyze = lambda *a: None
        w.engine._fill = lambda: None
        made.append(w)
        return w
    yield new
    for w in made:
        if not w.quitting:              # 測試裡已經關過的不能再關一次
            w.quitting = True; w.close()
    for x in [x for x in QApplication.topLevelWidgets() if not x.inherits("QListView")]:     # 輸入建議的清單由輸入框自己刪除
        x.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def fill(w, link=A, pw="p w", folder="X:\\甲"):
    d = w.open_adder()
    d.add_pairs([(link, pw)])
    d.folder.setText(folder); d.purpose.setText("用途 " + pw)
    d.has_exp.setChecked(True); d.exp.setDateTime(M.QDateTime.fromSecsSinceEpoch(1900000000 // 60 * 60))
    d.later.setChecked(True); d.at.setTime(M.QTime(6, 30))
    return d


def same(d, pairs=((A, "p w"),), folder="X:\\甲", purpose="用途 p w"):
    assert d.pairs() == list(pairs)
    assert (d.folder.text(), d.purpose.text(), d.expiry(), d.later.isChecked(), d.at.time().toString("HH:mm")) == (
        folder, purpose, 1900000000 // 60 * 60, True, "06:30")


def tasks(link=A):
    return [E.Task(link, link[-12:], h, [0] * 8, 1, "x", ["t", h]) for h in "xy"]


def restart(w, make):
    w.quitting = True; w.close()
    return make().open_adder()


def test_draft_keeps_everything(make):
    w = make(); fill(w).keep()
    same(w.open_adder())                    # 同一次執行
    d = restart(w, make); same(d)
    d.reject()
    v = make(); assert v.open_adder().pairs() == [] and not v.settings.contains("draft") and not v.adder.has_exp.isChecked()


def reopen(w, make):
    """結束後再開啟，並等它開始讀取。"""
    w.quitting = True; w.close(); w = make(); M.QApplication.processEvents()
    return w


def test_quit_while_reading_continues(make):
    """已經按過「加入下載」的，重開後照各自的設定繼續，不用再確認，也不會混在一起。"""
    w = make(); fill(w); w.submit(); at = w.start_at
    d = fill(w, B, "q", "Y:\\乙"); d.now.setChecked(True); d.has_exp.setChecked(False); w.submit()
    assert len(w.queue) == 1 and w.adder.pairs() == []
    w = reopen(w, make)
    assert w.scanning and w.items == {A: "p w"} and (w.place, w.purpose, w.mode, w.start_at) == (("X:\\甲", 1900000000 // 60 * 60), "用途 p w", "later", at)
    assert [b["items"] for b in w.vault.batches] == [[(A, "p w")], [(B, "q")]]
    w.cancel_scan()                                                     # 取消：先顯示第一批，處理完再顯示第二批
    same(w.adder); assert "1 批" in w.adder.result.text() and not w.vault.batches
    w = reopen(w, make); assert not w.scanning                          # 取消過的要再確認，不會自己開始
    same(w.open_adder()); w.adder.reject()
    assert w.adder.isVisible() and w.adder.pairs() == [(B, "q")] and (w.adder.folder.text(), w.adder.purpose.text(), w.adder.now.isChecked(), w.adder.expiry()) == ("Y:\\乙", "用途 q", True, None)
    w.submit(); assert w.place == ("Y:\\乙", None) and not w.vault.drafts and not w.adder.isVisible()


def test_quit_while_reading_with_another_batch(make):
    w = make(); fill(w); w.submit()
    d = w.adder; d.show(); d.capture_links([(B, "")])
    w = reopen(w, make)
    assert w.items == {A: "p w"} and w.open_adder().pairs() == [(B, "")]


def test_same_settings_come_back_together(make):
    w = make()
    for x in (A, B):
        w.open_adder().add_pairs([(x, "")]); w.submit()
    w.cancel_scan(); assert w.adder.pairs() == [(A, ""), (B, "")] and not w.vault.drafts


def test_old_draft_never_downloads_by_itself(make):
    w = make(); fill(w).keep(); w.settings.setValue("auto", True)
    w = reopen(w, make); w.settings.setValue("auto", True); calls = []; w.engine.analyze = lambda *a: calls.append(a)
    assert w.adder is None; w.on_copied(B)
    assert not w.toast.isVisible() and w.adder.isVisible() and dict(w.adder.pairs()) == {A: "p w", B: ""} and not calls


def test_waiting_batches_also_stop_auto(make):
    w = make(); w.settings.setValue("auto", True); w.vault.drafts = [V.batch([(A, "")])]
    w.on_copied(B); assert not w.toast.isVisible() and w.adder.isVisible()


def test_broken_batches_are_skipped(make):
    assert V.revive("x") == [] and V.revive([5, {}, {"items": [[1]]}, {"items": [[A, ""]], "draft": None, "start_at": "x"}]) == [V.batch([(A, "")])]
    for draft in ("", "x", "[]", '{"folder": 5, "expiry": "x", "purpose": 3, "mode": []}'):
        b = M.MainWindow.revive_batch(V.batch([(A, "")], draft)); assert b["mode"] == "now" and b["place"][1] is None


@pytest.mark.parametrize("step", ["choose", "check_big", "check_space", "check_metered"])
def test_cancel_returns_the_links(make, step):
    w = make(); fill(w); w.submit()
    for s in ("choose", "check_big", "check_space", "check_metered"):
        setattr(w, s, (lambda t: []) if s == step else (lambda t: t))
    w.on_analyzed(tasks(), [])
    assert not w.engine.tasks and w.adder.isVisible() and "還在這裡" in w.adder.result.text()
    same(w.adder)
    same(restart(w, make))


def test_accepted_batch_leaves_nothing_behind(make):
    w = make(); fill(w); w.submit()
    for s in ("choose", "check_big", "check_space", "check_metered"):
        setattr(w, s, lambda t: t)
    w.on_analyzed(tasks(), [])
    assert len(w.engine.tasks) == 2 and not w.vault.pending and not w.vault.reading and not w.settings.contains("draft")
    w.settings.setValue("dup", "skip")
    fill(w); w.submit(); w.engine.history = {t.id: ["n", 1, 1] for t in tasks()}; w.engine.tasks = []
    w.on_analyzed(tasks(), [])                                      # 全部略過不算取消
    assert not w.adder.isVisible() and not w.vault.reading and w.adder.pairs() == []


def test_batch_added_while_reading_is_kept(make):
    w = make(); fill(w); w.submit()
    fill(w, B, "q", "Y:\\乙")
    for s in ("choose", "check_big", "check_space", "check_metered"):
        setattr(w, s, lambda t: t)
    w.on_analyzed(tasks(), [])
    assert len(w.engine.tasks) == 2 and w.engine.tasks[0].memo == "用途 p w"
    same(w.adder, [(B, "q")], "Y:\\乙", "用途 q")
    same(restart(w, make), [(B, "q")], "Y:\\乙", "用途 q")


def test_forget_clears_reading(tmp_path, monkeypatch):
    monkeypatch.setattr(V, "protect", lambda b: b); monkeypatch.setattr(V, "unprotect", lambda b: b)
    v = V.Vault(tmp_path / "p.dat"); v.reading = [(A, "secret")]; v.forget()
    assert b"secret" not in (tmp_path / "p.dat").read_bytes() and V.Vault(tmp_path / "p.dat").reading == [(A, "")]


def test_broken_draft(make):
    w = make(); d = w.open_adder()
    for bad in ("", "x", "[]", '{"folder": 5, "expiry": "x", "at": 3, "mode": []}', '{"expiry": 1e99}', None):
        d.restore(bad)
    assert d.now.isChecked() and not d.has_exp.isChecked()


@pytest.mark.parametrize("text, want", [
    ("解壓縮密碼：two words", "two words"), ("密碼: a b c", "a b c"), ("密碼：abc 請於三天內下載", "abc"), ("密碼：abc（三天內）", "abc"),
    ("password: abc (valid 3 days)", "abc"), ("密碼：abc | 到期 12/30", "abc"), ("密碼：天下第一 關", "天下第一"), ("密碼：\nabc", "abc"),
    ("Password: abc expires at noon tomorrow", "abc"), ("密碼：a,b;c|d!", "a,b;c|d!"), ("解壓縮密碼：z1 下載密碼：d1", "z1"), ("密碼：abc  其他", "abc"), ("無", "")])
def test_password_after_link(text, want):
    assert M.parse_links(A + "\n" + text) == [(A, want)] and M.parse_links(A + " " + text)[0][1] == want


@pytest.mark.parametrize("text, want", [
    ("會議改到下午三點", ""), ("me@example.com", ""), ("好的，謝謝", ""), ("see you at three", ""), ("www.example.com", "www.example.com"),
    ("Xy9!k", "Xy9!k"), ("two words", "two words"), ("芝麻開門", "芝麻開門"), ("密碼：two words", "two words"), ("密碼：會議改到下午三點", "會議改到下午三點"), ("a@b", "a@b")])
def test_copied_text(text, want):
    assert M.copied_password(text) == want


def test_notes_are_not_passwords():
    text = f"{A}\n\n# 客戶密碼：abc\n{B} | 真的\n#密碼：x\n解壓縮密碼：y y"
    assert M.parse_links(text, notes=True) == [(A, ""), (B, "y y")]


def test_same_link_in_any_form(make):
    forms = [A, A.replace("https", "http"), A.replace("transfer", "www.transfer")]
    assert M.parse_links("\n".join(forms)) == [(A, "")]
    d = make().open_adder(); d.add_pairs([(A, "")])
    d.set_row(1, forms[1], "pw"); d.check()
    assert d.pairs() == [(A, "pw")]


def test_waiting_for_password_ends(make, monkeypatch):
    d = make().open_adder(); d.capture_links([(A, "")])
    assert "現在去複製" in d.result.text() and d.until - time.monotonic() <= 120.5
    d.stop_waiting(); assert d.recent
    d.until = 0; d.stop_waiting()
    assert "現在去複製" not in d.result.text() and d.capture_password("abc") == []
    d.capture_links([(B, "")])
    assert d.capture_password("會議改到下午三點") == [] and d.capture_password("abc") == [B] and dict(d.pairs())[B] == "abc"      # 先複製到別的文字，還能等到密碼


def test_comment_links_are_ignored():
    text = f"# {B} 密碼：不要加入\n   # {B}\n{A}\n密碼：two words"
    assert M.parse_links(text, notes=True) == [(A, "two words")]


def test_submit_works_when_draft_cannot_be_saved(make, monkeypatch):
    w = make(); fill(w)
    monkeypatch.setattr(w.vault, "save", lambda: False)
    w.submit()
    assert w.scanning and w.vault.reading == [(A, "p w")]            # 資料夾不能寫入時，仍然可以下載
    monkeypatch.setattr(M.QMessageBox, "warning", lambda *a: None)
    w.on_analyzed([], [(A, "網路", "retry")]); same(w.adder)


def test_queue_save_failure_keeps_draft(make, monkeypatch):
    w = make(); fill(w); w.submit()
    for name in ("choose", "duplicates", "separate", "check_big", "check_space", "check_metered"):
        setattr(w, name, lambda t: t)
    monkeypatch.setattr(w.engine, "_save", lambda: False)
    w.on_analyzed(tasks(), [])
    assert len(w.engine.tasks) == 2
    same(w.adder)
    assert w.vault.pending == [(A, "p w")]


def test_processing_blocks_another_submit(make, monkeypatch):
    w = make(); fill(w); w.submit()
    original_items = dict(w.items)

    def choose(items):
        assert w.scanning
        fill(w, B, "q", "Y:\\乙")
        w.submit()  # 可在巢狀 Qt 事件迴圈觸發，但不能取代正在處理的批次
        assert w.items == original_items and len(w.queue) == 1
        return items

    monkeypatch.setattr(w, "choose", choose)
    for name in ("duplicates", "separate", "check_big", "check_space", "check_metered"):
        setattr(w, name, lambda t: t)
    w.on_analyzed(tasks(), [])
    assert not w.scanning and len(w.engine.tasks) == 2 and w.vault.reading == [(B, "q")]
    M.QApplication.processEvents()
    assert w.scanning and w.items == {B: "q"}           # 接著處理下一批


def test_restore_without_expiry_clears_old_value(make):
    w = make(); d = fill(w)
    d.restore('{"expiry": null}')
    assert not d.has_exp.isChecked()
