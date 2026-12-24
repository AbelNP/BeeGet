"""不需要網路與畫面的單元測試。執行方式：python -m pytest tests"""
import os
import subprocess
import threading
import time
import zipfile

import pytest

import engine as E
import extractor as X
import main as M
import vault as V

U = "https://transfer.it/t/"


@pytest.fixture(scope="session")
def app():
    return M.make_app()


@pytest.fixture
def eng(app):
    e = E.Engine()
    e.timer.stop()
    yield e
    e.shutdown()


def task(tmp, name, link="A", size=100, state=E.DONE, base="b", **k):
    return E.Task(link, link, name, [0] * 8, size, str(tmp), [base, name], state=state, **k)


# ---------- 文字解析 ----------
def test_parse_links():
    text = (f"連結：{U}{'A' * 12} 密碼：ab12\n{U}{'B' * 12} | x y\n{U}{'C' * 12} | 到期=2026-12-31\n"
            f"{U}{'D' * 12} 下載密碼：d1 解壓密碼：z2")
    assert M.parse_links(text) == [(U + "A" * 12, "ab12"), (U + "B" * 12, "x y"), (U + "C" * 12, ""), (U + "D" * 12, "z2")]
    assert M.parse_links(U + "A" * 12 + " 下載密碼：d1") == [(U + "A" * 12, "")]        # 下載密碼不從剪貼簿取得
    assert M.parse_links(U + "short") == []


@pytest.mark.parametrize("now,ok", [("23:30", True), ("06:59", True), ("07:00", False), ("12:00", False)])
def test_window_crosses_midnight(now, ok):
    assert M.in_window(now, "23:00", "07:00") is ok


# ---------- 壓縮檔名稱與路徑 ----------
@pytest.mark.parametrize("name,expected", [
    ("A.part01.rar", ("a", 1)), ("a.7z.002", ("a.7z", 2)), ("a.rar", ("a.rar", None)), ("a.r00", ("a.rar", 2)),
    ("a.z01", ("a.zip", 2)), ("x.mp4", None)])
def test_volume_of(name, expected):
    assert X.volume_of(name) == expected


@pytest.mark.parametrize("name", ["../x", "a/../../x", "C:\\x", "/x", "\\\\s\\x", "a.txt:ads", "CON", "x/nul.txt", ".. /a", ".../a"])
def test_unsafe_names(name):
    assert not X._safe(name)


@pytest.mark.parametrize("name", ["a.b/c d.txt", "./a", "console.txt", "說明 檔.txt"])
def test_safe_names(name):
    assert X._safe(name)


# ---------- 分組與資料夾 ----------
def test_volumes_from_different_links_stay_apart(eng, tmp_path):
    g = eng.groups([task(tmp_path, "s.part1.rar", "A", base="a"), task(tmp_path, "s.part2.rar", "A", base="a"),
                    task(tmp_path, "s.part3.rar", "B", base="b")])
    assert [len(x) for x in g] == [2, 1]


def test_allocate_checks_whole_batch(eng, tmp_path):
    (tmp_path / "b (2)").mkdir()
    (tmp_path / "b (2)" / "second.bin").write_text("x")
    batch = [task(tmp_path, "first.bin"), task(tmp_path, "second.bin")]
    eng.allocate(batch)
    assert {t.parts[0] for t in batch} == {"b (3)"}


def test_space_estimate(eng, tmp_path, monkeypatch):
    monkeypatch.setattr(E, "GROWTH", 1)
    eng.unzip["on"] = True
    files = [task(tmp_path, f"a{i}.7z", size=10 * E.GB, state=E.PAUSE) for i in range(10)]
    for after, need in (("keep", 200), ("delete", 110)):
        eng.unzip["after"] = after
        assert eng.space_plan(files)[0][3] == need * E.GB


# ---------- 下載引擎 ----------
def test_limit_can_be_removed_while_waiting():
    limit = E.SpeedLimit()
    limit.set_rate(1000)
    t = threading.Thread(target=lambda: limit.take(10**6, threading.Event()))
    t.start()
    time.sleep(0.2)
    limit.set_rate(0)
    t.join(2)
    assert not t.is_alive()


def test_purge_keeps_part_file_of_readded_task(eng, tmp_path):
    old, new = task(tmp_path, "a.bin", state=E.PAUSE), task(tmp_path, "a.bin", state=E.PAUSE)
    old.part.parent.mkdir()
    old.part.write_text("x")
    eng.purge, eng.tasks = [(old, 0)], [new]
    eng._purge()
    assert new.part.exists()


