# 發行檢查

1. 確認這是乾淨分離的程式碼目錄。核對 `release-files.txt`、待提交變更及即將公開的 Git 歷史。研究原件與私人測試記錄需保留在專案以外。
2. 在有 Git 的目錄，檢查程式會比較已納入索引的檔案清單與工作目錄，避免工作副本和發行內容不一致。解壓版則直接檢查清單列出的檔案。兩種模式都只打包明列的來源。
3. 在裝好[開發依賴](../CONTRIBUTING.md)的環境依序執行以下指令。使用空的建置輸出目錄。

```sh
python tools/release.py --check
python -m build --wheel
python tools/release.py --wheel-dir dist --archive dist/Sumeru-source.zip
```

最後一個指令逐檔核對安裝包和原始碼，檢查必要資源及常見個人路徑、憑證、電子郵件樣式，再建立固定順序和時間戳記的 ZIP。輸出檔已存在時請改用另一個檔名。此工具不會接觸記憶庫或上傳資料。

4. 另開空白 Python 環境，執行以下指令，驗證安裝包可單獨使用。

```sh
python -m pip install --no-index --no-deps --find-links=dist --pre sumeru-external-memory
python -I -m sumeru demo
python -I -m sumeru selftest
python -I -m unittest discover -s tests -v
```

5. 建立 Windows x64 可攜版時，請在乾淨、可核對來源的 Windows CPython 3.12 x64 環境中對已驗證的 wheel 執行 python tools/portable.py dist Sumeru-Windows-x64.zip。執行環境來自該 Python 的基底安裝，請檢視附帶的檔案、相依元件與再散布條件。請勿打包個人安裝目錄或使用過的 data 資料夾。

6. 正式公開前確認[授權與外部元件](../NOTICE.md)、回報聯絡管道、文件連結及平台測試結果。工作流程只定義檢查，沒有發佈或上傳步驟。
