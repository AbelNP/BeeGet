"""分割壓縮檔（.part01.rar、.7z.001 等）從下載完成、解壓縮到處理來源檔的整個流程。

7-Zip 不能產生 rar，所以 rar 用模擬的解壓縮程式：檔案是真的，只有執行外部程式的部分是假的。
"""
import os
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

import engine as E
import extractor as X
import main as M

TOOL = os.environ.get("BEEGET_7Z") or X.find_tool()
UNRAR, SEVEN = "UnRAR.exe", "7z.exe"


class Rar:
    """模擬 UnRAR 和 7-Zip。chain 是真正屬於同一套的檔案數量。"""

    def __init__(self, chain, password="", talk="Extracting from {0}"):
        self.chain, self.password, self.talk, self.first = chain, password, talk, []

    def __call__(self, args, stop, progress=None, quiet=False):
        rar, first = args[0] == UNRAR, Path(args[-2] if args[0] == UNRAR and args[1] == "x" else args[-1])
        given = next((a[2:] for a in args if re.match(r"-p(?!-$)", a)), "")
        if self.password and given != self.password:
            return (11, "Incorrect password") if rar else (2, "Wrong password")
        if args[1] == "lb":
            return 0, "電影/a.bin\n電影/b.txt\n"
        if args[1] == "l":
            return 0, f"Type = Rar5\nVolumes = {self.chain}\n----------\nPath = a.bin\nSize = 5\n"
        self.first.append(first.name)
        out = Path(args[-1]) if rar else Path(next(a[2:] for a in args if a.startswith("-o")))
        (out / "a.bin").write_bytes(b"hello")
        n = X.volume_of(first.name)[1] or 1
        vols = sorted((p for p in first.parent.iterdir() if (v := X.volume_of(p.name)) and v[0] == X.volume_of(first.name)[0]), key=lambda p: X.volume_of(p.name)[1] or 1)
        return 0, "\r\n".join([*(self.talk.format(p) for p in vols[n - 1:self.chain]), "All OK"]) + "\r\n"


@pytest.fixture
def world(tmp_path, monkeypatch):
    M.make_app(); e = E.Engine(); e.timer.stop(); e.reserve = 0
    monkeypatch.setattr(X, "resolve_tool", lambda p: (p, X.RAR if p == UNRAR else X.SEVEN) if p else None)
    monkeypatch.setattr(X, "too_old", lambda *a: ""); monkeypatch.setattr(X, "find_tools", lambda: [])
    e.unzip = {"on": True, "tool": UNRAR, "scope": "all", "folder": "", "after": "delete", "clash": "rename"}

    def add(names, folder="片", link="A"):
        out = []
        for n in names:
            t = E.Task("https://transfer.it/t/" + link * 12, link, n, [0] * 8, 9, str(tmp_path), [folder, n], state=E.DONE)
            t.path.parent.mkdir(exist_ok=True); t.path.write_bytes(b"x" * 9); out.append(t)
        e.tasks += out
        return out

    def go(rar, tasks):
        monkeypatch.setattr(X, "_run", rar)
        e.extract(tasks[:1]); e._extract_next(); end = time.time() + 20
        while (e.x_group or any(t.x in ("wait", "run") for t in tasks)) and time.time() < end:
            QApplication.processEvents(); time.sleep(.01)
        return [t.name for t in tasks if t.path.exists()]
    yield e, add, go
    e.shutdown()


NAMES = {
    "補零 part01 到 part09": [f"電影.part{n:02d}.rar" for n in range(1, 10)],
    "補零超過十個": [f"v.part{n:02d}.rar" for n in range(1, 13)],
    "不補零超過十個": [f"v.part{n}.rar" for n in range(1, 13)],
    "三位數": [f"v.part{n:03d}.rar" for n in range(1, 5)],
    "大寫": [f"V.PART{n:02d}.RAR" for n in range(1, 4)],
    "空格與括號": [f"[字幕組] 我的 影片 (2026) #1.part{n:02d}.rar" for n in range(1, 4)],
    "名稱裡也有 part": [f"book.part2.final.part{n:02d}.rar" for n in range(1, 4)],
    "舊式 r00": ["v.rar", "v.r00", "v.r01"],
    "rar.001": [f"v.rar.{n:03d}" for n in range(1, 4)],
}


