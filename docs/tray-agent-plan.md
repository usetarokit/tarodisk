# 系統匣常駐（背景小幫手）實作規劃

狀態：規劃稿，尚未實作。目標版本：0.3.x 系列（例如 0.3.7）。

## 1. 目標與原則

- 視窗關閉後，右下角留一個小圖示，負責三件事：**空間不足提醒、硬碟健康提醒、閒置時的每日掃描**，外加每日檢查更新。
- **打遊戲、跑 AI 時不能有感**：背景只剩每 10 分鐘一次、幾乎零成本的剩餘空間查詢。
- **預設不打擾**：常駐、開機啟動、背景掃描都要使用者自己打開（見第 9 節待決定事項）。
- 不增加新的第三方套件（`requirements-build.txt` 有雜湊鎖定；`pystray` 還需要 Pillow）。

## 2. 現況（從程式碼確認）

| 項目 | 現況 | 對規劃的影響 |
|---|---|---|
| 主介面 | `web_desktop.run()`：WebView2 視窗（GUI 程序）＋ `_controller` 子程序（隱藏的 Tk 與 `app.App`），兩個程序透過 Pipe 溝通 | 視窗開著時至少有 2 個 Python 程序，再加上 WebView2 的多個程序，記憶體偏重，不適合隱藏起來常駐 |
| 關閉 | `Bridge.window_close` → `Controller.request('close')` → `App.close()`，有工作進行中會先詢問 | 常駐小幫手不需要改這段，視窗照舊完整結束 |
| 掃描 | `App.start_scan` / `App.finish_scan`（`app.py:1473`、`app.py:1846`）呼叫 `engine.scan_to_file`，接著寫 `last-scan.json`、刪掉舊資料庫、記錄 `scan_rates`、自動存 baseline | 收尾邏輯都綁在 Tk 的 App 裡，背景掃描要先把它**抽成不依賴 UI 的函式** |
| MFT 掃描 | `ntfs.py` 讀 MFT，需要**系統管理員權限**；沒有權限時改成逐一走訪資料夾（重很多） | 背景掃描的權限是關鍵決定（第 9 節） |
| 健康 | `disk_health.collect()` 每次啟動 PowerShell 執行 `Get-Disk`／`Get-PhysicalDisk`，另外用 `disk_ata.py`、`disk_nvme.py` 直接讀 SMART | PowerShell 啟動很貴；直接讀 SMART 可能把休眠中的 HDD 喚醒 |
| 更新 | `updates.due()` 已有每日檢查的邏輯；`selfupdate.start_setup` 以 `/SILENT` 執行 Setup | 小幫手可以重用 `updates.check`；更新前必須讓小幫手先結束 |
| 安裝程式 | `installer.iss`：`CloseApplications=yes`、`PrivilegesRequired=lowest` | Restart Manager 不一定關得掉只有隱藏視窗的程序，要自己處理 |
| 設定 | `i18n.read_settings()` / `update_settings()`，存放在 `%LOCALAPPDATA%\TaroKit\DiskInspector\settings.json` | 新設定沿用同一個檔案 |

## 3. 架構：獨立的輕量小幫手程序

**建議：** 同一個 exe 用 `TaroKitDiskInspector.exe --agent` 啟動一個獨立的小程序，負責系統匣圖示和排程。主視窗關閉時照舊完全結束。

```
┌────────────────────────────┐      點圖示「開啟」      ┌──────────────────────────────┐
│ 小幫手 --agent（常駐）       │ ───────────────────────▶ │ 主介面（照舊）                 │
│ ・系統匣圖示與選單            │   啟動 exe（不帶參數）     │ ・WebView2 GUI 程序            │
│ ・排程器（每分鐘醒來一次）     │                          │ ・_controller（Tk＋App）       │
│ ・空間／健康／更新檢查         │ ◀─────────────────────── │ 開啟時持有 UI mutex             │
│ ・閒置時的背景掃描             │   UI mutex＋具名事件       │ 開始手動掃描時通知小幫手停下      │
└────────────────────────────┘                          └──────────────────────────────┘
```

為什麼不把主視窗藏起來就好：

