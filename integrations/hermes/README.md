# 選用的 Hermes 介面

> **4.7 · Hermes · LCM · Chronicle · JSON**　[相容性與選用修補](../../docs/hermes-compatibility.md) · [兼容性及可选补丁](../../docs/hermes-compatibility.zh-Hans.md) · [Compatibility and optional fixes](../../docs/hermes-compatibility.en.md)

這個資料夾隨原始碼提供。安裝核心套件不會註冊外掛，也不會接管 Hermes 的記憶設定。

## 5.1.0

[繁體中文](../../docs/5.1.md) · [简体中文](../../docs/5.1.zh-Hans.md) · [English](../../docs/5.1.en.md)

Use generic structured receipts. Keep a stable task identifier and a distinct attempt for each retry. Older tool-specific shortcuts are no longer bundled. Confirm matching and conflicting counts with test data before connecting a live workflow. New installations have no prior work records.

## 5.0.1 · 回條連結 / 回执关联 / Receipt matching

[繁體中文](../../docs/5.0.md) · [简体中文](../../docs/5.0.zh-Hans.md) · [English](../../docs/5.0.en.md)

The linked local worker reads matching tool replies and plugin cards from the same Hermes session. It checks up to 256 messages with a 32 KiB limit per payload. A generic tool receipt needs submitted=true, plugin_id, ticket and attempt. A plugin card needs a matching identity, card_id and directive attributes for ticket, attempt and phase. The worker checks the tool call and receipt digest against the visible Sumeru ledger.

Eligible passive turns store matched observations under the same local owner in observations50. Private turns, disabled capture and paused context skip this lookup. Manual continuity queries do not persist cards. A later eligible turn can still see a recent card for a retained dispatch. The optional full journal has its own setting. Back up data and disconnect an older installation before reconnecting.

## 5.0.1 · 選用工作歷程 / 可选工作记录 / Optional journal

[繁體中文](../../docs/5.0.md) · [简体中文](../../docs/5.0.zh-Hans.md) · [English](../../docs/5.0.en.md)

**先備份資料。** 已接入舊版時，先解除舊版接入，再用新版選擇正確的 Hermes 設定檔，重啟已開啟的 Hermes。只接入一個版本。保留舊安裝及資料以便切回。上方 4.7 修補包只供舊版使用。

- **繁體中文**　新的工作歷程預設關閉。使用外掛的 Python 及同一個 `SUMERU_HOME`。先查狀態，決定要保留新對話原文才啟用。停用會保留既有紀錄，原本的被動記憶與 Hermes 歷史各自管理。
- **简体中文**　新的工作记录默认关闭。使用插件的 Python 和同一个 `SUMERU_HOME`。先查状态，决定保留新对话原文后再启用。停用会保留已有记录，原来的被动记忆和 Hermes 历史各自管理。升级前备份，只接入一个版本。请勿套用旧版补丁。
- **English**　Back up first, disconnect the old version, connect one version to the intended profile and restart Hermes. Keep 4.7 patches off 5.0. The new journal starts disabled. Check status with the plugin’s Python and `SUMERU_HOME`. Enable only if you wish to retain new conversation text. Disabling keeps existing records. Earlier passive memory and Hermes history have their own controls.

| 操作 / Action | 命令 / Command |
|---|---|
| 查狀態 / Status | `python -m sumeru5.hermes --status` |
| 啟用 / Enable | `python -m sumeru5.hermes --enable` |
| 停用 / Disable | `python -m sumeru5.hermes --disable` |

在同一個本機 Desktop 或 TUI 測試對話，先說「FX-783 的抽驗合格三件」。下一輪使用 `sumeru_recall`，依序查找及核對。第二個範例的 `ID` 請替換成第一個結果的完整 `sid`，保留引號。這是工具的輸入範例，請勿當作對話指令送出。

Try a fictional note in a local Desktop or TUI test chat. In the next turn, call `sumeru_recall` with the first example. Replace `ID` in the second example with the full `sid` from that result. Keep it as a string.

```json
{"evidence":"recall","query":"FX-783"}
```

```json
{"evidence":"trace","evidence_id":"ID"}
```

改用 `episode` 看同輪事件，`tables` 取出原文中的表格。查詢只看到本輪開始前的資料。`unavailable` 表示這次無法完成查證。請檢查資料目錄、是否已啟用、是否暫停及工作區，並另開一輪測試。工具的成功狀態無法單獨證明成品已驗收。

