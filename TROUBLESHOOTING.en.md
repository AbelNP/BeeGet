# BeeGet troubleshooting guide

Start with the quick checks, which solve most problems. If they don't help, find your symptom below.

[繁體中文](TROUBLESHOOTING.md)


## Quick checks

1. Open the same transfer.it link in your browser. If it fails there too, the problem is the link or the network, not BeeGet.
2. Click the file in the list and read "Details" below the list. Hover over a red status to see the full reason.
3. Look at the bottom of the window for notices about disk space, the transfer quota or the connection.
4. Right-click the icon in the notification area, choose "Exit", open BeeGet again and click "Start". The list and partial downloads are kept. The X at the top right only hides the window; it does not exit.
5. Make sure you have the latest version. See "Help → About".


## 1. Installing and starting

### Windows says it protected your PC, or antivirus shows a warning

The files are not code-signed, so a warning can appear.

1. Check that the file came from the Releases page of the BeeGet project.
2. Check the hash. Run this in PowerShell and compare the result with `SHA256SUMS.txt`:

       Get-FileHash .\downloaded-file-name

3. Choose "More info → Run anyway" only if they match. If they differ, delete the file and don't run it.

Don't turn off your antivirus completely just to run BeeGet.

### Nothing happens when I open it, or new features are missing

BeeGet may still be running in the notification area. Opening it again only brings back the old window.

1. Find the BeeGet icon in the notification area. You may need to click "^" first.
2. Right-click it and choose "Exit".
3. Open the new version and check it under "Help → About".
4. Always replace `BeeGet.exe` and the `_internal` folder together, never `BeeGet.exe` alone.

### The portable version does not open

Extract the whole zip into a folder first, then run `BeeGet.exe` inside it. Don't run it from inside the zip, and don't copy `BeeGet.exe` alone. It needs the `_internal` folder next to it.

### run.bat says Python 3.11 is required

Python is missing or too old. Select "Add python.exe to PATH" when you install it.

### run.bat cannot install packages

Check your connection and run it again. On a restricted work network, ask the administrator to allow `pypi.org` and `files.pythonhosted.org`.

### run.bat stops working after I move the folder

Delete the `.venv` folder and run `run.bat` again.


## 2. Adding links

### The "Add downloads" window does not open when I copy a link

1. The link must start with `https://transfer.it/t/`.
2. In "Options", check that "Detect transfer.it links" is selected.
3. If the link is already in the list, BeeGet tells you so instead of opening the window.
4. If "Download right away without asking" is on, you get a countdown in the middle of the screen instead of the window.
5. You can also press Ctrl+V in the main window or drag the link into it.

### There is no countdown, and the "Add downloads" window opens instead

The countdown is off by default. The quickest way to turn it on is to select "From now on, download right away without this window" in the "Add downloads" window and click "Add to queue". Or, on the first page of "Options", select "Download right away without asking" and click "OK". A sample appears in the middle of the screen right away.

When it is on, the window still opens in these cases, and it tells you why:

- You downloaded the link before.
- There is an unfinished draft. Click "Add to queue" or "Cancel" first.

While the "Add downloads" window is open, new links go straight into it without a countdown. With two screens, the countdown appears on the one with the mouse pointer.

### I don't want the countdown

During the countdown, select "From now on, ask me in the window first". The window opens the next time you copy a link. To drop the current links too, click "Cancel". Or clear "Download right away without asking" in "Options".

### The countdown is too fast

Move the mouse over it to pause it. If it covers the password you want to copy, drag it aside. Click "Edit…" to change the folder, purpose or password. If the files were already added, remove them from the list.

### Some links were not put in the "Add downloads" window

Links already in the list are left out, and the window shows which ones. To download them again, click "Add anyway and download again".

### The window keeps saying "Reading links"

BeeGet tries several times when the site cannot be reached, for up to about two minutes per link. Files from the other links are added in the meantime. Click "Cancel" to stop. Links not added yet go back to the "Add downloads" window.

### The password is not filled in when I copy it

