# -*- coding: utf-8 -*-
"""重新下載、欄位排序、收合、欄位設定、倒數條、共用密碼、音效，以及不同解壓縮程式的差別。"""
import io
import time
import wave
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication
from transferit._api import MegaAPI

import engine as E
import extractor as X
import main as M
import sound
from test_auto import A, B, C, task, w  # noqa: F401
from test_download import DATA, LINK, server  # noqa: F401


# ---------- 重新下載：真的下載 ----------
class World:
    def __init__(self, url, folder):
        self.app, self.e, got = M.make_app(), E.Engine(api=MegaAPI(url)), []
        self.e.reserve = 0
        self.e.analyzed.connect(lambda tasks, errors: got.append((tasks, errors)))
        self.e.analyze([(LINK, "")], None, str(folder))
        self.wait(lambda: got)
        self.e.tasks = got[0][0]; self.t = self.e.tasks[0]
        self.e.admit(self.e.tasks, True)
        self.wait(lambda: self.t.state == E.DONE)

    def wait(self, cond, sec=20):
        end = time.time() + sec
        while not cond():
            assert time.time() < end, [t.log for t in self.e.tasks]
            self.app.processEvents(); time.sleep(0.01)


@pytest.fixture
def real(server, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(E.Engine, "_pause", lambda self, stop, sec: stop.wait(0.05))
    r = World(server[0], tmp_path); r.ranges = server[1]; r.bin = []
    monkeypatch.setattr(E, "trash", lambda p: (r.bin.append((Path(p).name, Path(p).read_bytes())), Path(p).unlink()))
    yield r
    r.e.shutdown()


def test_old_file_is_replaced_only_after_the_new_one_is_verified(real):
    t = real.t; t.path.write_bytes(b"damaged"); n = len(real.ranges)
    assert real.e.again([t]) == 1 and t.path.read_bytes() == b"damaged"        # 下載完成前舊檔案還在
    real.wait(lambda: t.state == E.DONE)
    assert t.path.read_bytes() == DATA and real.bin == [("檔案 (舊).bin", b"damaged")] and len(real.ranges) > n
    assert sorted(p.name for p in t.path.parent.iterdir()) == ["檔案.bin"] and not t.swap and real.e.history[t.id][3] == str(t.path)


def test_same_size_file_is_still_downloaded_again(real):
    t = real.t; n = len(real.ranges)
    real.e.again([t]); real.wait(lambda: t.state == E.DONE)
    assert len(real.ranges) == n + 1 and not t.kept and real.bin[0][1] == DATA      # 不會因為檔案已經在就當成完成


def test_keep_both(real):
    t = real.t; old = t.path
    real.e.again([t], keep=True); real.wait(lambda: t.state == E.DONE)
    assert t.path.name == "檔案 (2).bin" and t.path.read_bytes() == old.read_bytes() == DATA and not real.bin
    real.e.again([t], keep=True); real.wait(lambda: t.state == E.DONE)
    assert t.path.name == "檔案 (3).bin"


def test_file_in_use_keeps_the_download(real, monkeypatch):
    t, rename = real.t, E.os.rename
    old = t.path; old.write_bytes(b"open")

    def busy(a, b):
        if str(a).endswith(str(old)):       # Windows 的長路徑前面會多一段
            raise PermissionError(13, "in use")
        rename(a, b)
    monkeypatch.setattr(E.os, "rename", busy); real.e.again([t]); real.wait(lambda: t.state == E.FAIL)
    assert "其他程式使用" in t.why and old.read_bytes() == b"open" and t.part.exists() and t.swap
    monkeypatch.setattr(E.os, "rename", rename); n = len(real.ranges); real.e.start([t]); real.wait(lambda: t.state == E.DONE)
    assert old.read_bytes() == DATA and len(real.ranges) == n                   # 不用再下載一次


def test_old_file_that_cannot_be_trashed_is_kept(real, monkeypatch):
    def no(p):
        raise OSError("no bin")
    monkeypatch.setattr(E, "trash", no); t = real.t; t.path.write_bytes(b"old"); real.e.again([t]); real.wait(lambda: t.state == E.DONE)
    assert t.path.read_bytes() == DATA and t.path.with_name("檔案 (舊).bin").read_bytes() == b"old" and any("保留" in x for _, x in t.log)


def test_pausing_and_removing_leave_the_old_file(real):
    t = real.t; t.path.write_bytes(b"old"); real.e._fill = lambda: None
    real.e.again([t]); assert t.state == E.WAIT and t.done == 0 and not t.exists
    again = E.Engine._revive({k: getattr(t, k) for k in E.Task.SAVED})          # 重新開啟程式後仍記得要換掉舊的
    assert again.swap and not again.exists and again.done == 0
    real.e.pause([t]); real.e.remove([t]); assert t.path.read_bytes() == b"old"


def test_folder_with_the_same_name_is_never_replaced(real):
    t = real.t; t.path.unlink(); t.path.mkdir(); (t.path / "x").write_text("mine"); old = t.path
    real.e.again([t]); real.wait(lambda: t.state == E.DONE)
    assert (old / "x").read_text() == "mine" and t.path != old and t.path.read_bytes() == DATA


def test_parts_keep_their_names(tmp_path):
    M.make_app(); e = E.Engine(); e._fill = lambda: None
    e.tasks = ts = [E.Task(A, "A" * 12, str(i), [0] * 8, 5, str(tmp_path), ["t", f"v.part{i}.rar"], state=E.DONE, title="t") for i in (1, 2, 3)]
    for t in ts:
        t.path.parent.mkdir(exist_ok=True); t.path.write_bytes(b"12345")
    assert not e.whole_sets(ts[:1]) and e.whole_sets(ts)
    e.again(ts[:1], keep=True); assert ts[0].path.name == "v.part1.rar" and ts[0].swap      # 只有一部分時一定用原來的名稱
    ts[0].state = E.DONE; e.again(ts, keep=True)
    assert {t.parts[0] for t in ts} == {"t (2)"} and [t.name for t in ts] == ["v.part1.rar", "v.part2.rar", "v.part3.rar"]
    e.shutdown()


# ---------- 重新下載：視窗 ----------
class Gone(Exception):
    code = E.EXPIRED


def ready(w, monkeypatch, tmp_path, answer):  # noqa: F811
    t = task(A); t.folder, t.state, t.done = str(tmp_path), E.DONE, 100
    t.path.parent.mkdir(); t.path.write_bytes(b"x"); w.engine.tasks = [t]
    monkeypatch.setattr(w.engine, "ask", lambda work, then: then(answer))
    return t


def test_dialog(w, monkeypatch, tmp_path):  # noqa: F811
    t = ready(w, monkeypatch, tmp_path, {"h"}); d = M.AgainDialog(w, [t]); d.show()
    assert d.ok.isEnabled() and d.swap.isChecked() and "a (2).zip" in d.keep.text() and d.unzip.isVisible() and d.result_tasks() == ([t], [])
    monkeypatch.setattr(w.engine, "ask", lambda work, then: then(Gone())); d = M.AgainDialog(w, [t]); d.show()
    assert not d.ok.isEnabled() and "失效" in d.state.text() and not d.swap.isVisible() and t.state == E.DONE and t.path.exists()
    monkeypatch.setattr(w.engine, "ask", lambda work, then: then(set())); assert not M.AgainDialog(w, [t]).ok.isEnabled()      # 檔案已從連結移除
    monkeypatch.setattr(w.engine, "ask", lambda work, then: then(OSError())); assert M.AgainDialog(w, [t]).ok.isEnabled()     # 沒有網路：先排入，連上後繼續
    t.x, t.x_note = "fail", "解壓密碼錯誤"; assert any("密碼不對" in x.text() for x in M.AgainDialog(w, [t]).findChildren(M.QLabel))


def test_from_the_history(w, monkeypatch, tmp_path):  # noqa: F811
    old = tmp_path / "s" / "a.zip"; old.parent.mkdir(); old.write_bytes(b"x"); key = "A" * 12 + ":h"
    w.engine.history = {key: ["a.zip", 100, 1700000000, str(tmp_path / "s" / "a"), "客戶"]}          # 解壓縮後，紀錄的是解開的資料夾
    monkeypatch.setattr(w.engine, "ask", lambda work, then: then([task(A), task(A, "b.zip", "i")]))
    monkeypatch.setattr(M.AgainDialog, "exec", lambda d: d.ok.isEnabled())
    h = M.HistoryDialog(w, w.engine); h.table.selectRow(0); assert h.b_again.isEnabled(); h.again()
    t, = w.engine.tasks; assert (t.path, t.memo, t.state, t.swap) == (old, "客戶", E.WAIT, True)
    said = []; monkeypatch.setattr(M.QMessageBox, "information", lambda *a: said.append(a[2])); w.again_records([key], w); assert "已經在下載清單" in said[0]
    w.engine.tasks = []
    e = type("P", (Exception,), {"code": M.client.PASSWORD})(); monkeypatch.setattr(w.engine, "ask", lambda work, then: then(e))
    d = M.AgainDialog(w, [], [(key, w.engine.history[key])]); d.show(); assert d.key_row.isVisible() and not d.ok.isEnabled()
    monkeypatch.setattr(w.engine, "ask", lambda work, then: then([task(A)])); d.key.setText("pw"); d.b_key.click(); assert d.ok.isEnabled() and not d.key_row.isVisible()


# ---------- 排序 ----------
def due(days):
    return time.time() + days * 86400


def order(w):  # noqa: F811
    return " ".join(t.name for t in w.engine.tasks)


def join(w, *tasks):  # noqa: F811
    w.engine.tasks += tasks; w.settle(list(tasks))


def test_earliest_expiry_comes_first_even_after_moving(w):  # noqa: F811
    a, b = task(A, "a", expiry=due(5)), task(B, "b", expiry=due(6)); join(w, a, b); assert order(w) == "a b"
    a.state = E.PAUSE; a.held = True; early = task(C, "early", expiry=due(1)); join(w, early); assert order(w) == "early a b"
    w.engine.tasks.remove(early); w.model.refresh(); w.view.selectRow(1); w.move(-1); assert order(w) == "b a" and w.rule() is None
    join(w, early); assert order(w) == "early b a"                              # 自己移動過順序，最早到期的仍排最前面
    w.engine.tasks.remove(early); late = task(C, "late", expiry=due(9)); join(w, late); assert order(w) == "b a late"
    for t in w.engine.tasks:
        t.state = E.DONE
    join(w, task("https://transfer.it/t/" + "D" * 12, "n", expiry=due(3))); assert w.rule() == (5, False)     # 都完成後恢復依到期日


def test_click_a_heading(w):  # noqa: F811
    a, b, c = task(A, "part10", expiry=due(1)), task(B, "part2", expiry=due(2)), task(C, "part1", expiry=due(3)); a.size, b.size, c.size = 5, 9, 1
    join(w, a, b, c); head = lambda c: w.model.headerData(c, M.Qt.Horizontal)
    assert "↑" in head(5)
    w.sort_column(1); assert order(w) == "part1 part10 part2" and "↑" in head(1) and "↑" not in head(5)
    w.sort_column(1); assert order(w) == "part2 part10 part1" and "↓" in head(1)
    d = task("https://transfer.it/t/" + "D" * 12, "big", expiry=due(9)); d.size = 99; join(w, d); assert order(w).startswith("big")    # 新增的也照大小排
    w.engine.tasks.remove(d); w.sort_column(0); assert order(w) == "part1 part2 part10"
    a.speed = 5; w.sort_column(3); assert w.engine.tasks[0] is a and not any("↑" in head(c) or "↓" in head(c) for c in range(7))
    b.speed = 9; w.sort_column(3); assert order(w).startswith("part2 part10")    # 再按一次由大到小，沒有速度的都在後面
    for col in (2, 4, 6):
        w.sort_column(col); w.sort_column(col)
    w.sort(); assert order(w) == "part10 part2 part1" and "↑" in head(5)


# ---------- 收合與欄位 ----------
def test_fold_all_in_every_category(w):  # noqa: F811
    ts = [task(x, f"{x[-1]}{i}", str(i)) for x in (A, B) for i in range(3)]
    for t in ts:
        t.state = E.WAIT
    w.engine.tasks = ts; w.show(); w.model.refresh(); w.refresh(); assert len(w.model.rows) == 8 and w.a_fold.isEnabled() and not w.a_unfold.isEnabled()
    w.b_fold.click(); assert len(w.model.rows) == 2 and not w.b_fold.isEnabled() and w.b_unfold.isEnabled() and w.b_fold.isVisible() and w.b_unfold.isVisible()
    w.tree.setCurrentItem(w.tree.topLevelItem(2)); assert w.model.state == E.WAIT and len(w.model.rows) == 2       # 「等待中」也一樣
    w.b_unfold.click(); assert len(w.model.rows) == 8
    w.tree.setCurrentItem(w.tree.topLevelItem(0)); ts[0].state = E.RUN; w.model.refresh(); w.fold_all(True); assert len(w.model.rows) == 2 and not w.b_fold.isEnabled(); w.fold_all(False)   # 正在下載的也一次收合
    w.tree.setCurrentItem(w.tree.topLevelItem(1)); assert w.model.rows == [ts[0]]                                # 只看得到一個時不用分組
    w.tree.setCurrentItem(w.tree.topLevelItem(0)); w.model.search("a"); w.refresh(); assert not w.a_fold.isEnabled() and not w.a_unfold.isEnabled() and not w.b_fold.isVisible()


def test_columns(w):  # noqa: F811
    w.resize(1200, 600); w.show(); w.give_widths({1: 150, 5: 200}); w.hide_columns({5, 6}); assert w.view.isColumnHidden(5) and not w.view.isColumnHidden(4)
    w.save_layout(); assert w.settings.value("columns")[4] == "200" and w.settings.value("columns_hidden") == "5,6"
    w.hide_columns(set()); w.hide_columns({5}); w.load_layout(); assert w.hidden == {5} and w.column_width(5) == 200
    w.hide_columns(set()); w.resize(900, 600); assert w.view.isColumnHidden(6) and not w.view.isColumnHidden(4)           # 太窄時先收狀態
    w.hide_columns({5, 6}); assert not w.view.isColumnHidden(4)
    w.give_widths({4: 150}); w.resize(1200, 600); assert not w.view.isColumnHidden(4) and w.view.columnWidth(4) == 150 and w.view.isColumnHidden(3)      # 視窗窄的時候設定的也有效
    w.reset_columns(); assert not w.hidden and [w.view.columnWidth(c) for c in M.COLUMNS] == [w.WIDTHS[c] for c in M.COLUMNS]
    w.engine.tasks = [task(A)]; w.model.refresh(); w.fit_columns(); assert all(w.view.columnWidth(c) >= 60 for c in M.COLUMNS)


# ---------- 倒數條 ----------
def test_busy_strip(w, monkeypatch):  # noqa: F811
    idle = [0.0]; monkeypatch.setattr(M.system, "idle_seconds", lambda: idle[0]); s = w.busy_strip; w.show()
    t = task(); t.state = E.RUN; w.engine.tasks = [t]; w.on_second(); assert s.isHidden()
    w.settings.setValue("busy_slow", True); w.on_second(); assert s.isVisible() and s.bar.value() == 1000 and "5:00" in s.left.text()
    idle[0] = 150; w.on_second(); assert s.bar.value() == 500 and "2:30" in s.left.text()
    s.pick.setCurrentIndex(s.pick.findData(1)); s.pick.activated.emit(0); assert w.settings.value("busy_minutes", 5, int) == 1 and not w.busy_now and s.bar.value() == 0 and s.isVisible()
    w.settings.setValue("busy_minutes", 7); assert M.away_minutes(w.settings) == 5              # 設定檔被改成不能選的數字
    t.state = E.DONE; idle[0] = 0; w.on_second(); assert s.isVisible() and "待命中" in s.title.text() and "目前沒有檔案在處理" in s.toolTip() and s.height() == 33     # 沒有在下載也看得到
    w.settings.setValue("busy_slow", False); w.on_second(); assert s.isHidden()


def test_busy_strip_appears_right_after_options(w, monkeypatch):  # noqa: F811
    monkeypatch.setattr(M.system, "idle_seconds", lambda: 0.0); w.show(); w.timer.stop(); w.engine.tasks = []; on = [True]

    def ok(d):
        d.busy_slow.setChecked(on[0]); return M.QDialog.Accepted
    monkeypatch.setattr(M.OptionsDialog, "exec", ok)
    w.options(); assert w.busy_strip.isVisible() and "放慢下載" in w.busy_strip.title.text() and w.busy_strip.bar.value() == 1000
    on[0] = False; w.options(); assert not w.busy_strip.isVisible()


# ---------- 共用密碼與長度 ----------
def test_one_password_for_every_link(w, monkeypatch):  # noqa: F811
    asked, answer = [], [M.QMessageBox.No]
    d = w.open_adder(); d.add_pairs([(A, "")]); assert d.share_row.isHidden()
    d.add_pairs([(B, ""), (C, "")]); assert d.share_row.isVisible()
    d.expect([A, B, C]); w.settings.setValue("auto", False); monkeypatch.setattr(M.QMessageBox, "question", lambda *a: asked.append(a[2]) or answer[0])
    w.on_copied("abc"); QApplication.processEvents(); assert len(asked) == 1 and "3 個連結" in asked[0] and not any(p for _, p in d.pairs())    # 選「否」就不填
    answer[0] = M.QMessageBox.Yes; d.expect([A, B, C]); w.on_copied("abc"); QApplication.processEvents(); assert dict(d.pairs()) == {A: "abc", B: "abc", C: "abc"} and d.shared.isChecked() and d.one_pw.text() == "abc"
    d.one_pw.setText("new"); d.share(); assert {p for _, p in d.pairs()} == {"new"}
    new = "https://transfer.it/t/" + "D" * 12; d.add_pairs([(new, "")]); assert dict(d.pairs())[new] == "new"     # 後來加入的也一起填
    d.table.item(0, 1).setText("other"); assert not d.shared.isChecked() and dict(d.pairs())[B] == "new"          # 改了其中一個就分開
    d.shared.setChecked(True); assert d.one_pw.text() == "" and dict(d.pairs())[A] == "other"                       # 填得不一樣時不會自己蓋掉
    d.reject(); assert not d.shared.isChecked() and not d.one_pw.text()


def test_password_length(w):  # noqa: F811
    assert M.copied_password("x" * 128) and not M.copied_password("x" * 129)
    w.settings.setValue("pw_max", 200); w.apply_options(); assert M.copied_password("x" * 200)
    w.settings.setValue("pw_max", 128); w.apply_options()


# ---------- 音效 ----------
def test_noises(w, monkeypatch):  # noqa: F811
    heard = []; monkeypatch.setattr(sound, "play", lambda name, volume: heard.append(name)); full = [False]; monkeypatch.setattr(M.system, "full_screen", lambda: full[0])
    a, b = task(A), task(B); a.state = E.DONE; b.state = E.FAIL; w.engine.tasks = [a, b]; w.heard = None; w.make_noise(); assert not heard      # 開啟時原本就有的
    c = task(C); c.state = E.RUN; w.engine.tasks.append(c); w.make_noise(); c.state = E.DONE; w.make_noise(); assert heard == ["ding"]  # 單一檔案預設是短音
    heard.clear(); w.settings.setValue("snd_file", ""); c.state = E.RUN; w.make_noise(); c.state = E.DONE; w.make_noise(); assert not heard      # 可以改成不播放
    w.settings.setValue("snd_file", "ding"); c.state = E.RUN; w.make_noise(); c.state = E.DONE; w.make_noise(); assert heard == ["ding"]
    w.noise = {"file", "all"}; w.hear(); w.noise = {"all", "fail", "link"}; w.hear(); assert heard == ["ding", "chime", "low"]     # 同時發生只播一個
    full[0] = True; w.noise = {"all"}; w.hear(); assert len(heard) == 3


@pytest.mark.parametrize("wide, channels", [(1, 1), (2, 2), (3, 1), (4, 2)])
def test_wav_files(tmp_path, wide, channels):
    p = tmp_path / "a.wav"
    with wave.open(str(p), "wb") as f:
        f.setnchannels(channels); f.setsampwidth(wide); f.setframerate(8000); f.writeframes(bytes(range(1, 241)) * wide * channels)
    out = wave.open(io.BytesIO(sound.load(str(p), 50))); assert (out.getsampwidth(), out.getnchannels(), out.getnframes()) == (2, channels, 240) and sound.usable(str(p))
    p.write_bytes(b"not a wav"); assert not sound.usable(str(p)) and not sound.usable(str(tmp_path / "gone.wav"))
    assert all(sound.usable(n) for n in sound.TONES) and set(filter(None, sound.EVENTS.values())) <= set(sound.TONES)


# ---------- 不同的解壓縮程式 ----------
@pytest.fixture
def tools(tmp_path, monkeypatch):
    """建立假的程式檔；回傳 use(要有哪些)，會模擬這台電腦找得到它們。"""
    old = []
    monkeypatch.setattr(X, "too_old", lambda p, kind: "7.01" if kind != X.SEVEN and p in old else ""); monkeypatch.setattr(X, "outdated", lambda *a: "")

    def use(*names):
        found = []
        for n in names:
            p = tmp_path / n; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b""); found.append(str(p))
        monkeypatch.setattr(X, "find_tools", lambda: sorted((p for p in found if "UnRAR" not in p or "alone" in p), key=lambda p: "7z" not in p)); return found
    use.old = old
    return use


