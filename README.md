<p align="center"><img src="docs/main.png" width="900" alt="BeeGet 主畫面"></p>

# BeeGet

**繁體中文** ｜ [English](README.en.md)

Windows 上的 [transfer.it](https://transfer.it) 下載工具。複製連結就能排隊下載，斷線會續傳，下載完自動解壓縮。

> 非官方工具，與 transfer.it、MEGA 沒有任何關係。截圖內容為示範資料。

## 功能

- **排隊下載**：同時下載 1～20 個，完成一個自動補下一個，順序可以拖曳調整，或按欄位標題排序
- **依連結分組**：同一個連結的檔案收成一組，顯示整組進度，可以一鍵全部收合或展開
- **自動偵測連結**：複製 transfer.it 連結就跳出視窗，接著複製的文字會填入解壓縮密碼，確認後才下載
- **提早檢查密碼**：RAR5 檔案一開始下載就檢查解壓縮密碼，不對會馬上提醒
- **重複檔案提醒**：加入名稱和大小相同的檔案時，先問要不要略過
- **共用密碼**：一次複製多個連結時，密碼只要複製或輸入一次
- **重新下載**：檔案損壞或被刪除時，按右鍵就能重新下載；新檔案檢查完才換掉舊的
- **斷線續傳與驗證**：斷網時會等待，恢復後自動繼續；重開程式也能接著下載，每個檔案都會檢查內容是否完整
- **到期日排序**：先到期的先下載，3 天內到期顯示紅字並提醒
- **自動解壓縮**：使用 7-Zip 或 WinRAR（選的程式不能解時自動改用 7-Zip），支援密碼與分割檔，成功後預設直接刪除壓縮檔（可以改成保留或移到資源回收筒）；可以限制 CPU 用量，並在每組之間休息
- **磁碟空間檢查**：下載前預估空間（包含解壓縮），不夠會提醒，也會告訴你整份清單放不放得下；可設定至少保留多少；清出空間後自動繼續
- **排程**：定時開始、每天指定時段下載、分時段放慢、開機自動啟動，全部完成後關機、睡眠或休眠
- **連結檢查**：提前找出已過期或被刪除的連結，不用等到排程才發現；定時任務和放很久的連結會自動定期檢查
- **流量額度**：用完時自動改用網頁的下載方式；也不行才等待，並隔一段時間自動再試
- **深色模式、中英文介面**：預設跟隨 Windows
- **貼心提醒**：顯示預計幾點完成；使用手機熱點，或存到放不下大檔案的 FAT32 磁碟時，先提醒再下載
- **暫停 1 小時**：從右下角圖示暫停或限速，時間到自動恢復
- **自動化**：複製連結後直接下載、有人用電腦時自動放慢並顯示倒數、從留言找解壓縮密碼、一鍵安裝 7-Zip
- **記錄用途**：下載時寫下用途，自動保存寄件人留言和壓縮檔內容，之後用任何一項都找得到
- **整理清單**：搜尋、一鍵移到最前面、匯入與匯出連結，移除時可以一起刪除檔案
- **立即下載**：按右鍵就能讓急用的檔案先下載，不改變清單順序
- **做完再結束**：正在驗證或解壓縮時結束程式，可以等目前的做完才自動關閉
- **看得懂的狀態**：滑鼠移到狀態上就說明意思；移到右下角圖示，看得到速度和完成時間；按 F1 看快速鍵
- **下載紀錄**：搜尋以前下載過的檔案，也能匯出 CSV
- **統計**：今天、本月、全部的下載量，平均和最快速度，以及 7 天、30 天、12 個月的長條圖
- **音效**：完成或失敗時播放，可以自選聲音
- **其他**：速度上限、下載前勾選檔案、重複下載處理、縮到右下角執行

| 新增下載 | 選擇檔案 |
|---|---|
| ![新增下載](docs/add.png) | ![選擇檔案](docs/pick.png) |

<p align="center"><img src="docs/dark-main.png" width="900" alt="深色模式"></p>

| 解壓縮設定 | 排程與速度 |
|---|---|
| ![解壓縮設定](docs/extract.png) | ![排程與速度](docs/options.png) |

| 下載紀錄 | 統計 |
|---|---|
| ![下載紀錄](docs/records.png) | ![統計](docs/history.png) |

## 安裝

在 Windows 11 上測試；Windows 10（1809 以上）可以安裝，但沒有測試過。到 [Releases](https://github.com/AbelNP/BeeGet/releases/latest) 下載：

| 檔案 | 適合 |
|---|---|
| `BeeGet-版本-setup.exe` | 一般使用者。安裝到自己的帳號，不需要系統管理員權限 |
| `BeeGet-版本-portable.zip` | 不想安裝的人。解壓縮後執行 `BeeGet.exe` |

要自動解壓縮，需要 [7-Zip](https://www.7-zip.org/)（免費）；第一次開啟時可以直接按「一鍵安裝 7-Zip」。也可以使用 WinRAR 7.13 以上版本（解 7z 仍需要 7-Zip）。

### 出現安全警告時

程式沒有數位簽章，而且用 PyInstaller 打包，Windows 或防毒軟體可能會顯示警告或誤判。請先確認檔案來自這個專案的 Releases，再用 PowerShell 核對雜湊值，要和同一頁的 `SHA256SUMS.txt` 相同：

```
Get-FileHash .\BeeGet-1.0.0-setup.exe
```

不符就不要執行。不放心的話，可以改用下面的方式直接執行原始碼。

### 從原始碼執行

需要 [Python 3.11 以上版本](https://www.python.org/downloads/windows/)。安裝 Python 時請勾選 **Add python.exe to PATH**。

1. 下載這個專案（**Code → Download ZIP**）並解壓縮
2. 雙擊 `run.bat`，第一次會自動安裝需要的套件

## 使用方式

### 複製連結，自動偵測

<p align="center"><img src="docs/flow.png" width="725" alt="複製連結、複製密碼、自動下載、完成"></p>

1. 開著 BeeGet，在瀏覽器複製 transfer.it 連結，「新增下載」視窗會自動跳出並填好連結
2. 壓縮檔有密碼的話，2 分鐘內接著複製密碼，會自動填入
3. 確認儲存位置，按「加入下載」
4. 清單顯示「需要下載密碼」時，按那一列的「輸入密碼」

### 更省事：直接下載

<p align="center"><img src="docs/auto.png" width="580" alt="複製連結、倒數 5 秒、自動下載"></p>

在「新增下載」視窗勾選「以後直接下載，不用再開這個視窗」，再按「加入下載」。之後複製連結，螢幕正中間會倒數 5 秒，時間到就自動加入，倒數時可以修改或取消。

這項功能預設關閉。以前下載過的連結仍會先問，避免重複下載。

詳細說明請看 [readme.txt](readme.txt)；遇到問題請看[疑難排解指南](TROUBLESHOOTING.md)。

## 網站改版

transfer.it 沒有公開 API，BeeGet 透過 [transferit-py](https://github.com/viperadnan-git/transferit-py) 存取，網站改版時可能暫時無法使用。程式偵測到時會提示；回報問題時，請附上「說明 → 複製診斷資訊」的內容（不含連結、檔名、路徑與密碼）。

## 到期日的限制

transfer.it 通常不會提供連結的到期時間。沒有資料時，程式會先下載較早上傳的檔案；知道到期日的話，請自己填寫。

## 隱私與安全

- 清單、設定和密碼都只存在你的電腦，不會傳給開發者
- 紀錄檔（`%LOCALAPPDATA%\BeeGet\logs`）只記錯誤種類與程式位置，不含連結、檔名、路徑與密碼，也不會自動上傳
- 除了 transfer.it，程式只會連到 GitHub 檢查新版本，不傳送個人資料，可以在「選項」關閉。按「一鍵安裝 7-Zip」時，由 Windows 內建的 winget 下載
- 下載密碼不存檔；解壓縮密碼以 Windows DPAPI 加密，只有同一台電腦的同一個 Windows 帳號能解開
- 寄件人的留言可能寫有密碼，所以也加密存放；匯出 CSV 時會包含留言，分享前請先檢查
- 選項、清單和密碼（`settings.ini`、`tasks.json`、`history.json`、`stats.json`、`passwords.dat`）都放在程式資料夾裡
- **不要直接把用過的程式資料夾分享給別人**：`tasks.json` 包含下載連結與解密資訊。請分享這個網頁，或重新下載的檔案
- 刪除 `settings.ini` 就會恢復預設值（請先結束程式）；解除安裝時，上面這些檔案會保留
- 解壓縮時，密碼會以命令列參數交給 7-Zip 或 WinRAR，同一台電腦上的其他程式可能看得到
- 程式只檢查檔案是否完整，不檢查是否安全，開啟來源不明的檔案前請先掃毒

請只下載你有權取得的檔案，並遵守 transfer.it 的服務條款。

## 開發

```
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest tests
```

雙擊 `build_exe.bat` 可以在自己的電腦打包，結果在 `dist` 資料夾；要做安裝檔需要先安裝 [Inno Setup](https://jrsoftware.org/isinfo.php)。

在 Actions 的 build 按「Run workflow」時，GitHub 會先測試，通過才打包並建立草稿 Release；按下 Publish 才會公開並建立標籤。

介面文字以中文撰寫，英文在 `lang.py`，漏翻時測試不會通過。

## 使用的專案

[transferit-py](https://github.com/viperadnan-git/transferit-py)、[PySide6](https://doc.qt.io/qtforpython-6/)、[httpx](https://www.python-httpx.org/)、[PyCryptodome](https://www.pycryptodome.org/)

## 授權

[MIT](LICENSE)

第三方元件的授權在 [licenses](licenses/README.txt)，安裝檔和免安裝版也附有完整條文。