1. The "Add downloads" window must be open, or the countdown must be showing, and the password cell must be empty.
2. Copy the password within 2 minutes of copying the link. Text that looks like a sentence or an email address is not filled in; paste it into the password column instead.
3. Password managers may mark copied text as private. Paste it yourself in that case.

### "Needs password" or "Wrong password" before downloading

This is the password of the **link**, not of the archive. Click "Password" on that row.

If the copied text clearly says "Download password:", BeeGet uses it automatically.

### "Link expired" or "Not found"

The link no longer works, and retrying won't help. Ask the sender for a new one.


## 3. Downloading

### A file keeps waiting and never starts

- **Outside hours**: it is outside your download hours. Change them in "Options → Advanced → Schedule and speed".
- **Paused for now**: you chose "Pause for 1 hour" in the notification area. Click "Resume now" at the bottom of the window to continue.
- **On battery**: BeeGet is set to pause on battery. Plug in, or click "Download anyway".
- **Waiting for space**: the disk is too full. See section 5.
- **Waiting for quota**: the site's transfer quota is used up. See the next item.
- **Waiting for network**: transfer.it cannot be reached. Downloads continue by themselves once it can.
- **Anything else**: the "At once" limit is reached. The next file starts when one finishes.

### "Transfer quota used up"

This is a limit of the site, not a fault. When the regular download quota runs out, BeeGet switches to the website's own download method, the same one your browser uses. If that is refused too, it tries again after 1 minute, then waits longer each time, up to 30 minutes. Downloads continue where they stopped.

If you don't want to wait, click "Start", or "Try now" at the bottom of the window. BeeGet starts as many files as you have set.

### "The site is not allowing more files at once"

Files already downloading continue, but the site refused the others. BeeGet tries again every 1 to 2 minutes. If this happens often, lower the number of simultaneous downloads.

### "The site asked to slow down"

Too many requests were made in a short time. BeeGet waits as long as the site asks, then continues. If it happens often, lower "At once".

### A new file is not at the top

By default the earliest expiry comes first. Look at the arrow in the headings: with the arrow on "Size" or "File name", the list follows that order. Click "Expires" to go back. Files without an expiry date are placed by upload time.

### Downloads are slow

1. Check that "Speed limit" at the bottom right is "Unlimited".
2. Check whether the bottom of the window mentions slower hours, or the strip above the list says "Downloads slowed". Change them in "Options → Advanced → Schedule and speed".
3. Download the same file in your browser. If that is just as slow, the network or the site is the limit.
4. Set "At once" to between 1 and 3. More is not always faster.

### Downloads keep failing or stopping

1. Try the same link in your browser.
2. Turn off your VPN or try another network, such as a phone hotspot. Watch your mobile data with large files.
3. Then click "Retry" next to the file, or "Retry all" at the bottom of the window. Downloads continue where they stopped.
4. On an unstable network, raise the number of retries in "Options → Advanced → Downloads".

### "The download server closed the connection"

Your internet works, but the server that stores this file refuses to send it. BeeGet has already tried every download method. Click "Retry" later. If your browser can download the file, use the browser for now and report it with "Help → Copy diagnostics".

### "Verification failed repeatedly"

The data does not match the site's record. BeeGet has already retried. Try another network and click "Retry". If it still fails, ask the sender to upload the file again.

### "Cannot write the file"

1. Check that the folder still exists and that external or network drives are connected.
2. Check that you may write to that folder. Try your Downloads folder instead.
3. Close any program that may be using the file.
4. A USB drive formatted as FAT32 cannot hold a single file of 4 GB or more. BeeGet warns you when you add such a file, but it cannot know the size of extracted files in advance. Use a drive formatted as NTFS or exFAT.
5. Controlled folder access may be blocking BeeGet. You can allow it in Windows Security.

### There is no warning on a phone hotspot

BeeGet relies on a Windows setting. Open "Settings → Network & internet" in Windows and turn on "Metered connection" in the properties of the current connection.

### Windows shows a warning, or Word opens the file in Protected View

This is normal. Files from the internet are marked so that you can check the source first. If you are sure a file is safe, right-click it, choose "Properties" and select "Unblock".

### A finished file is missing from the list

"Active" shows only files that still need work. Finished files are under "Completed" on the left. You can also press Ctrl+H to open "Download history", select the file and click "Show file".