@pytest.mark.parametrize("have, want", [
    (["7/7z.exe"], "7z.exe 7z.exe 7z.exe"),
    (["W/WinRAR.exe", "W/UnRAR.exe"], "WinRAR.exe - UnRAR.exe"),                            # 只有 WinRAR：7z 不能解
    (["W/WinRAR.exe", "W/UnRAR.exe", "7/7z.exe"], "WinRAR.exe 7z.exe UnRAR.exe"),
    (["W/WinRAR.exe"], "WinRAR.exe - -"),                                                      # 缺少命令列版時，rar 也無法先檢查
    (["alone/UnRAR.exe"], "- - UnRAR.exe"), (["alone/UnRAR.exe", "7/7z.exe"], "7z.exe 7z.exe UnRAR.exe"),
    (["a/7za.exe"], "7za.exe 7za.exe -"), (["a/7za.exe", "7/7z.exe"], "7za.exe 7za.exe 7z.exe")])
def test_which_tool_opens_what(tools, have, want):
    found = tools(*have); plan = X.plan(found[0])
    assert " ".join(Path(v[0]).name if v else "-" for v in (plan["zip"], plan["7z"], plan["rar"])) == want


def test_old_or_removed_tools_are_replaced(tools):
    rar, _, seven = tools("W/WinRAR.exe", "W/UnRAR.exe", "7/7z.exe"); tools.old.append(rar)
    assert all(v[0] == seven for v in X.plan(rar).values()) and all(v[0] == seven for v in X.plan("C:/gone/WinRAR.exe").values())
    tools("W/WinRAR.exe", "W/UnRAR.exe")
    with pytest.raises(X.ExtractError, match="漏洞"):
        X.choose(rar, "a.rar")
    assert [X.format_of(n) for n in ("a.zip", "a.z01", "a.zip.001", "a.7z.001", "a.part1.rar", "a.r00")] == ["zip", "zip", "7z", "7z", "rar", "rar"]


