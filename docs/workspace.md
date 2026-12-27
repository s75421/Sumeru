# 工作存檔 · Work savepoints

表格排過序，把「我剛選的那筆」當成原來的第三列就可能改錯。應用程式可以把當時的物件編號、版本、少量欄位和來源位置交給 `Workspace`。同一份存檔可以讓另一個程式接手。這個 Python 介面只記錄呼叫端提供的事件，不擷取桌面、滑鼠或聊天。範例在暫存目錄中執行，結束後清除示範檔案。

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from sumeru.workspace import Workspace

with TemporaryDirectory() as folder:
    db = Path(folder) / "work.sqlite3"
    with Workspace(db, actor="demo", workspace="orders") as w:
        with w.batch():
            w.put("K-7", version="1", fields={"day": "Wed", "status": "new"}, source="order/K-7/1")
            w.put("K-9", version="1", fields={"day": "Wed", "status": "new"}, source="order/K-9/1")
            both = w.select(["K-7", "K-9"], source="selection/1")
            w.remember("prepare", field="status", value="ready", source="receipt/8")
        assert w.resolve("day")["state"] == "common"
        assert w.resolve("day")["value"] == "Wed"
        assert w.propose("prepare")["proposal"] is None
        w.select(["K-9"], source="selection/2")

    with Workspace(db, actor="demo", workspace="orders") as w:
        draft = w.propose("prepare")["proposal"]
        assert draft == {"id": "K-9", "version": "1", "field": "status", "value": "ready"}
        assert w.resolve("status")["value"] == "new"
        w.put("K-9", version="2", fields={"day": "Fri", "status": "new"}, source="order/K-9/2")
        assert w.resolve("day")["state"] == "stale"
        assert w.resolve("day", at=both)["value"] == "Wed"
        w.select(["K-7", "K-9"], source="selection/3")
        assert w.resolve("day")["state"] == "alternatives"
```

## 使用重點

- 為每個操作者、工作區指定穩定且不重複的字串代號。獨立的 SQLite 檔案可以共享給同一台電腦上的多個程式。每個執行緒各開一條連線。`actor` 用於分流，無法驗證身分。有檔案存取權的人也能讀取資料。
- 每次 `put` 提供一個物件要保存的完整欄位子集。版本也是字串，內容改變時換新版本。相同版本、欄位、來源重送會回傳前一筆編號，來源不同則另存並保留兩個出處。請使用可回查的來源位置。只改排序時沿用物件編號和物件版本。
- 用 `select([id], source=...)` 記錄真實選取，`select([], source=...)` 表示不再選取。保留多種解讀時，一次列出所有合理候選。若刪除物件，呼叫 `delete(id, version=..., source=...)` 留下事件。後來即使重新使用同一編號與版本，舊選取仍會失效。
- 存檔按收到的順序排列。每次寫入回傳整數事件編號，請在批次成功提交後使用。`resolve(field, at=編號)` 查當時記錄到的狀態，`events(after=編號, limit=20)` 依序讀下一頁。來源系統沒通知的更動、過期選取或傳錯順序，都可能讓判斷錯誤。實際寫檔前由使用端核對來源、版本和操作結果。
- `remember` 保存明確指定的單欄更新範本，沒有自動認定過去的嘗試成功。`propose` 只對單一有效物件、已知的目標欄位傳回草稿。它不執行草稿，也不會重做之前的工作。

| `resolve` 的狀態 | 含義 |
| --- | --- |
| `empty` | 尚無選取或已清空 |
| `selected` | 唯一物件仍有效。指定欄位時也有明確值 |
| `common` | 所列候選在所問欄位都有同型別的相同值。無法據此確定物件 |
| `alternatives` | 多個候選、值不同，或欄位缺失、空白、為空值 |
| `stale` | 至少一個物件未記錄、已刪除、重建或換版，請查看 `candidates` |

若問「誰寄」卻查了寄件日期，兩箱都是星期三也會答錯。欄位及候選集合由呼叫端指定。相同結果只涵蓋列出的物件與欄位。

## 資源範圍

不需要常駐程式或模型。每個物件最多 96 個欄位，以 UTF-8 JSON 計最多 16 KiB，值限字串、有限數字、布林或空值。一次選取上限 32 個物件，一頁上限 100 個事件。超出範圍會報錯，不會截短。請把大檔留在原系統，僅提供來源和必要欄位。

共同值比較採用儲存時的 JSON 表示。數學上相等的 `0.0`、`-0.0` 或整數 `0` 可能列為不同候選。應用程式可在送入前統一格式。

SQLite 以索引讀取最近的選取，並針對各候選比較選取當時和查詢當時的物件。每條連線設定約 1 MiB 的頁面快取目標，整體程序記憶體另計。可用 `batch()` 合併多筆小型更新，例外離開會回復整批。資料庫保留事件歷史，磁碟用量隨寫入增加。實際使用請將範例改為持久路徑，備份時先關閉所有連線或使用 SQLite 備份介面。

## English quick guide

Common values require the same JSON representation. Even `0.0` and `-0.0` can remain separate choices. Run the example with the installed wheel. Use a dedicated, persistent SQLite file in place of the temporary demo folder. Open one connection per thread. Supply object IDs that survive sorting, object revisions, scoped actor and workspace IDs, and traceable source references. Publish changes in order, including deletions and deselection. The library does not observe the desktop or verify host events.

Use `resolve()` for identity or `resolve(field)` for a specific value. A shared value is valid only across the supplied candidates for that field. A stale candidate, a missing field or competing values leave the top-level value unknown. `resolve(field, at=event_id)` reads an earlier observation. `events(after=event_id, limit=20)` pages through the stream. The declarative template produces a proposal only for one current object with a known target field. The host is responsible for validating the revision and applying any edit. An incorrect field, missed update or obsolete selection can still yield an incorrect proposal. Scope labels do not provide access control.