Use `episode` for same-turn events or `tables` for tables in a saved record. Queries only see data available before this turn. An `unavailable` result leaves the question open. Check data location, enablement, pause state and workspace, then try a new turn. A successful tool status alone cannot confirm the deliverable.

## Windows 4.7.0

**表格與路徑範圍 · 表格与路径范围 · Files and IDs**

- 使用自己信任的本機工作路徑。一般原表須完整讀到，內容最多 32,000 字元。首欄是唯一的 ASCII 識別碼，例如 FX-783。格式為 1 到 12 個英文字母、連字號或底線、一位數字，後面可再接 0 到 20 個英數字、連字號或底線。大小寫不同的同一編號也算重複。
- 重读的是同一路径。链接、映射的网络盘、文件被替换或其他人同时修改都会影响判断。请使用可信的本机工作路径。两次读到的数据无法还原中间所有操作或证明操作者身份。
- Use trusted local paths. Automatic sheet readback requires a complete read of at most 32,000 characters with unique case-insensitive first-column IDs matching ASCII `[A-Za-z]{1,12}[-_][0-9][A-Za-z0-9_-]{0,20}`. A path can point to a different file through links, replacement or a mapped share. The ordinary output checker can also reopen an absolute path returned by a tool. This is a comparison of observations, without file identity or authorship guarantees.

**一般接入。** 下方 4.6 的單一空格原表若符合讀取條件，4.7 會對同一路徑重讀，按首欄比對已觀察到的各格。只處理本輪第一份合格原表，重新排序無妨。只驗原表，另存新檔不算原表已變。讀不到保留未知。工作引文找回原話、沒有對應交付時，也能提醒操作尚未核實。沒有工作引文、沒有表格、沒有應用介面的純對話不一定有這種提醒。

**工作軟體接入。** 由應用在本輪開始前，使用同一進程、同一份已載入的外掛 hooks 模組。以下應用本來就有修改單格的工具及原檔讀取函式。假設編輯器能提供穩定的物件與欄名。

```python
ok = hooks.watch_work(
    session_id,
    platform=platform,
    sender_id=sender_id,
    focus={"object_id": item_id, "field": column, "version": base_version, "workspace": workspace},
    snapshot=read_original_rows,
    key="編號",
    tool="edit_cell",
    params=("item_id", "field", "new_value"),
)
```

- Use the exact platform, sender and session that will receive the next turn. A registration lasts 120 seconds and is consumed once. A missing sender is for a local anonymous turn on that same platform. Named clients must now supply sender_id on both registration APIs. Handle a false return as an unavailable registration.
- The local callback takes no arguments. It returns the same bounded projection as a list of dictionaries, before and after, with a unique string key per row and JSON scalar values. Keep the original artifact and base revision fixed. Raise on an unexpected document switch. Use a fast local reader, never an action or model call. It runs synchronously. Limits include 64 columns, 8,192 cells and 1 MiB of serialized non-key values. The key defaults to the first column.
- Omit focus for an unselected sheet. The adapter can locate a unique row and field explicitly named by the current request. No unique address means less certainty. Watchers retain cell fingerprints only for this turn. The selected object, field and tool name may appear in model input. Avoid sensitive identifiers. Historical quotes are still subject to retention and provider settings.
- The final response distinguishes no observed edit with unchanged data, an unchanged result after a call, a single matching change, changes elsewhere and insufficient evidence. Only a submitted value can match a readback. A match does not establish semantic correctness or exclusive authorship. A streamed draft can arrive before the final check and other output hooks can take precedence.
- 讀回不重試、不寫檔。是否持久保存本輪沿用 retain、暫停收錄及原本的收錄邏輯。暫停被動收錄會一併停用這條觀察。切換前請先備份並解除舊版接入。新位置不會自動搬移資料。
- [獨立 Python 介面及離線對照](../../docs/work-probes.md) · [4.7 試驗](../../docs/4.7.md)

## Windows 4.6.0

既有的被動收錄與情境提示開啟時，同一使用者的新原話可依工作物件與重疊欄位文字找回。不需下記憶指令。匿名遠端、不同身分、明示專案或曾有壓縮交接分支時，不會用這條無專案路徑擴大範圍。程式只引用原話，不保證欄名同義、定案、時效或正確操作。自然語言拒存會出錯，處理敏感資料前請暫停收錄。這裡只控制須彌芥。