def test_screen_says_what_each_tool_can_do(w, tools, monkeypatch):  # noqa: F811
    monkeypatch.setattr(M.system, "winget", lambda: "winget")
    rar = tools("W/WinRAR.exe", "W/UnRAR.exe")[0]; w.settings.setValue("tool", rar); w.apply_options()
    t = task(A, "a.7z"); z = task(B, "b.zip"); w.engine.tasks = [t, z]; w.refresh()
    assert "1 個檔案（7z）" in w.s_tool.text() and "7-Zip" in w.s_tool.text()       # 還沒下載就先提醒
    o = M.OptionsDialog(w, w.settings, w.vault); assert "不能解 7z" in o.tool_state.text() and not o.b_seven2.isHidden() and not o.b_seven.isHidden()
    W = M.Welcome(w.settings); assert "7z" in W.tool.text() and not W.b_seven.isHidden()
    t.state, t.x, t.x_note = E.DONE, "skip", "tool"; more = []; monkeypatch.setattr(w.engine, "extract", more.extend)
    w.unzip_skipped(); assert not more
    tools("W/WinRAR.exe", "W/UnRAR.exe", "7/7z.exe"); o.installed(); assert o.tool.currentText() == rar and "7z 會改用 7-Zip" in o.tool_state.text() and "百分比" in o.tool_note.text() and o.b_seven2.isHidden()
    w.unzip_skipped(); assert more == [t]
    w.apply_options(); w.refresh(); assert not w.s_tool.text()