@pytest.mark.parametrize("tool", [UNRAR, SEVEN])
@pytest.mark.parametrize("names", NAMES.values(), ids=NAMES.keys())
def test_every_part_is_deleted(world, names, tool):
    e, add, go = world; e.unzip["tool"] = tool
    ts = add(names[::-1])                                   # 完成的順序不一定照編號
    rar = Rar(len(names))
    assert go(rar, ts) == [] and all(t.x == "ok" for t in ts), [(t.x, t.x_why) for t in ts]
    assert rar.first == [names[0]] and (Path(ts[0].x_dir) / "a.bin").read_bytes() == b"hello"


@pytest.mark.parametrize("talk", ["Extracting from {0}", "正在從 {0}", "\n從 {0}  "])
def test_unrar_in_other_languages(world, talk):
    e, add, go = world
    assert go(Rar(4, talk=talk), add([f"v.part{n:02d}.rar" for n in range(1, 5)])) == []


def test_unrar_asks_7zip_first(world, monkeypatch):
    e, add, go = world; monkeypatch.setattr(X, "find_tools", lambda: [UNRAR, SEVEN])
    assert go(Rar(3, talk="安靜模式"), add([f"v.part{n}.rar" for n in (1, 2, 3)])) == []


def test_unknown_count_keeps_everything(world):
    e, add, go = world; names = [f"v.part{n:02d}.rar" for n in (1, 2, 3)]; ts = add(names)
    assert go(Rar(3, talk="安靜模式"), ts) == names and any("無法確認" in x for _, x in ts[0].log)


@pytest.mark.parametrize("tool", [UNRAR, SEVEN])
def test_part_of_another_set_is_kept(world, tool):
    e, add, go = world; e.unzip["tool"] = tool
    ts = add([f"v.part{n:02d}.rar" for n in range(1, 6)])
    assert go(Rar(3), ts) == ["v.part04.rar", "v.part05.rar"] and [t.x for t in ts] == ["ok"] * 3 + ["skip"] * 2


def test_other_choices(world, monkeypatch):
    e, add, go = world; gone = []; names = [f"v.part{n:02d}.rar" for n in (1, 2)]
    monkeypatch.setattr(E, "trash", lambda p: (gone.append(Path(p).name), os.remove(p)))
    e.unzip["after"] = "keep"; assert go(Rar(2), add(names, "a", "A")) == names
    e.unzip["after"] = "recycle"; assert go(Rar(2), add(names, "b", "B")) == [] and gone == names


def test_missing_part_or_wrong_password_keeps_everything(world):
    e, add, go = world
    ts = add(["v.part01.rar", "v.part03.rar"], "a", "A"); assert go(Rar(3), ts) == [t.name for t in ts] and {t.x for t in ts} == {"parts"}
    ts = add(["w.part01.rar", "w.part02.rar"], "b", "B"); assert go(Rar(2, "s3"), ts) == [t.name for t in ts] and {t.x for t in ts} == {"fail"}
    e.passwords_for = lambda t: (["s3"], []); assert go(Rar(2, "s3"), ts) == []


def test_two_sets_do_not_touch_each_other(world):
    e, add, go = world
    a, b = add([f"a.part{n:02d}.rar" for n in (1, 2)]), add([f"b.part{n:02d}.rar" for n in (1, 2, 3)])
    e._extract_next(); assert go(Rar(2), a) == [] and all(t.path.exists() for t in b)


def test_one_locked_file_does_not_stop_the_rest(world, monkeypatch):
    e, add, go = world; real = os.remove

    def remove(p, *a, **k):
        if "part02" in str(p):
            raise PermissionError(13, "檔案使用中")
        return real(p, *a, **k)
    ts = add([f"v.part{n:02d}.rar" for n in (1, 2, 3)]); monkeypatch.setattr(os, "remove", remove)
    assert go(Rar(3), ts) == ["v.part02.rar"] and any("沒有刪除" in x for _, x in ts[1].log)


class WinRar(Rar):
    """選擇 WinRAR.exe：同資料夾有 UnRAR.exe 或 Rar.exe 就用它；沒有時 WinRAR.exe 不會輸出任何文字。"""

    def __call__(self, args, *a, **k):
        name = Path(args[0]).name
        if name == "WinRAR.exe":
            self.first.append(Path(args[-2]).name); (Path(args[-1]) / "a.bin").write_bytes(b"hello")
            return 0, ""
        return super().__call__([UNRAR if name in (UNRAR, "Rar.exe") else name, *args[1:]], *a, **k)


