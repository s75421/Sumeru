# 工作存檔 · 工作存档 · CSV savepoints

## 繁體中文

例如，紅箱和白箱同一天寄出。試算表重新排序之後，可以按箱號找回當時選的兩筆，查看寄件日是否相同。

1. 把試算表另存為 UTF-8 CSV。開啟須彌芥桌面版的「工作存檔」，按「開啟 CSV」。
2. 「固定編號欄」選不會因排序而變動的唯一編號。「核對欄位」選寄件日。請避免用列號或可重複使用的名稱。
3. 選取一筆，或按住 Ctrl、Shift 複選。按「保存選取」會保存所選的完整資料列，包括畫面上沒顯示的欄位。
4. 下次再開同一路徑的 CSV，選同一個編號欄，按「還原並核對」。每次按下都會重讀文件。可以換核對欄位再按一次。
5. 查看下方的核對結果。需要交給 Hermes 時，按「複製下方交接文字」再自行貼上。請先核對內容和發送對象。複製只讀取下方當時顯示的文字，檔案可能已在別處變動。

試試這份小清單。先存前兩筆，再把資料列順序顛倒。核對寄件日應該相同，核對收件區則會列出兩個結果。

```csv
箱號,寄件日,收件區
K-01,星期三,北區
K-02,星期三,南區
K-03,星期五,西區
```

**核對範圍**　共同值限於指定欄位。兩箱同日寄出仍然是兩筆不同的物件。改了任何欄位或刪除一筆，都要重新確認。確認後可以重新選取並存檔。若刪掉後以相同編號、相同內容重建，期間從未核對過，僅憑兩個相同的 CSV 快照無法分辨。移動、改名或改用另一個編號欄會開啟不同的存檔範圍。

**資料位置**　本機資料目錄的 `standalone/workmarks.sqlite3`。此功能獨立於上方的個人記憶庫，在相同資料目錄下使用同一份工作存檔。依檔案路徑和編號欄區分，每個範圍還原最近一次主動保存的選取。還原時會記錄該選取的內容變動和缺失。相同內容維持原版次。每列依欄名與文字值計算版本，單純重新排列欄位或資料列不影響判定。交接文字列出檔名、欄位、編號、版本摘要與核對值。過長資料會提示回原表。原檔不會被改寫。沒有背景監看、桌面操作擷取或自動傳送。

**規模**　逗號分隔的 UTF-8 CSV，可有 BOM。表頭 2 至 48 欄，欄名不可空白或重複，欄名和編號各最多 512 個 UTF-8 位元組。每檔最多 2 MiB、2,500 筆和 60,000 個資料格。每次選取 1 至 32 筆，每筆轉為含欄名的 JSON 後最多 16 KiB。只在按鍵時讀檔或查詢。

## 简体中文

在「工作存檔」打开 UTF-8 CSV，选择固定的唯一编号列和要核对的字段。用 Ctrl 或 Shift 多选后按「保存選取」。下次重新打开相同路径并选择同一个编号列，按「還原並核對」。上方示例中前两个箱子的寄件日相同，收件区却不同。排序改变后仍能按编号匹配。内容变化或对象缺失请重新确认。两次检查之间若删除并重建了完全相同的记录，系统无法区分。

本地 `standalone/workmarks.sqlite3` 独立于个人记忆库。保存包含未显示字段的完整选中行，恢复时记录这些行的变化。不会修改原文件、监听桌面或自动发送。需要时请核对下方内容，手动复制给 Hermes。文件上限 2 MiB、2,500 行数据、60,000 个单元格，最多 48 列，每次选择 1 到 32 行，每行含字段名编码后最多 16 KiB。

## English

In **工作存檔**, open a UTF-8 CSV and choose the stable unique ID column and the field to compare. Select rows with Ctrl or Shift and click **保存選取**. Reopen the same path, choose the same ID column, then click **還原並核對**. This reloads the file. In the example above, the first two boxes have the same dispatch day and different destinations. A shared field does not identify a unique box.

Reordering rows or columns is supported. Check changed or missing records before making a new selection. An identical deletion and recreation between observations cannot be detected. Renaming the file or changing its ID column starts a different scope.

Saved rows include fields beyond the preview. The journal under `standalone/workmarks.sqlite3` is separate from personal vaults. Restoring records changes to previously selected rows. The pane leaves the original CSV alone, runs no desktop monitoring, and sends nothing automatically. Review the displayed excerpt and click **複製下方交接文字** to copy it manually for Hermes.

Limits per file are 2 MiB, 2,500 data rows and 60,000 data cells. Use 2–48 unique named columns, with nonblank IDs and headers up to 512 bytes each. Save 1–32 rows at once, up to 16 KiB per row as UTF-8 JSON including field names.
