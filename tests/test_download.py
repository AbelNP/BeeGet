"""用本機模擬伺服器測試完整下載流程：續傳、解密、驗證、同名檔案。"""
import io
import json
import os
import re
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from transferit._api import MegaAPI
from transferit._crypto import (CHUNKMAP, ONE_MB, a32_to_b64, b64url_encode, condense_macs,
                                encrypt_attr, encrypt_chunk_and_mac, rand_a32)

import engine as E
import main as M

LINK = "https://transfer.it/t/AAAAAAAAAAAA"
DATA = os.urandom(3 * ONE_MB + 7)


@pytest.fixture
def server():
    ul, macs, enc, pos = rand_a32(6), [], b"", 0
    while pos < len(DATA):
        n = CHUNKMAP.get(pos, ONE_MB)
        c, m = encrypt_chunk_and_mac(DATA[pos:pos + n], ul, pos)
        enc, pos = enc + c, pos + n
        macs.append(m)
    m = condense_macs(macs, ul)
    key = [ul[0] ^ ul[4], ul[1] ^ ul[5], ul[2] ^ m[0] ^ m[1], ul[3] ^ m[2] ^ m[3], ul[4], ul[5], m[0] ^ m[1], m[2] ^ m[3]]
    fk = rand_a32(4)
    nodes = [{"h": "ROOT0000", "p": "", "t": 1, "a": b64url_encode(encrypt_attr({"n": "r"}, fk)), "k": a32_to_b64(fk)},
             {"h": "FILE0000", "p": "ROOT0000", "t": 0, "s": len(DATA), "ts": int(time.time()),
              "a": b64url_encode(encrypt_attr({"n": "檔案.bin"}, key)), "k": a32_to_b64(key)}]
    ranges = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            a = json.loads(self.rfile.read(int(self.headers["Content-Length"])))[0]["a"]
            r = {"xi": {"t": b64url_encode("標題".encode())}, "f": {"f": nodes}}.get(
                a, {"g": f"http://127.0.0.1:{srv.server_port}/file", "s": len(DATA)})
            out = json.dumps([r]).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def do_GET(self):
            if self.path == "/":            # 程式在確認網路通不通
                self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()
                return
            rng = self.headers.get("Range")
            ranges.append(rng)
            start = int(re.search(r"\d+", rng)[0]) if rng else 0
            self.send_response(206 if rng else 200)
            self.send_header("Content-Length", str(len(enc) - start))
            if rng:
                self.send_header("Content-Range", f"bytes {start}-{len(enc) - 1}/{len(enc)}")
            self.end_headers()
            end = len(enc)
            if len(ranges) == 1:            # 第一次故意中斷
                end, self.close_connection = ONE_MB + 5, True
            self.wfile.write(enc[start:end])

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/", ranges
    srv.shutdown()


@pytest.mark.parametrize("naming", ["code", "title", "none"])
def test_title_same_as_an_existing_file(server, tmp_path, monkeypatch, naming):
    """標題就是檔名，而那裡已經有同名檔案（例如用瀏覽器下載過）：不能失敗，也不能動到原檔。"""
    app = M.make_app()
    monkeypatch.setattr(E.Engine, "_pause", lambda self, stop, sec: stop.wait(0.05))
    api = MegaAPI(server[0])
    real = api.req
    monkeypatch.setattr(api, "req", lambda p, **k: {**real(p, **k), "t": b64url_encode("檔案.bin".encode())} if p["a"] == "xi" else real(p, **k))
    e, got = E.Engine(api=api), []
    e.naming = naming
    (tmp_path / "檔案.bin").write_bytes(b"browser"); (tmp_path / "檔案.bin (2)").write_bytes(b"other")
    e.analyzed.connect(lambda tasks, errors: got.append(tasks))
    e.analyze([(LINK, "")], None, str(tmp_path))
    end = time.time() + 20
    while time.time() < end and not (got and got[0][0].state in (E.DONE, E.FAIL)):
        app.processEvents(); time.sleep(0.01)
        if got and not e.tasks:
            e.tasks = got[0]; e.admit(e.tasks, True)
    t = got[0][0]
    assert t.state == E.DONE and t.path.read_bytes() == DATA, t.log
    assert (tmp_path / "檔案.bin").read_bytes() == b"browser" and (tmp_path / "檔案.bin (2)").read_bytes() == b"other"
    e.shutdown()