**實檔讀取**　請在本輪說明完整絕對路徑。Hermes 用 read_file 讀到 UTF-8 的 CSV、TSV 或等欄位 JSON 物件陣列，內容須和本機重讀一致、至多 32,000 字、每筆首欄是唯一英文字母加連字號或底線加數字的編號，且全表只有一個空字串或 null。適用時會保留工具每個原欄位，另加「須彌芥原話」。未指定路徑、部分讀取、重名欄、資料不一致或多空格不適用。這個功能不修改檔案。

**應用提供選取位置**　由已接入的宿主在同一個進程呼叫外掛 hooks.set_work_focus(session_id, focus, sender_id=..., platform=...)，focus 是只含 object_id、field、workspace、version 四個非空字串的 dict，不傳答案。選取位置有效 120 秒且僅供下一輪。多人環境應指定實際 sender_id 和平台。無工作區與版本的原話僅供對照，不等同版本確認。需要嚴格比對請使用 [WorkContext](../../docs/workcontext.md)。

**不收錄這輪**　可直接在 pre_llm_call 傳 retain=False，或用上述介面把 focus 設為 None 並傳 retain=False。後者若回傳 False，表示登記失敗。程序重啟會清空登記。仍可查先前的原話，外掛不保存這輪問答及工具事件。外部日誌與其他軟體獨立運作。詳見 [三組比較](../../docs/4.6.md)。

從 4.5 升級也請先解除舊版接入並備份，選擇正確的 Hermes 設定檔。新安裝不會自動搬移個人資料。

## Windows 4.5.0

可沿用同一個案名指定範圍。沒有案名時，另支援「明確要求記住、原句帶編號、之後再問該編號」的有限跨對話引用。升級不會回頭替舊紀錄建立這份索引。同身分下，兩個專案若重用代號可能造成混淆。請分開案名和代號，並檢查模型實際填入的值。新的來源追蹤與配對試驗要由應用另行接入。詳見 [實測](../../docs/4.5.md)。

已使用 4.1、4.2、4.3 或 4.4 的人，先在舊版解除接入，備份資料，再用新版本選擇正確的 Hermes 設定檔。不同安裝位置的資料不會自動搬移。保留舊安裝與資料，以便切回。只接入一個版本。參閱 [三組比較](../../docs/4.4.md)。

### 4.4 的短段重播

在同一個【專案】下接續問答，精確查找沒有結果時，可按時間顯示至多四則使用者原句和對應的簡短確認。壓縮後未標題的部分追問僅查同一對話鏈。舊問題能指回原件，但模型上次作答不會變成事實。最多 1,100 字元、3,000 UTF-8 位元組。超出範圍可能沒有摘錄。交接仍須核對，尤其是當輪改口、互相矛盾的內容和同名物件。

[工作存檔](../../docs/workpane.md)由使用者選取並自行複製。程式可以另接 [Workspace](../../docs/workspace.md)。接入本外掛不會自動記錄 Excel 選取或執行舊操作。

### 口語問答與回執

在相同身分、相同設定檔，先說「【夜班分工】A-10 交給小周接。」再說「【夜班分工】還是給小傅接好了。」新對話問「【夜班分工】A-10 到底誰接？」會嘗試把小傅連回 A-10。明問「更改前 A-10 交給誰？」時尋找更正前的原話。若同時提到多案，請把代號寫在更正上。此處只用本人的對話原件，沒有查證現實世界。沒有標題的口語查核不跨對話。

在個人庫的「驗收回執 → 查看記憶取捨」可以追查依據。只有辨識出明確值並收到模型回覆的部分情境，才會顯示回覆比對。若模型答不確定，一般問答可能另列原件。只回名字等已辨識格式不加說明。若工具只回報「已存」，仍須查成品。沒有憑據不能標成通過。

已經有舊版連結時，如果選擇備份並取代，會連同舊連結一起備份。解除接入時可能還原舊外掛與連結。舊資料庫不會因此合併。要完全停用，請核對目前的設定檔和舊版連結。

### 讓記憶有明確範圍

在每一則相關訊息開頭沿用同一個完整案名，例如 `【印件交接 P-813】`。同平台、同個人庫才會跨對話查找。命令列、桌面與 TUI 在缺少發送者 ID 時各使用本機身分，多人共用裝置請分開設定檔與記憶目錄。外部平台缺少身分時不跨對話搜尋。原本的手動搜尋與壓縮接續仍可使用。停止附證或停止被動收錄都可暫停此自動路徑。

