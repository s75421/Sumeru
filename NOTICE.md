# 授權與外部元件

本版尚未指定開源授權。專案擁有人仍需決定公開方式、授權條款及署名。發行前應確認各檔案的來源與散布權，依最後決定補上相應的授權文件和套件中繼資料。

- 原始碼套件包含須彌芥核心、獨立編寫的 Hermes 介面、合成測試資料和說明。Hermes 主程式、研究參考專案的下載目錄、個人資料庫與模型權重均不隨附。
- 執行基本功能需要 Python 與其 SQLite 支援。桌面介面另需 Tk。
- 語意檢索使用選配的 NumPy、ONNX Runtime、Tokenizers、OpenCC Python 實作。使用者另行提供相容的 BGE 或 E5 模型檔。
- 建置、檢查工具列於 `pyproject.toml`。以上套件和外部模型各有自己的發行條件。若日後要一起打包，需另外核對相應版本的授權。


## Windows x64 測試包

可攜封裝另含 Python 3.12、SQLite、Tcl/Tk 和隨 Python 提供的執行期元件。隨附聲明可在 runtime/LICENSE.txt 與 runtime/tcl/tk8.6/license.terms 查閱。這份清單只描述測試包內容。向公眾再散布前，需要查對實際 Python 發行來源、所含的第三方程式庫和對應的授權與聲明。原始碼及 wheel 沒有打包這些執行期檔案。
