# 選用的 Hermes 介面

這個資料夾隨原始碼提供。安裝核心套件不會註冊外掛，也不會接管 Hermes 的記憶設定。

## Windows 4.1.0

安裝後選「入門 · Hermes」→「接入 Hermes」。核對設定檔和 Python 所在位置，確認後才安裝。已開啟的 Hermes 需自行重啟。桌面中的「檢查連線」會另開 Hermes 程序，核對外掛來源、記憶位置與核心，透過工具執行一筆排序。這項檢查不代表目前的聊天室已重新載入外掛。解除接入後再移除程式。

測試環境為原生 Windows、Hermes 1.1.1 公開 Python SDK。僅對選定設定檔進行操作。預設尋找 HERMES_HOME、本機應用程式資料夾的 hermes、使用者目錄下的 .hermes 及 profiles。非標準位置可選資料夾和 Python。尚未驗證 WSL、Docker、舊版 Hermes、遠端主機及其他插件組合。

設定檔中的 plugins/sumeru-recall 為介面，sumeru-link.json 指向獨立程式與資料位置。連接時用暫存設定檔執行 Hermes 的 plugins enable，套用後啟動新程序驗證。原設定和舊介面留在該設定檔的 .sumeru-backups 子目錄，可能含私密設定，請勿分享。程式內的 data/connections 留存對應關係。若設定沒改，解除時逐位元組還原。若只新裝了外掛且後來改過設定，透過 Hermes 停用此外掛並保留其他設定。已替換舊外掛又改過設定時需手動合併。先備份並停止使用中的工作再處理。

**English** · Use the Windows wizard for click setup. The adapter requires the public Python SDK tested with native Hermes 1.1.1. It runs a separate Sumeru worker. The wheel alone does not install the adapter. Close and reopen Hermes after connecting or disconnecting. Local profile backups may contain secrets. Do not attach them to a report.

**简体中文** · 先安装 Windows 版，在入门页选择配置目录，点击接入。连接和解除后请重新打开 Hermes。插件使用独立的须弥芥进程。备份可能包含私人设置，请勿上传。

## 手動接入自己的測試環境

1. 在專用 Python 環境安裝核心，執行 `python -I -m sumeru demo` 確認能使用。請使用一般安裝，外掛的獨立程序不靠目前工作目錄找程式。
2. 在啟動測試用 Hermes 前設定 `SUMERU_HOME` 為空的測試資料夾，設定 `SUMERU_PYTHON` 為上一步 Python 執行檔的完整路徑。若核心安裝在 Hermes 自己的環境，後者可以省略。
3. 將整個 `sumeru-recall` 子目錄放入測試設定檔的 `plugins` 目錄，保留 `plugin.yaml` 和所有 Python 檔案。在該設定檔啟用此外掛，檢查 `sumeru_recall` 是否可用。
4. 用虛構的表單試一次更正與壓縮接續。先說「新表 A-484 是 1234」，再說「新表整份作廢，先不要出貨」。壓縮後詢問新表箱號，檢查是否帶回「作廢」原話。若只看到數字，請查看接續紀錄及原話是否都已收錄。

## 資料會去哪裡

- 外掛可把新對話、工具結果、任務及壓縮事件透過本機標準輸入傳給記憶程序。取回的上下文會交給當前 Hermes 所使用的模型。使用遠端模型時，這些片段可能隨請求送出。
- 共享庫、依來源身分區分的個人庫、接續索引存於 `SUMERU_HOME` 下的 `standalone/memory3`。同一平台未提供發言者識別的本機介面可能共用身分。請為不同使用者分開資料目錄。
- 桌面介面可分別暫停被動收錄和自動附證。停用外掛後，已存檔案仍會保留。切換現有系統前請先備份並保留原外掛副本。
- [自動測試](../../tests/test_hermes.py) 會用臨時目錄、模擬註冊環境和真正的記憶程序測試。它沒有連上線上帳號或要求模型推論。
