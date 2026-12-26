"""先下載到比較快的硬碟：壓縮檔直接解到儲存資料夾，其他檔案驗證後搬過去。disk1 是儲存資料夾，disk2 是比較快的。"""
import time
from pathlib import Path

import pytest

import engine as E
import extractor as X
import main as M
from test_contention import Rig, rig  # noqa: F401
from test_ui import window  # noqa: F401


@pytest.fixture
def fast(rig, monkeypatch):  # noqa: F811
    rig.e.fast = str(rig.tmp / "disk2" / "BeeGet")
    monkeypatch.setattr(E, "FAST_KEEP", 0)
    rig.room = {"disk1": 10**9, "disk2": 10**9}
    monkeypatch.setattr(E.Engine, "free", lambda self, p: rig.room[E.Engine.drive(p)] - sum(
        f.stat().st_size for f in (rig.tmp / E.Engine.drive(p)).rglob("*") if f.is_file()))
    rig.slow = {"下載": 0.05, "驗證": 0.05, "解壓縮": 0.05}
    return rig


def run(r, ok, sec=8):
    end = time.monotonic() + sec
    while time.monotonic() < end and not ok():
        M.QApplication.processEvents(); time.sleep(0.005)
    assert ok(), [(t.name, t.state, t.note, t.x, t.haul, t.h_why, t.folder, t.home) for t in r.e.tasks]


def files(r, disk):
    return sorted(p.name for p in (r.tmp / disk).rglob("*") if p.is_file())


def idle(r):
    return all(t.state == E.DONE and not t.home for t in r.e.tasks)


def test_plain_file_is_moved_after_checking(fast):
    t = fast.add("movie.bin"); fast.e._fill()
    assert t.home and "disk2" in str(t.path) and "disk1" in str(t.final)
    run(fast, lambda: idle(fast))
    assert files(fast, "disk1") == ["movie.bin"] and files(fast, "disk2") == [] and t.path.read_bytes() == b"x" * 64
    assert fast.e.history[t.id][3] == str(t.path) and M.is_over(t)
    assert not (Path(fast.e.fast) / t.xh).exists()                          # 空的資料夾一起收掉


def test_archive_is_extracted_straight_to_the_save_folder(fast, monkeypatch):
    fast.e.unzip["after"] = "delete"; seen = []
    real = fast.extract
    monkeypatch.setattr(X, "extract", lambda tool, vols, parent, *a, **k: (seen.append((vols, str(parent))), real(tool, vols, parent, *a, **k))[1])
    t = fast.add("a.zip"); fast.e._fill()
    run(fast, lambda: idle(fast) and t.x == "ok")
    assert "disk2" in seen[0][0][0] and "disk1" in seen[0][1]
    assert files(fast, "disk1") == files(fast, "disk2") == []               # 壓縮檔沒有經過儲存資料夾


def test_kept_archive_ends_up_in_the_save_folder(fast):
    t = fast.add("a.zip"); fast.e._fill()                                   # 預設保留
    run(fast, lambda: idle(fast) and t.x == "ok"); assert files(fast, "disk1") == ["a.zip"]


def test_off_means_nothing_changes(fast):
    fast.e.fast = ""; t = fast.add("movie.bin"); fast.e._fill(); assert not t.home
    run(fast, lambda: t.state == E.DONE); assert files(fast, "disk1") == ["movie.bin"] and files(fast, "disk2") == []


def test_same_drive_or_started_files_stay(fast):
    a, b = fast.add("a.bin", "disk2"), fast.add("b.bin")
    b.path.parent.mkdir(exist_ok=True); b.part.write_bytes(b"x" * 10); b.done = 10
    fast.e._fill(); assert not a.home and not b.home


def test_full_fast_drive_waits_for_earlier_files(fast):
    fast.room["disk2"] = 100                                                # 一次只放得下一個（64）
    a, b = fast.add("a.bin"), fast.add("b.bin"); fast.e._fill()
    assert a.home and not b.home and b.state == E.WAIT and b.note == "等前面的處理完"
    run(fast, lambda: idle(fast)); assert files(fast, "disk1") == ["a.bin", "b.bin"]
    assert any(k == "下載" and n == "b.bin" and d == "disk2" for k, n, d, *_ in fast.log)


def test_too_big_goes_straight_to_the_save_folder(fast):
    fast.room["disk2"] = 50; t = fast.add("a.bin"); fast.e._fill()
    assert t.state == E.RUN and not t.home


def volumes(r, n):
    ts = [r.add(f"s.part{i + 1}.rar") for i in range(n)]
    for t in ts:
        t.link, t.xh = ts[0].link, ts[0].xh
    return ts