@pytest.mark.parametrize("existing", [None, b"other content", b"\0" * len(DATA)], ids=["沒有同名檔", "大小不同", "大小相同"])
@pytest.mark.parametrize("naming", ["code", "title", "none"])
def test_download(server, tmp_path, monkeypatch, existing, naming):
    app = M.make_app()
    url, ranges = server
    monkeypatch.setattr(E.Engine, "_pause", lambda self, stop, sec: stop.wait(0.05))
    e = E.Engine(api=MegaAPI(url))
    e.naming = naming

    def wait(cond):
        end = time.time() + 20
        while not cond():
            app.processEvents()
            time.sleep(0.01)
            assert time.time() < end, [t.log for t in e.tasks]
    got = []
    e.analyzed.connect(lambda tasks, errors: got.append((tasks, errors)))
    e.analyze([(LINK, "")], None, str(tmp_path))
    wait(lambda: got)
    tasks, errors = got[0]
    assert not errors
    t = tasks[0]
    first = t.path
    assert (first.parent == tmp_path) is (naming == "none")
    if existing is not None:
        first.parent.mkdir(exist_ok=True)
        first.write_bytes(existing)
        t.look_at_disk()
    e.tasks = tasks
    e.admit(tasks, True)
    wait(lambda: t.state == E.DONE)
    assert t.path.read_bytes() == DATA and not t.part.exists()
    assert ranges[0] is None and ranges[1].startswith("bytes=")     # 有續傳
    if existing is not None:
        assert t.path != first and first.read_bytes() == existing   # 原檔保留
        assert t.path.name == first.name and t.path.parent.name.endswith(" (2)")
    e.shutdown()


@pytest.mark.parametrize("works", [1, 2, None], ids=["改用第二種", "改用第三種", "全部被切斷"])
def test_server_drops_the_connection(tmp_path, monkeypatch, server, works):
    """下載伺服器直接切斷一般的下載：改用網頁的下載方式，續傳也要正確；全部不行才算失敗。"""
    app = M.make_app()
    monkeypatch.setattr(E.Engine, "_pause", lambda self, stop, sec: stop.wait(0.02))
    seen = []

    class Site(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            route = 1 if self.path.startswith("/plain") else 2 if self.path.startswith("/cs/g?") else 0
            seen.append((route, self.path, self.headers.get("Range")))
            if route != works:              # 送出 RST，和真實情況一樣
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                self.connection.close()
                self.close_connection = True
                self.wfile = self.rfile = io.BytesIO()
                return
            rng = self.headers.get("Range")
            start = int(re.search(r"\d+", rng)[0]) if rng else 0
            self.send_response(206 if rng else 200)
            self.send_header("Content-Length", str(len(DATA) - start))
            if rng:
                self.send_header("Content-Range", f"bytes {start}-{len(DATA) - 1}/{len(DATA)}")
            self.end_headers()
            cut = sum(x[0] == works for x in seen) == 1     # 第一次中途斷線，要能續傳
            self.close_connection = True
            self.wfile.write(DATA[start:ONE_MB + 5] if cut else DATA[start:])

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}/"
    api = MegaAPI(server[0])
    real = api.req

    def req(p, **k):
        r = real(p, **k)
        return {**r, "g": base + ("plain" if p.get("pt") else "dl")} if p["a"] == "g" else r
    monkeypatch.setattr(api, "req", req)
    source = E.Client.source
    monkeypatch.setattr(E.Client, "source", lambda self, *a: (source(self, *a)[0].replace(server[0], base), source(self, *a)[1]))
    e, got = E.Engine(api=api), []
    e.max_retry = 2
    e.analyzed.connect(lambda tasks, errors: got.append(tasks))
    e.analyze([(LINK, "")], None, str(tmp_path))
    end = time.time() + 20
    while time.time() < end and not (got and got[0][0].state in (E.DONE, E.FAIL)):
        app.processEvents(); time.sleep(0.01)
        if got and not e.tasks:
            e.tasks = got[0]; e.admit(e.tasks, True)
    t = got[0][0]
    if works is None:
        assert t.state == E.FAIL and {x[0] for x in seen} == {0, 1, 2} and "下載伺服器中斷了連線" in str(t.log), t.log
    else:
        assert t.state == E.DONE and t.path.read_bytes() == DATA, t.log
        good = [x for x in seen if x[0] == works]
        assert len(good) == 2 and good[1][2].startswith("bytes=") and t.route == works
        assert works == 1 or "x=AAAAAAAAAAAA&n=FILE0000&fn=%E6%AA%94" in good[0][1]
    e.shutdown(); srv.shutdown()


