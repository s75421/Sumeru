# 一筆資料經過哪些步驟？ · Evidence lineage

客服答應週五到貨，倉庫需要件數，通知信需要日期。把這三個環節都記成「訂單已處理」，看不出通知信漏了日期。應用程式可以用 `Lineage` 留下每個產物實際用的版本、需要的欄位與核對回條。只有外部應用提供的資訊會被記錄。模組不會自行查看文件、操作工作流程或呼叫模型。

## 從原始要求追到交件

下例在暫存資料庫執行。回條是示範用的固定資料。實際整合時由讀回檔案的程式、外部驗收器或人員提供真實結果與可回查的位置。

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from sumeru.lineage import Lineage

with TemporaryDirectory() as temp:
    path = Path(temp) / "flow.sqlite3"
    with Lineage(path, actor="staff", workspace="orders") as flow:
        with flow.batch():
            order = flow.record(
                "A17",
                version="1",
                stage="order",
                source="requests/17#row3",
                required={"delivery": "週五", "quantity": 2},
            )
            box = flow.record(
                "box",
                version="1",
                stage="packing",
                source="boxes/17",
                inputs=[order],
                uses={order: ["quantity"]},
                receipts={"quantity": ("confirmed", "counts/7")},
            )
            draft = flow.record(
                "email",
                version="1",
                stage="draft",
                source="outbox/17-v1",
                inputs=[order],
                uses={order: ["delivery"]},
            )
            sent = flow.record(
                "email",
                version="1",
                stage="export",
                source="export/17-v1",
                inputs=[draft],
                receipts={"delivery": ("missing", "review/8")},
            )

    with Lineage(path, actor="staff", workspace="orders") as flow:
        result = flow.audit(sent)
        date = result["pins"]["delivery"]
        assert date["value"] == "週五"
        assert date["origin"] == order
        assert date["first_unverified"] == draft
        assert date["first_missing"] == sent
        assert flow.audit(date["first_missing"])["source"] == "export/17-v1"
        assert flow.audit(box)["state"] == "confirmed"
        assert flow.audit(box, against=order)["untracked"] == ["delivery"]
        affected = flow.impact(order, pin="delivery", limit=20)
        assert affected == {"nodes": [draft, sent], "truncated": False}
```

這裡能確定輸出時已缺少日期，無法確定草稿是否已遺漏。補上日期後可再記一個新版本，以原有輸出為輸入並附上新的核對回條。若改從原訂單重做，請改傳該訂單的編號。兩種修復路徑都保留原始紀錄，只有沿用舊輸出的路徑會繼承它的缺失歷史。

## 交接規則

- `record(object_id, version=..., stage=..., source=...)` 建立一份輸出，回傳此資料庫的整數編號。同一操作者、工作區、物件、版本、步驟的相同請求重送會拿到原編號。變更內容、順序或判讀需要新版本。若原始檔可被覆蓋，請由應用保存原檔與固定版本位置。可傳 `digest` 記下小寫的 SHA-256 字串。程式只檢查格式，並不代為讀檔。
- `required` 用穩定標籤和少量值記錄新要求，例如使用者選定的規格。允許非空字串、有限數字、布林值及空值。宣告當站的 `origin` 等於當站編號，`confirmed` 僅表示要求已按來源登記。這不能證明來源正確。後續步驟不應把舊要求重新宣告為新要求。
- `inputs` 依實際使用順序列出先前的節點編號。每個輸入預設承接所有要求。以 `uses={輸入編號: [標籤]}` 縮小某項用途的適用範圍。空清單保留產物依賴，但不承接該輸入的要求。來自不同來源的同名標籤不自動合併，請明確限定用途或在來源使用不同名稱。
- 每個輸出都需要新的 `receipts`。值為狀態和核對依據的二元組。`confirmed` 表示核對者報告有保留，`missing` 表示核對者報告有遺失，`unverified` 表示尚不能確認。省略的繼承欄位也會標為 `unverified`。回條內容可存引文或紀錄位置。依據來自什麼驗收器、有無誤判，都要另行驗證。
- `audit(id)` 顯示當站適用的要求、依據與第一筆缺失或未核對的節點編號。多條路徑合流時，以記錄編號最小者為先。這是被記錄到的順序，無法還原未通報的實際時間或判定因果。若需要核對整套原始要求，請指定 `against=原始編號`，檢查 `untracked` 中未承接或來源不同的標籤。
- 總狀態優先顯示 `missing`，其次是 `unverified`（含未承接的比較項），全部適用要求都確認才為 `confirmed`，無項目可查則為 `empty`。即使本版確認，前版的缺失也仍可回查。必要項目由呼叫端選定，不具備自動判讀任意語句意義的能力。
- `impact(id, pin=None, limit=100)` 按廣度優先列出可能受影響的後續產物，不含起點。可指定單一要求，只沿承接該要求的路徑查找。`truncated=True` 表示尚有結果，不能把清單當成全部。原始與修正版可同時出現，是否重做仍需應用判斷。這個方法不執行操作。

## 資源與保存

使用獨立的 SQLite 檔案，每個執行緒各開一條連線。操作者及工作區是查詢範圍，不提供身分驗證或加密。`batch()` 將多次寫入合併提交。若整批失敗，僅可使用先前已提交的編號。用戶端切勿跨檔案或跨工作區混用編號。

每站最多 64 個輸入、64 項要求，選取的要求依賴加上產物依賴最多 1,024 條。單一要求的字串上限為 8 KiB，單筆來源、摘要、輸入、宣告、回條及用途序列化後合計上限為 64 KiB。大檔案請存版本位置與核對碼。後續查詢上限為 4,096 個節點。核對單站時依編號取回宣告和已記錄的缺失位置，無需重讀完整歷程。磁碟使用量仍會隨產物與依賴筆數增加。
