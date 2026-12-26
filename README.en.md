<p align="center"><img src="docs/en-intro.gif" width="900" alt="BeeGet in action: copy links and passwords, early password check, verification, automatic extraction, scheduled downloads"></p>

# BeeGet

[繁體中文](README.md) ｜ **English**

A Windows download manager for [transfer.it](https://transfer.it). Copy a link to queue it, resume after interruptions, and extract archives automatically.

<p align="center"><img src="docs/en-main.png" width="900" alt="BeeGet main window"></p>

> Unofficial. Not affiliated with transfer.it or MEGA. Screenshots show sample data.

## Features

- **Download queue**: 1 to 20 files at a time; the next one starts when one finishes. Drag files to change the order, or click a column heading to sort
- **Grouped by link**: files from the same link are shown together with their combined progress; collapse or expand them all in one click
- **Clipboard detection**: copying a transfer.it link opens the add window, and the next text you copy is filled in as the archive password. Nothing downloads until you confirm
- **Early password check**: RAR5 archives are checked right after you add them, before the download finishes. If the password is wrong, a window opens so you can correct it or cancel the download
- **Duplicate check**: asks before adding a file that has the same name and size as one you already have
- **One password for many links**: copy several links at once, then copy or type the password a single time
- **Download again**: right-click a damaged or deleted file to fetch it again; the old file is replaced only after the new one is verified
- **Resume and verify**: downloads wait when the network drops and continue when it is back, even after a restart, and every file is checked for integrity
- **Expiry order**: files that expire first download first; those due within 3 days are shown in red, with a reminder
- **Automatic extraction**: uses 7-Zip or WinRAR (and switches to 7-Zip when the chosen program cannot open a file), handles passwords and split archives, and deletes the archive afterwards by default (it asks the first time; you can keep it or use the Recycle Bin instead). You can limit CPU use and rest the drive between archives
- **Disk space checks**: estimates the space needed, including extraction, before downloading, tells you whether the whole list will fit, and always keeps an amount you choose free. Waits when space runs low and continues once you free some up
- **Scheduling**: start at a set time, download only within daily hours, slow down during the day, start with Windows, and shut down, sleep or hibernate when everything is done
- **Link check**: find expired or deleted links before a scheduled download runs. Scheduled files and older links are checked regularly on their own
- **Transfer quota**: when it runs out, BeeGet switches to the website's own download method. If that is refused too, it waits and keeps trying
- **Dark mode, English and Traditional Chinese**: follows Windows by default
- **Helpful warnings**: shows when downloads should finish, and warns you before using mobile data or saving large files to a FAT32 disk
- **Pause for 1 hour**: pause or slow down from the notification area; downloads return to normal by themselves
- **Hands-off**: download copied links without asking, slow down while you use the computer with a visible countdown, find archive passwords in the sender's message, install 7-Zip in one click
- **Faster drive first**: when the save folder is on an external drive, download to an SSD first; files are then extracted or moved over automatically
- **Remember what files are for**: write a purpose when you add a download; the sender's message and archive contents are kept too, and all of it is searchable
- **Attention**: files that failed, need a password or ran out of space are collected in one place
- **Manage the list**: search, move to the top, import and export links, and delete files along with their entries
- **Download now**: right-click an urgent file to start it first, without changing the list order
- **Finish, then exit**: when files are being verified or extracted, BeeGet can finish them and then close by itself
- **Clear status**: hover over a status to see what it means, or over the notification area icon to see the speed and finish time; press F1 for shortcuts
- **Download history**: search files you downloaded before, and export them as CSV
- **Stats**: totals for today, this month and all time, average and top speed, and charts for 7 days, 30 days or 12 months
- **Sounds**: when downloads finish or fail, with sounds you can choose
- **More**: speed limit, file selection, duplicate handling, and minimize to tray

| Add downloads | Choose files |
|---|---|
| ![Add downloads](docs/en-add.png) | ![Choose files](docs/en-pick.png) |

<p align="center"><img src="docs/dark-main.png" width="900" alt="Dark mode (Chinese interface)"></p>

| Extraction settings | Schedule and speed |
|---|---|
| ![Extraction settings](docs/en-extract.png) | ![Schedule and speed](docs/en-options.png) |

| Download history | Statistics |
|---|---|
| ![Download history](docs/en-records.png) | ![Stats](docs/en-history.png) |

## Installation

Tested on Windows 11. It also installs on Windows 10 (1809 or later), but that is untested. Download from [Releases](https://github.com/AbelNP/BeeGet/releases/latest):

| File | For |
|---|---|
| `BeeGet-version-setup.exe` | Most people. Installs for your account only, no administrator rights needed |
| `BeeGet-version-portable.zip` | Running without installing. Extract it and open `BeeGet.exe` |

Automatic extraction needs [7-Zip](https://www.7-zip.org/) (free). You can install it with one click when you first open BeeGet. WinRAR 7.13 or newer also works, but 7z files still need 7-Zip.

### If you see a security warning

The app is not code-signed and is packaged with PyInstaller, so Windows or antivirus software may warn about it or flag it by mistake. Make sure the file came from this project's Releases page, then compare its hash in PowerShell with `SHA256SUMS.txt` on the same page:

```
Get-FileHash .\BeeGet-1.1.0-setup.exe
```

If they differ, do not run it. You can also run the source code directly, as described below.

### Running from source

Requires [Python 3.11 or newer](https://www.python.org/downloads/windows/). Tick **Add python.exe to PATH** in the Python installer.

1. Download this project (**Code → Download ZIP**) and extract it
2. Double-click `run.bat`. The first run installs the required packages

## Usage

### Copy a link and BeeGet picks it up

<p align="center"><img src="docs/en-flow.png" width="735" alt="Copy link, copy password, auto download, done"></p>

1. With BeeGet running, copy a transfer.it link in your browser. The "Add downloads" window opens with the link filled in
2. If the archive has a password, copy it within 2 minutes and it is filled in for you
3. Check the save folder and click **Add to queue**
4. If the list says **Needs password**, click **Password** on that row

### Even less work: download right away

<p align="center"><img src="docs/en-auto.png" width="619" alt="Copy link, 5-second countdown, auto download"></p>

In the "Add downloads" window, select **From now on, download right away without this window**, then click **Add to queue**. After that, copying a link starts a 5-second countdown in the middle of the screen, and the link is added when it ends. You can edit or cancel during the countdown.

This is off by default. Links you downloaded before still ask first.

If something goes wrong, see the [troubleshooting guide](TROUBLESHOOTING.en.md).

## If transfer.it changes

transfer.it has no public API. BeeGet relies on [transferit-py](https://github.com/viperadnan-git/transferit-py) and may stop working when the site changes. The app tells you when it sees an unexpected response. When reporting a problem, include the text from **Help → Copy diagnostics**. It contains no links, file names, paths or passwords.

## Expiry dates

transfer.it does not usually report when a link expires. When the date is unknown, BeeGet downloads older uploads first. If you know the date, enter it yourself.

## Privacy and security

- Your list, settings and passwords stay on your computer and are never sent to the developer
- Log files (`%LOCALAPPDATA%\BeeGet\logs`) record error types and code locations only, never links, file names, paths or passwords. They are not uploaded
- Apart from transfer.it, BeeGet only contacts GitHub to check for new versions. No personal data is sent, and you can turn it off in Options. If you use the one-click 7-Zip install, winget (built into Windows) downloads it
- Link passwords are never saved. Archive passwords are encrypted with Windows DPAPI and can only be read by the same Windows account on the same computer
- Messages from senders may contain passwords, so they are encrypted too. CSV exports include them, so check before sharing
- Options, the list and passwords (`settings.ini`, `tasks.json`, `history.json`, `stats.json`, `passwords.dat`) are kept in the program folder
- **Do not share a program folder you have used**: `tasks.json` contains links and decryption data. Share this page or a fresh download instead
- To reset options, exit BeeGet and delete `settings.ini`. Uninstalling keeps the files listed above
- Archive passwords are passed to 7-Zip or WinRAR on the command line, where other programs on the same computer may be able to see them
- BeeGet checks that files are complete, not that they are safe. Scan files from unknown sources before opening them

Only download files you are entitled to, and follow the transfer.it terms of service.

## Development

```
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest tests
```

Double-click `build_exe.bat` to package it yourself; the result is in `dist`. The installer also needs [Inno Setup](https://jrsoftware.org/isinfo.php).

Click **Run workflow** for the build workflow in Actions to run the tests, then package the app and create a draft release if they pass. Clicking **Publish** makes it public and creates the tag.

Interface text is written in Chinese, with English in `lang.py`. The tests fail if a translation is missing.

## Built with

[transferit-py](https://github.com/viperadnan-git/transferit-py), [PySide6](https://doc.qt.io/qtforpython-6/), [httpx](https://www.python-httpx.org/), [PyCryptodome](https://www.pycryptodome.org/)

## License

[MIT](LICENSE)

Licenses of third-party components are in [licenses](licenses/README.txt). The packaged versions include the full texts.
