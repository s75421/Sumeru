# 開發與驗證

在專案根目錄使用獨立 Python 環境。請以虛構原件重現問題，保留更正先後次序、欄位與預期答案。

```sh
python -m pip install ".[dev]"
ruff check .
ruff format --check .
python -I -m sumeru selftest
python -I -m unittest discover -s tests -v
```

測試會啟動安裝好的記憶程序。修改執行程式後請重新安裝本機套件。基本測試不需要模型、Hermes 帳號或正式記憶庫。

- 自測含 116 個驗收案例，每個案例重播兩次，另有 66 個關係檢查。
- `test_continuity.py` 從固定種子生成 40 批共 1,920 組虛構對話，輪流插入 2、12、40、80 筆干擾項。依序將輸入和接續輸出標準化，再與原 3.9 的 SHA-256 對照。這項測試只驗證既有行為，有意改善選句時需先解釋改變的實例和依據，不能只更新摘要。
- 記憶測試涵蓋原始位元組、重複寫入、歷史更正、矛盾、分類版本、備份和損壞辨識。外掛測試使用臨時的主程式介面和實際子程序。
- 新增檔案時更新 `release-files.txt`。變更儲存格式時請附相容性檢查和遷移說明。提交前請依[發行檢查](docs/release.md)核對打包內容。

尚未決定專案授權，現階段請先討論設計和重現案例。

## 換一種工作再試 · 换个工作再试 · Try a second domain

遇到記憶錯誤，先留一個不含私密資料的例子。分開記錄使用者原話、後來的更正、預期、模型回覆和成品。保持事實不變，改一個條件再試，例如換詞、換物件、加入相似代號或撤回。若不確定正確答案，可以先檢查改動無關紀錄會不會改變答案。[離線範例與工具](docs/transfer.md)

请用虚构内容，记录改写前后的问法和结果。即使不知道答案，也能试试更改无关的物品是否会影响结果。不要上传数据库或私人聊天。

Use fictional examples. Keep the evidence fixed while changing just the question. Then rename the object or add an unrelated fact. Save both failures and successes. A different result after an irrelevant change can reveal a problem even without a known answer. Keep personal files and chats out of public reports.

## 4.4 的重算與重現

請分開記錄使用者選取、程式收到的事件、交給模型的內容、模型回覆和存檔後的狀態。相同編號與版本不一定能證明物件持續存在。更動、刪除或同名重建請各做一例。參考[測試設計和失敗案例](docs/4.4.md)及[接入範例](docs/workspace.md)。