def test_tasks_survive_restart(app, tmp_path):
    e = E.Engine(tmp_path / "tasks.json")
    e.timer.stop()
    e.tasks = [task(tmp_path, "a", state=E.PAUSE, start_at=2e9), task(tmp_path, "b", state=E.WAIT)]
    e.shutdown()
    e = E.Engine(tmp_path / "tasks.json")
    e.timer.stop()
    assert [(t.start_at, t.state) for t in e.tasks] == [(2e9, E.PAUSE), (None, E.PAUSE)]
    e.shutdown()


# ---------- 解壓縮 ----------
def test_merge_rolls_back(tmp_path):
    src, dst = tmp_path / "s", tmp_path / "d"
    src.mkdir()
    dst.mkdir()
    (src / "a").write_text("new")
    (src / "b").write_text("file")
    (dst / "a").write_text("old")
    (dst / "b").mkdir()
    with pytest.raises(X.ExtractError):
        X._merge(str(src), str(dst), str(tmp_path / "bk"))
    assert (dst / "a").read_text() == "old"


TOOL = os.environ.get("BEEGET_7Z") or X.find_tool()
needs_7z = pytest.mark.skipif(not TOOL or X.resolve_tool(TOOL)[1] != X.SEVEN, reason="沒有安裝 7-Zip")


def make(tmp, name, *args):
    src = tmp / "src"
    src.mkdir(exist_ok=True)
    (src / "說明.txt").write_text("內容", encoding="utf-8")
    (src / "資料.bin").write_bytes(os.urandom(300_000))
    subprocess.run([TOOL, "a", *args, str(tmp / name), "."], cwd=src, check=True, stdout=subprocess.DEVNULL)


def run(tmp, files, passwords=()):
    return X.extract(TOOL, files, tmp / "out", list(passwords), "rename", threading.Event())


@needs_7z
@pytest.mark.parametrize("ext", ["zip", "7z"])
def test_extract_with_password(tmp_path, ext):
    make(tmp_path, f"a.{ext}", "-psecret")
    with pytest.raises(X.ExtractError) as e:
        run(tmp_path, [tmp_path / f"a.{ext}"], ["wrong"])
    assert e.value.kind == "password" and not list((tmp_path / "out").iterdir())
    dest, used = run(tmp_path, [tmp_path / f"a.{ext}"], ["wrong", "secret"])
    assert used == 1 and (tmp_path / "out" / "a" / "說明.txt").read_text(encoding="utf-8") == "內容"


@needs_7z
@pytest.mark.parametrize("level", ["quiet", "normal", "full"])
def test_extract_at_every_level(tmp_path, level):
    make(tmp_path, "a.7z")
    dest, _ = X.extract(TOOL, [tmp_path / "a.7z"], tmp_path / "out", [], "rename", threading.Event(), level=level)
    assert (tmp_path / "out" / "a" / "說明.txt").read_text(encoding="utf-8") == "內容"


@needs_7z
def test_extract_volumes(tmp_path):
    make(tmp_path, "v.7z", "-v100k")
    files = sorted(tmp_path.glob("v.7z.*"))
    hidden = files[-1].rename(tmp_path / "hidden")
    with pytest.raises(X.ExtractError) as e:
        run(tmp_path, files[:-1])
    assert e.value.kind == "missing"
    hidden.rename(files[-1])
    assert run(tmp_path, files)[1] == len(files)


@needs_7z
def test_path_traversal_is_refused(tmp_path):
    with zipfile.ZipFile(tmp_path / "evil.zip", "w") as z:
        z.writestr("../../evil.txt", "x")
    with pytest.raises(X.ExtractError):
        run(tmp_path, [tmp_path / "evil.zip"])
    assert not (tmp_path.parent / "evil.txt").exists()


# ---------- Windows 專用 ----------
@pytest.mark.skipif(os.name != "nt", reason="只在 Windows 執行")
def test_passwords_are_encrypted(tmp_path):
    v = V.Vault(tmp_path / "p.dat")
    v.archive["link"] = "秘密secret"
    v.save()
    assert b"secret" not in (tmp_path / "p.dat").read_bytes()
    assert V.Vault(tmp_path / "p.dat").archive == {"link": "秘密secret"}


@pytest.mark.skipif(os.name != "nt", reason="只在 Windows 執行")
def test_file_version():
    major, _ = X.file_version(os.path.join(os.environ["SystemRoot"], "System32", "cmd.exe"))
    assert major >= 6


def test_second_instance_wakes_first(app, tmp_path):
    first, second, woke = M.Single(tmp_path), M.Single(tmp_path), []
    assert first.first() and first.listen(lambda: woke.append(1))
    assert not second.first()
    second.wake_other()
    end = time.time() + 3
    while not woke and time.time() < end:
        app.processEvents()
    assert woke


