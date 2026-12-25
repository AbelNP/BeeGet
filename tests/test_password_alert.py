"""解壓縮密碼不對：提醒視窗、清單上的紅字，以及還沒下載就先檢查。"""
import hashlib
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PySide6.QtCore import Qt

import engine as E
import extractor as X
import main as M
from test_ui import fill, window  # noqa: F401


def lock_for(password, power=4):
    salt = b"s" * 16
    out = [0] * 8
    for i, b in enumerate(hashlib.pbkdf2_hmac("sha256", password.encode(), salt, (1 << power) + 32)):
        out[i % 8] ^= b
    return power, salt, bytes(out)


def vint(n):
    out = bytearray()
    while n > 127:
        out.append(n & 127 | 128); n >>= 7
    return bytes([*out, n])


def rar_head(password):
    """最小的 RAR5 開頭：檔名沒有加密，內容有密碼。"""
    power, salt, check = lock_for(password)
    record = vint(1) + vint(0) + vint(1) + bytes([power]) + salt + b"i" * 16 + check + hashlib.sha256(check).digest()[:4]
    extra = vint(len(record)) + record
    main, file = vint(1) + vint(0) + vint(0), vint(2) + vint(1) + vint(len(extra)) + b"x" * 20 + extra
    return b"Rar!\x1a\x07\x01\x00" + b"".join(b"CRC4" + vint(len(h)) + h for h in (main, file))


def test_head_is_understood():
    lock = X.rar_lock(rar_head("good"))
    assert X.rar_opens(lock, "good") and not X.rar_opens(lock, "bad")
    assert E.lock_of(E.text_of(lock)) == lock and E.lock_of("-") is E.lock_of("") is E.lock_of("9:zz:1") is None


@pytest.fixture
def bad(window, monkeypatch):  # noqa: F811
    """a、b 兩個 RAR5 都在下載，密碼已經知道不對。"""
    fill(window, "a1 b1")
    window.played = []
    monkeypatch.setattr(window, "hear", lambda: (window.played.append(set(window.noise)), window.noise.clear()))
    monkeypatch.setattr(M.system, "full_screen", lambda: False)
    window.engine.unzip.update(on=True, tool="7z")
    for t in window.engine.tasks:
        t.parts, t.state, t.size, t.done, t.rar = [f"{t.name}.rar"], E.RUN, 10**9, 10**7, E.text_of(lock_for("good"))
        window.vault.archive[t.link] = "bad"
    settle(window)
    return window


def settle(w, sec=5):
    end = time.time() + sec
    while time.time() < end and not all(t.pw_bad for t in w.engine.tasks):
        w.engine.early_passwords(); M.QApplication.processEvents(); time.sleep(0.01)
    for _ in range(5):
        M.QApplication.processEvents()


def test_one_window_for_all_and_one_sound(bad):
    a, b = bad.engine.tasks
    d = bad.pw_box
    assert d.isVisible() and set(d.rows) == {a, b} and "2 個檔案" in d.title.text()
    assert bad.played == [{"fail"}]                              # 兩個檔案只響一次
    assert not d.isModal() and d.windowFlags() & Qt.WindowStaysOnTopHint
    assert a.state == b.state == E.RUN                          # 下載不受影響


def test_list_shows_red_text_and_button(bad):
    a = bad.engine.tasks[0]
    assert a.status == "密碼不對" and M.color_of(a) == "red" and M.remedy(a) == "password" and "下載中" in M.meaning(a)
    a.pw_bad = "none"
    assert a.status == "需要解壓縮密碼"
    a.pw_bad = "ok"
    assert a.status == "下載中" and M.remedy(a) == ""


def test_update_checks_at_once_and_tries_the_same_on_others(bad):
    a, b = bad.engine.tasks
    d = bad.pw_box
    d.rows[a][2].setText("wrong again"); d.ok.click()
    assert "還是不對" in d.rows[a][3].text() and bad.vault.archive[a.link] == "bad" and not bad.vault.unzip     # 不對的不要存
    d.rows[a][2].setText(" good "); d.ok.click()
    assert a.pw_bad == b.pw_bad == "ok" and bad.vault.unzip == {a.id: "good", b.id: "good"} and a.status == "下載中"
    d.done_with([a, b])
    assert not d.isVisible() and not d.rows


def test_cancel_removes_and_can_be_undone(bad):
    a, b = bad.engine.tasks
    bad.pw_box.cancel(a)
    assert bad.engine.tasks == [b] and set(bad.pw_box.rows) == {b} and bad.engine.purge[0][0] is a
    bad.undo()
    assert a in bad.engine.tasks and not bad.engine.purge


def test_later_does_not_ask_again(bad):
    a, b = bad.engine.tasks
    bad.pw_box.reject()
    assert not bad.pw_box.isVisible() and a.status == "密碼不對"        # 清單上仍然看得到
    bad.engine.forget_checks(); settle(bad); bad.on_second()
    assert a.pw_bad == "wrong" and not bad.pw_box.isVisible()
    bad.on_remedy(a, "password")
    for _ in range(5):
        M.QApplication.processEvents()
    assert bad.pw_box.isVisible() and set(bad.pw_box.rows) == {a} and sum("fail" in x for x in bad.played) == 1


