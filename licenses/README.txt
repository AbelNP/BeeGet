BeeGet 使用的第三方元件 / Third-party components
================================================

BeeGet 本身採 MIT 授權（見上一層的 LICENSE）。安裝檔和免安裝版另外包含以下元件，
各自的授權條文放在這個資料夾。
BeeGet itself is MIT-licensed (see LICENSE one level up). The packaged versions also
contain the components below. Their license texts are in this folder.

Qt 6 / PySide6-Essentials / shiboken6     LGPL-3.0        (LGPL-3.0.txt, GPL-3.0.txt)
Python                                    PSF License     (python.txt)
PyInstaller bootloader                    GPL-2.0 with exception   (pyinstaller.txt)
transferit-py, anyio, h11                 MIT
httpx, httpcore, idna, websockets         BSD-3-Clause
certifi                                   MPL-2.0
typing_extensions                         PSF-2.0
PyCryptodome (pycryptodomex)              BSD-2-Clause / Public Domain

Qt 與 PySide6（LGPL-3.0）
-------------------------
BeeGet 使用未經修改的 Qt 與 PySide6，以動態連結方式載入。它們是獨立的檔案，放在
BeeGet.exe 旁邊的 _internal\PySide6 與 _internal\shiboken6，你可以換成自己編譯的
相容版本。BeeGet 不限制為此目的進行的修改與還原工程。
BeeGet uses unmodified copies of Qt and PySide6, loaded as shared libraries. They are
separate files in _internal\PySide6 and _internal\shiboken6 next to BeeGet.exe, and you
may replace them with your own compatible builds. BeeGet does not restrict modification
of these libraries or reverse engineering for debugging such modifications.

版本見 requirements.txt。原始碼 / Versions are listed in requirements.txt. Source code:
  Qt         https://download.qt.io/official_releases/qt/
  PySide6    https://download.qt.io/official_releases/QtForPython/pyside6/
  Qt 內含的其他元件 / Third-party code in Qt:
             https://doc.qt.io/qt-6/licenses-used-in-qt.html
  BeeGet     https://github.com/AbelNP/BeeGet

certifi（MPL-2.0）的原始碼 / Source code of certifi:
             https://github.com/certifi/python-certifi

安裝程式的繁體中文翻譯 ChineseTraditional.isl 來自 Inno Setup 專案，作者列在檔案開頭。
The Traditional Chinese installer translation comes from the Inno Setup project; its
authors are listed at the top of the file.  https://github.com/jrsoftware/issrc