# ---------- 解壓縮失敗的原因 ----------
@pytest.mark.parametrize("text, name, kind, words", [
    ("ERROR: Unsupported Method : a.txt", "a.7z", "broken", "更新到最新版"), ("ERROR: Data Error : a.txt", "a.7z", "broken", "內容損壞"),
    ("ERROR: CRC Failed : a.txt", "a.7z", "broken", "內容損壞"), ("a.txt - checksum error", "a.rar", "broken", "內容損壞"),
    ("Cannot open the file as [7z] archive\nUnexpected end of archive", "a.7z", "broken", "不完整"), ("Unexpected end of archive", "a.7z.001", "missing", "分割檔"),
    ("Unexpected end of archive", "a.part2.rar", "missing", "分割檔"), ("ERROR = Missing volume : a.r00", "a.rar", "missing", "分割檔"),
    ("ERROR: Can't allocate required memory!", "a.7z", "broken", "記憶體"), ("Cannot open the file as archive", "a.7z", "broken", "不是有效"),
    ("ERROR: Something new : secret.txt", "a.7z", "broken", "代碼 2：ERROR: Something new"), ("", "a.7z", "broken", "直接開啟")])
def test_failures_say_what_to_do(text, name, kind, words):
    e = X._explain(X.SEVEN, 2, text, name); assert e.kind == kind and words in str(e) and "secret" not in str(e)


def test_narrow_windows_keep_speed_longest(w):  # noqa: F811
    def hidden():
        return [c for c in (4, 5, 6) if w.view.isColumnHidden(c)]
    w.resize(1100, 600); w.show(); assert hidden() == []
    w.give_widths({6: 190}); w.resize(900, 600); assert hidden() == [6]
    w.give_widths({1: 200, 2: 200}); w.resize(870, 600); assert hidden() == [5, 6] and w.view.isColumnHidden(1)
    w.reset_columns(); w.resize(*w.SMALLEST); QApplication.processEvents()
    assert (w.width(), w.height()) == w.SMALLEST and hidden() == [5, 6] and w.view.isColumnHidden(1) and not w.view.isColumnHidden(2)
    assert not w.tree.isVisible() and w.view.columnWidth(0) >= 150 and not w.view.horizontalScrollBar().maximum()
    side = w.wide["side"]; w.save_layout(); assert w.settings.value("columns")[6] == str(side) != "0"      # 收起的分類不會記成寬度 0
    w.give_widths({6: 190}); w.resize(1100, 600); assert hidden() == [] and w.view.columnWidth(6) == 190
