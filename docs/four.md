# 須彌芥 4.0.1 使用指南

## Windows x64 安裝版

在[發布頁](https://github.com/s75421/Sumeru/releases/tag/v4.0.1)選擇 `Sumeru-4.0.1-Setup-x64.exe`，安裝精靈有三種語言。這是專案自簽的測試版，請參閱[簽章與安裝說明](../README.md)。桌面用的記憶在所選資料夾內的 `data`，移除程式會保留它。安裝精靈不會設定 Hermes。

## 使用 Python 套件

從 [下載頁](https://github.com/s75421/Sumeru/releases/tag/v4.0.1) 取得 Python 安裝包或原始碼。依 [入門說明](../README.md) 安裝後，執行 `python -m sumeru gui` 開啟桌面介面，需要 Tk。也可在終端機使用下方指令。Hermes 和語意檢索需要另外設定。

開啟後，在「新增記憶」用同一專案各存一句「負責人是小竹。」和「後來換成小禾。」。到「時間軸與衝突」輸入「負責人」，按「連前後文查看」。兩句都會留下，後一句需要確認指的是誰。在「檢索」以「小禾」找原件。指定專案，按「逐份查漏」可比對目前可見的整份原文與索引命中。逐份核對會比較慢，獨立於標籤和舊版本勾選。

「資料維護」可完整驗證、重建文字索引、取得核對摘要及建立備份。「驗收回執」的驗收器自測使用臨時合成資料。這些操作不會讓模型學習權重。查不到的原文也可能是沒收錄、查詢範圍不同或搜尋線索不足。

## 資料放哪裡

Python 套件使用 `SUMERU_HOME` 或家目錄下的 `.sumeru`。換電腦前先關閉桌面程式與正在寫入的外掛，備份主庫、個人庫和接續資料，另存外部文件與模型。關閉桌面不會停止另外執行的 Hermes 外掛。選配語意檢索請參考 [使用說明](usage.md)。

<details>
<summary>僅供持有 Windows 可攜測試包的使用者，公開版沒有這些啟動檔</summary>

Windows x64 可攜版請整包解壓，移到可寫入的資料夾，再雙擊「須彌芥－開.vbs」。按視窗的 × 會收回背景。雙擊「須彌芥－關.vbs」會等操作完成後結束桌面程式。系統若停用 VBScript，可改用「開啟介面.cmd」及「結束背景.cmd」。需要登入後啟動時，把「須彌芥－背景啟動.vbs」的捷徑放到自己的啟動資料夾。可攜版不會自行改動系統設定。

可攜版的啟動檔固定使用旁邊的 data 資料夾。換電腦前先關閉桌面程式與正在寫入的外掛，連 data 一起移動。請保留異地備份，公開分享請使用全新的發行壓縮檔。關閉視窗或結束桌面不會停止另外執行的 Hermes 外掛。

可攜版已內含 Python 3.12、SQLite 和 Tk，可離線記錄、檢索、驗證。原始碼與 wheel 另需 Python 3.11 或 3.12，使用 SUMERU_HOME 或家目錄下的 .sumeru。三種版本都沒有個人資料、Hermes 本體或模型權重。選配語意檢索請參考 docs/usage.md。可攜版的命令以 sumeru.cmd 取代下文的 python -m sumeru。請在解壓的 Sumeru 目錄使用。

</details>

## 從 3.x 移轉

請保留舊庫。先停止寫入再複製，主庫和每個 passive 個人庫都要各做一次。僅適用於 SQLite 結構版本 300。接續索引、外部文件、模型、備份和暫停開關另行保存。新版索引會增加空間用量。請預留至少可同時容納原庫、新庫及暫存檔的空間。

```text
python -m sumeru migrate old.sqlite3 new.sqlite3
python -m sumeru --db new.sqlite3 audit
python -m sumeru --db new.sqlite3 checkpoint
python -m sumeru --db new.sqlite3 audit --against saved-checkpoint.json
python -m sumeru --db new.sqlite3 rebuild
```

請把 checkpoint 的完整 JSON 以 UTF-8 存為 saved-checkpoint.json，與原庫分開保管。外部摘要適合比較同一份快照。合法新增或重分類也會改變摘要。每次應先檢查 audit 的 ok、未封存對話數及定位覆蓋，再決定是否留存新摘要。重建只重做文字索引，原件受損需要用已核對的備份恢復。舊庫有些歷史欄位缺少上下文，只能按原文核對。

## 交給任何模型

```text
python -m sumeru demo
python -m sumeru selftest
python -m sumeru record "負責人是小竹。" --project 晨光
python -m sumeru bundle --project 晨光 --field 負責人 --budget 900
python -m sumeru corroborate --project 晨光 --query 小竹
python -m sumeru across --project 晨光 --query 小竹 a.sqlite3 b.sqlite3
```

Python 可用 m.call("bundle", project="晨光", field="負責人")。先保留回傳的 request，再以 m.call("verify_packet", packet=封包, request=原始請求) 重讀核對。成功時可給模型 context，保留 evidence 供查證。若 complete 為假，請提高預算或查看完整時間軸。長文件可改用 query 查 1 到 420 字片段。partial 表示只展示局部，complete 只涵蓋本次挑選的摘錄。相似項另列 suggestions，想查看可用 --explore。跨庫的編號要與庫序號一起使用。

核對確認原文存在、位置和封包是否對得上。它無法證實原話屬實、未進庫的資料齊全或所有語意關係正確。封包摘要沒有簽章，必須另外保留原始請求和可信快照。模型可能誤讀原文，實際工作結果要另行驗收。


## 4.0.1 驗證範圍

4.0.0 的結構版本 400 可直接使用，建議先備份。既有的歷史索引與接續關聯不會因升級自動重判。這版的舊庫移轉指令只供結構版本 300 使用。

原件校驗通過代表收錄檔案的內容符合寫入記錄。對於圖片或無法反推原始內文的轉換檔，檔名等線索可能出現在相似候選中，verified 為 false。audit 的 complete_text_coverage 表示能否為全部片段定位原始位元組，complete_turn_coverage 表示對話是否有完整的封存核對。兩者都應分開看。字面封包的 verify_packet 會額外解開指定專案與對象的現行原件比對來源，可能比一般搜尋慢。欄位關聯仍由歷史記載及規則產生，無法保證每個人的語意意圖都被辨認。