- 記憶體：主介面藏起來仍要約 630 MB，而且會隨掃描結果變大；小幫手約 6 MB（工作管理員的數字，見第 3.1 節實測）。
- 合併成一支程式也不划算：Python 把掃描結果載入後，關掉視窗也很難把記憶體還給系統，常駐程式會一直停在「開過主介面」後的大小。主介面用另一支程式開，關掉時整支結束，記憶體就全部還回去。
- 穩定：主介面當掉或被關閉，小幫手不受影響；反之亦然。
- 代價：從圖示開主介面是冷啟動，約等於現在的啟動時間（啟動畫面至少 2 秒，`SPLASH_SECONDS`）。

### 3.1 實測記憶體（2026-12-13，Windows 11，20 個邏輯處理器）

以**私有工作集**（Private Working Set）比較，這就是工作管理員「記憶體」欄顯示的數字，各程序加總不會重複計算。工作集（Working Set）把共用的 DLL 在每個程序各算一次，加總會灌水，只列在備註當參考。

| 對象 | 程序數 | 私有工作集（工作管理員） | 備註 |
|---|---|---|---|
| 最小 Python 系統匣程式（`Shell_NotifyIconW`＋每 5 秒查剩餘空間） | 1 | **約 6 MB** | 工作集約 19 MB |
| 同上，多建立一個隱藏的 Tk | 1 | 約 12 MB（私有記憶體） | 小幫手不需要 Tk |
| 同上，多 `import app` | 1 | 約 23 MB（私有記憶體） | 小幫手應該只載入需要的模組，不要載入 `app` |
| **TaroDisk 完整介面**（啟動 25 秒後） | 8 | **約 630 MB** | controller（Tk＋App）422 MB、GUI 程序 75 MB、WebView2 6 個程序共 135 MB |
| **MangoDisk 常駐**（主視窗未開） | 9 | **約 264 MB** | 主程式 40 MB、WebView2 約 222 MB（兩個 renderer 共 140 MB）；工作集加總約 726 MB。之前一次量測，平均 CPU 約為單核心的 3.7%（全機約 0.2%） |

結論：

- MangoDisk 常駐的大頭是 **WebView2**（約 222 MB），它的 Rust 主程式只有 40 MB。
- TaroDisk 的大頭是 **controller 程序**（422 MB），因為它載入了上次掃描的結果。這個數字會隨掃描的檔案數變大（另一次 20 秒時的量測，工作集只有 109 MB），這正是不能讓主介面常駐的原因。
- **我們的小幫手不帶 WebView2，也不載入掃描結果**，私有記憶體約 6 MB，是 MangoDisk 常駐的 1/40 左右。這是可以寫進行銷文字的優勢，但實作完成後要用正式版本重新量一次。
- Python 直譯器的基本成本約 6 MB（私有）／19 MB（工作集），和 Rust 原生程式的差距可以忽略。
- MangoDisk 的 CPU 用量來自每 1–3 秒的即時監控取樣。我們只有每 10 分鐘查一次空間，閒置時的 CPU 接近 0。
- 限制：以上都是單次快照。剛啟動的程式工作集偏高，執行很久的程式可能已經被 Windows 回收部分記憶體；每日健康檢查會暫時啟動 PowerShell，那 1–2 秒會多用幾十 MB，結束後釋放。

### 3.2 參考：MangoDisk 的常駐做法