@pytest.fixture
def winrar(world, tmp_path, monkeypatch):
    e, add, go = world; home = tmp_path / "WinRAR"; home.mkdir(); (home / "WinRAR.exe").write_bytes(b"")
    kinds = {"WinRAR.exe": X.WINRAR, UNRAR: X.RAR, "Rar.exe": X.RAR, SEVEN: X.SEVEN}
    monkeypatch.setattr(X, "resolve_tool", lambda p: (p, kinds[Path(p).name]))
    e.unzip["tool"] = str(home / "WinRAR.exe")
    return home


@pytest.mark.parametrize("beside", [UNRAR, "Rar.exe", SEVEN])
@pytest.mark.parametrize("names", NAMES.values(), ids=NAMES.keys())
def test_winrar_exe_deletes_every_part(world, winrar, monkeypatch, names, beside):
    e, add, go = world
    if beside == SEVEN:
        monkeypatch.setattr(X, "find_tools", lambda: [SEVEN])
    else:
        (winrar / beside).write_bytes(b"")
    ts = add(names); assert go(WinRar(len(names)), ts) == [] and {t.x for t in ts} == {"ok"}


@pytest.mark.parametrize("disk, note, left", [(2, b"", []), (2, b"note", []), (1, b"", ["v.z02"]), (0, b"", ["v.z01", "v.z02"])],
                         ids=["全部用到", "有註解", "少用一個", "沒有分割"])
def test_winrar_exe_with_split_zip(world, winrar, disk, note, left):
    e, add, go = world; ts = add(["v.zip", "v.z01", "v.z02"])
    with zipfile.ZipFile(ts[0].path, "w") as z:
        z.writestr("a.bin", b"hello"); z.comment = note
    data = bytearray(ts[0].path.read_bytes()); i = data.rfind(b"PK\5\6"); data[i + 4:i + 8] = disk.to_bytes(2, "little") * 2     # 這是第幾個分割檔
    ts[0].path.write_bytes(data)
    assert go(WinRar(3), ts) == left


def test_unreadable_zip_end(tmp_path):
    (tmp_path / "v.zip").write_bytes(b"broken"); assert X.zip_disks(tmp_path / "v.zip") is None and X.zip_disks(tmp_path / "no.zip") is None


@pytest.mark.skipif(not shutil.which("zip"), reason="需要 zip")
def test_real_split_zip(tmp_path):
    (tmp_path / "a.bin").write_bytes(os.urandom(200_000))
    subprocess.run(["zip", "-q", "-s", "64k", "v.zip", "a.bin"], cwd=tmp_path, check=True)
    n = len(list(tmp_path.glob("v.z*"))); assert n > 2 and X.zip_disks(tmp_path / "v.zip") == n
    assert X._inspect("WinRAR.exe", X.WINRAR, str(tmp_path / "v.zip"), "", None)[0] == ["a.bin"]


@pytest.mark.skipif(not TOOL, reason="需要 7-Zip")
@pytest.mark.parametrize("secret", ["", "pw"])
def test_real_7zip_volumes(tmp_path, secret):
    M.make_app(); e = E.Engine(); e.timer.stop(); e.reserve = 0; src = tmp_path / "src"; src.mkdir(); (src / "a.bin").write_bytes(os.urandom(1_150_000))
    box = tmp_path / "片"; box.mkdir()
    subprocess.run([TOOL, "a", "-v100k", *(["-p" + secret, "-mhe=on"] if secret else []), str(box / "電影.7z"), "."], cwd=src, check=True, stdout=subprocess.DEVNULL)
    names = sorted(p.name for p in box.iterdir()); assert len(names) > 10
    e.tasks = [E.Task("https://transfer.it/t/" + "A" * 12, "A", n, [0] * 8, 9, str(tmp_path), ["片", n], state=E.DONE) for n in names]
    e.unzip = {"on": True, "tool": TOOL, "scope": "all", "folder": "", "after": "delete", "clash": "rename"}; e.passwords_for = lambda t: ([secret], [])
    e.extract(e.tasks[:1]); e._extract_next(); end = time.time() + 30
    while e.x_group and time.time() < end:
        QApplication.processEvents(); time.sleep(.01)
    assert {t.x for t in e.tasks} == {"ok"} and not any(t.path.exists() for t in e.tasks)
    e.shutdown()
