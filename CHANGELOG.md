# 版本紀錄

## 5.1.0

- Keep progress unconfirmed when a receipt contains incompatible counts. Preserve a zero regardless of field order within the documented limits.
- Replay saved diagnostic events in order. Mark old examples that lack the evidence needed to check them.
- Read long compaction records across chunks. Keep capture choices intact.
- Start new installations with an empty local store. The optional Hermes adapter uses generic receipt fields. Check custom integrations on a copy before upgrading.
- [繁體中文](docs/5.1.md) · [简体中文](docs/5.1.zh-Hans.md) · [English](docs/5.1.en.md)

## 5.0.1

- Match a historical claim to the same job and dispatch attempt. Where available, show the tool notice and later user wording alongside the original.
- Avoid accidental reuse of unrelated work quotes. Preserve terminal receipts on late notifications. A completion report still requires separate acceptance.
- Preserve the reply when audit headings occur in the text. Distinguish tool identities from people and keep neighboring actions out of path values.
- See [繁體中文](docs/5.0.md) · [简体中文](docs/5.0.zh-Hans.md) · [English](docs/5.0.en.md) for upgrade steps, the bounded local notification lookup and its limits.

## 5.0.0

- Add a separate local journal with indexed retrieval, source tracing and surrounding conversation records. Use `python -m sumeru5 --help` to explore the standalone interface.
- Add optional evidence queries to Hermes through `sumeru_recall`. Journal capture starts off. Use `python -m sumeru5.hermes` with `--status`, `--enable` or `--disable` in the same data directory as the adapter.
- Keep structured values attached to their run, version, scope, metric and unit. Distinguish observations, reports, inferences, unknowns, explicit non-execution and conflicting sources.
- See [繁體中文](docs/5.0.md) · [简体中文](docs/5.0.zh-Hans.md) · [English](docs/5.0.en.md) for setup, privacy, synthetic retrieval checks and limits. The 4.7 Hermes and Qwen 4 trials below remain historical.

## 4.7.0

- Use the working table and its own column names to locate a quote. Keep the original sentence intact and separate historical context from the current action.
- Compare the original single-blank sheet with a fresh local read. Support turn-scoped snapshots from an integrated editor. Preserve the original model reply alongside a separate result.
- Add portable work probes for alternate values, withdrawal, existing values and unrelated changes. Let the host bind a known address without giving the model a reference number to copy.
- Match pending observations to the originating platform and sender. Supply the same identity as the incoming turn when calling set_work_focus or watch_work.
- See [results, limitations and regressions](docs/4.7.md). Ordinary installation does not attach a reader to every editor.

## 4.6.0

- Use an item ID and shared text or a corroborated selection to retrieve original, attributed user statements. Existing project and manifest flows remain available.
- Hermes can inspect a single empty cell after a matching local file read. Hosts can provide one-shot selection coordinates. WorkContext adds scoped, versioned evidence with separate session and persistent lifetimes.
- A skipped capture no longer cancels the entire lookup. Keep the existing opt-outs and add a local example-based estimate plus an explicit no-store signal. Natural-language requests remain fallible.
- [Results, privacy limits and reproducible checks](docs/4.6.md).

## 4.5.0 · Preview

- Record workflow dependencies, exact field-level checks and the earliest observed loss. Trace affected outputs without executing any actions.
- Compare matched outcomes, costs and repeated reviewer decisions in a separate store.
- Keep scoped project quotes and tool progress receipts distinct. Index new explicit reminders by exact object code. Show CSV changes since selection.
- [Evaluation, new features and limitations](docs/4.5.md)

## 4.4.0 · Windows preview

- Save selected CSV rows with stable IDs. Reopen after sorting and inspect shared values, alternatives and stale selections in [工作存檔](docs/workpane.md).
- Use the independent [Workspace API](docs/workspace.md) to query earlier states, follow changes, or bind a saved assignment to a new selection as a draft. Hosts supply events.
- Let Hermes retrieve short chronological quotes when a scoped question has no exact lookup. Earlier questions can point back to originals. Replay does not execute the quoted actions.
- Compare saved files, missing information and conflicting instructions in the [three-arm study](docs/4.4.md). Some tasks still fail. The evaluation spreadsheet tool is a research integration.

