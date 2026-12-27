# 換成你的工作，也管用嗎？ · 换成你的工作呢？ · Test your own examples

## 繁體中文

挑一件容易出錯、而且你自己能驗收的事。先在新的測試設定檔用假資料。不要放私人信件、公司資料或帳密。

1. 在同一個人、同一專案下，說「【桌上測試】M-35 的外殼紋路是霧面。」再說「【桌上測試】M-35 的外殼紋路改成拉絲。」
2. 開新對話，問「【桌上測試】M-35 外殼紋路最後是哪個？」預期是拉絲。明問「更改前」應是霧面。
3. 把「外殼紋路」換成你自己工作上的新名詞。再加一筆 M-350 的舊規格。M-35 不應該跟著變。若兩句互相矛盾且沒有說更正，應保留未知。不要只試一個成功例子。
4. 分開看原件是否真的有、交給模型的資料、原答，以及檔案或工具結果。相同字詞不等於同一物品。要寄送或執行前請核對原件。

下方程式只測「從這些原句會選出什麼」，不查你的記憶庫，不啟動模型，也不會把資料送出去。它不測身份、實際跨對話、Hermes 接入或寫檔結果。對這些環節請用上面的實機方法。測試機上的數字見 [4.3 報告](4.3.md)。

## 简体中文

请用虚构记录，先说一个物品的属性，再明确更正，换对话用相同项目名提问。接着改成你自己的名词，加入相似编号，再问更改前的值。分开检查原件、回答和实际文件。下面的小工具只对输入的原句做离线选择，不查私人数据库，不调用模型。通过不代表智能体或文件验收通过。

## English

Use made-up data. Try an initial assignment, a correction and a question in a fresh chat with the same project header. Then rename the field, add a near identifier, ask for the previous value and introduce an unmarked conflict. Check the original, the answer and the saved file separately. The script tests selection on supplied statements only. It never opens your vault or calls a model. It does not exercise identity boundaries, agent hooks, cross-chat delivery or file verification.

## 離線工具 · 离线工具 · Offline tool

Use the [4.3 source archive](https://github.com/s75421/Sumeru/releases/download/v4.3.0/Sumeru-4.3.0-source.zip) and Python 3.11+. From the extracted Sumeru directory with a suitable Python environment, install the project once. The generated checks vary field names, values, units, nearby records, cancellation and uncertainty. They reuse a small grammar.

```sh
python -m pip install .
python tools/check_transfer.py
```

自訂題目可存成 UTF-8 的 `cases.json`。使用原話、問題和先寫好的預期答案。`null` 表示不應給出值。缺少值、給錯值與需要人工查看摘錄分開計算。工具只印題號和狀態。每列是獨立測試。请勿上传私密记录。For custom cases, save the following array as UTF-8. Use `null` for an expected abstention. Keep sensitive examples local.

```json
[
  {
    "history": ["【桌上測試】M-35 的外殼紋路是霧面。", "【桌上測試】M-35 的外殼紋路改成拉絲。"],
    "question": "【桌上測試】M-35 外殼紋路最後是哪個？",
    "expected": "拉絲"
  },
  {
    "history": ["【桌上測試】M-350 的外殼紋路是霧面。"],
    "question": "【桌上測試】M-35 外殼紋路最後是哪個？",
    "expected": null
  },
  {
    "history": ["【Packaging】P-13 Edge Type = single", "【Packaging】P-13 Edge Type changed to double"],
    "question": "【Packaging】What is P-13 Edge Type?",
    "expected": "double"
  }
]
```

```sh
python tools/check_transfer.py --cases cases.json
```

| Status | 含義 · Meaning |
|---|---|
| matched | 符合填入的預期值 · matches the supplied expectation |
| withheld | 依預期保留未知 · no value as expected |
| missed | 有預期值但沒取回 · missing value |
| unexpected_value | 應保留未知卻給出值 · unexpected assertion |
| wrong_value | 取到其他值 · different value |
| missing_reference | 原文定位未通過 · literal source check failed |
| inspect_excerpt | 只拿到摘錄，請人工核對 · an excerpt needs review |

[回報可公開的最小重現案例 · Report a small, fictional example](https://github.com/s75421/Sumeru/issues/new?template=trial.yml)

## 不知道答案時，先問能不能重現 · 没有标准答案时 · No answer key

只要由人指出「這兩個問法在指同一件事」，就能比較同一份記錄會不會給出不同值、換了來源或有一邊找不到。把下面另存為 `pairs.json`。工具不會推斷兩句是否同義，也不會把新叫法寫進資料庫。

不知道答案也可以检查一致性。请先确认两种问法确实指向同一条事实。两次相同也可能两次都错。没有明确值时，仍需要查看原文。

Provide two questions you intend to mean the same thing. The tool compares the selected values and references, without an answer key. It does not infer equivalence, learn aliases or run the model. A stable pair can still be wrong twice.

```json
[
  {
    "history": ["【攝影測試】外景鏡頭是35mm。", "【攝影測試】外景鏡頭改成85mm。"],
    "questions": ["【攝影測試】外景鏡頭是什麼？", "【攝影測試】外拍那顆要帶哪顆？"]
  },
  {
    "history": ["【測試樣品】N-38 的燈罩材質是玻璃。"],
    "questions": ["【測試樣品】N-38 的燈罩材質是什麼？", "【測試樣品】N-38 燈罩材質最後是哪個？"]
  }
]
```

```sh
python tools/check_transfer.py --pairs pairs.json
```

| Status | How to read the result |
|---|---|
| stable_only | 值與來源事件相同，尚未證明正確 · same value and event references only |
| one_sided | 只有一邊取到結構化值 · only one phrasing returned a value |
| different_values | 兩個值或狀態不同 · inconsistent values or states |
| different_sources | 同值但事件不同 · different source events |
| inconclusive | 兩邊都沒形成明確值 · no structured answer on either side |

Non-stable results return exit code 1 for inspection. This is a diagnostic signal. It cannot tell which answer is right.

## 原文、對應、決定 · 原文、对应、决定 · Evidence, reference, decision

「外拍那顆」也可能指電池。能找到相似原文，只足以提供線索。讓使用者核對「鏡頭或電池」比直接把 85mm 當成已確認事實安全。使用者自己的明確更正要保留出處和有效範圍。4.3 支援檢索、部分明確欄位的核對、原件定位及這個離線診斷。沒有自動理解任意別名，也沒有保證會主動追問或自動學會別名。

相似的原话可以作为线索。4.3 不能保证识别任意代称、自动追问或记住新的别名。

A related excerpt can guide a clarification. The model's interpretation is not a user-confirmed alias. 4.3 does not guarantee automatic clarification or alias learning.