@pytest.mark.parametrize("works", [1, 2, None], ids=["改用第二種", "改用第三種", "全部額度用完"])
def test_quota_uses_the_web_page_method(tmp_path, monkeypatch, server, works):
    """一般下載的額度用完：改用瀏覽器的下載方式，續傳也要正確；每一種都用完才等待。"""
    app = M.make_app()
    monkeypatch.setattr(E.Engine, "_pause", lambda self, stop, sec: stop.wait(0.02))
    seen = []

    class Site(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            route = 1 if self.path.startswith("/plain") else 2 if self.path.startswith("/cs/g?") else 0
            seen.append((route, self.path, self.headers.get("Range")))
            if route != works:
                self.send_response(403 if route == 1 and works == 2 else 509)
                self.send_header("X-MEGA-Time-Left", "1500"); self.send_header("Content-Length", "0"); self.end_headers()
                return
            rng = self.headers.get("Range")
            start = int(re.search(r"\d+", rng)[0]) if rng else 0
            self.send_response(206 if rng else 200)
            self.send_header("Content-Length", str(len(DATA) - start))
            if rng:
                self.send_header("Content-Range", f"bytes {start}-{len(DATA) - 1}/{len(DATA)}")
            self.end_headers()
            cut = sum(x[0] == works for x in seen) == 1     # 第一次中途斷線，要能續傳
            self.close_connection = True
            self.wfile.write(DATA[start:ONE_MB + 5] if cut else DATA[start:])

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}/"
    api = MegaAPI(server[0])
    real = api.req

    def req(p, **k):
        r = real(p, **k)
        return {**r, "g": base + ("plain" if p.get("pt") else "dl")} if p["a"] == "g" else r
    monkeypatch.setattr(api, "req", req)
    source = E.Client.source
    monkeypatch.setattr(E.Client, "source", lambda self, *a: (source(self, *a)[0].replace(server[0], base), source(self, *a)[1]))
    e, got = E.Engine(api=api), []
    e.max_retry = 2
    e.analyzed.connect(lambda tasks, errors: got.append(tasks))
    e.analyze([(LINK, "")], None, str(tmp_path))
    end = time.time() + 20
    while time.time() < end and not (got and (got[0][0].state in (E.DONE, E.FAIL) or e.quota_until)):
        app.processEvents(); time.sleep(0.01)
        if got and not e.tasks:
            e.tasks = got[0]; e.admit(e.tasks, True)
    t = got[0][0]
    if works is None:
        assert t.state == E.WAIT and [x[0] for x in seen] == [0, 1, 2] and abs(e.quota_site - time.time() - 1530) < 5, t.log
    else:
        assert t.state == E.DONE and t.path.read_bytes() == DATA and not e.quota_until and "已改用網頁" in str(t.log), t.log
        good = [x for x in seen if x[0] == works]
        assert len(good) == 2 and good[1][2].startswith("bytes=") and t.route == works
        assert works == 1 or "x=AAAAAAAAAAAA&n=FILE0000&fn=%E6%AA%94" in good[0][1]
    e.shutdown(); srv.shutdown()


@pytest.mark.parametrize("already", [False, True], ids=["新下載", "已有同名空檔"])
def test_empty_file_with_wrong_checksum(tmp_path, already):
    """有些舊的上傳工具會給空檔案錯誤的驗證碼。沒有內容可以損壞，不能當成失敗；有內容的檔案仍要驗證。"""
    app = M.make_app()
    e = E.Engine(api=MegaAPI("http://127.0.0.1:9/"))      # 空檔案不需要連線，連不上也能完成
    t = E.Task(LINK, "A" * 12, "FILE0000", [1, 2, 3, 4, 5, 6, 7, 8], 0, str(tmp_path), ["t", "空的.txt"])
    if already:
        t.path.parent.mkdir(); t.path.write_bytes(b""); t.look_at_disk()
    e.tasks = [t]; e.admit(e.tasks, True)
    end = time.time() + 10
    while t.state not in (E.DONE, E.FAIL) and time.time() < end:
        app.processEvents(); time.sleep(0.01)
    assert t.state == E.DONE and t.path.read_bytes() == b"" and not t.part.exists(), t.log
    full = E.Task(LINK, "A" * 12, "FILE0001", t.key, 3, str(tmp_path), ["t", "b.txt"])
    full.part.write_bytes(b"abc")
    assert not e._verify(full, threading.Event(), full.part)
    full.part.write_bytes(b"")                      # 應該有內容，卻是空的
    assert not e._verify(full, threading.Event(), full.part)
    e.shutdown()
