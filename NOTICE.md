# 授權與外部元件

本版尚未指定開源授權。專案擁有人仍需決定公開方式、授權條款及署名。發行前應確認各檔案的來源與散布權，依最後決定補上相應的授權文件和套件中繼資料。

- 原始碼套件包含須彌芥核心、獨立編寫的 Hermes 介面、合成測試資料和說明。Hermes 主程式、研究參考專案的下載目錄、個人資料庫與模型權重均不隨附。
- 執行基本功能需要 Python 與其 SQLite 支援。桌面介面另需 Tk。
- 語意檢索使用選配的 NumPy、ONNX Runtime、Tokenizers、OpenCC Python 實作。使用者另行提供相容的 BGE 或 E5 模型檔。
- 建置、檢查工具列於 `pyproject.toml`。以上套件和外部模型各有自己的發行條件。若日後要一起打包，需另外核對相應版本的授權。

## Windows x64 安裝精靈 / 安装向导 / Installer

安裝精靈從公開的 5.1.0 wheel 和下列 Windows 版本的 Python 建置。安裝時顯示隨附元件條款。專案本身的開源授權仍未選定。舊版可攜 ZIP 未公開發行。

安装向导使用公开的 5.1.0 wheel 和下列 Windows 版 Python。安装时会显示随附组件的条款。项目自身的开源许可证尚未选定。旧版便携 ZIP 未公开发布。

This installer uses the published Sumeru 5.1.0 wheel and a subset of the Windows Python distribution below. The open-source license for Sumeru itself is still undecided. The earlier portable ZIP is not distributed.

- [Python Build Standalone release 20260814](https://github.com/astral-sh/python-build-standalone/releases/tag/20260814) · CPython 3.12.14, x86_64-pc-windows-msvc, install_only_stripped. Runtime files are unchanged. The bundle selects libraries for the desktop app, uses an isolated python312._pth and includes Sumeru as a separate package. No pip, personal profiles or model weights are included.
- Read `runtime/LICENSE.txt` for the Python license and Additional Conditions for this Windows binary build. The Windows runtime components shipped with CPython are included for use with that interpreter. The installer includes the applicable notices under `licenses`, including Tcl/Tk, SQLite, OpenSSL 3, zlib, bzip2, liblzma, libffi, Expat and libmpdec.
- Built with [Inno Setup](https://jrsoftware.org/inno-setup/). See `Inno-Setup-License.txt`. This project is independent of the vendors of the bundled components.
- Only the Windows setup download is project-signed. The included third-party components, Python wheel, source archive and the Git tag are not independently signed by this project as part of this release.
