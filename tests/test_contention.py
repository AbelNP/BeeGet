"""大量讀寫硬碟的工作（驗證、解壓縮、清理）要輪流做，不要互相搶。

用假的下載、驗證和解壓縮，只記錄每項工作何時開始、何時結束，再看有沒有重疊。
檔案放在 disk1、disk2 兩個資料夾，當成兩顆硬碟。
"""
import threading
import time
from pathlib import Path

import pytest

import engine as E
import extractor as X
import main as M

SLOW = 0.4


class Rig:
    def __init__(self, tmp_path, monkeypatch):
        self.app = M.make_app()
        self.log, self.lock, self.tmp = [], threading.Lock(), tmp_path
        self.e = e = E.Engine()
        e.timer.setInterval(20)
        e.jobs, e.reserve = 3, 0
        e.unzip.update(on=True, tool="7z")
        monkeypatch.setattr(E.Engine, "drive", staticmethod(lambda p: next((x for x in Path(p).parts if x.startswith("disk")), "")))
        monkeypatch.setattr(E.Engine, "_fetch", self.fetch)
        monkeypatch.setattr(E, "verify", self.verify)
        monkeypatch.setattr(X, "extract", self.extract)
        monkeypatch.setattr(X, "mark_from_web", lambda *a, **k: None)
        self.slow = {}

    def job(self, kind, name, disk, stop=lambda: None):
        row = [kind, name, disk, time.monotonic(), None]
        with self.lock:
            self.log.append(row)
        try:
            end = time.monotonic() + self.slow.get(name, self.slow.get(kind, SLOW))
            while time.monotonic() < end:
                stop()
                time.sleep(0.01)
        finally:
            row[4] = time.monotonic()

    def fetch(self, t, stop):
        if E.size_of(t.part) == t.size:
            t.done = t.size
            return

        def check():
            if stop.is_set():
                raise E.Stopped
        self.job("下載", t.name, E.Engine.drive(t.folder), check)
        Path(t.part).write_bytes(b"x" * t.size)
        t.done = t.size

    def verify(self, f, key, check=lambda: None):
        name = Path(f.name).name.split(".zip")[0].split(".bin")[0]
        self.job("驗證", name, E.Engine.drive(f.name), check)
        if self.slow.get("壞掉") == name:
            raise OSError("讀取失敗")
        return True

    def extract(self, tool, volumes, parent, passwords, clash, stop, *a, **k):
        def check():
            if stop.is_set():
                raise X.Cancelled
        self.job("解壓縮", Path(volumes[0]).stem, E.Engine.drive(parent), check)
        return str(parent), len(volumes)

    def add(self, name, disk="disk1", ready=False, state=E.WAIT):
        """ready：已經下載好，只差驗證。"""
        n = len(self.e.tasks)
        t = E.Task(f"https://transfer.it/t/{n:012d}", f"{n:012d}", f"H{n}", [0] * 8, 64, str(self.tmp / disk), [name], state=state)
        Path(t.folder).mkdir(exist_ok=True)
        if ready:
            Path(t.part).write_bytes(b"x" * 64)
            t.done = 64
        if state == E.DONE:
            t.path.write_bytes(b"x" * 64)
            t.done = 64
        self.e.tasks.append(t)
        return t

    def run(self, until, limit=15):
        end = time.monotonic() + limit
        while not until() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        assert until(), [(t.name, t.state, t.note, t.x) for t in self.e.tasks]

    def finished(self):
        return all(t.state == E.DONE and t.x in ("", "ok") for t in self.e.tasks)

    def clashes(self, *kinds, same_disk=True):
        rows = [r for r in self.log if r[0] in kinds]
        return [(a[:2], b[:2]) for i, a in enumerate(rows) for b in rows[i + 1:]
                if (a[2] == b[2]) is same_disk and a[3] < (b[4] or 9e9) and b[3] < (a[4] or 9e9)]


@pytest.fixture
def rig(tmp_path, monkeypatch):
    X.pause.clear()
    r = Rig(tmp_path, monkeypatch)
    yield r
    X.pause.clear()
    r.e.shutdown()


# ---------- 要輪流 ----------
def test_01_verify_and_extract_take_turns(rig):
    zipped = rig.add("a.zip", state=E.DONE)
    rig.add("b.bin", ready=True)
    rig.e.extract([zipped]); rig.e._fill()
    rig.run(rig.finished)
    assert not rig.clashes("驗證", "解壓縮")


def test_02_only_one_verify_at_a_time(rig):
    for n in "abc":
        rig.add(f"{n}.bin", ready=True)
    rig.e._fill()
    rig.run(rig.finished)
    assert not rig.clashes("驗證")


def test_03_verify_does_not_use_a_download_slot(rig):
    rig.e.jobs = 1
    rig.add("a.bin", ready=True); rig.add("b.bin")
    rig.e._fill()
    rig.run(rig.finished)
    start = {r[0]: r[3] for r in rig.log if r[1] in ("a", "b.bin")}
    done = next(r[4] for r in rig.log if r[:2] == ["驗證", "a"])
    assert start["下載"] < done                         # 驗證還沒做完，下一個就已經開始下載


def test_04_verify_goes_before_the_next_extraction(rig):
    first, second = rig.add("a.zip", state=E.DONE), rig.add("c.zip", state=E.DONE)
    rig.add("b.bin", ready=True)
    rig.e.extract([first]); rig.e.extract([second]); rig.e._fill()
    rig.run(rig.finished)
    assert [r[1] for r in sorted((r for r in rig.log if r[0] != "下載"), key=lambda r: r[3])] in (["a", "b", "c"], ["b", "a", "c"])


