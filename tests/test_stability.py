# -*- coding: utf-8 -*-
"""長時間執行、斷網、喚醒、復原與紀錄檔。每一項都對應一個曾經存在的問題。"""
import json
import logging
import threading
import time

import httpx
import pytest

import client
import engine as E
import extractor
import log
import main as M
import updates
from test_ui import LINK_A, fill, order, pick, window  # noqa: F401


def test_partial_file_survives_undo(window, tmp_path, monkeypatch):
    fill(window, "a1")
    e, t = window.engine, window.engine.tasks[0]
    t.folder = str(tmp_path); t.part.parent.mkdir(); t.part.write_bytes(b"1" * 50)
    window.take_off([t], True); e._tick()
    assert t.part.exists()                          # 可以復原的期間不刪
    window.undo(); e._tick()
    assert t.done == 50 and not e.purge
    monkeypatch.setattr(E, "UNDO_FOR", 0)
    window.take_off([t], True); e._tick()
    assert not t.part.exists()


def test_undo_expires(window):
    fill(window, "a1 b1")
    pick(window, "a1"); window.remove()
    window.undo_until = 0; window.on_second()
    assert not window.removed and not window.a_undo.isEnabled()
    window.undo()
    assert order(window) == "b1"


def test_cancel_after_unlock_keeps_locked_row(window, monkeypatch):
    fill(window, "a1")
    e, link = window.engine, window.engine.tasks[0].link
    e.tasks[0].state = E.DONE
    locked = e.add_locked(link, "x", None, False, None)
    new = E.Task(link, "a" * 12, "new", [0] * 8, 1, "x", ["t", "new"])
    monkeypatch.setattr(window, "accept_tasks", lambda tasks: None)     # 使用者在選檔視窗按取消
    window.unlocking = {link: locked}
    window.on_unlocked([new], [])
    assert locked in e.tasks


def test_history_points_to_extracted_folder(window, tmp_path):
    fill(window, "a1")
    e, t = window.engine, window.engine.tasks[0]
    e.history[t.id] = [t.name, 1, 1, "old.zip"]
    e.x_group = [t]
    e._on_extracted((str(tmp_path), 1))
    assert e.history[t.id][3] == str(tmp_path)


def test_quota_probe_needs_real_download(window, monkeypatch):
    monkeypatch.setattr(E.threading.Thread, "start", lambda self: None)
    e = window.engine
    fill(window, "a1 b1 c1")
    e.free = lambda p: 10**12
    a, b, c = e.tasks
    for t in e.tasks:
        t.state = E.WAIT
    a.exists, a.done = True, a.size                 # 已經存在的檔案不會真的下載
    e.probing = True
    e._fill()
    assert [t for t, _ in e.probe] == [a, b, c]     # 直接開到設定的數量，不是先開一個
    a.state, a.kept = E.DONE, True                  # 結果沒有用到流量，還不能算恢復
    e._fill()
    assert e.probing
    c.done = 10
    e._fill()
    assert not e.probing


def test_late_offline_report_is_ignored(window):
    e = window.engine
    fill(window, "a1")
    t = e.tasks[0]
    t.state, e.allowed = E.RUN, False
    e._on_online()
    e._on_finished(t, t.stop, f"offline:{e.online_at - 5}")
    assert not e.offline and t.state == E.WAIT
    t.state = E.RUN
    e._go_offline = lambda: setattr(e, "offline", True)
    e._on_finished(t, t.stop, f"offline:{e.online_at + 5}")
    assert e.offline