def test_waits_for_full_screen_and_other_questions(bad, monkeypatch):
    a, b = bad.engine.tasks
    bad.pw_box.reject()
    for t in (a, b):
        t.pw_told = False
    monkeypatch.setattr(M.system, "full_screen", lambda: True)
    bad.on_bad_password(a); bad.show_passwords()
    assert not bad.pw_box.isVisible()
    monkeypatch.setattr(M.system, "full_screen", lambda: False)
    monkeypatch.setattr(M, "blocker", lambda: bad)
    bad.show_passwords(); assert not bad.pw_box.isVisible()
    monkeypatch.setattr(M, "blocker", lambda: None)
    bad.show_passwords(); assert bad.pw_box.isVisible()


def test_window_does_not_block_power_off_or_exit(bad):
    for t in bad.engine.tasks:
        t.state, t.x, t.pw_bad = E.DONE, "ok", "wrong"
    assert bad.blocking() == ""
    bad.quitting = True; bad.close()
    assert not bad.pw_box.isVisible()


def test_failed_archive_is_extracted_after_update(bad, monkeypatch):
    a, b = bad.engine.tasks
    a.state, a.x, a.x_note = E.DONE, "fail", "解壓密碼錯誤"
    got = []
    monkeypatch.setattr(bad.engine, "extract", got.append)
    bad.pw_box.tidy()
    bad.pw_box.rows[a][2].setText("good"); bad.pw_box.ok.click()
    assert got == [[a]]


def test_known_lock_survives_restart(bad, tmp_path):
    e = bad.engine
    e.state_file = tmp_path / "t.json"; e._save()
    again = E.Engine(tmp_path / "t.json"); again.timer.stop()
    assert [t.rar for t in again.tasks] == [t.rar for t in e.tasks] and all(not t.pw_bad for t in again.tasks)
    again.shutdown()


# ---------- 還沒下載就先抓開頭 ----------
@pytest.mark.parametrize("first, state", [(200, E.WAIT), (509, E.WAIT), (200, E.PAUSE), ("cut", E.WAIT)], ids=["等待中", "一般下載額度用完", "定時", "連線被切斷"])
def test_look_ahead(window, monkeypatch, first, state):  # noqa: F811
    seen, data = [], (rar_head("good") + os.urandom(200_000))

    class Site(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append((self.path, self.headers["Range"]))
            if self.path == "/0" and first == "cut":
                self.close_connection = True
                return self.connection.close()
            if self.path == "/0" and first == 509:
                self.send_response(509); self.send_header("Content-Length", "0"); return self.end_headers()
            body = data[:E.PW_HEAD]
            if self.path == "/0":
                body = E.decryptor([1] * 8, 0).decrypt(body)        # CTR 模式加密和解密相同
            self.send_response(206); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    fill(window, "a1")
    e, t = window.engine, window.engine.tasks[0]
    monkeypatch.setattr(M.system, "full_screen", lambda: False)
    monkeypatch.setattr(e.client, "source", lambda xh, h, tok, route, name: (f"http://127.0.0.1:{srv.server_port}/{route}", route > 0))
    e.unzip.update(on=True, tool="7z")
    t.parts, t.key, t.state, t.size, t.done, e.allowed = ["big.rar"], [1] * 8, state, len(data), 0, False
    t.start_at = time.time() + 9999 if state == E.PAUSE else None
    window.vault.archive[t.link] = "bad"
    settle(window)
    assert t.pw_bad == "wrong" and window.pw_box.isVisible() and t.state == state and t.done == 0
    assert seen[0] == ("/0", f"bytes=0-{E.PW_HEAD - 1}") and len(seen) == (1 if first == 200 else 2)
    srv.shutdown()


def test_look_ahead_gives_up_quietly(window, monkeypatch):  # noqa: F811
    fill(window, "a1")
    e, t, clock = window.engine, window.engine.tasks[0], [1000.0]
    e.unzip.update(on=True, tool="7z")
    t.parts, t.state, t.size, t.done = ["big.rar"], E.WAIT, 10**6, 0
    tries = []
    monkeypatch.setattr(E.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(e, "ask", lambda work, then: (tries.append(1), then(result[0])))
    result = [E.Quota(0)]
    e.early_passwords(); e.early_passwords()
    assert len(tries) == 1 and t.peeks == 0                     # 額度用完：晚一點再試，不算失敗
    clock[0] += 601; result[0] = OSError("連不到")
    for _ in range(10):
        e.early_passwords(); clock[0] += 31
    assert len(tries) == 4 and t.pw_bad == "" and t.state == E.WAIT


def test_look_ahead_skips_what_cannot_be_checked(window, monkeypatch):  # noqa: F811
    fill(window, "a1 b1 c1")
    e, went = window.engine, []
    e.unzip.update(on=True, tool="7z")
    monkeypatch.setattr(e, "_look_ahead", lambda t: went.append(t.name))
    for t, n in zip(e.tasks, ("a.zip", "b.part2.rar", "c.mp4")):
        t.parts, t.state, t.size, t.done = [n], E.WAIT, 10**6, 0
    e.early_passwords()
    assert went == []