def test_05_cleanup_at_startup_goes_before_extraction(rig, monkeypatch):
    zipped = rig.add("a.zip", state=E.DONE)
    monkeypatch.setattr(X, "unfinished", lambda: [rig.tmp / "disk1" / ".解壓縮中-1234abcd"])
    monkeypatch.setattr(X, "sweep", lambda paths: rig.job("清理", "", "disk1") or 1)
    rig.e.sweep_stages()
    rig.e.extract([zipped])
    rig.run(rig.finished)
    assert not rig.clashes("清理", "解壓縮")


# ---------- 不應該互相等 ----------
def test_06_different_disks_work_at_the_same_time(rig):
    zipped = rig.add("a.zip", "disk1", state=E.DONE)
    rig.add("b.bin", "disk2", ready=True)
    rig.e.extract([zipped]); rig.e._fill()
    rig.run(rig.finished)
    assert rig.clashes("驗證", "解壓縮", same_disk=False)


def test_07_verify_pauses_while_the_pc_is_used(rig):
    """有人在用電腦時，驗證也停住；離開後從原處繼續，不會從頭來。"""
    b = rig.add("b.bin", ready=True)
    rig.e._fill()
    rig.run(lambda: b.note == "驗證中")
    X.pause.set()
    rig.run(lambda: b.note == "驗證暫停")
    time.sleep(SLOW * 2)
    assert b.state == E.RUN
    X.pause.clear()
    rig.run(rig.finished)
    assert len([r for r in rig.log if r[0] == "驗證"]) == 1


# ---------- 等待時不能卡住 ----------
def test_08_pause_while_waiting_for_the_disk(rig):
    rig.slow["解壓縮"] = 3
    zipped, b = rig.add("a.zip", state=E.DONE), rig.add("b.bin", ready=True)
    rig.e.extract([zipped]); rig.e._fill()
    rig.run(lambda: b.state == E.RUN)
    rig.e.pause([b])
    begin = time.monotonic()
    rig.run(lambda: not b.busy, 2)
    assert b.state == E.PAUSE and time.monotonic() - begin < 1


def test_09_exit_while_waiting_for_the_disk(rig):
    rig.slow["解壓縮"] = rig.slow["驗證"] = 8
    zipped = rig.add("a.zip", state=E.DONE)
    waiting = [rig.add(f"{n}.bin", ready=True) for n in "bcd"]
    rig.e.extract([zipped]); rig.e._fill()
    rig.run(lambda: all(t.state == E.RUN for t in waiting))
    begin = time.monotonic()
    rig.e.shutdown()
    assert time.monotonic() - begin < 2.5 and not any(t.busy for t in waiting)


def test_10_failure_lets_the_next_one_continue(rig, monkeypatch):
    rig.e.max_retry = 0
    rig.slow["壞掉"] = "a"
    a, b = rig.add("a.bin", ready=True), rig.add("b.bin", ready=True)
    rig.e._fill()
    rig.run(lambda: a.state == E.FAIL and b.state == E.DONE)


def test_11_many_files_all_finish(rig):
    rig.e.jobs = 8
    rig.slow.update({"下載": 0.02, "驗證": 0.02, "解壓縮": 0.02})
    for i in range(30):
        rig.add(f"f{i}.{'zip' if i % 2 else 'bin'}", f"disk{i % 3 % 2 + 1}")
    rig.e._fill()
    rig.run(rig.finished, 30)
    assert not rig.clashes("驗證", "解壓縮")


def test_12_pause_while_verify_is_paused(rig):
    b = rig.add("b.bin", ready=True)
    X.pause.set()
    rig.e._fill()
    rig.run(lambda: b.note == "驗證暫停")
    rig.e.pause([b])
    rig.run(lambda: not b.busy, 2)
    assert b.state == E.PAUSE and not rig.e.turns.held and not rig.e.turns.line


# ---------- 畫面 ----------
def test_13_verify_shows_percent(rig, monkeypatch):
    seen = []

    def read(f, key, check):
        for _ in range(4):
            f.read(16); check(); seen.append(b.status); time.sleep(0.01)
        return True
    monkeypatch.setattr(E, "verify", read)
    b = rig.add("b.bin", ready=True)
    rig.e._fill()
    rig.run(rig.finished)
    assert seen == ["驗證中 25%", "驗證中 50%", "驗證中 75%", "驗證中 100%"]


def test_14_waiting_is_shown(rig):
    a, b = rig.add("a.bin", ready=True), rig.add("b.bin", ready=True)
    rig.e._fill()
    rig.run(lambda: {a.note, b.note} == {"驗證中", "等待驗證"})
    rig.run(rig.finished)


def test_15_busy_disk_does_not_freeze_the_window(tmp_path, monkeypatch):
    """查詢可用空間很慢時，除了第一次，都不能讓主執行緒等。"""
    M.make_app()
    e, main, waited = E.Engine(), threading.get_ident(), []

    def slow(p):
        if threading.get_ident() == main:
            waited.append(p)
        time.sleep(0.05)
        return type("U", (), {"free": 123})
    monkeypatch.setattr(E.shutil, "disk_usage", slow)
    clock = [1000.0]
    monkeypatch.setattr(E.time, "monotonic", lambda: clock[0])
    for _ in range(8):
        assert e.free(str(tmp_path)) == 123
        clock[0] += 3
        time.sleep(0.08)
    assert len(waited) == 1
    e._free.clear()                     # 剛刪除或新增檔案：一定要查到新的
    e.free(str(tmp_path))
    assert len(waited) == 2
    e.shutdown()
