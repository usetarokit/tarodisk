# TaroDisk

[English](#english) · [正體中文](#正體中文)

![TaroDisk — 磁碟巡覽](docs/images/tarodisk-banner.png)

## English

Find out what fills your Windows drive and what it would take to recover the space. Quick Clean inventories known caches. A folder or drive scan reveals large files, duplicate content, old project outputs and locally stored AI models. The Games page lists how much space each installed PC game uses, with no drive scan needed.

**Free and open source · No account · Scans and cleans on your PC only**

### 🤖 Let your AI clean your drive: MCP + Skill built in

[Claude Code plugin, Claude Desktop extension and MCP clients](mcp/README.md) · [Windows setup](docs/ai-setup.md)

Your AI reads the caches, projects and AI models TaroDisk has already sorted out, digs deeper, checks its own picks and proposes a plan. **No file is touched until you press Start Cleaning.**

**One-step setup:** copy this line with the button on the right and paste it into Claude Code, Codex or another AI that can use your PC. It installs everything itself.

```text
Please install the TaroDisk MCP server and skill for me. Follow this guide step by step: https://raw.githubusercontent.com/usetarokit/tarodisk/master/docs/ai-setup.md
```

Then ask it: *"What is filling my C: drive?"* Needs TaroDisk 0.3.11 or later. [Setup guide](docs/ai-setup.md) · [How it works and privacy](#use-it-with-an-ai-assistant)

<details>
<summary>Already have TaroDisk? Set it up with commands</summary>

```powershell
$taro = "$env:LOCALAPPDATA\Programs\TaroKit Disk Inspector"
claude mcp add --scope user tarodisk -- "$taro\TaroDiskMCP.exe"   # Codex: codex mcp add tarodisk -- "$taro\TaroDiskMCP.exe"
$skills = mkdir -Force "$HOME\.claude\skills"                     # Codex: "$HOME\.agents\skills"
Copy-Item "$taro\_internal\skills\tarodisk" $skills -Recurse -Force
```

Then restart your AI program.

</details>

[![Dashboard with reclaimable caches, drive space and health, top space users and the space trend (demo data)](docs/images/dashboard-en.png)](docs/images/dashboard-en.png)

[![Space Overview: one treemap per drive, a block for every large folder (demo data)](docs/images/overview-en.png)](docs/images/overview-en.png)

| Quick Clean | Dev Artifacts |
| --- | --- |
| [![Quick Clean showing reclaimable space, safety ratings and cleanup methods](docs/images/quick-clean-en.png)](docs/images/quick-clean-en.png) | [![Dev Artifacts showing stale node_modules, .venv and Cargo targets](docs/images/projects-en.png)](docs/images/projects-en.png) |
| **AI Models** | **Games** |
| [![AI Models showing Hugging Face, Ollama, LM Studio and ComfyUI duplicates](docs/images/ai-models-en.png)](docs/images/ai-models-en.png) | [![Games showing per-game sizes across Steam, Xbox, Epic, Battle.net, Riot and HoYoPlay](docs/images/games-en.png)](docs/images/games-en.png) |
| **Installed Apps** | **Activity Log** |
| [![Installed Apps showing size, install date and last use of each program](docs/images/apps-en.png)](docs/images/apps-en.png) | [![Activity Log listing past cleanups and uninstalls with the space they freed](docs/images/history-en.png)](docs/images/history-en.png) |

### Dashboard

The app opens on a dashboard: free space on each fixed drive, caches that are safe to delete or need a decision, long-unused project artifacts, duplicate results, the space used by games, AI models and project artifacts, up to three suggested next steps, and the last cleanup and drive scan. It shows the latest saved results with their time, marks results from a stopped run as partial, and shows “—” instead of zero when something has not been calculated. On a fresh profile the Vue dashboard estimates cache size in the background. It reuses saved results on subsequent launches. The dashboard refresh button updates caches, projects, AI models and games. Use Start Scan on a drive card for a disk scan. Neither action deletes files. [Drive health](docs/drive-health.md) reads Windows status and available SMART counters once per session or on request. The optional administrator setting requests Windows authorization at the next launch. Cancelling opens the app with standard permissions. After two or more complete scans of the same scope, it also charts total size over time and lists the folders that grew most.

### Install v0.3.12

Download the installer or portable ZIP from [GitHub Releases](https://github.com/usetarokit/tarodisk/releases/tag/v0.3.12), then choose a method below. Both packaged editions include the runtime and support x64-compatible Windows 10 and 11.

| Edition | Getting started |
| --- | --- |
| Installer | Double-click `TaroKit-DiskInspector-Setup-0.3.12.exe`, complete the wizard, then open **TaroDisk** from Start (v0.3.12 binaries still carry the `TaroKit Disk Inspector` filename). |
| Portable | Extract all of `TaroKit-DiskInspector-Portable-0.3.12.zip` together. Run `TaroKitDiskInspector.exe` inside the extracted folder. |
| [Scoop](https://scoop.sh) | Run `scoop bucket add tarokit https://github.com/usetarokit/scoop-bucket`, then `scoop install tarokit/tarodisk`. This installs the portable edition. Update with `scoop update`, then `scoop update tarodisk`. |
| Source | Install Windows Python 3.12 with Tk, Node.js 22 and WebView2. Run `py -3.12 -m pip install pywebview==6.2.1 blake3`, `npm --prefix frontend ci` and `npm --prefix frontend run build`. From the folder containing `app.py`, run `py -3.12 app.py` or double-click `Start Disk Inspector.cmd`. |

> **Updating from v0.3.4 or earlier:** download and run the new installer once; your settings and results in `%LOCALAPPDATA%\TaroKit\DiskInspector` are kept. From v0.3.5 on, the installed edition offers **Update now** in the app. The new interface uses Microsoft Edge WebView2, which Windows 11 includes and Windows 10 gets with Edge; without it TaroDisk opens its original interface.

> **One edition is enough.** The installer and the portable edition (ZIP or Scoop) can be on the same PC, but they share the same settings and results and only one window opens at a time. Each one is updated separately, so keep the one you prefer.

> **Windows SmartScreen:** the first time you open the installer, Windows may show “Windows protected your PC”. This is expected for a new unsigned app and does not mean a virus was found: select **More info → Run anyway**. See [“Windows protected your PC”](#windows-protected-your-pc) below for why and how to check your download.

**Install from PowerShell.** Open PowerShell in the folder containing the installer and run the command below. It waits for silent installation to finish. Open the app from Start afterward.

```powershell
Start-Process -Wait -FilePath ".\TaroKit-DiskInspector-Setup-0.3.12.exe" -ArgumentList "/VERYSILENT","/NORESTART","/SP-"
```

### Windows protected your PC

The first time you open the TaroDisk installer, Microsoft Defender SmartScreen may show a blue window: “Microsoft Defender SmartScreen prevented an unrecognized app from starting.” It has not found a virus. Windows simply does not know this new program yet.

**How to continue**

1. Select **More info**.
2. Check that the app is `TaroKit-DiskInspector-Setup-<version>.exe` and the publisher reads **Unknown publisher**.
3. Select **Run anyway** and finish the setup wizard.

**Why it appears.** SmartScreen looks at two things: whether a program carries a paid code signing certificate, and how much download reputation the file has built up. TaroDisk is a free, open source personal project without a code signing certificate, which costs a fee every year, and each new version starts with few downloads, so Windows labels it unrecognized.

**Questions**

- **Does this mean it has a virus?** No. The window means Windows has not yet seen enough people run this file; it did not detect malware. When Microsoft Defender does detect a threat, it shows a different warning and blocks or quarantines the file.
- **How can I check my download was not changed?** Download only from [tarokit.com](https://tarokit.com/en/tarodisk/) or [GitHub Releases](https://github.com/usetarokit/tarodisk/releases). Every release includes `SHA256SUMS-<version>.txt`. Run `Get-FileHash .\TaroKit-DiskInspector-Setup-<version>.exe` in PowerShell and compare the hash with the one in that file. You can also upload the file to VirusTotal yourself.
- **How is the installer made?** The full source code is in this repository under GPL-3.0. Released files are built from it by Windows CI on GitHub Actions (`.github/workflows/windows.yml`), and the build logs are public.
- **Does TaroDisk upload my files or data?** No. Scanning and cleaning happen on your PC. The app only reads `release.json` from tarokit.com to check for a new version and sends no file names, paths, user names or identifiers. You can turn automatic update checks off in Settings. On the Games page, **Look Up Names Online** contacts the Steam store only after you press it and confirm.
- **Does the portable ZIP show it too? Will it appear every time?** The portable app may show the same window the first time you run it after extracting; continue the same way. It usually appears only the first time you open a freshly downloaded file. **Update now** in the installed edition checks the signature of the update information and the installer's size and SHA-256 before installing.

### First scan

Select a drive or folder and start a scan. Use the treemap to find the largest folders, or inspect duplicate files by full BLAKE3 hash. A source run without the BLAKE3 wheel uses SHA-256. For developer caches, open Quick Clean and read the cleanup method for each item before selecting it. Some caches can be rebuilt, while removing a model can require a large download. Start with ordinary user permissions. The NTFS MFT fast scan and certain cleanup operations require elevation.

Quick Clean previews the actual cache roots and cleans only the files recorded before confirmation. For command-only targets such as pnpm and Conda, run the tool directly to review its scope. In AI Models, matching names and sizes are candidates for full-content verification. Removing a verified duplicate requires a separate verified copy to remain.

**Games.** Open the Games page to see installed games from Steam, HoYoPlay, Epic, Xbox, Riot, GOG, EA, Ubisoft, Battle.net and standalone installs such as Genshin Impact or Wuthering Waves. It reads launcher libraries directly, so it needs no drive scan. A treemap or bar chart ranks games by size, and you can filter by platform or drive. Games are never deleted by the app. **Uninstall** hands off to Steam or Windows Settings, and the **Move to D: Guide** walks through each launcher's own move or library-folder option.

**Installed Apps.** Lists every desktop program Windows shows under Installed apps, with the measured size of its folder, its install date and when it last ran. A folder shared by several entries, such as a launcher and the games it installed, is counted once, and games take their size from the Games page. Filter by large programs, programs installed in the last 30 days or programs not used for 90+ days, or search by name or publisher. Last use comes from the Start menu and taskbar launch record; run the app as administrator to also read Windows' run record (Prefetch), which is much more complete. A program with no record shows “—” and is never listed as unused. **Uninstall** runs the program's own uninstaller after you confirm, the way Windows Settings does, and the list updates when it finishes. Then TaroDisk lists the folders the uninstaller left behind: the program folder is ticked, while settings and cache folders under AppData and ProgramData are matched by name only and left unticked, because they may hold settings, saved games or sign-ins. Nothing goes anywhere until you press the button, and ticked folders go to the Recycle Bin. Folders that belong to a program still installed, links and shared folders such as AppData itself are never offered. Store apps are not listed yet.

**Activity Log.** Every cleanup and uninstall is kept on the Activity Log page, newest first: what it removed, how much free space each drive gained, how long it took and what could not be done. It stays on your PC in `history.json` and keeps the last 300 operations.

### Use it with an AI assistant

TaroDisk lets an AI program look at your drive and propose a cleanup. It can start from what TaroDisk already sorted out (caches, rebuildable project folders, AI models, games), run its own read-only queries on the scan, review the exact files with what it knows about your work, and then send one plan.

**You decide.** A proposal opens a TaroDisk window with the exact files. Nothing is touched until you press **Start Cleaning** there. Files the AI picked itself always go to the Recycle Bin, and Windows, program and AppData folders are refused.

| Ask your AI | What TaroDisk gives it |
| --- | --- |
| What fills this drive? | Free space and Recycle Bin per drive, largest folders, who owns a folder and whether it may go |
| What grew since last week? | Folders and files that changed since an earlier scan |
| What can go? | Known caches, idle project folders, crash dumps, huge logs, old installers, copies proven identical, finished Git worktrees, unused programs and what uninstalled ones left |
| Undo that | Puts a cleanup back from the Recycle Bin, after you confirm |
| Keep this one | Remembers it, so no later proposal can include it |
| Is my SSD healthy? | Status, temperature and wear |

**You set the limits.** In **Settings** > **AI Assistants** you connect or disconnect Claude, Codex, Cursor, VS Code, Gemini CLI and others with one button, choose off, look only, or look and propose, hide private folders, and read what each AI asked for.

- **MCP** (Claude Desktop, Claude Code and other MCP programs): press **Connect** in Settings, or use `TaroDiskMCP.exe` in the TaroDisk folder as the command, or `py -3.12 mcp_server.py` from source. The [setup guide](docs/ai-setup.md) has the exact steps.
- **Skill and command line** (AI programs that use a terminal): copy [`skills/tarodisk`](skills/tarodisk/SKILL.md) into your AI program's skills folder. `py -3.12 mcp_server.py tools` lists every tool.

A fast scan needs the Windows administrator prompt each time; only the scan runs as administrator. **Privacy:** with a cloud AI, the results it asks for, including file and folder names, are sent to that AI's provider. Your account name is replaced with `%USERPROFILE%` or `%USERNAME%`, and file contents are never sent by TaroDisk. This applies only if you set it up.

### How it works

| Layer | Design |
| --- | --- |
| Desktop UI | Vue 3 and TypeScript run in pywebview (WebView2). A separate Python process retains Tk controllers and native dialogs. Use `py -3.12 app.py --classic` for the original interface. Source checkouts without a built frontend use the original interface. Background workers send progress events to the UI while scans run. |
| Storage analysis | `engine.py` indexes file metadata in SQLite. `ntfs.py` provides the optional NTFS fast scan. Scan results and settings are stored locally in `%LOCALAPPDATA%\TaroKit\DiskInspector`. Unexpected errors are written to `error.log` in the same folder (at most 1 MB); it stays on your PC, so you can attach it to a bug report. |
| Cleanup rules | `cleaners.py` defines known targets and cleanup methods. `verdict.py` classifies findings and explains them. Project markers help identify rebuildable dependency folders. |
| AI models | The inventory covers Hugging Face, Ollama and LM Studio. The ComfyUI audit compares model names against references in the workflow JSON and PNG files it finds. |
| Games | `games.py` reads launcher manifests and install records to list games and their sizes. `gametitles.py` holds the bundled localized game names. |
| Installed apps | `apps.py` reads the Uninstall registry keys, measures each program's folder, looks up its last run and, after an uninstall, finds the folders left behind. |
| Activity log | `history.py` keeps a capped log of every cleanup and uninstall in `history.json`. |
| Distribution | PyInstaller packages the app and resources. Inno Setup builds the installer. The interface supports English, Traditional Chinese (Taiwan and Hong Kong), Simplified Chinese, Japanese, Korean, Spanish and Brazilian Portuguese. |

### Build from source

Use Windows x64 Python 3.12 and Node.js 22. Run the resulting executable with `--web-smoke-test` to check Vue dashboard rendering using a temporary profile. The Windows workflow builds with Python 3.12.10, hash-locked dependencies, and Inno Setup 7.1.1. From the source directory, run:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements-build.txt
.\build.ps1 -PythonExe .\.venv\Scripts\python.exe
```

The script runs locale and regression checks, writes the portable ZIP and its SHA-256 checksum to `release\`, and includes the installer and its checksum if Inno Setup is available. Pass `-RequireInstaller` when both packages are required. The workflow uploads unsigned packages for review, checks portable startup, and tests an upgrade from the published 0.2.2 installer. To check a download locally, run `Get-FileHash -Algorithm SHA256 <file>` and compare it with the published `SHA256SUMS-<version>.txt`.

The packaged Python runtime includes its license at `_internal/licenses/python/LICENSE.txt`.

### How it compares

✅ Offered · 🟡 Partial or conditional · ➖ Not listed on official pages, or not offered

| Aspect | TaroDisk | WizTree | WinDirStat | DiskRaptor | TreeSize Free |
| --- | --- | --- | --- | --- | --- |
| Price & license | ✅ Free, open source (GPL-3.0), commercial use included | 🟡 Free (personal) / Paid (commercial) | ✅ Free, open source (GPL) | ✅ Free, open source (MIT), optional Pro | 🟡 Free edition: personal, non-commercial only |
| Tech stack | Python + pywebview + Vue 3 (+ Rust BLAKE3) | Native app | Native C++ | Rust + Tauri 2 | Windows desktop app |
| Platforms | Windows 10/11 only | ✅ Windows / macOS / Linux | Windows only | ✅ Windows / macOS / Linux | Windows only |
| Scan engine | ✅ NTFS MFT fast scan (admin) + SQLite | ✅ Reads the NTFS MFT directly | ✅ Directory scan; NTFS MFT option since 2.5 | ✅ Native multi-threaded | ➖ Not stated on official pages |
| Visualization | ✅ Treemap, ranked bars, stacked charts | ✅ Treemap | ✅ Treemap | ✅ Treemap, 3D Galaxy view | ✅ Treemap |
| Duplicate finder | ✅ Full-content BLAKE3 (multi-threaded) | 🟡 Name / size / date only, not content | ✅ Yes (selectable hash) | ✅ Yes (xxHash3) | ➖ Not in Free (paid editions have it) |
| **Cleanup risk ratings** | ✅ **Green / Amber / Red ratings + reasons** | ➖ Not listed | ➖ Not listed | ➖ Not listed | ➖ Not listed |
| **Dev caches & build artifacts** | ✅ **50+ caches + `node_modules` / `.venv` / `target`** | ➖ Not listed | 🟡 Custom cleanup commands only | ➖ Not listed | ➖ Not listed |
| **Local AI models & ComfyUI** | ✅ **HF / Ollama / LM Studio + ComfyUI workflow audit** | ➖ Not listed | ➖ Not listed | ➖ Not listed | ➖ Not listed |
| **PC game library** | ✅ **Steam / HoYoPlay / Epic / Standalone + move guides** | ➖ Not listed | ➖ Not listed | ➖ Not listed | ➖ Not listed |
| Space growth & cleanup plan | ✅ Auto baseline diff + target-GB plan | ➖ Not listed | 🟡 Exports scan snapshots | ➖ Not listed | 🟡 Snapshot comparison is paid |

“Not listed” means the official pages read in November 2026 did not mention it, not that it is certainly missing. This table covers only the tools shown; some newer open-source tools also clean developer caches or AI models. Sources: [WizTree](https://diskanalyzer.com/guide) · [WinDirStat](https://github.com/windirstat/windirstat) · [DiskRaptor](https://github.com/SunMe1977/DiskRaptor) · [TreeSize editions](https://www.jam-software.com/treesize/editions.shtml)

> Consider WizTree or DiskRaptor if you mainly want general-purpose disk scanning, a 3D view, or macOS/Linux support. Choose TaroDisk if you want Windows-focused cleanup guidance for developer caches, local AI models, and PC games.

### Design inspiration

- Exploring disk usage — [WinDirStat](https://github.com/windirstat/windirstat) · [WizTree](https://diskanalyzer.com/)
- Finding duplicate files — [Czkawka](https://github.com/qarmin/czkawka)
- Reviewing cleanup targets — [BleachBit](https://github.com/bleachbit/bleachbit)
- Identifying build artifacts and dependency folders — [npkill](https://github.com/voidcosmos/npkill) · [kondo](https://github.com/tbillington/kondo)

### Update check and privacy

Disk inspection runs 100% locally: scanning, duplicate detection and cleanup advice never upload your files, file names or paths. Only the two features below go online. If you connect an AI assistant yourself, [it receives the results it asks for](#use-it-with-an-ai-assistant).

**Game names.** The Games page translates common titles with data bundled in the app. **Look Up Names Online** contacts the Steam store only after you press it and confirm. It sends Steam app IDs, or the game name for non-Steam games.

**Update check.** Once a day the app reads the static `release.json` manifest on `tarokit.com` to check whether a newer version exists and shows a banner if one does. In the installed edition, **Update now** downloads the new installer from GitHub, checks its signature, installs it and reopens the app; the portable edition opens the download page. Nothing is installed unless you choose it. No installation ID, telemetry, file names, paths, or personal data are sent. Turn off **Check for updates automatically** in Settings and the app no longer checks by itself.

### Support

Enjoying my project? [Please support it on Ko-fi!](https://ko-fi.com/M4H82A8SOS)

### Technical references

- [Hugging Face cache management](https://huggingface.co/docs/huggingface_hub/guides/manage-cache)
- [ComfyUI model search paths](https://github.com/Comfy-Org/ComfyUI/blob/master/extra_model_paths.yaml.example)

### License

Copyright © 2026 TaroKit. Licensed under the [GNU General Public License v3.0](LICENSE).

The TaroKit name, logo, and mascot artwork in `assets/` are not licensed for rebranding or implying endorsement without permission.

## 正體中文

TaroDisk（磁碟巡覽）協助 Windows 開發者與本機 AI 使用者找出佔空間的檔案，並說明清理後可能需要重新下載或重建哪些內容；「遊戲空間」頁則不用掃描就能看出每款 PC 遊戲佔多少空間。

**免費開源 · 不用註冊帳號 · 掃描與清理都在本機**

### 🤖 叫你的 AI 來清硬碟：內建 MCP + Skill

AI 看得懂 TaroDisk 整理好的快取、專案和 AI 模型，還能自己追查、複查，再提出清理方案。**你按下「開始清理」前，不會動任何檔案。**

**一鍵安裝：**按右邊的複製鈕，把這一行貼給 Claude Code、Codex 等能操作電腦的 AI，它會自己裝好。

```text
請幫我安裝 TaroDisk 的 MCP 和 skill，照這份說明一步步做：https://raw.githubusercontent.com/usetarokit/tarodisk/master/docs/ai-setup.md
```

裝好後問它：「我的 C 槽被什麼塞滿了？」需要 TaroDisk 0.3.11 以上。[安裝說明](docs/ai-setup.md) · [運作方式與隱私](#搭配-ai-助理使用)

<details>
<summary>已經裝好 TaroDisk？直接用指令設定</summary>

```powershell
$taro = "$env:LOCALAPPDATA\Programs\TaroKit Disk Inspector"
claude mcp add --scope user tarodisk -- "$taro\TaroDiskMCP.exe"   # Codex: codex mcp add tarodisk -- "$taro\TaroDiskMCP.exe"
$skills = mkdir -Force "$HOME\.claude\skills"                     # Codex: "$HOME\.agents\skills"
Copy-Item "$taro\_internal\skills\tarodisk" $skills -Recurse -Force
```

完成後重新開啟 AI 程式。

</details>

[![儀表板顯示可清理的快取、磁碟空間與硬碟健康、主要佔用與空間趨勢（示範資料）](docs/images/dashboard-zh-tw.png)](docs/images/dashboard-zh-tw.png)

[![空間總覽：每顆磁碟一張方塊圖，每個大資料夾一塊（示範資料）](docs/images/overview-zh-tw.png)](docs/images/overview-zh-tw.png)

| 一鍵清理 | 開發專案產物 |
| --- | --- |
| [![一鍵清理的正體中文介面，列出可釋放空間、安全程度及清理方式](docs/images/quick-clean.png)](docs/images/quick-clean.png) | [![開發專案產物頁面，依技術棧找出久未使用的 node_modules、.venv 與建置輸出](docs/images/projects-zh-tw.png)](docs/images/projects-zh-tw.png) |
| **AI 模型** | **遊戲空間** |
| [![AI 模型頁面，統一盤點 Hugging Face、Ollama、LM Studio 與 ComfyUI 重複模型](docs/images/ai-models-zh-tw.png)](docs/images/ai-models-zh-tw.png) | [![遊戲空間頁面，一覽 Steam、Xbox、Epic、Battle.net、Riot 與 HoYoPlay 等平台遊戲容量](docs/images/games-zh-tw.png)](docs/images/games-zh-tw.png) |
| **已安裝程式** | **操作紀錄** |
| [![已安裝程式頁面，列出每個程式的大小、安裝日期與最後使用時間](docs/images/apps-zh-tw.png)](docs/images/apps-zh-tw.png) | [![操作紀錄頁面，列出過去的清理與解除安裝及釋放的空間](docs/images/history-zh-tw.png)](docs/images/history-zh-tw.png) |

### 儀表板

程式開啟後先進入儀表板：各固定磁碟剩餘空間、可刪除與看情況的快取、久未使用的專案產物、重複檔案結果、遊戲／AI 模型／專案產物的佔用量、最多三條建議下一步，以及上次清理與磁碟掃描紀錄。數字取自各頁最近一次的結果並標示時間；中途停止的結果會標為「部分結果」，尚未計算的項目顯示「—」而不是 0。全新使用 Vue 儀表板時會在背景估算快取，之後優先使用已存結果。右上角可重新整理快取、專案、AI 與遊戲。整碟分析請在磁碟卡片按「開始掃描」。這些操作都不會刪除檔案。[硬碟健康](docs/drive-health.md) 會在背景讀取 Windows 狀態及可用的 SMART 資訊，也能手動更新。設定可選擇下次啟動時要求系統管理員授權，取消後以一般權限開啟。同一掃描範圍完成兩次以上的掃描後，還會顯示總容量趨勢和增加最多的資料夾。

### 安裝 v0.3.12

從 [GitHub Releases](https://github.com/usetarokit/tarodisk/releases/tag/v0.3.12) 下載安裝版或可攜版，適用於相容 x64 的 Windows 10／11。安裝版與可攜版均內含 Python。

| 方式 | 操作 |
| --- | --- |
| 安裝版 | 雙擊 `TaroKit-DiskInspector-Setup-0.3.12.exe`，依精靈完成安裝，再從開始功能表開啟 **TaroDisk**（v0.3.12 安裝檔與執行檔仍沿用原檔名）。 |
| 可攜版 | 將 `TaroKit-DiskInspector-Portable-0.3.12.zip` 完整解壓縮到同一資料夾，執行其中的 `TaroKitDiskInspector.exe`。 |
| [Scoop](https://scoop.sh) | 執行 `scoop bucket add tarokit https://github.com/usetarokit/scoop-bucket`，再執行 `scoop install tarokit/tarodisk`，裝的是可攜版。更新時先執行 `scoop update`，再執行 `scoop update tarodisk`。 |
| 原始碼 | 安裝含 Tk 的 Python 3.12、Node.js 22 和 WebView2。先依序執行 `py -3.12 -m pip install pywebview==6.2.1 blake3`、`npm --prefix frontend ci`、`npm --prefix frontend run build`。在含有 `app.py` 的資料夾執行 `py -3.12 app.py` 或雙擊 `Start Disk Inspector.cmd`。 |

> **從 v0.3.4 或更早版本更新：** 請下載新版安裝檔執行一次，`%LOCALAPPDATA%\TaroKit\DiskInspector` 內的設定與結果都會保留。從 v0.3.5 起，安裝版可在程式內按「立即更新」。新介面使用 Microsoft Edge WebView2：Windows 11 內建，Windows 10 安裝 Edge 時也會一併安裝；沒有 WebView2 時會改開傳統介面。

> **裝一種就好。** 安裝版與可攜版（ZIP 或 Scoop）可以同時存在，但會共用同一份設定與結果，一次也只會開啟一個視窗。兩邊要各自更新，建議只留一種。

> **Windows SmartScreen 提示：** 第一次開啟安裝檔時，Windows 可能顯示「Windows 已保護您的電腦」。這是未簽章的新程式常見的提示，不代表偵測到病毒：點「其他資訊」→「仍要執行」即可。原因和如何確認檔案沒被動過，請見下方[「Windows 已保護您的電腦」說明](#windows-已保護您的電腦)。

**PowerShell 靜默安裝。** 在安裝檔所在的資料夾開啟 PowerShell 並執行以下指令。安裝完成後，從開始功能表開啟程式。

```powershell
Start-Process -Wait -FilePath ".\TaroKit-DiskInspector-Setup-0.3.12.exe" -ArgumentList "/VERYSILENT","/NORESTART","/SP-"
```

### Windows 已保護您的電腦

第一次開啟 TaroDisk 安裝檔時，Microsoft Defender SmartScreen 可能會跳出藍色視窗：「Microsoft Defender SmartScreen 已防止某個無法辨識的應用程式啟動。」這不是偵測到病毒，而是 Windows 還「不認識」這個新程式。

**如何繼續安裝**

1. 點「其他資訊」。
2. 確認「應用程式」是 `TaroKit-DiskInspector-Setup-<版本>.exe`，「發行者」顯示「未知的發行者」。
3. 點「仍要執行」，依安裝精靈完成。

**為什麼會出現？** SmartScreen 主要看兩件事：程式有沒有付費的程式碼簽章憑證，以及這個檔案累積了多少下載信譽。TaroDisk 是免費開源的個人專案，目前沒有購買每年都要付費的程式碼簽章憑證；每個新版本剛發布時下載數也還少，所以會被標成「無法辨識」。

**常見問題**

- **這代表有病毒嗎？** 不是。這個視窗表示 Windows 還沒看過足夠多人使用這個檔案，不是掃到惡意程式。如果 Microsoft Defender 真的偵測到威脅，會顯示另一種警告，並直接封鎖或隔離檔案。
- **怎麼確認我下載的檔案沒有被動過？** 只從 [tarokit.com](https://tarokit.com/tw/tarodisk/) 或 [GitHub Releases](https://github.com/usetarokit/tarodisk/releases) 下載。每個版本都附 `SHA256SUMS-<版本>.txt`，可在 PowerShell 執行 `Get-FileHash .\TaroKit-DiskInspector-Setup-<版本>.exe`，把結果和檔案中的值比對，一致就是原檔。也可以自行上傳到 VirusTotal 檢查。
- **安裝檔是怎麼做出來的？** 完整原始碼以 GPL-3.0 公開在這個儲存庫。發行檔由 GitHub Actions 的 Windows CI（`.github/workflows/windows.yml`）從公開原始碼建置，建置紀錄任何人都看得到。
- **TaroDisk 會上傳我的檔案或資料嗎？** 不會。掃描和清理都在你的電腦上完成。程式只會向 tarokit.com 讀取 `release.json` 確認有沒有新版本，不送出檔名、路徑、使用者名稱或任何識別碼，也可以在設定中關閉自動檢查更新。遊戲頁的「線上查詢名稱」只有在你按下並確認後，才會向 Steam 商店送出遊戲 ID 或名稱。
- **可攜版也會出現嗎？以後每次都會跳嗎？** 可攜版解壓縮後第一次執行，也可能出現同樣的視窗，做法相同。通常只在第一次開啟剛下載的檔案時出現。安裝版的「立即更新」會先驗證更新資訊的數位簽章，以及安裝檔的大小與 SHA-256，才會安裝。

### 搭配 AI 助理使用

AI 可以透過 TaroDisk 查看硬碟並提出清理方案：先用 TaroDisk 整理好的分類（快取、可重建的專案資料夾、AI 模型、遊戲），再對掃描結果做自己的唯讀查詢，並依它對你工作的了解複查實際檔案，最後送出一份方案。

**刪不刪由你決定。** 方案會開啟 TaroDisk 視窗，列出實際檔案；按下「開始清理」之前不會動任何檔案。AI 自己挑的檔案一律移到資源回收筒，Windows、程式和 AppData 資料夾會被拒絕。

| 問 AI | TaroDisk 提供什麼 |
| --- | --- |
| 這顆硬碟被什麼塞滿？ | 各磁碟的剩餘空間與資源回收筒用量、最大的資料夾、資料夾屬於哪個程式、能不能清 |
| 上週到現在多了什麼？ | 和先前掃描相比，變大的資料夾與檔案 |
| 哪些可以清？ | 已知快取、閒置專案資料夾、當機記錄、過大的記錄檔、舊安裝檔、內容確認相同的重複檔、已完成的 Git worktree、少用的程式與解除安裝後的殘留 |
| 剛剛清錯了 | 經你確認後，從資源回收筒放回原位 |
| 這個要留 | 記住決定，之後的提案都不會包含它 |
| SSD 還健康嗎？ | 狀態、溫度與磨耗 |

**範圍由你設定。** 在「設定」的「AI 助理」可以一鍵連接或中斷 Claude、Codex、Cursor、VS Code、Gemini CLI 等程式，選擇關閉、只能查看或可以提案，隱藏私人資料夾，並查看每個 AI 查過什麼。

- **MCP**（Claude 桌面版、Claude Code 等）：在「設定」按「連接」，或把指令填成 TaroDisk 資料夾裡的 `TaroDiskMCP.exe`，或從原始碼執行 `py -3.12 mcp_server.py`。詳細步驟見[安裝說明](docs/ai-setup.md)。
- **Skill 加命令列**（會用終端機的 AI）：把 [`skills/tarodisk`](skills/tarodisk/SKILL.md) 複製到 AI 程式的 skills 資料夾。`py -3.12 mcp_server.py tools` 會列出所有工具。

快掃每次都需要 Windows 系統管理員提示，而且只有掃描程式會提權。**隱私：**使用雲端 AI 時，它查詢的結果（包含檔案和資料夾名稱）會傳給該 AI 業者。帳號名稱會換成 `%USERPROFILE%` 或 `%USERNAME%`，TaroDisk 不會傳送檔案內容。只有你自己設定連接後才會發生。

### 設計與建置

主介面使用 pywebview（WebView2）與 Vue 3、TypeScript。Tk 控制器與原生對話框在獨立程序中運作。尚未建置前端時會開啟傳統介面，也可以用 `py -3.12 app.py --classic` 開啟。背景掃描透過事件佇列回報進度。`engine.py` 將檔案資訊寫入 SQLite，`ntfs.py` 提供 NTFS 快速掃描。`cleaners.py` 管理已知清理項目與方法，`verdict.py` 提供判斷原因。程式會依專案標記辨識開發產物，並比對 ComfyUI 工作流內的模型引用。

如要自行建置，請使用 Windows x64 版 Python 3.12 和 Node.js 22。建置後可在執行檔加上 `--web-smoke-test`，使用暫存設定驗證 Vue 儀表板能否顯示。Windows CI 固定使用 Python 3.12.10、具 SHA-256 雜湊鎖定的相依套件及 Inno Setup 7.1.1。在專案根目錄執行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements-build.txt
.\build.ps1 -PythonExe .\.venv\Scripts\python.exe
```

腳本會檢查八種語系與回歸測試，將可攜版及 SHA-256 校驗清單寫入 `release\`。偵測到 Inno Setup 時也會產生安裝程式並納入校驗清單。需要兩種套件時可加上 `-RequireInstaller`。CI 會驗證可攜版啟動，並從已發布的 0.2.2 安裝檔測試原地升級。下載後可用 `Get-FileHash -Algorithm SHA256 <檔案>` 比對發布的 `SHA256SUMS-<版本>.txt`。

### 清理判斷

每個結果都會說清楚「這是什麼」，並用顏色標出能不能刪：

| 顏色 | 意思 | 例子 |
|---|---|---|
| 🟢 可刪除 | 可重建的快取、當機傾印、編譯輸出、30 天前下載的安裝檔 | npm／pip／uv 快取、`.pdb`、Downloads 裡的 `.exe` |
| 🟠 看情況 | 你自己的資料、刪了要重新下載或高重建成本項目 | AI 模型、DirectX／顯卡著色器快取、影片、Hugging Face 快取、最近下載的檔案 |
| 🔴 不能刪 | 系統檔、已安裝的程式、虛擬磁碟，或單獨刪一個檔案就會壞掉的依賴 | `pagefile.sys`、Docker／WSL 的 `.vhdx`、`node_modules` 裡的單一檔案、Steam 遊戲檔 |

## 清理（不需要掃描）

- **一鍵清理**：概念類似 Windows「磁碟清理」的勾選清單，涵蓋約 50 個已知位置：Windows 暫存、Windows Update、當機傾印、縮圖快取、顯示卡著色器快取、資源回收筒、Chrome／Edge／Brave／Firefox 快取、npm／Yarn／pnpm／Bun／pip／uv／Poetry／Conda／NuGet／Gradle／Maven／Cargo／Go／Flutter／Composer 快取、VS Code／Cursor／Visual Studio／JetBrains 快取，以及 Hugging Face、PyTorch、Triton 快取。
  - 確認視窗會列出實際的清理路徑，只處理預覽前記錄的檔案。pnpm、Conda 和傳遞最佳化等需用官方工具的項目會提供手動指引，由你在工具內確認範圍。
  - 暫存檔只刪超過時間門檻的檔案，被程式鎖定的會略過；偵測到瀏覽器或 IDE 正在執行時會提示，預設不勾選。
  - 需要系統管理員權限的項目會標出來，可以按「以系統管理員重新啟動」。
  - Docker、WSL、Ollama、Windows.old、休眠檔這類項目只列出大小和正確的處理方式，不會由程式直接刪除。
- **開發專案產物**：功能類似 npkill／kondo。在程式碼資料夾裡找 `node_modules`、`.venv`、`target`、`bin`／`obj`、`build`、`.next`、`.gradle`、`.dart_tool`、`__pycache__` 等資料夾。旁邊必須有 `package.json`、`Cargo.toml`、`*.csproj` 之類的專案檔才會列出。項目預設不勾選，永久刪除前會顯示重建方式。
- **AI 模型**：一個模型一列，涵蓋 Hugging Face 快取（依 repo 列出）、Ollama（用 `ollama rm` 移除）、LM Studio（會讀取它的下載資料夾設定）、ComfyUI／Stability Matrix／共享模型資料夾和 PyTorch Hub。同名同大小的模型經完整內容雜湊確認後才標成重複，移除前會檢查是否另有可驗證的副本。
- **ComfyUI 模型**：自動偵測 ComfyUI、ComfyUI Desktop、Stability Matrix 和 `extra_model_paths.yaml`，然後比對工作流 JSON 和 PNG 裡記錄的模型引用。沒有被引用的標綠色，被引用的標紅色。
- **遊戲空間**：免全碟掃描，直接讀取各平台的安裝紀錄，列出 Steam、HoYoPlay、Epic、Xbox、Riot、GOG、EA、Ubisoft、Battle.net 與獨立安裝遊戲（原神、星鐵、絕區零、異環、鳴潮等）。
  - 方塊圖或長條圖依容量排行，可依平台或磁碟篩選，遊戲名稱會顯示成中文。
  - 程式不會直接刪除遊戲：「解除安裝」交給 Steam 或 Windows 設定處理；「搬移到 D 槽教學」說明各平台內建的搬移或遊戲庫資料夾設定。
- **已安裝程式**：列出 Windows「已安裝的應用程式」裡的每個桌面程式，附上資料夾實際大小、安裝日期和最後使用時間。
  - 多個項目共用同一個資料夾（例如啟動器和它裝的遊戲）只算一次；遊戲的大小沿用遊戲空間頁。
  - 可篩選大程式、最近 30 天安裝、超過 90 天沒用，或依名稱、發行者搜尋。「最後使用」來自開始選單和工作列的啟動紀錄；以系統管理員執行還會讀 Windows 執行紀錄（Prefetch），完整很多。沒有紀錄的程式顯示「—」，不會被當成沒在用。
  - 「解除安裝」在你確認後執行程式自己的解除安裝程式（和 Windows 設定的做法一樣），完成後清單自動更新。Microsoft Store 應用程式目前還不會列出。
  - 解除安裝完成後，TaroDisk 會列出它留下的資料夾：程式資料夾預設勾選；AppData、ProgramData 裡的設定和快取資料夾只是名稱相符，可能有設定、遊戲存檔或登入資料，所以預設不勾。按下按鈕前什麼都不會動，勾選的資料夾移到資源回收筒。仍在安裝中的程式的資料夾、連結，以及 AppData 這類共用資料夾，永遠不會列出。
- **操作紀錄**：每次清理和解除安裝都記在「操作紀錄」頁，最新的在最上面：處理了什麼、每個磁碟多出多少可用空間、花了多久、哪些沒做成。紀錄只存在你的電腦（`history.json`），保留最近 300 筆。

清理結果會分別顯示已處理項目的預估大小、移至資源回收筒的項目，以及觀察到的磁碟可用空間變化。清理中關閉視窗時，可以等到完成，或在下一個安全停止點結束。最近一次清理結果會保存在程式資料夾的 `last-cleanup.json`。

## 磁碟分析（需要掃描）

空間總覽（矩形圖）、大檔案（預設 0.5 GB 以上）、重複檔案、下載資料夾（會找出被移到其他磁碟的下載資料夾）、檔案類型、檔案年代（先列出最久沒修改的檔案）、空間變化、清理計畫、全部檔案、略過的項目。發行套件內含 BLAKE3；直接執行原始碼且未安裝 BLAKE3 時，會以 SHA-256 比對完整內容。

- 掃描結果會保留下來，下次開啟時直接顯示，並標出掃描時間。按「開始掃描」才會重新掃描。
- 停止掃描時可選擇在本次使用期間查看部分結果。下次啟動仍會載入最後一次完整掃描。
- 用系統管理員身分執行時，可以啟用 NTFS MFT 快速掃描。
- 符號連結和資料夾連結會在「略過的項目」顯示指向的目標。實際檔案會在目標位置計算，不會重複計算。
- 從大檔案頁刪除的檔案會移到資源回收筒，可以復原。

## 資料位置

結果和設定存放在 `%LOCALAPPDATA%\TaroKit\DiskInspector`。「空間變化」每天保留一份比較基準，最多保留 5 天。程式發生未預期的錯誤時，詳細內容會寫入同一資料夾的 `error.log`（上限 1 MB），只留在你的電腦上，回報問題時可附上。

磁碟檢查功能 100% 本機執行：掃描、重複檔案比對與清理建議都不會上傳檔案、檔名或路徑。只有以下兩項功能會連網。若你自行連接 AI 助理，[它會收到自己查詢的結果](#搭配-ai-助理使用)。

**遊戲名稱。** 遊戲空間頁以程式內建資料翻譯常見遊戲名稱。只有按下「線上查詢名稱」並確認後才會連上 Steam 商店，送出 Steam 遊戲編號；非 Steam 遊戲則送出遊戲名稱。

**更新檢查。** 程式每天最多一次讀取 `tarokit.com` 上的靜態 `release.json` 清單來確認是否有新版本，有的話在視窗上方顯示提示。安裝版按「立即更新」會從 GitHub 下載安裝檔、驗證簽章、安裝並重新開啟；可攜版則開啟下載頁。沒有按就不會安裝任何東西。不會傳送安裝代碼、遙測資料、檔名、路徑或個人資料。在「設定」取消「自動檢查更新」，程式就不會自動檢查。

發行檔內附 Python 執行環境授權，位置為 `_internal/licenses/python/LICENSE.txt`。

### 與常見磁碟分析工具比較

✅ 有提供 · 🟡 部分提供或有條件 · ➖ 官方頁面未列出或未提供

| 比較項目 | TaroDisk | WizTree | WinDirStat | DiskRaptor | TreeSize Free |
| --- | --- | --- | --- | --- | --- |
| 價格與授權 | ✅ 免費開源（GPL-3.0），商用也免費 | 🟡 個人免費／商用付費 | ✅ 免費開源（GPL） | ✅ 免費開源（MIT），另有選購 Pro | 🟡 免費版限個人非商用 |
| 技術架構 | Python + pywebview + Vue 3（重複比對用 Rust BLAKE3） | 原生程式 | 原生 C++ | Rust + Tauri 2 | Windows 桌面程式 |
| 支援平台 | 僅限 Windows 10／11 | ✅ Windows／macOS／Linux | 僅限 Windows | ✅ Windows／macOS／Linux | 僅限 Windows |
| 掃描引擎 | ✅ NTFS MFT 快掃（管理員）+ SQLite | ✅ 直讀 NTFS MFT | ✅ 目錄掃描；2.5 起可選 NTFS MFT | ✅ 原生多執行緒 | ➖ 官方頁面未說明 |
| 視覺化圖表 | ✅ 矩形圖、容量排行長條圖、堆疊分布圖 | ✅ 矩形圖 | ✅ 矩形圖 | ✅ 矩形圖、3D Galaxy 檢視 | ✅ 矩形圖 |
| 重複檔案比對 | ✅ 完整內容 BLAKE3（多執行緒） | 🟡 比名稱／大小／日期，不比內容 | ✅ 有（可選雜湊演算法） | ✅ 有（xxHash3） | ➖ 免費版沒有（付費版有） |
| **刪除風險分級** | ✅ **綠／橘／紅安全分級＋說明原因** | ➖ 未列出 | ➖ 未列出 | ➖ 未列出 | ➖ 未列出 |
| **開發快取與建置產物** | ✅ **50+ 快取＋`node_modules`／`.venv`／`target`** | ➖ 未列出 | 🟡 僅自訂清理指令 | ➖ 未列出 | ➖ 未列出 |
| **本機 AI 模型與 ComfyUI** | ✅ **HF／Ollama／LM Studio＋工作流引用核對** | ➖ 未列出 | ➖ 未列出 | ➖ 未列出 | ➖ 未列出 |
| **PC 遊戲空間專頁** | ✅ **Steam／HoYoPlay／Epic／獨立版＋搬移教學** | ➖ 未列出 | ➖ 未列出 | ➖ 未列出 | ➖ 未列出 |
| 空間變化與清理計畫 | ✅ 自動基準比對＋依目標 GB 產生清單 | ➖ 未列出 | 🟡 可匯出掃描快照 | ➖ 未列出 | 🟡 快照比較需付費版 |

「未列出」指查證時（2026 年 11 月）所讀的官方頁面沒有寫到，不代表一定沒有。本表只比較上列工具；部分較新的開源工具也提供開發快取或 AI 模型清理。 資料來源：[WizTree](https://diskanalyzer.com/guide) · [WinDirStat](https://github.com/windirstat/windirstat) · [DiskRaptor](https://github.com/SunMe1977/DiskRaptor) · [TreeSize 版本比較](https://www.jam-software.com/treesize/editions.shtml)

> 若主要需要通用磁碟掃描、3D 檢視，或要在 macOS／Linux 使用，WizTree 與 DiskRaptor 值得考慮；若主要在 Windows 整理開發快取、本機 AI 模型與 PC 遊戲且希望先看安全建議，TaroDisk 會更貼近需求。

### 設計啟發

- 瀏覽磁碟空間分布 — [WinDirStat](https://github.com/windirstat/windirstat) · [WizTree](https://diskanalyzer.com/)
- 找出重複檔案 — [Czkawka](https://github.com/qarmin/czkawka)
- 檢視可清理項目 — [BleachBit](https://github.com/bleachbit/bleachbit)
- 辨識專案的建置產物與相依套件資料夾 — [npkill](https://github.com/voidcosmos/npkill) · [kondo](https://github.com/tbillington/kondo)

### 支持贊助

喜歡我的專案嗎？[請到 Ko-fi 上支持贊助！](https://ko-fi.com/M4H82A8SOS)

### 技術參考

- [Hugging Face 快取管理文件](https://huggingface.co/docs/huggingface_hub/guides/manage-cache)
- [ComfyUI 模型搜尋路徑設定範例](https://github.com/Comfy-Org/ComfyUI/blob/master/extra_model_paths.yaml.example)

### 授權條款

Copyright © 2026 TaroKit。本專案採用 [GNU General Public License v3.0](LICENSE) 授權。

`assets/` 內的 TaroKit 名稱、標誌與吉祥物圖像不隨程式碼授權，未經許可不得用於重製品牌或暗示官方背書。

### CLI 掃描與效能紀錄

在專案目錄以 PowerShell 執行下列指令。掃描整顆本機 NTFS 磁碟時，以系統管理員開啟 PowerShell 可嘗試 MFT 快掃。子目錄使用一般掃描。

```powershell
py -3.12 scan_cli.py C:\ D:\ --log scan-detail.jsonl
py -3.12 scan_cli.py C:\Windows\System32
```

`--log FILE` 會建立新的 UTF-8 JSON Lines 檔，請為每次測試指定新檔名。`--standard` 可強制一般掃描，方便在相同磁碟與權限下比較。CLI 使用獨立暫存資料庫，結束後清除，既有 UI 掃描紀錄會保留。一般 UI 掃描和省略 `--log` 的 CLI 掃描均不寫診斷紀錄。

同一個父目錄與檔名若對應多筆 MFT 記錄，掃描會略過該路徑，繼續處理其他項目。被略過的路徑不會進入這份掃描的清理清單；若是目錄，也會略過其子樹。UI 僅在遇到此情況時追加寫入 `%LOCALAPPDATA%\TaroKit\DiskInspector\mft-conflicts.jsonl`，超過 5 MB 時改名為 `mft-conflicts.jsonl.1` 再重新開始。CLI 的 `--log` 也包含這些事件。`mft_name_conflict` 記錄候選識別碼，遇到可達路徑時，`mft_name_resolution` 另記核對當下的 Windows 識別碼及略過結果。識別碼包含記錄序號，後續核對無法追溯確切的變更時間。

- `method` 記錄每個根目錄實際採用的 `mft` 或 `directory`，以及選擇原因。
- `mft_attempt` 的 `read_seconds` 包含區塊讀取與複製，`setup_parse_build_seconds` 包含開啟磁碟、解析、建立記憶體索引與進度通知。失敗的嘗試也會留下耗時與已讀位元組數。
- `root_done` 記錄每個根目錄的檔案數、略過數及耗時。`walk_classify_write_seconds` 包含走訪、分類和批次寫入，`file_insert_seconds` 是其中 SQLite 寫入呼叫的累計時間。一般掃描的走訪執行緒與寫入可能同時工作，這兩個時間不能相加，也無法單靠相減算出分類的 CPU 時間。
- `folder_totals`、`sqlite_indexes` 和 `commit` 是整次掃描共用的最後階段。索引在同一筆交易中建立，最後的交易提交另計於 `commit`。
- `complete` 是 CLI 掃描總時間，包含暫存資料庫的關閉與清除。比較前後速度時，使用同一範圍、同一權限，並區分首次和快取後的掃描。