## 4. Extraction

### Archives are not extracted automatically

1. In "Options", check that "Extract archives after downloading" is selected.
2. Check that the line under "Program" says "Ready". If not, click "Install 7-Zip", or install [7-Zip](https://www.7-zip.org/) yourself and click "Find".
3. Check whether the strip above the list says "extraction and verification paused". You turned this on in Options; it continues some time after you leave the computer. The time can be chosen on the right of that strip.
4. If "Extract automatically" is set to "Only those with a password filled in", other archives are left alone.
5. Right-click the file and choose "Extract now".

### "Wrong password" after downloading

Click "Password" next to the file. You don't need to download it again. BeeGet has already tried any password in the sender's message. Check upper and lower case and any spaces at either end.

### "Needs parts"

Split archives such as `part1`, `part2` and `part3` can only be extracted once every part is there. Add the missing links, and don't rename the files.

If the parts come from different links, BeeGet asks before combining them. If you chose "No" and changed your mind, restart BeeGet and it asks again.

### "Install 7-Zip" is missing or fails

- The button only appears when no extraction program is found, when WinRAR is too old, or when some format cannot be extracted.
- It needs winget, which is part of Windows. Without it, download 7-Zip from the [official site](https://www.7-zip.org/).
- Windows may ask for permission. Click "Yes". Work computers may not allow it, so ask your administrator.

### "N files cannot be extracted without 7-Zip"

The program chosen in Options cannot open this format, and 7-Zip is not on the PC. Press "Set up", then "Install 7-Zip". Archives that were skipped are extracted afterwards.

| Chosen program | zip | 7z | rar |
|---|---|---|---|
| 7-Zip (recommended) | yes | yes | yes |
| 7-Zip reduced version `7za.exe` | yes | yes | uses the full 7-Zip or WinRAR |
| WinRAR | yes | uses 7-Zip | yes |
| UnRAR | uses 7-Zip | uses 7-Zip | yes |

### WinRAR shows no extraction progress

WinRAR does not report progress for zip files, so BeeGet only shows "Extracting". To see a percentage, choose 7-Zip in "Options → Advanced → Extraction".

### Extracted file names are garbled

The zip was made on Windows in another language and does not say which encoding it uses, so the program has to guess. Extract it with the other program, or ask the sender for a 7z file.

### Extraction failed

Select the file. "Details" at the bottom gives the reason:

| Reason shown | What to do |
|---|---|
| The compression method is not supported | Update 7-Zip, then press "Retry" |
| The archive is incomplete or damaged | Download it again. If it still fails, ask the sender to upload it again |
| Not a valid archive | Ask the sender to check the file |
| Not enough memory, or in use by another program | Close other programs, then press "Retry" |
| A code with a message | Open the file in 7-Zip directly and see whether it fails too |

BeeGet verifies every download against the site. If a fresh download still fails, the uploaded file is usually the problem. Right-click the file and choose "Download again…". For split archives, one part can be downloaded on its own.

### "Resting until…"

This is the break you set in Options, not a freeze. Click "Skip" to continue now.

### The computer gets slow or hot while extracting

In "Options → Advanced → Extraction":

- Set "Extraction load" to "Quiet".
- Set "After each archive" to rest for 3 minutes.


## 5. Disk space

### Not enough space when downloading again

The old file stays until the new one has been verified, so space for both is needed. Free up space, or delete the old file yourself first.

### Not enough space, although the disk is not full

- BeeGet always keeps at least 1 GB free. You can change the amount in "Options → Advanced → Downloads".
- During extraction, the archive and the extracted files exist together, so you need about twice the size of the archive, sometimes more.

What you can do:

1. Free up some space. BeeGet then continues by itself.
2. Choose another disk when you add a link.
3. In "Options", set "After extraction" to delete the archive (the default). This cannot be undone. For archives you kept earlier, use "Tools → Delete extracted archives".
4. Empty the Recycle Bin. Files in it still use space.


## 6. Schedules, sleep and shutting down

### A scheduled download did not start

1. BeeGet must be running. It can stay in the notification area.
2. The computer must not be off or asleep. Closing a laptop lid usually puts it to sleep.
3. Turn on "Start BeeGet" under "When Windows starts" in "Options".

### BeeGet does not start with Windows

Open "Startup apps" in Task Manager and check that BeeGet is not disabled. Work computers may restrict this.

### The computer did not shut down when everything finished

1. Turn on "When done: shut down" in the "Tools" menu, or tick "This time," in Options. A yellow button then appears on the toolbar. It applies only once.
2. By default the computer stays on if a file failed. Select "Do it even if some files failed" in "Options → Advanced → Schedule and speed" to change this.
3. It also stays on while there are paused or scheduled files, links that need a password, or archives that are not extracted. The reason is shown in a notification and at the bottom of the window.
4. If you chose hibernate and the computer does not support it, BeeGet shuts it down instead.


## 7. List, settings and passwords

### The list is empty

1. Check that you opened the same copy of BeeGet as usual. Each program folder has its own list.
2. Choose "Show settings file" from the "Tools" menu and look for `tasks.json`.
3. To restore the backup, exit BeeGet, rename `tasks.json` to keep it, then copy `tasks.backup.json` and rename the copy to `tasks.json`.

Don't delete `.part` files. Partial downloads continue from them after you add the links again.

### There are `.part` files in the folder

These are files still being downloaded; they are renamed after verification. Windows may not update their date and size right away, so they can look stuck. Search for the name under "Active" first, and keep the file if it is there.

To remove ones you no longer need, use "Tools → Clean up leftover files". It lists only files that are no longer in the list.

### "The list file is in use by another program"

Antivirus or cloud sync is temporarily locking `tasks.json`. Your files are added back automatically once it can be read, so keep BeeGet open. If it does not recover, make sure the program folder is not inside a synced folder.

### Some entries in the download list could not be read

Only the damaged entries were skipped. The original file is kept as `tasks.bad-date.json`.

### Saved passwords don't work on a new computer

Only the same Windows account on the original computer can read them. Enter them again. The download history is kept, but without the original links, and BeeGet no longer warns you about files you downloaded before.

### I want the default settings back

Open Options and click "Restore defaults" at the bottom. Your download list, passwords and history are not affected.

### "Verifying" or "Waiting to verify" takes a long time

After a download, BeeGet reads the whole file once to make sure it is not damaged, and shows the percentage. Large files on slow disks take longer; a 20 GB file on an external disk can take several minutes.

Only one file is verified or extracted at a time on the same disk, because taking turns is faster than doing both at once. If you exit or pause while a file is being verified, it is not downloaded again, but verification starts over.

### A blue bar stays above the list

This is the countdown for "While I use the PC". It means slower downloads or paused extraction and verification is turned on. Things go back to normal after you have been away for the time chosen on the right of the bar. To turn it off, clear the boxes in "Options → Advanced → Schedule and speed".

### No sound is played

1. In "Options → Advanced → Notifications", check that the event is not set to "None", then press "Play".
2. By default nothing plays while a video or game is in full screen.
3. If "Play" is silent too, check that BeeGet is not muted in the Windows volume mixer.

### Buttons are missing from the toolbar

Right-click the toolbar to add "Up", "Down", "Folder" and "When done: shut down". Everything is still available from the menus.

### A window is too large, too small or off the screen

Choose "Reset window sizes" from the "Tools" menu.


## 8. The site may have changed

transfer.it has no public API, so BeeGet can stop working when the site changes.

1. Try another network first. Work and public networks can also intercept connections.
2. Check for a new version.
3. If there is none, report the problem as described below. Until it is fixed, download with your browser.


## 9. Reporting a problem

Please include:

1. **What you did**, step by step.
2. **What happened**, with the exact text or a screenshot.
3. **What you expected**.
4. **Diagnostics**: choose "Copy diagnostics" from the "Help" menu and paste the text.

The diagnostics contain no links, file names, paths or passwords. Screenshots may show file names, so cover them first.

**Do not share** `tasks.json` or `tasks.backup.json`. They contain your links and decryption data. Keep `history.json` and `settings.ini` to yourself too; they contain file names, purposes and folder locations.
