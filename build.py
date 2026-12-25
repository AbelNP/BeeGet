# -*- coding: utf-8 -*-
"""製作給別人使用的版本，放在 dist：

BeeGet-<版本>-portable.zip   免安裝版，解壓縮後執行 BeeGet.exe
BeeGet-<版本>-setup.exe      安裝檔（需要 Inno Setup，沒有就略過；加上 --installer 時沒有會視為失敗）
SHA256SUMS.txt               檔案雜湊值，讓下載的人核對
notes.md                     GitHub Release 的說明，取自 CHANGELOG.md
"""
import glob
import hashlib
import os
import re
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST, WORK, SAVED = ROOT / "dist", ROOT / "build", ROOT / "saved-data"
VERSION = re.search(r'^VERSION = "([\d.]+)"', (ROOT / "main.py").read_text(encoding="utf-8"), re.M)[1]
INFO = """VSVersionInfo(
  ffi=FixedFileInfo(filevers=({n}), prodvers=({n})),
  kids=[StringFileInfo([StringTable('040904B0', [
          StringStruct('FileDescription', 'BeeGet - transfer.it downloader'), StringStruct('ProductName', 'BeeGet'),
          StringStruct('CompanyName', 'BeeGet contributors'), StringStruct('LegalCopyright', 'MIT License'),
          StringStruct('OriginalFilename', 'BeeGet.exe'), StringStruct('FileVersion', '{v}'), StringStruct('ProductVersion', '{v}')])]),
        VarFileInfo([VarStruct('Translation', [1033, 1200])])])
"""


def app():
    """資料夾版：不必每次啟動都先解壓縮到暫存資料夾。"""
    WORK.mkdir(exist_ok=True)
    info = WORK / "version.txt"
    info.write_text(INFO.format(n=", ".join([*VERSION.split("."), "0"]), v=VERSION), encoding="utf-8")
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed", "--noupx", "--name", "BeeGet",
               "--icon", str(ROOT / "app.ico"), "--distpath", str(DIST), "--workpath", str(WORK), "--specpath", str(WORK)]
    if os.name == "nt":
        command += ["--version-file", str(info)]
    for name in ("TROUBLESHOOTING.md", "TROUBLESHOOTING.en.md", "help.png"):      # 「說明」選單要讀的內容
        command += ["--add-data", f"{ROOT / name}{os.pathsep}."]
    for name in ("transferit-py", "httpx", "pycryptodomex", "PySide6-Essentials"):
        command += ["--copy-metadata", name]
    subprocess.run([*command, str(ROOT / "main.py")], check=True, cwd=ROOT)
    for name in ("readme.txt", "LICENSE", "CHANGELOG.md"):
        shutil.copy2(ROOT / name, DIST / "BeeGet" / name)
    for name in ("TROUBLESHOOTING", "TROUBLESHOOTING.en"):      # 一般使用者用記事本就能開啟
        text = (ROOT / f"{name}.md").read_text(encoding="utf-8")
        (DIST / "BeeGet" / f"{name.lower()}.txt").write_text(text, encoding="utf-8-sig", newline="\r\n")


def licenses():
    """第三方元件的授權條文。PySide6 沒有附條文，用專案裡的 LGPL／GPL；其他的從安裝好的套件複製，版本才會一致。"""
    out = DIST / "BeeGet" / "licenses"
    shutil.copytree(ROOT / "licenses", out)
    shutil.copy2(ROOT / "requirements.txt", out / "requirements.txt")
    names = re.findall(r"^([\w.-]+)==", (ROOT / "requirements.txt").read_text(encoding="utf-8"), re.M)
    for name in [*names, "pyinstaller"]:
        texts = [f for f in metadata.files(name) or [] if ".dist-info" in str(f) and re.match(r"(LICENSE|COPYING)", f.name, re.I)]
        if not texts and name.lower() not in ("pyside6-essentials", "shiboken6"):
            sys.exit(f"No license text found for {name}")
        if texts:                               # 有些套件不只一份，合在一起，不要互相蓋掉
            (out / f"{name.lower()}.txt").write_bytes(b"\n\n".join(Path(f.locate()).read_bytes() for f in texts))
    for f in (Path(sys.base_prefix) / "LICENSE.txt", Path(os.__file__).with_name("LICENSE.txt")):
        if f.is_file():
            shutil.copy2(f, out / "python.txt")
            break
    else:
        sys.exit("No license text found for Python")


def portable():
    return Path(shutil.make_archive(str(DIST / f"BeeGet-{VERSION}-portable"), "zip", DIST, "BeeGet"))


def installer(required):
    places = [shutil.which("iscc")]
    for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        root = os.environ.get(base)
        places += sorted(glob.glob(os.path.join(glob.escape(root), "**" if base == "LOCALAPPDATA" else "", "Inno Setup *", "ISCC.exe"))) if root else []
    tool = next((p for p in reversed(places) if p), None)
    if not tool:
        if required:
            sys.exit("Inno Setup was not found")
        print("Inno Setup was not found, so the installer was skipped: https://jrsoftware.org/isdl.php")
        return None
    subprocess.run([tool, "/Q", f"/DVersion={VERSION}", str(ROOT / "installer.iss")], check=True)
    return DIST / f"BeeGet-{VERSION}-setup.exe"


def keep_data():
    """在 dist 裡試用過的話，清單和設定就在那裡；先移出來，避免被刪除或包進要分享的檔案。"""
    for kind in ("settings", "tasks", "history", "stats", "passwords"):      # 包括備份（tasks.backup.json）和損壞時保留的原檔（*.bad-*）
        for f in (DIST / "BeeGet").glob(f"{kind}.*"):
            if f.is_file():
                SAVED.mkdir(exist_ok=True)
                shutil.copy2(f, SAVED / f.name)


def restore_data():
    if SAVED.is_dir():
        for f in SAVED.iterdir():
            shutil.copy2(f, DIST / "BeeGet" / f.name)
        shutil.rmtree(SAVED)


def notes(files):
    sums = "".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in files)
    (DIST / "SHA256SUMS.txt").write_text(sums, encoding="utf-8")
    log = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    part = re.search(rf"^## {re.escape(VERSION)}\n(.*?)(?=^## |\Z)", log, re.M | re.S)
    if not part:
        sys.exit(f"CHANGELOG.md has no section for {VERSION}")
    (DIST / "notes.md").write_text(
        part[1].strip() + "\n\n---\n一般使用者請下載 **setup.exe**；不想安裝就下載 **portable.zip**。程式沒有數位簽章，Windows 可能會顯示警告，"
        "請先核對雜湊值。\n\nMost people should download **setup.exe**. Use **portable.zip** to run without installing. "
        f"The files are not code-signed, so Windows may show a warning. Check the hashes first.\n\n```\n{sums}```\n", encoding="utf-8")


if __name__ == "__main__":
    keep_data()
    shutil.rmtree(DIST, ignore_errors=True)
    try:
        app()
        licenses()
        files = [f for f in (installer("--installer" in sys.argv), portable()) if f]
        notes(files)
    finally:                                    # 中途失敗也要把清單和設定放回去
        if (DIST / "BeeGet").is_dir():
            restore_data()
    print("Done:", *(f.name for f in files))