## 4.3.0 · Windows preview

- Match previously unseen object and property labels against literal assignments. Exercise the selector with [your own offline cases](docs/transfer.md).
- Resolve some short Traditional Chinese handoffs, distinguish a previous value from the latest correction and keep conflicting or withdrawn statements traceable. Untagged conversational checks stay within a chat.
- Show response status alongside the original evidence. A mention can still be wrong. For supported ordinary questions, a separate note can accompany an abstention. Explicit short-answer formats are preserved when recognized.
- Distinguish a quoted form fallback from a withdrawal. Back up the prior adapter link on confirmed replacement and restore it on detach. Connection changes do not migrate the user's vault.
- See [three-way comparisons, wording experiments and failures](docs/4.3.md).

## 4.2.0 · Windows preview

- Compare scoped source sentences before supplying a correction, cancellation or manifest to Hermes. Inspect the original sentence offsets from the desktop.
- Look up matching user instructions across chats in the same personal vault with explicit project headers. Keep independent histories and the original records.
- Compare a supported local CSV with the expected three fields on disk. Show the verdict separately from model prose, including missing evidence and changed files.
- See [paired trials and limitations](docs/4.2.md). Neither a different model nor a retrained model is required.

## 4.1.0 · Windows preview

- Added a three-language first-run lookup, per-profile Hermes discovery, explicit plugin setup, registry and worker verification, backups and disconnect.
- Migrated the adapter to the typed public Hermes SDK tested with 1.1.1. The core remains independent. No migration of chat history or model weights.
- Added [paired evaluation and limitations](docs/4.1.md), a feedback form and walkthroughs.

## 4.0.1

- 將首次開庫和建立索引置於同一筆交易，避免同時啟動時誤認舊庫。
- 檔名及無法定位的轉換文字只列為候選。原件完整性與可引用內文分開標示。
- 查驗字面摘錄時，另從原件比對命中清單。缺片和位置錯誤會回報。合法的換行、JSON 轉換會在寫入時建立定位。
- 同一會話中指名欄位的取消或否定，即使中途談到別的欄位，仍會標為待核。非現行記載不再被當成現值。
- 修正可攜版文件中的本機連結。保留資料結構版本 400。

## 4.0.0

- 記憶庫結構升級到 400。新增逐庫查詢、可重建文字索引、原件清單及外部校驗摘要。舊庫需另檔移轉。
- 欄位查詢附帶上下文及出處。合併相同原件，超過預算明示資料不足。相似候選分列。
- 新增自測、索引遺漏檢查、封包重播和 Windows x64 可攜版。詳見 [4.0 使用指南](docs/four.md)。

## 3.9.0rc1

從現有 3.9 執行程式整理出的獨立發行候選版。

- 將歷代執行相依整合為 `src/sumeru`，依證據庫、對話、上下文、表格操作和研究文件分工。資料庫結構維持 300。
- 納入原本散落在早期模組的文字切分、向量編碼及舊索引識別函式。一般安裝不要求模型。
- 新增可移動的儲存路徑、命令列說明、臨時示範與自測失敗代碼。直接執行 `python -m sumeru` 顯示說明，圖形介面改用 `gui`。
- 公開候選版移除工作站專用的自動標籤詞例、舊報告連結和預選研究目錄。研究原文改由使用者指定，個別自動標籤可能和原機不同。
- Hermes 介面獨立放在 `integrations`，透過安裝好的 Python 模組交談。保留 3.9 工具及事件名稱。未包含工作站自啟動、桌面捷徑及系統整合腳本。
- 新增合成對話回歸、原件與兩個時間軸的測試、來源清單、安裝包核對和 CI 設定。
