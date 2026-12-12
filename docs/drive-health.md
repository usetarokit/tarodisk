# 硬碟健康功能的產品決策

2026-12-12 決定，TaroDisk 的硬碟健康功能只讀取狀態。用途是讓使用者在清理前了解磁碟空間和硬體狀況。容量不足與裝置健康分開顯示，空間快滿不等於硬碟有故障。

## 支援範圍

- 用 Windows 儲存裝置資訊將磁碟機代號對應到實體磁碟。無法確認對應時，不把數據指派給特定磁碟機。Windows 健康狀態若無法取得則顯示未知。
- NVMe 使用 Windows 標準的裝置屬性查詢，讀取 SMART / Health Information Log。以目前帳戶權限讀取，結果依驅動程式及控制器而定。
- 直連 SATA SSD 和 HDD 僅允許讀取 SMART 資料。SSD 壽命和寫入單位依型號確認，對照表及依據保留在 [disk_ata.py](../disk_ata.py)。未知型號不推估壽命。HDD 顯示重配置、待處理及無法修正磁區等可用計數。
- 估計健康度為 max(0%, 100% − 已用壽命)。已用壽命可以超過 100%。此值描述廠商估計的寫入耐用度，不能預測故障時間。異常只提示備份與檢查，不能觸發清理、刪除或修復。
- 每次啟動後首次進入儀表板才於背景讀取一次。使用者可手動更新。結果僅存於記憶體，不記錄序號、每日歷史或每日寫入量，也不把整顆磁碟的寫入量歸因於特定應用程式。
- 權限不足時說明限制，升權沿用 Windows 授權流程。健康查詢本身不自動升權。

## 明確排除

不提供韌體更新、磁碟抹除或 Sanitize、PSID 恢復、Momentum Cache、預留空間調整或其他廠商專屬操作。不啟用、停用或修改 SMART，不啟動裝置自我測試，不向磁碟送出寫入指令。

本階段不做 USB 橋接或 RAID 成員碟穿透，也不引入 smartctl、LibreHardwareMonitor 或其他第三方執行檔。僅呈現 Windows 已提供的資訊及無法取得其餘資料的原因。

## 參考資料

- [Microsoft 的 NVMe 健康欄位定義](https://learn.microsoft.com/en-us/windows/win32/api/nvme/ns-nvme-nvme_health_info_log)
- [Microsoft 的 NVMe 查詢介面](https://learn.microsoft.com/en-us/windows/win32/fileio/working-with-nvme-devices)
- [Windows 儲存裝置查詢](https://learn.microsoft.com/en-us/powershell/module/storage/get-disk)