def test_split_set_never_gets_stuck_half_way(fast):
    fast.room["disk2"] = 64 * 3 + 10; fast.e.unzip["after"] = "delete"
    a = volumes(fast, 2)
    fast.e._fill(); assert all(t.home for t in a)                           # 整套一起決定
    big = fast.add("t.part1.rar"), fast.add("t.part2.rar"), fast.add("t.part3.rar"), fast.add("t.part4.rar")
    for t in big:
        t.link, t.xh = big[0].link, big[0].xh
    fast.e._fill(); assert not any(t.home for t in big) and all(t.note != "等前面的處理完" for t in big)      # 永遠放不下，直接下載
    run(fast, lambda: idle(fast) and all(t.x == "ok" for t in (*a, *big)))


def test_failed_set_can_be_extracted_after_part_of_it_moved(fast, monkeypatch):
    bad = [True]; real = fast.extract; seen = []

    def extract(tool, vols, *a, **k):
        seen.append({E.Engine.drive(v) for v in vols})
        if bad[0]:
            raise X.ExtractError("password", "密碼不對")
        return real(tool, vols, *a, **k)
    monkeypatch.setattr(X, "extract", extract)
    ts = volumes(fast, 3); fast.e._fill()
    run(fast, lambda: any(not t.home for t in ts) and all(t.state == E.DONE for t in ts) and ts[0].x == "fail")
    bad[0] = False; fast.e.extract(ts[:1])
    run(fast, lambda: idle(fast) and all(t.x == "ok" for t in ts)); assert all(len(d) == 1 for d in seen)


def test_no_room_in_the_save_folder_waits_and_tells(fast):
    t = fast.add("a.bin"); fast.room["disk1"] = 10; fast.e._fill()
    run(fast, lambda: t.haul == "space"); assert t.needy and t.status == "等待空間" and "disk2" in t.why and not M.is_over(t)
    fast.room["disk1"] = 1000; t.h_next = 0
    run(fast, lambda: idle(fast)); assert files(fast, "disk1") == ["a.bin"]


def test_write_error_keeps_the_file_and_tries_again(fast, monkeypatch):
    real, n = E.os.fsync, []

    def sync(fd):
        n.append(1)
        if len(n) == 1:
            raise OSError(5, "寫入失敗")
        return real(fd)
    monkeypatch.setattr(E.os, "fsync", sync)
    t = fast.add("a.bin"); fast.e._fill()
    run(fast, lambda: t.haul == "error"); assert files(fast, "disk2") == ["a.bin"] and files(fast, "disk1") == [] and "寫入失敗" in t.why
    t.h_next = 0; run(fast, lambda: idle(fast)); assert files(fast, "disk1") == ["a.bin"]


def test_someone_elses_file_is_not_overwritten(fast):
    t = fast.add("a.bin"); fast.e._fill()
    (fast.tmp / "disk1").mkdir(exist_ok=True); (fast.tmp / "disk1" / "a.bin").write_bytes(b"mine")
    run(fast, lambda: idle(fast))
    assert (fast.tmp / "disk1" / "a.bin").read_bytes() == b"mine" and t.name == "a (2).bin" and t.path.exists()


def test_removed_from_the_list_is_still_moved(fast):
    t = fast.add("a.bin"); fast.room["disk1"] = 10; fast.e._fill()
    run(fast, lambda: t.haul == "space")
    fast.e.remove([t]); fast.room["disk1"] = 1000; t.h_next = 0
    run(fast, lambda: not t.home); assert files(fast, "disk1") == ["a.bin"] and not fast.e.carry


def test_waits_for_the_drive_and_survives_a_restart(fast):
    a, b = fast.add("a.zip"), fast.add("b.bin"); fast.slow.update({"解壓縮": 0.8, "b.bin": 0.3}); fast.e._fill()
    run(fast, lambda: a.x == "run" and b.state == E.DONE); assert b.haul == "wait"                       # 儲存資料夾的硬碟正在解壓縮
    again = E.Engine._revive({k: getattr(b, k) for k in E.Task.SAVED} | {"log": []}); assert again.home == b.home and again.path == b.path
    run(fast, lambda: idle(fast))


def test_space_plan_counts_the_save_folder_only(fast):
    fast.e.unzip["after"] = "delete"; t = fast.add("a.zip", state=E.PAUSE); u = fast.add("b.bin", state=E.PAUSE)
    plan = {E.Engine.drive(w): (down, full) for w, _, down, full in fast.e.space_plan([])}
    assert set(plan) == {"disk1"} and plan["disk1"][0] == u.size and plan["disk1"][1] == u.size + int(t.size * E.GROWTH)


def test_option(window, tmp_path):  # noqa: F811
    d = M.OptionsDialog(window, window.settings, window.vault)
    assert not d.fast.isChecked() and not d.fast_dir.isEnabled()
    d.fast.setChecked(True); d.fast_dir.setText(""); assert d.wrong
    d.fast_dir.setText(str(tmp_path)); assert not d.wrong and "同一顆" in d.fast_note.text()
    d.save(); window.apply_options(); assert window.engine.fast == str(tmp_path)
    window.settings.setValue("fast", False); window.apply_options(); assert window.engine.fast == ""
