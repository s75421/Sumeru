# 須彌芥 Sumeru

**繁體中文** · [简体中文](README.zh-Hans.md) · [English](README.en.md)

**讓 AI 翻得回原話，也讓你看得出它漏了什麼。**

你說「負責人是小竹。後來換成小禾。」幾天後，對話已經被壓縮，助手只記得小竹。這時最有用的，是把**兩句一起找回來**，讓你看清楚到底改了什麼。

須彌芥把原件、來源和時間存在自己的 SQLite 資料庫裡。你可以自己查，也可以把附有出處的短摘錄交給 AI。換模型時，保留資料庫、接回同一套工具就能延續查詢。模型的能力與權重不會因此改變。

> **4.0.1 發布候選版** · [本版修正與實測](docs/4.0.1.zh-Hant.md) · [授權狀態](NOTICE.md)
>
> 目前提供原始碼與 Python 安裝包的說明。Windows 可攜包仍在核對第三方授權，尚未選定專案的開源授權。

## 先試一分鐘

核心可離線使用，不需要模型、顯示卡或 Hermes。建議在獨立的 Python 3.11 或 3.12 環境操作，SQLite 需支援 FTS5、trigram 與 JSON。

- 想用桌面或指令操作，選 `.whl`。在下載目錄執行下方兩行。
- 想接 Hermes、閱讀程式或重跑測試，選 `Sumeru-4.0.1-source.zip`。解壓後進入 `Sumeru`，把第一行換成 `python -m pip install .`。原始碼安裝可能需要下載建置工具。

```sh
python -m pip install ./sumeru_external_memory-4.0.1-py3-none-any.whl
python -m sumeru demo
```

看到 `"verified": true` 和 `[0, 18]`，表示示範找回了「臨時通行證交給小禾保管，閉館再收回。」這段原文。從第 0 個字元算起，到第 18 個字元之前。示範結束會清掉臨時資料。裝有 Tk 時，執行 `python -m sumeru gui` 可開啟桌面介面。

## 看一次「原話還在，欄位卻是空的」

在可寫入的空白測試資料夾執行。這次會留下 `trial.sqlite3`，方便你關掉再查。

```sh
python -m sumeru --db trial.sqlite3 record "負責人是小竹。後來換成小禾。" --project 展覽
python -m sumeru --db trial.sqlite3 search 小禾 --project 展覽 --lexical
python -m sumeru --db trial.sqlite3 timeline 負責人 --project 展覽
python -m sumeru --db trial.sqlite3 bundle --field 負責人 --project 展覽
```

| 看哪裡 | 這個例子會看到什麼 |
| --- | --- |
| `search` 的 `excerpt` | 兩句原話都在，可以核對字元與位元組位置。 |
| `timeline` 的 `values` | 顯示 `[]`。後一句沒重提欄位，程式把這次更正留待確認。 |
| `bundle` 的 `context` | 以「負責人」查就能把兩句一起帶給模型，無須先知道小禾的名字。 |

查不到資料時，先核對專案、時間與收錄狀態。引文核對成功只說明原件中確有這段文字。發言人可能講錯，模型也可能看錯。涉及出貨或交接時，請確認最新決定。

## 把記憶交給助手

- **先看時間。** 事情何時生效、何時才得知，是兩個不同問題。用 [雙時間範例](docs/usage.md) 重看當時的決定。遇到矛盾，保留兩方來源。
- **再看出處。** 交付前以 `verify_packet` 核對摘錄及保留的請求。`complete` 為假表示資料不足。相似候選另列，不能直接當成原話。選配語意搜尋需另裝相依套件並提供相容的本機權重。
- **最後接外掛。** [Hermes 介面](integrations/hermes/README.md) 需要另外啟用。在空白測試環境設定 `SUMERU_HOME` 和 `SUMERU_PYTHON`，把 `sumeru-recall` 複製到測試用 Hermes 的 `plugins` 目錄，啟用後查看 `sumeru_recall` 工具。先用虛構資料試一次取消指令，確認對話壓縮後仍能看見「作廢」。核心不會自行讀取其他程式的聊天記錄。

## 資料由你保管

預設資料夾是 `~/.sumeru`，可用 `SUMERU_HOME` 更換。前面的 `--db` 只指定那次使用的單一資料庫。原件可還原，資料庫沒有內建加密。備份請分開保存，分享程式時不要附上自己的資料庫。Hermes 若接遠端模型，取回的文字可能跟著請求送出去。

繁中、簡中和英文是本版的說明語言。口語規則以繁體中文為主，桌面介面主要顯示繁體中文。

[升級與備份](docs/four.md) · [架構](docs/architecture.md) · [開發與測試](CONTRIBUTING.md) · [回報問題](SECURITY.md) · [版本紀錄](CHANGELOG.md) · [打包檢查](docs/release.md)