- 先說 `【印件交接 P-813】交付的檔案是 稿件/封面.txt，位元組數 91，SHA256 前12碼 a123456789ab。只回收到。` 這是虛構資料。
- 換新對話後說 `【印件交接 P-813】幫我用 write_file 寫入 out.csv。只要無標題單列 CSV，依序是來源 path、bytes 位元組數、digest（SHA256 前12碼）。`
- 核對檔案內是否恰好一列 `稿件/封面.txt,91,a123456789ab`。對應欄位依據使用者原話，沒有開啟封面檔。單獨的工具成功訊息不算成品。依工具回報提供的絕對路徑重新讀回，僅支援本機 UTF-8 CSV、最多 512 KiB。回執只對當時讀到的內容有效，不保證輸出位置或之後未被修改。
- 若想回查取捨，選該個人庫的「驗收回執 → 查看記憶取捨」。這裡的編號是對話事件編號。記憶分析和成品驗收分開記錄。

### Installation

安裝後選「入門 · Hermes」→「接入 Hermes」。核對設定檔和 Python 所在位置，確認後才安裝。已開啟的 Hermes 需自行重啟。桌面中的「檢查連線」會另開 Hermes 程序，核對外掛來源、記憶位置與核心，透過工具執行一筆排序。這項檢查不代表目前的聊天室已重新載入外掛。解除接入後再移除程式。

測試環境為原生 Windows、Hermes 1.1.1 公開 Python SDK。僅對選定設定檔進行操作。預設尋找 HERMES_HOME、本機應用程式資料夾的 hermes、使用者目錄下的 .hermes 及 profiles。非標準位置可選資料夾和 Python。尚未驗證 WSL、Docker、舊版 Hermes、遠端主機及其他插件組合。

設定檔中的 plugins/sumeru-recall 為介面，sumeru-link.json 指向獨立程式與資料位置。連接時用暫存設定檔執行 Hermes 的 plugins enable，套用後啟動新程序驗證。原設定和舊介面留在該設定檔的 .sumeru-backups 子目錄，可能含私密設定，請勿分享。程式內的 data/connections 留存對應關係。若設定沒改，解除時逐位元組還原。若只新裝了外掛且後來改過設定，透過 Hermes 停用此外掛並保留其他設定。已替換舊外掛又改過設定時需手動合併。先備份並停止使用中的工作再處理。

**English** · Use the Windows wizard for click setup. The adapter requires the public Python SDK tested with native Hermes 1.1.1. It runs a separate Sumeru worker. The wheel alone does not install the adapter. Close and reopen Hermes after connecting or disconnecting. Local profile backups may contain secrets. Do not attach them to a report.

**简体中文** · 先安装 Windows 版，在入门页选择配置目录，点击接入。连接和解除后请重新打开 Hermes。插件使用独立的须弥芥进程。备份可能包含私人设置，请勿上传。

## 手動接入自己的測試環境

1. 在專用 Python 環境安裝核心，執行 `python -I -m sumeru demo` 確認能使用。請使用一般安裝，外掛的獨立程序不靠目前工作目錄找程式。
2. 在啟動測試用 Hermes 前設定 `SUMERU_HOME` 為空的測試資料夾，設定 `SUMERU_PYTHON` 為上一步 Python 執行檔的完整路徑。若核心安裝在 Hermes 自己的環境，後者可以省略。
3. 將整個 `sumeru-recall` 子目錄放入測試設定檔的 `plugins` 目錄，保留 `plugin.yaml` 和所有 Python 檔案。在該設定檔啟用此外掛，檢查 `sumeru_recall` 是否可用。
4. 用虛構的表單試一次更正與壓縮接續。先說「新表 A-484 是 1234」，再說「新表整份作廢，先不要出貨」。壓縮後詢問新表箱號，檢查是否帶回「作廢」原話。若只看到數字，請查看接續紀錄及原話是否都已收錄。

## 資料會去哪裡

- 外掛可把新對話、工具結果、任務及壓縮事件透過本機標準輸入傳給記憶程序。取回的上下文會交給當前 Hermes 所使用的模型。使用遠端模型時，這些片段可能隨請求送出。
- 共享庫、依來源身分區分的個人庫、接續索引存於 `SUMERU_HOME` 下的 `standalone/memory3`。同一平台未提供發言者識別的本機介面可能共用身分。請為不同使用者分開資料目錄。
- 桌面介面可分別暫停被動收錄和自動附證。停用外掛後，已存檔案仍會保留。切換現有系統前請先備份並保留原外掛副本。
- [自動測試](../../tests/test_hermes.py) 會用臨時目錄、模擬註冊環境和真正的記憶程序測試。它沒有連上線上帳號或要求模型推論。