def test_reachable_is_checked_once(monkeypatch):
    calls = []

    def get(*a, **k):
        calls.append(1); time.sleep(0.1)
        raise httpx.ConnectError("x")
    monkeypatch.setattr(client.httpx, "get", get)
    c = client.Client(type("Api", (), {"base": "http://x/"})())
    got = []
    ts = [threading.Thread(target=lambda: got.append(c.reachable())) for _ in range(20)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert got == [False] * 20 and len(calls) == 1


def test_offline_probe_stops_without_waiting_tasks(window, monkeypatch):
    monkeypatch.setattr(E, "NET_WAIT", (0.01,))
    e, asked, back = window.engine, [], threading.Event()
    e.client.reachable = lambda: asked.append(1) or False
    e._online.connect(back.set, M.Qt.DirectConnection)
    e._go_offline()
    assert back.wait(3) and not asked


def test_scheduled_check_has_no_blind_spot(window):
    window.next_check = 0
    window.auto_check()
    assert window.next_check - time.time() < 600


def test_wake_up_reconnects(window):
    e = window.engine
    fill(window, "a1")
    t = e.tasks[0]
    t.state, stop, e.allowed = E.RUN, t.stop, False
    e.wall = time.time() - 100
    e._tick()
    assert t.state == E.WAIT and stop.is_set() and "睡眠" in t.log[-1][1]


def test_recent_messages_survive_restart(tmp_path):
    M.make_app()
    e = E.Engine(tmp_path / "t.json")
    t = E.Task("l", "x", "h", [0] * 8, 1, str(tmp_path), ["b", "n"])
    for i in range(50):
        t.say(f"訊息{i}")
    e.tasks = [t]; e.shutdown(); e.shutdown()       # 重複關閉不能出錯
    for _ in range(3):
        e = E.Engine(tmp_path / "t.json"); e.shutdown()
    texts = [x for _, x in e.tasks[0].log]
    assert "訊息49" in texts and len(texts) <= E.KEEP_LOG + 1 and texts.count("已從上次的清單載入") == 1


def test_old_list_without_log_still_loads(tmp_path):
    M.make_app()
    t = E.Task("l", "x", "h", [0] * 8, 1, str(tmp_path), ["b", "n"])
    (tmp_path / "t.json").write_text(json.dumps([{k: getattr(t, k) for k in ("link", "xh", "handle", "key", "size", "folder", "parts", "state")}]), encoding="utf-8")
    e = E.Engine(tmp_path / "t.json"); e.shutdown()
    assert len(e.tasks) == 1


def test_copied_password_expires(window):
    window.on_copied(LINK_A)
    window.adder.until = time.monotonic() - 1
    window.on_copied("later text")
    assert window.adder.pairs() == [(LINK_A, "")]
    window.adder.reject()


# ---------- 紀錄檔 ----------
@pytest.fixture
def logfile(tmp_path, monkeypatch):
    monkeypatch.setattr(log, "folder", None)
    log.start(tmp_path)
    yield tmp_path / "beeget.log"
    for h in list(log._log.handlers):
        if isinstance(h, logging.FileHandler):
            h.close(); log._log.removeHandler(h)


def test_log_has_no_private_data(logfile):
    for text in (r"C:\Users\王小明\Downloads\機密.zip 找不到", "https://transfer.it/t/AbCdEfGhIjKl bad", "file '機密.zip' in use",
                 r"\\server\share\機密.zip", "/home/user/機密.zip: denied", "transfer.it/t/AbCdEfGhIjKl",
                 r"D:\My Users Folder\機密 檔案.zip: permission denied", r"D:\機密.zip", "C:/My Users/機密.zip", r"\\server\My Share\機密.zip x",
                 "/home/my folder/機密 1.zip: denied"):
        log.event(text)
    try:
        open("/no/機密/path.zip")
    except OSError as e:
        log.error("download", e)
    text = logfile.read_text(encoding="utf-8")
    assert text.count("\n") == 12 and "test_stability.py" in text and "FileNotFoundError" in text
    for secret in ("機密", "王小明", "AbCdEf", "server", "Users", "home"):
        assert secret not in text, secret


def test_unexpected_errors_are_logged(logfile, monkeypatch):
    shown = []
    monkeypatch.setattr(log.sys, "excepthook", None); monkeypatch.setattr(log.threading, "excepthook", None)
    monkeypatch.setattr(log.sys, "stderr", None)    # 打包後的情況
    monkeypatch.setattr(log, "on_crash", lambda: shown.append(1))
    log.catch()
    try:
        raise KeyError("x")
    except KeyError as e:
        log.sys.excepthook(type(e), e, e.__traceback__)
    t = threading.Thread(target=lambda: 1 / 0); t.start(); t.join()
    assert shown == [1] and "KeyError" in log.tail() and "ZeroDivisionError" in log.tail()


def test_prerelease_version():
    assert updates.number("1.2.0-rc1") == (1, 2, 0)


@pytest.mark.parametrize("version, want", [((24, 9), "24.09"), ((25, 0), "25.00"), ((25, 1), ""), ((26, 0), ""), (None, "")])
def test_old_7zip_is_reported(monkeypatch, version, want):
    monkeypatch.setattr(extractor, "file_version", lambda p: version)
    assert extractor.outdated("7z.exe", extractor.SEVEN) == want and extractor.outdated("x", extractor.WINRAR) == ""


# ---------- 解壓縮期間目的地被別的程式建立 ----------
@pytest.mark.parametrize("clash", ["rename", "skip", "overwrite"])
def test_destination_created_while_extracting(tmp_path, clash):
    dest = tmp_path / "報告 (2)"                    # 壓縮檔本來就叫這個名字
    src = tmp_path / "stage"
    for folder, text in ((dest, "ORIGINAL"), (src, "NEW")):
        folder.mkdir(); (folder / "x.txt").write_text(text)

    def place():
        return extractor._place(str(src), dest, clash, tmp_path / "backup", "報告 (2)")
    if clash == "skip":
        with pytest.raises(extractor.ExtractError):
            place()
    else:
        got = place()
        assert got.name == ("報告 (2) (2)" if clash == "rename" else "報告 (2)") and (got / "x.txt").read_text() == "NEW"
    assert (dest / "x.txt").read_text() == ("NEW" if clash == "overwrite" else "ORIGINAL")


# ---------- 清單損壞 ----------
def row(i, **extra):
    return {"link": "l", "xh": "x", "handle": str(i), "key": [0] * 8, "size": 1, "folder": "x", "parts": ["b", f"檔案{i}"], "state": E.PAUSE, **extra}


BAD_ROWS = [{"bogus": 1}, "text", None, row(9, size=-1), row(9, size="1"), row(9, parts=[]), row(9, parts=["..", "x"]), row(9, parts=["a/b"]),
            row(9, key=[1]), row(9, state="?"), row(9, log=[1])]


@pytest.mark.parametrize("bad", BAD_ROWS)
def test_one_bad_entry_does_not_lose_the_rest(tmp_path, bad):
    M.make_app()
    f = tmp_path / "tasks.json"
    f.write_text(json.dumps([row(1), row(2), bad, row(4)]), encoding="utf-8")
    e = E.Engine(f); e.shutdown()
    assert [t.handle for t in e.tasks] == ["1", "2", "4"] and "1 筆" in e.load_problem
    assert len(json.loads(f.read_text(encoding="utf-8"))) == 3 and len(list(tmp_path.glob("tasks.bad-*.json"))) == 1


def test_broken_list_uses_backup(tmp_path):
    M.make_app()
    f = tmp_path / "tasks.json"
    f.write_text(json.dumps([row(1), row(2)]), encoding="utf-8")
    e = E.Engine(f); e.shutdown()                   # 正常開啟一次就會有備份
    assert not e.load_problem
    f.write_bytes(b"\0" * 200)                      # 斷電後常見的損壞
    e = E.Engine(f); e.shutdown()
    assert len(e.tasks) == 2 and "備份" in e.load_problem
    f.unlink()                                      # 使用者自己刪除：從空的清單開始
    e = E.Engine(f); e.shutdown()
    assert not e.tasks and not e.load_problem


def test_locked_list_is_retried(tmp_path, monkeypatch):
    M.make_app()
    f = tmp_path / "tasks.json"
    f.write_text(json.dumps([row(1)]), encoding="utf-8")
    real, tries = E.Engine._read_list, []

    def flaky(self, path):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError(13, "locked")
        return real(self, path)
    monkeypatch.setattr(E.Engine, "_read_list", flaky)
    e = E.Engine(f); e.shutdown()
    assert len(e.tasks) == 1 and not e.load_problem


# ---------- 等待時間 ----------
@pytest.mark.parametrize("value, low, high", [("600", 600, 600), ("0", 10, 10), ("999999", 3600, 3600), (None, 60, 60), ("junk", 60, 60), ("-5", 60, 60),
                                              ("Wed, 21 Oct 2015 07:28:00 GMT", 10, 10)])
def test_retry_after(value, low, high):
    assert low <= E.retry_after(value) <= high


def test_unreasonable_quota_time_is_capped(window):
    fill(window, "a1")
    window.engine._hold_for_quota(window.engine.tasks[0], 10**12)
    assert window.engine.quota_until < time.time() + 86400 + 60


def test_quota_wait_survives_restart(window, tmp_path):
    fill(window, "a1")
    window.engine._hold_for_quota(window.engine.tasks[0], 1800)
    window.on_second()
    again = M.MainWindow(E.Engine(), window.settings)
    again.timer.stop(); again.engine.timer.stop()
    assert abs(again.engine.quota_until - window.engine.quota_until) < 1
    again.quitting = True; again.close()


def test_too_many_requests_is_not_a_failure(window):
    fill(window, "a1 b1")
    e = window.engine
    for t in e.tasks:
        t.state = E.WAIT
    e.tasks[0].state = E.RUN
    e._on_finished(e.tasks[0], e.tasks[0].stop, "busy:600")
    assert {t.note for t in e.tasks} == {"等待重試"} and all(t.state == E.WAIT for t in e.tasks)
    window.on_second()
    assert "放慢" in window.s_quota.text()


# ---------- 其他 ----------
def test_strange_handles_are_ignored():
    good = {"h": "AbCd_-12", "t": 0, "s": 1, "k": [1] * 8, "name": "ok", "p": "", "ts": 1}
    rows = [good, {**good, "h": "../../evil"}, {**good, "h": "a:b"}, {**good, "h": "x", "k": ["1"] * 8}, {**good, "h": "y", "k": [2**32] * 8}]
    api = type("Api", (), {"fetch_transfer": lambda self, xh, password=None: (rows, None)})()
    files, _ = client.Client(api).files("x")
    assert [f["handle"] for f in files] == ["AbCd_-12"]


def test_pause_at_the_last_moment_still_counts(window):
    fill(window, "a1")
    e, t = window.engine, window.engine.tasks[0]
    t.state, e.allowed = E.RUN, False
    e.pause([t])                                    # 檔案剛改好名稱，完成的通知還沒送到
    e._on_finished(t, t.stop, E.DONE)
    assert t.state == E.DONE and not t.held
    e._on_finished(t, threading.Event(), E.FAIL)    # 過期的通知不影響
    assert t.state == E.DONE


def test_password_save_failure_is_reported(tmp_path, monkeypatch):
    import vault
    v = vault.Vault(tmp_path / "p.dat")
    told = []
    v.on_fail = lambda: told.append(1)
    monkeypatch.setattr(vault, "protect", lambda b: b)
    v.archive["a"] = "secret"
    assert v.save() and not told
    monkeypatch.setattr(vault.os, "replace", lambda a, b: (_ for _ in ()).throw(PermissionError(13, "x")))
    assert not v.save() and told
    v.common = ["keep"]
    v.forget()                                      # 存不進去也不能留下舊密碼
    assert not (tmp_path / "p.dat").exists()


def test_missing_files_are_told_apart(window, tmp_path, monkeypatch):
    fill(window, "a1 b1")
    e, (a, b) = window.engine, window.engine.tasks
    e.tasks = []
    (tmp_path / "in").mkdir()
    e.history = {a.id: ["a1", 1, 1, str(tmp_path / "in")], b.id: ["b1", 1, 1, str(tmp_path / "gone")]}
    assert window.still_there(a) and not window.still_there(b)
    seen = []

    def choose(box):
        seen.append((box.text(), box.informativeText(), [x.text() for x in box.buttons()]))
        box.clickedButton = lambda: next(x for x in box.buttons() if x.text() == "只下載找不到的")
    monkeypatch.setattr(M.QMessageBox, "exec", choose)
    assert window.duplicates([a, b]) == [b]
    assert "其中 1 個" in seen[0][0] and "b1（找不到檔案）" in seen[0][1]


def test_log_keeps_ordinary_text():
    for text in ("timeout 5/10 done", "extract failed: password", "quota used up, wait 1800s", "HTTP 503"):
        assert log.clean(text) == text


# ---------- 睡眠、限速、自動移除 ----------
def test_saves_before_sleep(window, tmp_path):
    e = window.engine
    e.state_file = tmp_path / "t.json"
    fill(window, "a1"); e.tasks[0].state = E.DONE
    window.settings.setValue("off_action", "sleep")
    seen = []
    window.power_off = lambda action: seen.append((action, e.state_file.exists())) or True
    window.countdown_off(0)
    assert seen == [("sleep", True)] and not window.quitting


def test_unsupported_action_falls_back(window, monkeypatch):
    window.settings.setValue("off_action", "hibernate")
    assert window.action == "hibernate"
    monkeypatch.setattr(M.system, "allowed", lambda a: a != "hibernate")
    assert window.action == "shutdown"
    assert M.OptionsDialog(window, window.settings, window.vault).off_action.currentData() == "shutdown"


@pytest.mark.parametrize("limit, text", [(0.1, "0.1"), (0.3, "0.3"), (5.0, "5"), (2.5, "2.5"), (10.0, "10")])
def test_slow_limit_is_shown_exactly(window, limit, text):
    s = window.settings
    s.setValue("slow", True); s.setValue("slow_limit", limit); s.setValue("s_start", "00:00"); s.setValue("s_end", "00:00")
    window.on_second()
    assert f"上限 {text} MB/s" in window.s_sched.text()


def test_link_is_cleared_as_a_whole(window, monkeypatch):
    monkeypatch.setattr(M, "CLEAR_AFTER", 0)
    window.settings.setValue("clear_done", True)
    fill(window, "a1 a2 b1")
    a1, a2, b1 = window.engine.tasks
    a1.state = b1.state = E.DONE
    window.clear_finished()
    assert order(window) == "a1 a2"                 # a2 還沒好，a1 先留著
    a2.state = E.DONE
    window.clear_finished()
    assert order(window) == ""


def test_cleared_count_does_not_leak(window):
    window.cleared, window.was_active = 3, True
    window.engine.tasks = []                        # 最後一個任務被手動移除
    window.check_finished()
    assert window.cleared == 0


def test_same_name_is_checked_again_after_changing_folder(window, tmp_path, monkeypatch):
    from test_ui import named
    one, two = tmp_path / "1", tmp_path / "2"
    one.mkdir(); two.mkdir()
    window.engine.tasks = [named("a", "會議", "x.zip", True, str(two))]
    new = [named("b", "會議", "x.zip", True, str(one))]
    answers = iter([(100, 100, ""), (0, 0, "")])
    monkeypatch.setattr(window, "shortage", lambda tasks: next(answers, (100, 100, "")) if len(tasks) == 1 else (0, 0, ""))

    def choose(box):
        window.shortage = lambda tasks: (0, 0, "")
        box.clickedButton = lambda: next(x for x in box.buttons() if x.text() == "換資料夾…")
    monkeypatch.setattr(M.QMessageBox, "exec", choose)
    monkeypatch.setattr(M.QFileDialog, "getExistingDirectory", lambda *a: str(two))
    got = window.check_space(new)
    assert got[0].folder == str(two) and got[0].path != window.engine.tasks[0].path


def test_connection_reference_is_released(window, monkeypatch, tmp_path):
    """下載失敗或取消後，不能留著已經關閉的連線。"""
    fill(window, "a1")
    e, t = window.engine, window.engine.tasks[0]
    t.folder = str(tmp_path); t.part.parent.mkdir()

    class Reply:
        status_code, headers = 200, {}
        extensions = {"network_stream": type("S", (), {"get_extra_info": lambda self, k: "socket"})()}
        __enter__ = lambda self: self
        __exit__ = lambda self, *a: None
        raise_for_status = lambda self: None

        def iter_raw(self, n):
            assert t.sock == "socket"
            raise httpx.ReadError("x")
            yield
    monkeypatch.setattr(e.client, "url", lambda *a: "http://x")
    monkeypatch.setattr(e.http, "stream", lambda *a, **k: Reply())
    with pytest.raises(httpx.ReadError):
        e._fetch(t, threading.Event())
    assert t.sock is None


def test_new_connections_after_wake(window):
    e = window.engine
    old, calls = e.http, []
    e.client.renew = lambda: calls.append(1)
    e._wake_up()
    assert e.http is not old and not e.http.is_closed and calls == [1]


def test_client_renew():
    from client import Client
    c = Client()
    old = c.api
    c.renew()
    assert c.api is not old
    fake = object()
    c = Client(fake)
    c.renew()
    assert c.api is fake


# ---------- 解壓縮強度與休息 ----------
@pytest.mark.parametrize("cores, quiet, normal", [(1, 1, 1), (2, 1, 1), (8, 2, 4), (24, 6, 12), (256, 64, 64), (None, 1, 1)])
def test_extraction_threads(monkeypatch, cores, quiet, normal):
    monkeypatch.setattr(extractor.os, "cpu_count", lambda: cores)
    assert [extractor.threads(x) for x in ("quiet", "normal", "full")] == [quiet, normal, 0]
    assert extractor._limit(extractor.SEVEN, "quiet") == [f"-mmt={quiet}"]
    assert extractor._limit(extractor.WINRAR, "normal") == extractor._limit(extractor.RAR, "normal") == [f"-mt{normal}"]
    assert extractor._limit(extractor.SEVEN, "full") == []


def zips(window, names):
    fill(window, names)
    for t in window.engine.tasks:
        t.parts[-1] += ".zip"; t.state, t.x = E.DONE, "wait"
    return window.engine.tasks


@pytest.fixture
def jobs(window, monkeypatch):
    """不真的解壓縮，只記錄開始了哪些，由測試決定什麼時候完成。"""
    begun = []
    monkeypatch.setattr(window.engine, "_x_work", lambda g, args: begun.append(g[0].id))
    monkeypatch.setattr(window.engine, "_discard", lambda g: None)
    return begun


def test_rest_between_archives(window, jobs, monkeypatch):
    e = window.engine
    window.settings.setValue("x_rest", "3"); window.settings.setValue("x_level", "quiet"); window.apply_options()
    assert e.unzip["rest"] == 3 and e.unzip["level"] == "quiet"
    a, b = zips(window, "a1 b1")
    e._extract_next(); e.x_thread.join()
    e._on_extracted(("x", 1))
    assert a.x == "ok" and b.x == "wait" and not e.x_group and 170 < e.rest_until() - time.time() <= 180
    window.on_second()
    assert "硬碟休息到" in window.s_rest.text() and e.keep_awake      # 休息時電腦不能睡著
    now = time.time()
    monkeypatch.setattr(E.time, "time", lambda: now + 181)
    e._extract_next(); e.x_thread.join()
    assert b.x == "run" and jobs == [a.id, b.id]
    window.on_second()
    assert not window.s_rest.text()


def test_rest_can_be_skipped_or_turned_off(window, jobs):
    e = window.engine
    a, b, c = zips(window, "a1 b1 c1")
    e.unzip["rest"] = 5
    e.x_ended = time.time()
    e._extract_next()
    assert not e.x_group
    e.skip_rest(); e.x_thread.join()
    assert a.x == "run"
    e._on_extracted(("x", 1))
    assert not e.x_group
    e.unzip["rest"] = 0                             # 改成不休息，立即生效
    e._extract_next(); e.x_thread.join()
    assert b.x == "run"
    e.x_ended = time.time() + 9999                  # 時鐘往回調，不能一直等
    e.unzip["rest"] = 5
    assert e.rest_until() == 0


def test_quick_failure_needs_no_rest(window, jobs):
    e = window.engine
    a, b = zips(window, "a1 b1")
    e.unzip["rest"] = 5
    e._extract_next(); e.x_thread.join()
    e._on_extracted(extractor.ExtractError("password", "x"))
    assert a.x == "fail" and b.x == "run"


def test_rest_option_is_remembered(window):
    window.settings.setValue("x_rest", "5"); window.settings.setValue("x_level", "full")
    d = M.OptionsDialog(window, window.settings, window.vault)
    assert d.rest.currentText() == "休息 5 分鐘" and d.level.currentData() == "full"
    d.rest.setCurrentIndex(1); d.save()
    assert window.settings.value("x_rest", 0, int) == 1


# ---------- 統計 ----------
def test_daily_totals(tmp_path):
    e = E.Engine(tmp_path / "tasks.json")
    today = E.date.today()
    e.stats = {f"{today}": [1, 100], "2020-01-02": [5, 5000], f"{today:%Y-%m}-00": [2, 200]}
    e.count(50)
    assert e.totals() == [(2, 150), (4, 350), (9, 5350)]
    e.shutdown()
    again = E.Engine(tmp_path / "tasks.json")       # 「-00」不是真的日期，讀取時視為損壞，改用下載紀錄計算
    assert again.totals() == [(0, 0)] * 3
    again.count(7); again.shutdown()
    last = E.Engine(tmp_path / "tasks.json")
    assert last.totals()[2] == (1, 7)
    last.shutdown()


@pytest.mark.parametrize("bad", [None, "{壞", "[]", '{"2026-01-01": 5}', '{"2026-01-01": ["x", 1]}'])
def test_totals_come_from_history_when_missing(tmp_path, bad):
    when = int(time.time())
    (tmp_path / "history.json").write_text(json.dumps({"a:b": ["x", 100, when, "p"], "a:c": ["y", 50, when], "a:d": ["z", 1, 10**30]}), encoding="utf-8")
    if bad is not None:
        (tmp_path / "stats.json").write_text(bad, encoding="utf-8")
    e = E.Engine(tmp_path / "tasks.json")
    assert e.totals()[0] == (2, 150) and (tmp_path / "stats.json").exists()
    e.history.clear(); e.save_history(); e.shutdown()
    e = E.Engine(tmp_path / "tasks.json")           # 清除紀錄後，統計仍保留
    assert e.totals()[2] == (2, 150)
    e.shutdown()


def test_only_real_downloads_are_counted(window):
    fill(window, "a1 b1")
    e = window.engine
    a, b = e.tasks
    b.kept = True                                   # 沿用原本就有的檔案
    for t in (a, b):
        t.state, t.stop = E.RUN, threading.Event()
        e._on_finished(t, t.stop, E.DONE)
    assert e.totals()[0] == (1, 100)


def test_history_shows_totals(window):
    window.engine.stats = {f"{E.date.today()}": [3, 2 * E.GB]}
    d = M.HistoryDialog(window, window.engine)
    d.show(); d.grab()
    assert [x.text() for x in d.numbers] == ["2.00 GB"] * 3 + ["—"] * 2
    assert "3 個檔案，2.00 GB" in d.chart.tip(29) and "0 個檔案" in d.chart.tip(0)
    window.engine.stats = {}
    M.HistoryDialog(window, window.engine).chart.grab()     # 沒有資料也要能畫


# ---------- 清單檔被鎖住 ----------
def test_locked_list_is_never_overwritten(tmp_path, monkeypatch):
    make = lambda n: E.Task("https://transfer.it/t/" + n * 12, n * 12, "h", [0] * 8, 1, "x", ["t", n])
    e = E.Engine(tmp_path / "tasks.json"); e.tasks = [make("a"), make("b")]; e.shutdown()
    before = (tmp_path / "tasks.json").read_text(encoding="utf-8")
    real, locked = E.Engine._read_list, [True]

    def read(self, path):
        if locked[0]:
            raise PermissionError(13, "locked")
        return real(self, path)
    monkeypatch.setattr(E.Engine, "_read_list", read); monkeypatch.setattr(E.time, "sleep", lambda s: None)
    e = E.Engine(tmp_path / "tasks.json")
    assert not e.tasks and "占用" in e.load_problem and not list(tmp_path.glob("*.bad-*"))
    e.tasks = [make("b"), make("c")]
    e._save()
    assert (tmp_path / "tasks.json").read_text(encoding="utf-8") == before
    locked[0] = False
    e._save()
    assert [t.name for t in e.tasks] == ["a", "b", "c"]
    e.shutdown()
    again = E.Engine(tmp_path / "tasks.json"); assert len(again.tasks) == 3; again.shutdown()


def test_locked_then_found_broken(tmp_path, monkeypatch):
    f = tmp_path / "tasks.json"; f.write_text("壞", encoding="utf-8")
    e = E.Engine(None); e.state_file = f; e.unread.add("tasks")
    monkeypatch.setattr(E.store, "set_aside", lambda p: (_ for _ in ()).throw(OSError("x")))
    e._save(); assert f.read_text(encoding="utf-8") == "壞"            # 留不住原檔時不能覆蓋
    monkeypatch.undo()
    e._save(); assert f.read_text(encoding="utf-8") == "[]" and list(tmp_path.glob("*.bad-*"))
    e.state_file = None; e.shutdown()


def test_cancelled_queued_analysis_is_discarded(window):
    e = window.engine
    got = []
    e.analyzed.connect(lambda tasks, errors: got.append((tasks, errors)))
    e._scan += 1
    e._analysis_ready.emit(e._scan, ["old"], [])
    e.cancel_analyze()
    e._scan += 1
    e._analysis_ready.emit(e._scan, ["new"], [])
    M.QApplication.processEvents()
    assert got == [(["new"], [])]


def test_initial_corrupt_list_preserved_if_copy_fails(tmp_path, monkeypatch):
    f = tmp_path / "tasks.json"
    f.write_text("壞", encoding="utf-8")
    copy2 = E.shutil.copy2
    monkeypatch.setattr(E.shutil, "copy2", lambda *a: (_ for _ in ()).throw(OSError("copy failed")))
    e = E.Engine(f)
    assert "tasks" in e.unread and e._save() is False
    assert f.read_text(encoding="utf-8") == "壞"
    monkeypatch.setattr(E.shutil, "copy2", copy2)
    assert e._save() is True and f.read_text(encoding="utf-8") == "[]"
    assert list(tmp_path.glob("tasks.bad-*.json"))
    e.shutdown()


@pytest.mark.parametrize("bad_time", [float("nan"), float("inf"), 10**40, -1])
def test_invalid_task_timestamp_does_not_break_list(tmp_path, bad_time):
    t = E.Task("https://transfer.it/t/" + "a" * 12, "a" * 12, "h", [0] * 8, 1, str(tmp_path), ["t", "x"])
    valid = {k: getattr(t, k) for k in E.Task.SAVED}
    f = tmp_path / "tasks.json"
    f.write_text(json.dumps([dict(valid, expiry=bad_time), valid]), encoding="utf-8")
    e = E.Engine(f)
    assert len(e.tasks) == 2 and all(t.expiry is None for t in e.tasks) and not e.load_problem      # 只清掉壞的日期
    e.shutdown()


def test_no_power_action_when_save_fails(window, monkeypatch):
    fill(window, "a1")
    window.engine.tasks[0].state = E.DONE
    actions, notices = [], []
    monkeypatch.setattr(window, "save_all", lambda: False)
    monkeypatch.setattr(window, "power_off", lambda action: actions.append(action) or True)
    monkeypatch.setattr(window, "notice", lambda *args: notices.append(args))
    window.countdown_off(0)
    assert not actions and notices and not window.quitting


def test_quota_is_tried_soon(window, monkeypatch):
    """不能一等就是半小時：先等一分鐘用一個檔案試，不行再越等越久。"""
    e, now = window.engine, [1e9]
    monkeypatch.setattr(E.time, "time", lambda: now[0])
    fill(window, "a1 b1")
    a, b = e.tasks
    waits = []
    for _ in range(6):
        e._hold_for_quota(a, E.QUOTA_WAIT)
        first = e.quota_until
        e._hold_for_quota(b, E.QUOTA_WAIT)              # 同時遇到的只算一次
        assert e.quota_until == first
        waits.append(round(first - now[0]))
        now[0] = first + 1
    assert waits == [60, 120, 300, 600, 1800, 1800]
    e.quota_tries = 0
    e._hold_for_quota(a, 7200)                          # 網站說要等很久，也提早試
    assert round(e.quota_until - now[0]) == 60 and "網站說" in e.quota_text()
    now[0] += 61
    b.state, b.sock, e.quota_tries = E.RUN, object(), 9     # 別的檔案還在下載，最多等兩分鐘
    e._hold_for_quota(a, E.QUOTA_WAIT)
    e.allowed = True
    e._fill()
    b.sock, text = None, e.quota_text()
    assert round(e.quota_until - now[0]) == 120 and "同時下載" in text


def test_retry_now_starts_all(window, monkeypatch):
    """按「立即重試」要馬上開始到設定的數量，不是只開一個。"""
    monkeypatch.setattr(E.threading.Thread, "start", lambda self: None)
    e = window.engine
    fill(window, "a1 b1 c1 d1")
    e.free, e.jobs = lambda p: 10**12, 3
    for t in e.tasks:
        t.state = E.WAIT
    e._hold_for_quota(e.tasks[0], E.QUOTA_WAIT)
    e._fill()
    assert not any(t.state == E.RUN for t in e.tasks)
    e.retry_quota()
    assert sum(t.state == E.RUN for t in e.tasks) == 3


def test_start_button_ends_quota_wait(window, monkeypatch):
    """等待額度時「開始」要能按，按了馬上再試。"""
    monkeypatch.setattr(E.threading.Thread, "start", lambda self: None)
    e = window.engine
    fill(window, "a1 b1 c1 d1")
    e.free, e.jobs = lambda p: 10**12, 3
    for t in e.tasks:
        t.state = E.WAIT
    e._hold_for_quota(e.tasks[0], 1800)
    e._fill()
    window.view.clearSelection()
    window.on_changed() if hasattr(window, "on_changed") else window.on_second()
    assert window.a_start.isEnabled()
    window.a_start.trigger()
    assert sum(t.state == E.RUN for t in e.tasks) == 3 and not e.quota_until
