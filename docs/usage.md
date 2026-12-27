# 用兩個時間查回當時的決定

「當天誰負責」和「當時我知道誰負責」可以有不同答案。假設先收到阿蘭值班的通知，稍後才收到一份追溯到二月一日的更正。以下程式可直接執行，不會開啟你的正式記憶庫。

```python
from tempfile import TemporaryDirectory
from sumeru import Memory

with TemporaryDirectory() as home, Memory(root=home) as m:
    first = m.call(
        "record",
        text="負責人是阿蘭。",
        valid="2020-01-01",
        claims=[{"field": "負責人", "value": "阿蘭"}],
        index=False,
    )
    m.call(
        "record",
        text="負責人是小竹。",
        valid="2020-02-01",
        claims=[{"field": "負責人", "value": "小竹"}],
        op="更正",
        ref=first["facts"][0],
        index=False,
    )

    def who(**clock):
        state = m.call("timeline", field="負責人", valid="2020-03-01", **clock)
        return [v["value"] for v in state["values"]]

    print(who(known=first["recorded"]))  # ['阿蘭']
    print(who())  # ['小竹']
```

- `valid` 指事件生效時間，`known` 限制查詢能看到的收錄時間。只填日期查詢時取當天結束。既有資料格式把未標時區的時間視為 UTC+8，跨區使用請附時區。
- `ref` 在更正時指向舊事實的編號。回查原件用 `sid`。兩種編號不可互換。
- 來源互相矛盾時請查看 `timeline` 的 `history` 和 `evidence`。相同內容經多人轉傳不能只看票數決定真偽。
- `search` 回傳的 `chars` 和可用的 `raw_bytes` 都以零為起點，不含右端。無法可靠對回原始位元組時，後者可能為空。請保留原始檔與引文一起查核。

## 儲存與移轉

| 設定 | 用途 |
| --- | --- |
| `SUMERU_HOME` | 預設為家目錄下的 `.sumeru`。主庫放在其下的 `standalone/memory3/vault.sqlite3` |
| `--db PATH` | 指定單一資料庫，例如 `python -m sumeru --db trial.sqlite3 status` |
| `SUMERU_LIBRARY` | 獨立的研究原文資料夾，預設為記憶根目錄下的 `library`。在「研究原文」選更新時才遞迴索引 Markdown 和文字檔 |
| `SUMERU_MODELS` | 兩個選用向量模型的共同上層目錄，預設為記憶根目錄下的 `standalone/models` |
| `SUMERU_PYTHON` | 供 [Hermes 外掛](../integrations/hermes/README.md) 啟動獨立程序的 Python 路徑 |

`Memory(root=...)` 指定該連線的資料根目錄。環境變數控制整個程序的選用模型與研究原文。若要切換不同工作區，請在啟動前分開設定。

`python -m sumeru backup` 用 SQLite 備份目前選定的資料庫，回傳檔名和摘要。外部研究文件、其他個人庫、接續索引和模型要另行保存。請用 [migrate 複製舊庫](four.md) 後檢查。只有匯入早期文件庫才需要 `sync`。請不要把正式資料放到程式碼倉庫。

## 選用語意檢索

基本安裝使用文字與分類索引。另裝 `python -m pip install ".[semantic]"` 才需要 NumPy、ONNX Runtime、Tokenizers 和 OpenCC。程式不會下載模型。

若手邊已有對應版本的本機模型，在 `SUMERU_MODELS` 下建立 `weights`（中文 BGE）或 `e5`（多語 E5），每個資料夾各放 `model_quantized.onnx` 和 `tokenizer.json`。檔案應符合 [encoder.py](../src/sumeru/vault/encoder.py) 的 SHA-256。名稱相同、內容不同的模型不能直接沿用舊向量。

執行 `python -m sumeru index` 後搜尋。看 `coverage` 確定哪些向量索引實際參與，看 `warnings` 確認有沒有載入或核對失敗。缺少模型時仍可用文字搜尋。加上 `--lexical` 可略過向量搜尋。

## 現有限制

口語判讀以繁體中文規則為主。雙關、代詞、省略主詞和跨案同名都可能選錯，關鍵決定可用明確欄位和指定原件更正。可驗證摘錄支持追溯，仍須自行查證原始說法是否屬實。
