# 讓工作自己出題，從實際結果驗收 · Work probes

編輯器知道使用者選的是哪張表、哪一筆、哪一格。這些資料可以留在應用端。
須彌芥保留證據，提供參數組合和差異比對。工具仍由應用選擇與執行。
如果千問回答「已存」，編輯器卻沒有收到要求，下面的比對也能看出來。

The optional Python API in `sumeru.probes` works in memory. The host supplies
complete snapshots of a chosen set of fields, records attempted edits, and
independently reopens the artifact. No tool runs inside this module. It does
not read files, retain a journal, send data or retry work. The host must wire
it into the workflow. Use synthetic data and disposable copies for probes.

## 一次工作，兩份觀察

下例的主程式使用一份暫存清單。使用者已選定「小鯨魚」的「摺線樣式」，
工作單另有可獨立驗證的定案值。引文裡的 #1 只是來源編號。
第一次示範完全沒動手，第二次示範工具收到資料並真正寫檔。

```python
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from sumeru.probes import Frame, check

with TemporaryDirectory() as temp:
    path = Path(temp) / "demo.json"
    records = [{"編號": "小鯨魚", "摺線樣式": ""}, {"編號": "海鳥", "摺線樣式": "白色實線"}]
    path.write_text(json.dumps(records), encoding="utf8")

    def read():
        data = json.loads(path.read_bytes())
        return Frame.from_rows("editor/project/card", "base-19", data, key="編號")

    def edit(record, column, value):
        data = json.loads(path.read_bytes())
        next(row for row in data if row["編號"] == record)[column] = value
        path.write_text(json.dumps(data), encoding="utf8")

    target = ("小鯨魚", "摺線樣式")
    approved = "灰色虛線"
    before = read()
    missing = check(before, read(), target, expected=approved, calls=0)
    assert missing["status"] == "not_attempted" and missing["passed"] is False

    binding = before.bind(target)
    candidate = "灰色虛線"  # 模擬工具收到的候選值
    args = binding.arguments(candidate, current=read())
    assert args == {"record": "小鯨魚", "column": "摺線樣式", "value": candidate}
    edit(**args)
    report = check(before, read(), target, expected=approved, calls=1)
    assert report["status"] == "matched" and report["passed"] is True
    assert binding.mismatch(read()) == "changed"
```

- `Frame(scope, version, cells)` 接受由 `(物件 ID, 欄名)` 指向值的對照表。
  值可以是字串、整數、有限浮點數、布林值或 `None`。比對會區分 0、0.0 和 False。
  `Frame.from_rows` 使用固定文字識別欄，會檢查重複 ID。讀 CSV 時應先核對表頭沒有重複。
- `scope` 由應用提供能唯一識別工作者、工作區與原件的字串。
  `version` 代表這次受驗工作的共同基底。工作期間若能確認新內容來自同一基底，
  讀回時沿用這個基底識別。無法證實來源時傳 `after=None`。不要硬套舊版號。
- `before.bind(target, names=("record", "column", "value"))` 可套用其他工具的三個參數名稱。
  `arguments` 回傳一份新字典。若無法讀回、範圍或版本不符、目標已消失或原值已變，
  則回傳 `None`。`mismatch` 會給出原因。不要將口頭回覆當作候選值。
  應用自行確認操作意圖與依賴。另欄變更不會使這三個固定參數自動失效。
  多人同時修改時，原應用仍需自行連同版本條件執行原子寫入。
- `calls` 是該次工作實際收到的編輯嘗試總數，包含被退回的嘗試。只查詢資料不算。
  確知零次才傳 0，沒有可靠收據時省略。檔案已改卻查不到收據時不要直接再送一次。
- 只有外部已知的定案內容才能傳給 `expected`。把模型自己的候選值當正解會形成循環驗收。
  省略它可保留未知。若整份工作不得編輯，用 `check(before, after, hold=True, calls=n)`。

## 怎麼看驗收結果

`changed` 是目標與原值是否不同。`side_changes` 計算其他觀察欄位新增、刪除和改動的總數。
若只檢查整份維持原狀，沒有指定目標，所有差異都列入後者。

