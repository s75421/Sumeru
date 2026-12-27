# 在要填欄位時查回原話 · WorkContext

旅宿業者把試算表換了行序，兩份表又剛好都有 A17。程式知道哪份原件、哪個版本、哪個物件、哪個欄位正要填，就能直接查回那一格的原話。使用者不用再問一次「還記得嗎」。若現有表格有資料，應用可以明確告知不需要補。

`WorkContext` retrieves one exact quotation for a caller-identified missing field. It uses stable IDs and the current object revision. The application supplies the evidence, decides what to do and reads back the result. Session entries stay in memory. Use a dedicated database and choose durable storage explicitly for persistence.

## 可執行示例 · 寫回工作表後再看一眼

下例使用虛構的清單和確認內容。檔案、查詢與回條都在暫存目錄中完成。只有表格程式動到文件。若換成 Hermes 整合，可以在工具準備動作時呼叫 `need`，把有來源的 `evidence` 交給模型核對。現有工具仍須實作這個接點，安裝模組不會自動接管所有工具。

```python
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
from sumeru.workcontext import WorkContext

with TemporaryDirectory() as temp:
    folder = Path(temp)
    db = folder / "checkout.sqlite3"
    host = dict(actor="host-5", project="north-lodge")
    item = dict(artifact_id="booking-list-73", object_id="A17", version="r2", field="備品")
    with WorkContext(db, **host) as memory:
        memory.record(
            **item, quote="A17 的備品選水岸組。", source="chat/12#turn9", lifetime="durable"
        )

    sheet = folder / "reordered.csv"
    sheet.write_text("id,備品\nB12,山林組\nA17,\n", encoding="utf8")

    def read_rows():
        with sheet.open(encoding="utf8", newline="") as stream:
            return list(csv.DictReader(stream))

    with WorkContext(db, **host) as memory:
        rows = read_rows()
        (row,) = [r for r in rows if r["id"] == item["object_id"]]
        field = item["field"]
        before = row[field]
        focus = memory.need(**item, missing=not before)
        assert focus["state"] == "evidence"
        assert focus["evidence"]["source"] == "chat/12#turn9"
        assert focus["evidence"]["quote"] == "A17 的備品選水岸組。"
        # The host has separately confirmed this value for this row.
        row[field] = "水岸組"
        with sheet.open("w", encoding="utf8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=["id", field])
            writer.writeheader()
            writer.writerows(rows)
        (actual,) = [r[field] for r in read_rows() if r["id"] == item["object_id"]]
        receipt = memory.observe(
            focus=focus, before=before, after=actual, source="reordered.csv#A17", lifetime="durable"
        )
        assert receipt["after"] == "水岸組"
        assert memory.need(**item, missing=not actual)["state"] == "present"
```

## 可執行示例 · 同名原件和臨時更正

```python
from sumeru.workcontext import WorkContext

with WorkContext(None, actor="operator-1", project="archive") as memory:
    key = dict(artifact_id="origin-22", object_id="track-3", version="cut-8", field="title")
    memory.record(**key, quote="保留第一版片名。", source="draft/8#12")
    memory.record(**key, quote="改用『日照』。", source="review/9")
    assert memory.need(**key, missing=True)["evidence"]["quote"] == "改用『日照』。"
    alias = dict(key, artifact_id="same-name-copy")
    assert memory.need(**alias, missing=True)["state"] == "missing"
    assert memory.need(**dict(key, version="cut-9"), missing=True)["state"] == "stale"
    memory.withdraw(**key, source="review/10")
    assert memory.need(**key, missing=True)["state"] == "withdrawn"
```

## 命令列

將下列 JSON 存成 `request.json`，執行 `python -m sumeru work-context request.json`。省略檔名或使用 `-` 可從標準輸入讀 JSON。這個範例在單一行程內展示零件清單的交接。回條是示範用資料。

```json
{
  "actor": "worker-7",
  "project": "parts",
  "steps": [
    {"op": "record", "object_id": "T7", "version": "1", "field": "label", "quote": "Use label B.", "source": "order/8", "lifetime": "session"},
    {"op": "need", "object_id": "T7", "version": "1", "field": "label", "missing": true},
    {"op": "observe", "focus": "previous", "before": "", "after": "B", "source": "sheet/4", "lifetime": "session"}
  ]
}
```

持久化時請為這個介面指定一個專用的新檔案。把下面的內容放進 `save.json`，執行 `python -m sumeru --db parts-focus.sqlite3 work-context save.json`。之後把第二個請求存成 `lookup.json`，執行 `python -m sumeru --db parts-focus.sqlite3 work-context lookup.json`。

```json
{"actor":"worker-7","project":"parts","op":"record","artifact_id":"sheet-4","object_id":"T7","version":"1","field":"label","quote":"Use label B.","source":"order/8","lifetime":"durable"}
```

```json
{"actor":"worker-7","project":"parts","op":"need","artifact_id":"sheet-4","object_id":"T7","version":"1","field":"label","missing":true}
```

- 支援 `record`、`withdraw`、`need`、`observe` 和 `events`。每次 `need` 要傳布林值 `missing`，其他命令必須明示 `lifetime`。使用 `steps` 時只能讀寫臨時事件清單，若指定了 `--db`，其中的 `need` 仍可讀取對應的持久資料。一次最多 64 步。單獨提交 `observe` 時，`focus` 傳先前 `need` 回傳的完整物件。
- `need` 的狀態為 `present` 時，代表呼叫端已有值。找不到指定資料為 `missing`，版本不符為 `stale`，撤回為 `withdrawn`。只有 `evidence` 會附上原話、來源、版本、事件編號及保存期間。這是已登記的話，並非對正確性的保證。
- 操作者、專案、原件、物件及欄位逐字相符才會取回。原件編號可在物件編號已經是專案內唯一時省略。若一開始有提供 `artifact_id`，查詢也需要它。改名、重新排序、複製檔案後是否為同一份原件由外部應用認定。沒有穩定對應關係時就留空待查。
- `version` 由主程式指定，按收到的順序判斷先後，沒有比較版本字串的大小。換版本會使舊版其他欄位失效。同版本再登記同一欄位會取代目前引用。撤回保留歷史。若多個更新可能亂序到達，請由應用端先核對版本與事件先後。
- `observe` 接受實際讀回的單一欄位及其來源。證據已換版、被撤回或被改動時，會拒絕把結果連到舊證據。回條本身不會變成下一次的原話。需要比較效益時，可用回條的事件編號與外部檔案摘要為 [Experience](experience.md) 提供出處，另行驗收交件。

## 資料與範圍

- Python 寫入預設為 `session`，保留到這個實例關閉。路徑傳 `None` 只使用記憶體。臨時原話不能透過 `observe` 轉存成持久回條。示例 JSON 檔、終端輸出與主程式日誌由呼叫者管理。
- 臨時更正或撤回只影響本次工作。實例關閉後，舊的持久資料仍在。若希望下次也不要引用，須以 `durable` 明確撤回。持久寫入會建立使用 SQLite 的獨立工作歷程，不要把其他記憶庫當作目的檔案。每個執行緒各用一個實例。分流欄位不提供加密或使用者驗證。
- 使用 `events(lifetime="durable", after=0, limit=20)` 按順序讀取，將本頁最後一筆的 `event` 傳給同一條歷程的下一頁。單頁最多 100 筆。每段引文最多 8 KiB，來源最多 2 KiB。只需交接本次缺少的那一項，無須把歷史清單整份送進模型。