[MangoDisk](https://github.com/harry0703/MangoDisk)（Tauri／Rust，GPL-3.0）的常駐是**即時系統監控**：在工作列、系統匣或浮動視窗顯示 CPU、GPU、記憶體、網路和磁碟用量。它**沒有**背景排程掃描、沒有空間不足提醒，也不發 Windows 系統通知（連新版本提示都只顯示在自己的面板裡）。所以「閒置時每日掃描＋空間／健康提醒」仍然是 TaroDisk 的差異化功能。

採用的做法（參考設計，不複製程式碼）：

| 做法 | MangoDisk | 我們怎麼用 |
|---|---|---|
| 開機啟動以 OS 為準 | 開機啟動的狀態直接讀系統登錄，不在自己的設定檔另存一份布林值 | 不設 `agent_autostart`，開關狀態直接讀 Run 機碼（第 7 節） |
| 開機時才隱藏 | 只有「開機啟動」**而且**「常駐已開啟」時才不顯示主視窗 | 開機以 `--agent` 啟動時，常駐若已被關閉就直接結束 |
| 需要時才載入 | 讀取元件只在需要時建立，不需要時就釋放 | 健康檢查、更新檢查的模組在要執行時才 import，做完不留大型物件 |
| 錯過不累積 | 每 5 秒檢查是否到期；改設定、睡眠醒來、系統時間跳動都重新計時 | 第 5 節的排程規則 |
| 失敗退避 | 更新檢查失敗依 1、5、30、60 分鐘重試；健康讀取失敗 30 秒後重試 | 各項檢查失敗依 30 秒、1、5、30、60 分鐘重試，不影響下一次正常排程 |
| 前景視窗事件 | 監聽前景視窗切換（`SetWinEventHook`），有變化就立刻檢查是否全螢幕 | `idle.py` 加上同樣的事件，背景掃描能更快停下 |
| 不要求管理員權限 | 排程功能不用 Windows 服務、不要求管理員權限、不建立工作排程器工作 | 第 9 節權限決定的參考 |

### 程序間協調（具名核心物件，全部在 `Local\` 命名空間）

| 名稱 | 誰建立 | 用途 |
|---|---|---|
| `Local\TaroKitDiskInspector.Agent` mutex | 小幫手 | 只允許一個小幫手；安裝程式用它判斷小幫手是否在執行 |
| `Local\TaroKitDiskInspector.UI` mutex | `_controller` 啟動時 | 主介面開著時，小幫手**不做背景掃描** |
| `Local\TaroKitDiskInspector.AgentQuit` event | 小幫手等待 | 安裝程式、一鍵更新、設定頁「關閉常駐」用來請小幫手結束 |
| `Local\TaroKitDiskInspector.ScanYield` event | 小幫手等待 | 使用者在主介面開始手動掃描時，請背景掃描立刻停下 |

## 4. 新增與修改的檔案

| 檔案 | 內容 |
|---|---|
| `agent.py`（新） | 小幫手主程式：單一實例、訊息迴圈、排程器、各項檢查、通知 |
| `tray.py`（新） | 用 ctypes 呼叫 `Shell_NotifyIconW`：建立隱藏視窗、圖示、右鍵選單、氣球通知（Windows 10/11 會顯示成系統通知）；處理 `TaskbarCreated` 訊息，Explorer 重啟後重新加回圖示 |
| `idle.py`（新） | 判斷「現在適不適合做重的事」：`GetLastInputInfo`、`SHQueryUserNotificationState`、GPU 使用率（PDH 計數器 `\GPU Engine(*)\Utilization Percentage`）、磁碟忙碌度（PDH `\PhysicalDisk(_Total)\% Idle Time`）、`GetSystemPowerStatus`；另外提供 `background_mode()`，以 `PROCESS_MODE_BACKGROUND_BEGIN/END` 降低 I/O 與 CPU 優先權 |
| `scanjob.py`（新） | 把 `App.start_scan` 和 `App.finish_scan` 裡不屬於 UI 的部分抽出來：建立暫存資料庫 → `engine.scan_to_file` → 寫 `last-scan.json` → 刪除舊資料庫 → 記錄 `scan_rates` → `engine.auto_save_baseline` → `scansummary.build`。**App 改成呼叫同一套函式**，避免兩份收尾邏輯日後不一致 |
| `agentstate.py`（新） | 讀寫 `agent-state.json`：上次完整掃描、上次健康檢查、各磁碟上次的健康狀態、空間警報等級、今天背景掃描嘗試次數。檔案大小固定，不會隨檔案數量變大 |
| `app.py` | `main()` 加入 `--agent`、`--agent-smoke-test`；`finish_scan` 改用 `scanjob`；開始手動掃描前設定 `ScanYield` |
| `web_desktop.py` | `_controller` 啟動時建立 UI mutex；`Controller.settings` 與 `configure` 加入新設定；設定變更時啟動或結束小幫手 |
| `frontend/src/Preferences.vue` | 新增「背景小幫手」區塊（第 7 節） |
| `native/tarodisk-scanner` | 加 `--background` 參數，由掃描器自己呼叫 `SetPriorityClass(GetCurrentProcess(), PROCESS_MODE_BACKGROUND_BEGIN)`。這個模式只對呼叫者自己的程序有效，不會從小幫手繼承 |
| `disk_inventory.py`（新） | 用 ctypes 直接向 Windows 查磁碟清單，取代 PowerShell（見第 4.1 節） |
| `disk_health.py` | `collect()` 先用 `disk_inventory`，失敗才退回 PowerShell；新增「跳過休眠中磁碟」：先用 `GetDevicePowerState` 檢查，休眠中的 HDD 不讀 SMART |
| `selfupdate.py` | `start_setup` 前先設定 `AgentQuit`，等小幫手結束（最多 5 秒） |
| `installer.iss` | 見第 8 節 |
| `locales/*.json`（8 個） | 新增 `agent.*`、`tray.*`、`settings.agent.*` 等字串 |
| `tests/test_agent.py` 等 | 見第 10 節 |

### 4.1 健康檢查改用 Python 直接讀取，不開 PowerShell

**現況：** `disk_health.collect()` 每次都啟動一個 PowerShell，用 `Get-Disk`、`Get-PhysicalDisk`、`Get-Partition`、`Win32_DiskDrive` 查磁碟清單。真正的 SMART 數值早就由 `disk_ata.py`、`disk_nvme.py` 直接讀取。實測（2026-12-13，兩顆 NVMe）：PowerShell 清單每次 **1.7–2.0 秒**，而且每次都多開一個程序。

**做法：** 新增 `disk_inventory.py`，用 ctypes 直接呼叫 Windows API，輸出和現在 PowerShell 一樣的欄位，讓 `_normalize` 以後的流程完全不用改：

| 欄位 | 現在（PowerShell） | 改成（直接呼叫） |
|---|---|---|
| 磁碟編號清單 | `Get-Disk` | 依序開啟 `\\.\PhysicalDrive0`、`1`、`2`…（存取權限給 0，不需要系統管理員權限），開不了就停止。若遇到編號跳號，改用 `SetupDiGetClassDevs(GUID_DEVINTERFACE_DISK)` 列舉 |
| 型號、匯流排類型 | `Get-Disk.FriendlyName`、`BusType`；`Win32_DiskDrive.Model` | `IOCTL_STORAGE_QUERY_PROPERTY` → `StorageDeviceProperty`（`STORAGE_DEVICE_DESCRIPTOR` 的 VendorId、ProductId、BusType）。`disk_ata._property` 已經這樣讀 BusType，可以共用 |
| SSD／HDD | `Get-PhysicalDisk.MediaType`；NVMe 視為 SSD | `StorageDeviceSeekPenaltyProperty`（`engine._query_seek_penalty` 已經有）；NVMe 仍視為 SSD |
| 磁碟機代號對應 | `Get-Partition -DiskNumber` | 對每個磁碟機代號開啟 `\\.\C:`，查 `IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS`。跨多顆磁碟的磁區（例如 RAID、儲存空間）會回傳多個編號，沿用 `_normalize` 現有規則：歸屬不明確就不顯示代號 |
| 健康狀態 | `Get-Disk.HealthStatus`、`OperationalStatus` | `StorageDeviceManagementStatus` 屬性（Windows 10 1803 以後才有，回傳 Healthy／Warning／Unhealthy 和運作狀態）。不支援時用 `IOCTL_STORAGE_PREDICT_FAILURE`（SMART 預測故障旗標），再和 `disk_ata`／`disk_nvme` 直接讀到的狀態取較差者（現有的 `_worst_status`） |

**原則：**

- **不讀序號**：`STORAGE_DEVICE_DESCRIPTOR` 裡有 SerialNumberOffset，一律略過，維持現在「序號不離開查詢程序」的隱私承諾。
- **保留 PowerShell 當備援**：直接查詢失敗、或一顆磁碟都沒查到時，才退回現在的 PowerShell 路徑；主介面和小幫手都走同一個 `collect()`。
- **全部唯讀**：只用查詢類 IOCTL，不送出任何寫入或設定指令。
- **主介面也受惠**：儀表板的健康卡片不用再等 1–2 秒的 PowerShell。

**要驗證的地方：**

- `StorageDeviceManagementStatus` 在不同驅動程式上的支援度（Intel RST、AMD RAID、USB 外接盒），以及它和 `Get-Disk.HealthStatus` 是否總是一致。這一點要先在實機上確認，再決定能不能取代。
- 一次性的比對工具：同一台電腦上，直接查詢和 PowerShell 的輸出（編號、型號、匯流排、SSD／HDD、代號、狀態）必須完全相同。在開發機、一台有 SATA HDD 的電腦，以及有 USB 外接碟的情況各跑一次。
- 量直接查詢的耗時，目標 < 100 毫秒。

## 5. 排程規則

小幫手每 60 秒醒來一次，用一個**純函式**決定要做什麼（方便測試）：

```python
def next_actions(now, state, settings, signals) -> list[str]:
    ...  # 回傳 'space'、'health'、'update'、'scan' 的子集合
```

| 檢查 | 頻率 | 前提條件 | 成本 |
|---|---|---|---|
| 剩餘空間 | 每 10 分鐘 | 不需要 | `GetDiskFreeSpaceExW`，不讀磁碟 |
| 健康 | 小幫手啟動 5 分鐘後一次，之後每 24 小時（可設定 12／24 小時） | 跳過休眠中的 HDD；`QUNS_BUSY` 或全螢幕 D3D 時延後 | 改用直接查詢後只有幾個查詢指令＋每顆磁碟幾個 SMART 指令，不另開程序（第 4.1 節）；退回 PowerShell 時約 2 秒 |
| 檢查更新 | 沿用 `updates.due()`（每日） | 已開啟自動檢查更新 | 一次 HTTPS 請求 |
| 背景完整掃描 | 每天一次（可設定每天／每週／關閉） | 第 6 節的閒置條件**全部**成立 | 讀 MFT 加寫入 SQLite，重 |

錯過不補做：例如電腦整天都在忙，就等下一個閒置時段；開機後 15 分鐘內不做背景掃描。

計時規則（參考 MangoDisk）：

- 到期時間用牆上時鐘記錄在 `agent-state.json`，所以睡眠的時間也算進間隔裡。
- 偵測到睡眠醒來（`WM_POWERBROADCAST` 的 `PBT_APMRESUMEAUTOMATIC`）或系統時間跳動（`WM_TIMECHANGE`）時，重新計時，不要醒來就一次補做全部檢查。
- 改了相關設定也重新計時。
- 任何一項檢查失敗時依 30 秒、1、5、30、60 分鐘退避重試；成功一次就回到正常間隔。失敗不會讓下一次正常排程提前或延後。

## 6. 背景掃描：避開遊戲和跑 AI

### 開始條件（全部成立才開始）

1. 主介面沒開（沒有 UI mutex）。
2. 距離上次成功掃描 ≥ 設定的間隔（每天＝20 小時，避免時間一直往後推）。
3. 使用者**連續 10 分鐘**沒有鍵盤滑鼠輸入（`GetLastInputInfo`）。
4. `SHQueryUserNotificationState` 回傳 `QUNS_ACCEPTS_NOTIFICATIONS` 或 `QUNS_QUIET_TIME`（不是全螢幕、簡報模式或 D3D 全螢幕）。
5. **GPU 使用率連續 2 分鐘 < 15%**（用來抓跑 AI：跑 AI 時人通常不在電腦前，第 3 點會誤判成閒置）。
6. 磁碟閒置時間連續 2 分鐘 > 85%（用來抓下載、複製、載入模型）。
7. 插著電源（`GetSystemPowerStatus.ACLineStatus == 1`）。
8. 今天嘗試次數 < 3。

### 掃描中

- 小幫手在掃描期間進入 `PROCESS_MODE_BACKGROUND_BEGIN`；原生掃描器帶 `--background`。
- 每 2 秒重新檢查第 3–7 點；另外用 `SetWinEventHook(EVENT_SYSTEM_FOREGROUND)` 監聽前景視窗切換，一切換就立刻檢查是否全螢幕。**任何一點不成立就設定 cancel 事件**（`engine.scan_to_file` 已經接受 `threading.Event`），刪除這次的暫存資料庫。
- **用「取消後重來」取代「暫停後繼續」**：暫停的程序會一直開著檔案和資料庫，比較危險；而 `previous_db` 的增量掃描和 MFT 快取（`mft_cache.py`）會讓重來的成本低很多。
- 收到 `ScanYield` 事件（使用者打開主介面開始手動掃描）也立刻取消。

### 掃描範圍與權限

- 範圍：沿用使用者上次手動掃描的範圍（`last-scan.json` 的 `choice`／`folder`）；從沒掃過就不做背景掃描。
- 權限：見第 9 節第 1 點。

### 完成後

- 透過 `scanjob` 寫入 `last-scan.json`，主介面下次開啟時 `restore_scan` 就會顯示新結果。
- 系統匣提示文字更新為「上次掃描：今天 03:12」，**不跳通知**（不必要的打擾）。

## 7. 通知與設定

### 通知（全部可以個別關閉）

| 事件 | 觸發 | 防止重複 |
|---|---|---|
| 空間偏低 | 任一固定磁碟 < 10% **或** < 20 GB | 每個磁碟記錄目前等級，只有等級變差才通知；回升到門檻＋2% 以上才重新啟用 |
| 空間嚴重不足 | < 5% **或** < 5 GB | 同上 |
| 健康變差 | 某顆磁碟狀態從 `healthy` 變成 `warning`／`unhealthy`（`disk_health` 的狀態值） | 只在狀態改變時通知；磁碟以「編號＋型號」辨識，不使用序號（`disk_health` 的序號不會離開 PowerShell，維持這點） |
| 有新版本 | `updates.check` 回報較新版本 | 每個版本只提示一次；沿用 `updates.skipped()` |

- 全螢幕或專注模式時（`SHQueryUserNotificationState` 不是 `QUNS_ACCEPTS_NOTIFICATIONS`）先排隊，結束後再顯示。
- 點通知會用對應的 `--page` 開主介面，例如 `--page quick`。`_parse_startup_args` 已經支援這個參數。

### 右鍵選單

開啟 TaroDisk ／ 立即掃描（開主介面並開始掃描）／ 暫停背景工作 1 小時 ／ 設定 ／ 結束常駐

### 設定頁「背景小幫手」區塊（`settings.json` 的鍵）

| 鍵 | 預設 | 說明 |
|---|---|---|
| `agent_enabled` | `false` | 關閉視窗後保留系統匣圖示 |
| （不存）開機啟動 | 關 | **不寫進 `settings.json`**。開關狀態直接讀 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 裡有沒有 `"…\TaroKitDiskInspector.exe" --agent`，切換時直接新增或刪除這個值，避免兩邊不一致。開機啟動的小幫手發現 `agent_enabled` 為假時直接結束 |
| `agent_scan` | `'daily'` | `'off'`／`'daily'`／`'weekly'`（只在 `agent_enabled` 時有效） |
| `agent_space_alerts` | `true` | 空間提醒 |
| `agent_health_alerts` | `true` | 健康提醒 |
| `agent_health_hours` | `24` | 12 或 24 |

內部值一律用穩定的英文代碼，顯示文字在 UI 層呼叫 `t(...)`（AGENTS.md 規定）。

## 8. 安裝、更新與移除

- **更新前讓小幫手結束：**
  - 一鍵更新：`selfupdate.start_setup` 先設定 `AgentQuit`。
  - 手動執行 Setup：在 `installer.iss` 的 `[Code]` 加入 `PrepareToInstall`，設定 `AgentQuit` 事件並等 Agent mutex 釋放（最多 10 秒），逾時才結束該程序。不使用 `AppMutex`，因為在 `/SUPPRESSMSGBOXES` 下它可能讓靜默更新直接中止。
- **更新後重新啟動小幫手：** 主介面啟動時，如果 `agent_enabled` 為真但小幫手不在執行，就把它啟動起來。一鍵更新本來就會重新開啟主介面（`IsOneClickUpdate`），所以不必改 `[Run]`。
- **移除：** `[Code]` 的 `CurUninstallStepChanged` 先讓小幫手結束，再刪除 Run 機碼的值。
- **AppId 不變**（AGENTS.md 規定）。

## 9. 待決定事項

1. **背景掃描的權限（最重要）**
   - A（建議）：使用者開啟背景掃描時，如果已設定「一律以系統管理員身分執行」（`always_admin`），就建立一個「以最高權限執行」的工作排程器工作，在登入時啟動小幫手（只需要在設定時同意一次 UAC）。沒有管理員權限時，背景掃描改用走訪資料夾，並且**只在 SSD 上執行**（`engine.detect_storage_kind`），HDD 跳過。
   - B：背景掃描一律不用管理員權限，所有磁碟都用走訪資料夾。比較簡單，但大磁碟每天走訪一次，I/O 負擔明顯較重。
   - 參考：MangoDisk 的排程功能完全不要求管理員權限，也不建立工作排程器工作（第 3.2 節）。如果選 A，建議讓它成為使用者自己勾選的進階選項，而不是開啟背景掃描就自動要求 UAC。
2. **預設值：** 建議全部預設關閉，第一次關閉視窗時用一次性提示詢問「要不要保留在右下角？」；也可以選擇新安裝的使用者預設開啟。
3. **關閉按鈕的行為：** 建議開啟常駐後，關閉＝結束主介面但保留圖示；另一種做法是增加「縮小到系統匣」按鈕，關閉仍是完全結束。

## 10. 測試

| 測試 | 內容 |
|---|---|
| `tests/test_agent_schedule.py` | `next_actions` 純函式：各種時間、狀態、訊號組合；錯過不補做；20 小時規則；每日 3 次上限；開機 15 分鐘內不掃描 |
| `tests/test_agent_alerts.py` | 空間等級與回升門檻；健康狀態改變才通知；全螢幕時排隊 |
| `tests/test_scanjob.py` | 在產生的資料夾樹上跑 `scanjob`，確認 `last-scan.json`、舊資料庫刪除、baseline 都和手動掃描結果一致；取消時不留下暫存檔 |
| `tests/test_agent_ipc.py` | UI mutex 存在時不掃描；`ScanYield`／`AgentQuit` 會讓對應迴圈結束；同時啟動兩個小幫手時只留下一個 |
| `tests/test_disk_inventory.py` | 用假的 IOCTL 回應測試：各種 BusType、SSD／HDD、跨磁碟磁區、不支援 `StorageDeviceManagementStatus`、開啟失敗；確認從不讀序號；直接查詢失敗時會退回 PowerShell |
| `tests/test_idle.py` | 把各種 Win32 呼叫換成假的實作，確認判斷邏輯；任何一項讀取失敗都視為「忙碌」（寧可不掃） |
| `--agent-smoke-test` | 打包後確認小幫手能建立圖示並正常結束，加進 CI |
| 背景迴圈不能死 | 每項檢查都用 try/except 包起來，錯誤寫進 `errorlog`，迴圈繼續 |
| `py -3.12 check_i18n.py` | 必須回傳 0 |

**手動驗證（寫進 PR）：**

- 用打包後的正式版實測小幫手閒置時的記憶體與 CPU，並和第 3.1 節的數字比較：目標是私有工作集 ≤ 15 MB（工作管理員的數字）、閒置 CPU 接近 0。
- 確認小幫手沒有載入 `app`、`tkinter`、`webview`（可以在 `--agent-smoke-test` 檢查 `sys.modules`）。
- 實際開一個全螢幕遊戲，以及跑一個 GPU 推論，確認背景掃描不會開始；掃描進行中啟動它們，確認會在 2 秒內取消。
- 用 HDD 確認休眠中的磁碟不會被喚醒。
- 走一次完整的一鍵更新與手動 Setup，確認小幫手會結束、更新成功、之後重新啟動。

## 11. 分階段

| 階段 | 範圍 | 主要風險 |
|---|---|---|
| **0. 健康檢查不開 PowerShell** | `disk_inventory.py`、`disk_health.collect()` 改為直接查詢優先、PowerShell 備援；主介面立即受惠，可以先單獨發版 | 不同驅動程式的健康狀態不一致 |
| **1. 小幫手骨架** | `--agent`、系統匣圖示與選單、單一實例、開機啟動、空間提醒、每日健康提醒、每日檢查更新、安裝與更新處理、設定頁、i18n | 安裝與更新時結束小幫手 |
| **2. 背景掃描** | `scanjob` 重構（App 也改用它）、`idle.py`、原生掃描器 `--background`、取消後重來、權限處理 | 和主介面同時存取資料庫；判斷閒置的準確度 |
| **3. 異常增長提醒** | 背景掃描後用既有的 `growth_top`／baseline 比較，某個資料夾一天成長超過門檻（例如 10 GB）就通知 | 誤報（例如遊戲更新） |

每個階段各自發一個 0.3.x 版本。
