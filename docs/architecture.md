# 架構與資料流

核心公開入口為 `from sumeru import Memory`，主介面為 `Memory.call(action, **options)`。任何對話模型都可以透過自己的介面使用這個套件。Hermes 的生命週期留在外掛。

```mermaid
flowchart TD
    A[CLI / Tk / Python] --> M[Memory]
    H[Hermes] --> P[Optional adapter]
    P -->|JSON over stdin and stdout| W[sumeru.bridge]
    W --> E[Conversation events]
    W --> C[Context selection]
    W --> O[Verified operations]
    E --> M
    C --> L[Turn ledger and seals]
    E --> L
    M --> V[Evidence vault]
    V --> D[(Local SQLite)]
    V -. optional .-> S[CPU encoders]
    A --> R[Research document index]
```

| 目錄或入口 | 責任 | 維護時先檢查 |
| --- | --- | --- |
| [vault](../src/sumeru/vault/) | 原件、時間軸、來源群組、分類版本、搜尋與備份 | `core.py` 定義交易，`clock.py` 處理時間，`integrity.py` 核對指紋，`offsets.py` 處理原文字元和位元組 |
| [conversation](../src/sumeru/conversation/) | 被動收錄、來源辨識、對話接續、驗收 | `ledger.py` 記錄發言與工作界線，`seals.py` 核對原話，`continuity.py` 整理接續資訊 |
| [context](../src/sumeru/context/) | 判讀對話片段，依上下文選取引文 | `lens.py` 提供干擾線索，`tables.py` 處理表格，`selection.py` 決定保留內容 |
| [procedures](../src/sumeru/procedures/) | 表格查詢、排序、比較與可重驗的回執 | `operations.py` 是入口，計算與顯示分開 |
| [library](../src/sumeru/library/) | 選定資料夾的文件樹和摘錄 | 檔案變更後需重建索引，標題只拿來定位 |
| [Hermes adapter](../integrations/hermes/) | 註冊事件、啟動程序、交付檔驗收、引用 | 外掛不必把核心路徑插入 Python 搜尋目錄 |

## 穩定界線

1. 基本套件無第三方執行相依。儲存層不引用外掛、對話流程或 GUI。語意模型只在實際索引或搜尋時載入。
2. 檔案匯入保留原件。索引是查詢線索，找到候選後回讀原件並驗證位置。時間軸可以回查更正前的資料。
3. 壓縮接續用對話所屬範圍和原件核對結果決定可見片段。無法核對時保留不確定性。歷史相容格式不會被補寫成當年已驗證。
4. 產品版本由 `_version.py` 提供。SQLite 結構版本 400、歷代回執版本、向量格式編號及資料表名稱各自有相容性意義，請勿隨套件改名而一併改寫。
5. `tests/test_architecture.py` 檢查套件邊界與內部匯入。新功能應加在對應職責的模組中，歷代研究快照另存。