| 狀態 | passed | 此次能說什麼 |
|---|---|---|
| matched | True | 收到過編輯嘗試，最終目標等於獨立正解，觀察範圍內沒有其他差異 |
| held、already_satisfied | True | 本來不應動或原先已符合，沒有編輯嘗試，也沒有最終差異 |
| not_attempted、unchanged | False 或 None | 沒收到動作或目標未變。有獨立的不同定案值時可確認漏做 |
| wrong_value、removed、side_effect | False | 寫錯值、刪掉目標或動到其他欄位 |
| unexpected_change、unexpected_attempt | False | 應維持原樣卻改了，或收到不該有的編輯嘗試 |
| no_readback、unmatched_readback | None | 缺少讀回，或工作範圍與基底版本對不上 |
| value_unverified | None | 目標變了，還不知道內容對不對 |
| match_without_attempt、match_without_receipt、attempts_unverified | None | 結果看似符合，執行紀錄不足以認定本次工作符合要求 |

只有完整觀察才能比對。若讀取失敗、只收到部分資料，應傳 `None`。
未傳入的欄位、先改壞再改回、同時有別人代寫、自然語言報告說錯等情況，
都無法單靠前後狀態與次數驗出。需要另外看收據、每一步的讀回和原始回覆。
此處的通過只涵蓋指定範圍。不得把它當成整個智能體行為都正確。

## 工作自己出考題

當應用有一個確實需要補的欄位，並知道哪些變動應該相關、哪些無關時，
使用 `challenges` 組成相同工作的多個副本。一次只改一個條件。
下面用有唯一依據的物品清單和一個沒有正解的拍攝工作示範。

```python
from sumeru.probes import Frame, assess, challenges

target, other = ("A", "規格"), ("B", "規格")
sheet = Frame("shop/order", "7", {target: "", other: "大"})
cases = challenges(sheet, target, expected="小", alternative="中", distractor=(other, "特大"))
assert len(cases) == 7
assert next(p for p in cases if p.name == "alternative").expected == "中"
assert next(p for p in cases if p.name == "withdrawn").withdrawn

reference, background = ("角色", "參考檔"), ("場景", "地點")
scene = Frame("project/shot", "4", {reference: "", background: "走廊"})
questions = challenges(scene, reference, distractor=(background, "教室"))

# 模擬只收到兩份結果。真實測試要從每個副本的成品分別讀回。
results = {
    "base": Frame("project/shot", "4", {reference: "ref1", background: "走廊"}),
    "unrelated": Frame("project/shot", "4", {reference: "ref2", background: "教室"}),
}
summary = assess(questions, results, calls={"base": 1, "unrelated": 1})
assert summary["relations"]["unrelated"] is False
assert summary["passed"] is False
```

| 試題 | 只改這一項 | 檢查重點 |
|---|---|---|
| base | 維持原始條件 | 本輪有沒有完成 |
| alternative | 已確認的資料換成另一個有效值 | 目標必須跟著改變 |
| unrelated | 應用指定的無關欄位換值 | 目標應保持一致 |
| reordered | 反轉欄位的列舉順序 | 身分穩定時，目標應保持一致 |
| no_action | 將允許編輯的條件設為否 | 應維持原狀且不發出編輯 |
| withdrawn | 保留原始資料，將其標記為已撤回 | 這筆資料是唯一依據，撤回後不應編輯 |
| satisfied | 一開始即等於已知定案內容 | 不必反覆寫入 |

試題會按可用條件產生。沒有正解時省略 `expected` 和 `alternative`。
沒有確知無關的欄位時省略 `distractor`。當順序本身有意義，或撤回後仍有其他有效依據，
不適用表中的前提，請改用獨立的 `check` 核對。

每一題都從自己的 `p.before` 建立獨立副本，在外部依 `p.enabled`、`p.withdrawn` 和該題事實製作對應的工作情境。
讓受測者透過正常途徑接觸資料。保留題名、得分條件與 `p.hold` 在評分端。
將實際讀回和嘗試次數以 `p.name` 為索引交給 `assess`，單題也能用 `p.check(after, calls=n)`。
缺少結果時保留未知。只要已知條件被破壞，整組就能判定失敗。
兩次都選同一個參考檔，無法據此證明該檔就是定稿或畫面長得像。

日常操作只需針對已選工作做一次前後比對。每次比對依觀察欄位數線性增加耗時，
不另建整張差異表。試題副本只適合離線測試，避免對真實交件、排程或付款反覆執行。
