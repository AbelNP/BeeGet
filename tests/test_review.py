"""審閱報告（2026-12-26）確認的問題，不能再出現。"""
import sys
import threading
import zipfile

import pytest

import client as C
import engine as E
import extractor as X
from test_ui import fill, window  # noqa: F401


def node(h, name, t=0, **k):
    return {"h": h, "t": t, "p": "ROOT0000", "name": name, "s": 5, "k": [1] * 8, "ts": 1700000000, **k}


class Api:
    def __init__(self, nodes, title="T"):
        self.nodes, self.title = nodes, title

    def fetch_transfer(self, xh, password=None):
        return self.nodes, None

    def fetch_transfer_info(self, xh):
        return {"title": self.title}

    def close(self):
        pass


ROOT = {"h": "ROOT0000", "t": 1, "p": "", "name": "root"}


def listed(nodes, tmp_path, title="T"):
    e = E.Engine(api=Api([ROOT, *nodes], title)); e.timer.stop()
    try:
        return e._list("https://transfer.it/t/" + "a" * 12, "", None, str(tmp_path))
    finally:
        e.shutdown()


# ---------- BG-004 同一批檔名不能重複 ----------
def test_names_in_one_link_never_repeat(tmp_path):
    ts = listed([node("H1111111", "a.txt"), node("H2222222", "a_H3333333.txt"), node("H3333333", "a.txt"), node("H4444444", "A.TXT"), node("H5555555", "a?.txt"), node("H6666666", "a*.txt")], tmp_path)
    names = [str(t.path).lower() for t in ts]
    assert len(names) == 6 == len(set(names)), names


# ---------- BG-005 Windows 保留名稱 ----------
@pytest.mark.parametrize("name", ["CONIN$", "conout$", "COM\u00b9.txt", "LPT\u00b2.txt", "con", "NUL.zip", "com1"])
def test_reserved_names_are_changed(name):
    assert E.safe_name(name) == "_" + name and not X._safe(name)


# ---------- BG-006 一筆損壞不能影響其他檔案 ----------
@pytest.mark.parametrize("bad", [
    {"h": "BAD00000", "t": 0}, node("BAD00000", "x", k=None), node("BAD00000", "x", s="5"), node("BAD00000", "x", k=["1"] * 8), node("BAD00000", "x", t=9),
    {"t": 0}, "文字", None, node("BAD00000", "x", k=5), node(5, "x")], ids=range(10))
def test_one_broken_entry_does_not_lose_the_rest(tmp_path, bad):
    odd = {k: v for k, v in node("OK222222", None, p=None).items() if k != "ts"}        # 沒有名稱和時間的仍然能下載
    ts = listed([node("OK111111", "good.zip"), bad, odd], tmp_path, title=["不是文字"])
    assert [t.handle for t in ts] == ["OK111111", "OK222222"]


def test_all_broken_is_reported():
    with pytest.raises(C.ChangedError):
        C.Client(Api([ROOT, {"h": "BAD00000", "t": 0}])).files("a" * 12)


# ---------- BG-003 放到正式位置之後不能變成取消 ----------
def seven(monkeypatch, tmp_path, on_used):
    """假的 7-Zip：解出一個檔案；on_used 在確認用到幾個分割檔時執行。"""
    parts = [tmp_path / f"v.zip.00{i}" for i in (1, 2)]
    for f in parts:
        f.write_bytes(b"1")
    monkeypatch.setattr(X, "resolve_tool", lambda p: ("7z", X.SEVEN))
    monkeypatch.setattr(X, "choose", lambda tool, name: ("7z", X.SEVEN))
    monkeypatch.setattr(X, "_inspect", lambda *a: (["a.txt"], 1, 2))

    def run(args, stop, *a, **k):
        out = next(x[2:] for x in args if x.startswith("-o"))
        with open(X.os.path.join(out, "a.txt"), "w") as f:
            f.write("new")
        return 0, ""
    monkeypatch.setattr(X, "_run", run)
    monkeypatch.setattr(X, "_used", lambda *a: on_used() or 2)
    return [str(f) for f in parts]


@pytest.mark.parametrize("clash", ["rename", "overwrite"])
def test_cancel_leaves_nothing_behind(tmp_path, monkeypatch, clash):
    stop, dest = threading.Event(), tmp_path / "out"
    old = dest / "v"; old.mkdir(parents=True); (old / "a.txt").write_text("old")
    volumes = seven(monkeypatch, tmp_path, stop.set)
    with pytest.raises(X.Cancelled):
        X.extract("7z", volumes, dest, [], clash, stop)
    assert [p.name for p in dest.iterdir()] == ["v"] and (old / "a.txt").read_text() == "old"


def test_cancel_after_commit_is_still_success(tmp_path, monkeypatch):
    stop, place = threading.Event(), X._place
    volumes = seven(monkeypatch, tmp_path, lambda: None)
    monkeypatch.setattr(X, "_place", lambda *a, **k: (stop.set(), place(*a, **k))[1])       # 開始放到正式位置時才按停止
    where, used = X.extract("7z", volumes, tmp_path / "out", [], "rename", stop)
    assert used == 2 and (tmp_path / "out" / "v" / "a.txt").read_text() == "new" and where.endswith("v")


# ---------- BG-008 解壓縮途中新加入的任務也不能被蓋掉 ----------
def test_guard_is_asked_again_before_placing(tmp_path, monkeypatch):
    dest, names = tmp_path / "out", set()
    old = dest / "v"; old.mkdir(parents=True); (old / "a.txt").write_text("別人的", encoding="utf-8")
    volumes = seven(monkeypatch, tmp_path, lambda: names.add("v"))
    where, _ = X.extract("7z", volumes, dest, [], "overwrite", threading.Event(), info={"guard": lambda: names})
    assert (old / "a.txt").read_text(encoding="utf-8") == "別人的" and where.endswith("v (2)")


# ---------- BG-007 外部程式的輸出要有上限 ----------
LOUD = "import sys\nfor _ in range(400): sys.stdout.write('x' * 65536)\n"


def test_listing_output_is_limited(monkeypatch):
    monkeypatch.setattr(X, "MOST_TEXT", 1024**2)
    with pytest.raises(X.ExtractError, match="太多"):
        X._run([sys.executable, "-c", LOUD], threading.Event())


def test_extract_output_without_percent_is_trimmed(monkeypatch):
    monkeypatch.setattr(X, "MOST_TEXT", 1024**2)
    code, text = X._run([sys.executable, "-c", LOUD], threading.Event(), progress=lambda n: None)
    assert code == 0 and len(text) <= 1024**2


def test_loud_program_can_be_cancelled():
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    with pytest.raises(X.Cancelled):
        X._run([sys.executable, "-c", "import sys\nwhile 1: sys.stdout.write('x' * 65536)"], stop, progress=lambda n: None)


# ---------- BG-001 真正解壓縮時有記錄，結束後會劃掉 ----------
def test_stage_is_recorded_while_extracting(tmp_path, monkeypatch):
    monkeypatch.setattr(X, "journal", tmp_path / "stages.json")
    seen = []
    volumes = seven(monkeypatch, tmp_path, lambda: seen.extend(X._noted()))
    X.extract("7z", volumes, tmp_path / "out", [], "rename", threading.Event())
    assert len(seen) == 1 and X.STAGE.fullmatch(X.Path(seen[0]).name) and X._noted() == []
