# 記憶對照實驗 · Matched trials and reviewer controls

要知道多給一段記憶有沒有幫忙，可以固定一份輸入，做一次原流程和一次只改這段記憶的流程。兩次都交付檔案，交給同一版本的外部驗收器評分。再把輸入和交件的識別碼、結果、成本和來源交給 `Experience`。改變一段程式、換一種欄位核對方法，也可以這樣比較。

## 試做一組出貨核對

下面是模擬資料。實際整合時，應用端負責執行兩次工作、確認輸入相同和提供可回查的憑據。這個例子驗收的是「交付欄位是否等於原訂單所選代碼」，不採用模型自己報告的成功或失敗。

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from sumeru.experience import Experience

with TemporaryDirectory() as folder:
    with Experience(
        Path(folder) / "trials.db",
        actor="demo",
        workspace="dispatch",
        model="assistant/3",
        reviewer="column-test/2",
    ) as study:
        expected = "P32"
        with study.batch():
            study.pair(
                "run-7",
                task="order-7",
                context="copy-part-code",
                intervention="show-source-row",
                before=dict(
                    input="order-7/v2",
                    output="artifact/31",
                    ok="P23" == expected,
                    memory="none",
                    ms=100,
                    tokens=56,
                ),
                after=dict(
                    input="order-7/v2",
                    output="artifact/32",
                    ok="P32" == expected,
                    memory="selection/17",
                    ms=116,
                    tokens=68,
                ),
                source="receipts/7",
            )
            for name, kind, first, second in [
                ("right", "known", "P32" == expected, True),
                ("wrong", "known", "P23" == expected, False),
                ("again", "repeat", "P32" == expected, "P32" == expected),
            ]:
                study.check(
                    name,
                    context="copy-part-code",
                    kind=kind,
                    first=first,
                    second=second,
                    source="checks/" + name,
                )

        result = study.report(context="copy-part-code", intervention="show-source-row")
        assert result["helped"] == 1 and result["ms_delta"] == 16
        assert result["recommendation"] == "replicate"
        assert study.get(result["examples"]["helped"][0])["source"] == "receipts/7"
```

## 如何讀結果

- 一份獨立 SQLite 檔可容納多組研究。使用者、工作區、模型版本、驗收器版本任一改變，都分開統計。上下文 `context` 包含任務類別、適用情境與測試規格版本。`intervention` 標示要比較的改變，例如新增、刪除或換掉一份記憶。不同實驗不要共用同一個名稱。
- `task` 是穩定的工作代碼，兩邊的 `input` 必須是相同的原始輸入版本。`output` 建議使用實際交件內容的摘要，`source` 指向兩次工作與驗收憑據。若回條遺失，請將 `ok` 填為 `None`。程式不會自行開啟來源檔驗真，無從發現呼叫端隱瞞的變因。
- 同一觀察代碼與相同欄位重送會回傳原編號，矛盾重送會報錯。真正重新執行的觀察應使用新代碼，並保留原本的工作代碼。`events(after=0, limit=20)` 按記錄次序讀取，取最後一筆 `seq` 作為下一頁的 `after`。每頁最多 100 筆。
- `helped` 是未通過變成通過，`hurt` 是通過變成未通過。`both_pass` 和 `both_fail` 分開計算。任何一邊未核實都計入 `unknown`。同樣交件得出相反結論的 `inconsistent` 同時計入 `unknown`，避免誤算成改善。`unstable_inputs` 統計相同輸入在多次有效配對中結果類別改變的數量。
- `ms_delta` 與 `tokens_delta` 是各自兩邊都有量測的「改後減改前」總和。分母分別見 `ms_pairs` 與 `tokens_pairs`。沒有完整成本配對時回傳 `None`。耗時須為非負有限數，詞元數須為非負整數。

## 驗收器也要接受核對

| `study.check` 的 kind | first 與 second | 如何使用 |
| --- | --- | --- |
| known | 實際判讀、獨立標準答案 | 同時準備故意做錯與正確的對照 |
| repeat | 重複核對完全相同輸入所得的兩次判讀 | 數值型結果另報最大絕對差 `max_repeat_delta` |
| reverse | 對調選項前後的兩次勝出物件代碼 | 須先還原成穩定物件代碼，同樣選左邊可能代表兩個不同物件 |

`study.reliability(context="copy-part-code")` 按項列出相同次數和樣本數。未做的項目顯示零筆。一致只能證明當次相同，仍可能兩次都判錯。判讀值可用非空字串、布林或有限分數。數值採精確比較。需要容差時，請由版本化的驗收器先定義合格範圍，另存原始評分。

## 何時值得再試

報告的 `recommendation` 提供下次實驗方向。沒有資料用 `untested`，看見退步用 `review_harm`，發現評審矛盾用 `check_reviewer`。標準答案未涵蓋至少兩種不同結果、沒做重測或控制組超出視窗時，建議 `collect_controls`。

其餘情況下，只有至少三個不同工作及三份不同輸入出現改善，而且配對視窗完整、沒有未知或反覆不穩定的輸入，才標為 `candidate`，否則建議 `replicate`。這是安排後續驗證的簡易準則，不保證統計顯著或因果關係。涉及選項位置時請另檢查 `reverse.total`。程式不會自動採用候選、更改提示、啟動工具或寫入已確認事實。

## 使用範圍與資源

每個執行緒各開一條連線。報告使用索引，預設各看最近 1,024 組配對和 1,024 組驗收對照。`limit` 最多 8,192。兩類視窗各自標記 `truncated`，更早的原始紀錄仍可分頁讀出。觀察按寫入順序排列。版本名稱與有效期限由應用端管理，若評審已改版或判準已變，請使用新版本代碼並重新測試。

識別碼和標籤以 UTF-8 計最多 512 位元組。工作區、來源、輸入、交件及記憶參照各最多 2,048 位元組。只需提供參照，不需要複製大檔。批次寫入用 `batch()` 共同提交，失敗會回滾。資料庫保存在本機，分流代碼沒有身分驗證功能。