# ---------- 解到同一層 ----------
def spread(tmp_path, clash, inside, there=(), keep=()):
    """inside、there：{相對路徑: 內容}。回傳 (結果位置, 解完後的所有檔案)。"""
    stage, out = tmp_path / "out" / ".stage", tmp_path / "out"
    stage.mkdir(parents=True)
    for root, files in ((stage, inside), (out, dict(there))):
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text, encoding="utf-8")
    error = None
    try:
        got = X._spread(str(stage), out, clash, out / ".backup", set(keep))
    except X.ExtractError as e:
        got, error = None, e.kind
    files = {p.relative_to(out).as_posix(): p.read_text(encoding="utf-8") for p in out.rglob("*") if p.is_file() and ".stage" not in p.parts}
    return (got.relative_to(out).as_posix() if got else error), files


def test_flat_keeps_both(tmp_path):
    got, files = spread(tmp_path, "rename", {"a.txt": "新", "a (2).txt": "新2", "d/x": "新", "b": "新"}, {"a.txt": "舊", "d/x": "舊"})
    assert got == "." and files == {"a.txt": "舊", "a (3).txt": "新", "a (2).txt": "新2", "d/x": "舊", "d (2)/x": "新", "b": "新"}


def test_flat_skip_changes_nothing(tmp_path):
    got, files = spread(tmp_path, "skip", {"a.txt": "新", "b.txt": "新"}, {"b.txt": "舊"})
    assert got == "exists" and files == {"b.txt": "舊"}          # 已經搬過去的 a.txt 也要搬回來


def test_flat_overwrite_never_replaces_the_archive(tmp_path):
    got, files = spread(tmp_path, "overwrite", {"a.zip": "裡面的", "x": "新"}, {"a.zip": "壓縮檔", "x": "舊", "y": "舊"}, {"a.zip"})
    assert files == {"a.zip": "壓縮檔", "a (2).zip": "裡面的", "x": "新", "y": "舊"}


def test_flat_returns_single_item(tmp_path):
    assert spread(tmp_path, "rename", {"d/x": "1", "d/y": "2"})[0] == "d"


@needs_7z
@pytest.mark.parametrize("clash", ["rename", "overwrite", "skip"])
def test_extract_flat(tmp_path, clash):
    make(tmp_path, "a.7z", "-psecret")
    (tmp_path / "說明.txt").write_text("舊", encoding="utf-8")

    def go():
        return X.extract(TOOL, [tmp_path / "a.7z"], tmp_path, ["secret"], clash, threading.Event(), flat=True)
    if clash == "skip":
        with pytest.raises(X.ExtractError) as e:
            go()
        assert e.value.kind == "exists" and not (tmp_path / "資料.bin").exists()
    else:
        assert go() == (str(tmp_path), 1) and (tmp_path / "資料.bin").stat().st_size == 300_000
    assert not (tmp_path / "a").exists() and (tmp_path / "a.7z").exists()
    assert (tmp_path / "說明.txt").read_text(encoding="utf-8") == ("內容" if clash == "overwrite" else "舊")
    assert (tmp_path / "說明 (2).txt").exists() is (clash == "rename")
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".")]      # 沒有留下暫存資料夾


def test_changelog_has_this_version():
    """打包的最後一步要讀這一段，標題多加文字就會失敗。"""
    import re
    from pathlib import Path

    import main
    text = (Path(main.__file__).parent / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(rf"^## {re.escape(main.VERSION)}$", text, re.M)


@pytest.mark.parametrize("seven, output, used", [
    (3, "", 3), (2, "", 2),                                                                  # 7-Zip 說用到幾個
    (None, "Extracting from D:\\x\\s.part1.rar\r\n\r\nExtracting from D:\\x\\s.part2.rar\r\nAll OK\r\n", 2),   # 第 3 個不屬於同一套
    (None, "正在從 D:\\x\\s.part3.rar\n完成", 3), (None, "All OK", None), (None, "Extracting from D:\\x\\as.part3.rar\n", None)])
def test_unrar_volume_count(monkeypatch, seven, output, used):
    """UnRAR 不列出分割檔數量，仍要知道用到哪些，才能刪除來源檔。"""
    vols = [f"D:/x/s.part{n}.rar" for n in (1, 2, 3)]
    monkeypatch.setattr(X, "find_tools", lambda: ["7z"] if seven else [])
    monkeypatch.setattr(X, "resolve_tool", lambda p: (p, X.SEVEN))
    monkeypatch.setattr(X, "_inspect", lambda *a: (["a"], 1, seven))
    assert X._used(X.RAR, None, vols, output, vols[0], "", None) == used
    assert X._used(X.RAR, None, vols[:1], output, vols[0], "", None) == 1
    assert X._used(X.SEVEN, 2, vols, "", vols[0], "", None) == 2
