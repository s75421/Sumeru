# 须弥芥 Sumeru

[繁體中文](README.md) · **简体中文** · [English](README.en.md)

**让 AI 找回原话，也让你知道它漏掉了什么。**

你说过“负责人是小竹。后来换成小禾。”几天后，对话已经压缩，助手只记得小竹。如果能把**两句话一起找回来**，你就能看清当时到底改了什么。

须弥芥把原始资料、来源和时间存进独立的 SQLite 数据库。你可以自己查，也可以把带出处的摘录交给 AI。更换模型后，保留数据库并重新接入工具，就能继续查询。这个过程不会训练模型或改变模型权重。

> **4.0.1 候选版** · [版本说明与实测](docs/4.0.1.zh-Hans.md) · [授权状态](NOTICE.md)
>
> 本版介绍源码包和 Python 安装包。Windows 便携包仍在核对第三方许可，项目尚未选定开源许可证。

## 一分钟试用

核心功能可离线使用，无需模型、显卡或 Hermes。建议使用独立的 Python 3.11 或 3.12 环境，SQLite 需要支持 FTS5、trigram 和 JSON。

- 需要桌面界面或命令行，选择 `.whl` 文件。在下载目录执行下面两行。
- 需要 Hermes 插件、源码或复测工具，选择 `Sumeru-4.0.1-source.zip`。解压后进入 `Sumeru` 目录，把第一行换成 `python -m pip install .`。从源码安装可能需要下载构建工具。

```sh
python -m pip install ./sumeru_external_memory-4.0.1-py3-none-any.whl
python -m sumeru demo
```

看到 `"verified": true` 和 `[0, 18]`，说明程序找回了“臨時通行證交給小禾保管，閉館再收回。”这段原话，范围从第 0 个字符开始，到第 18 个字符之前。演示结束后会清理临时数据。如果已安装 Tk，运行 `python -m sumeru gui` 可以打开桌面界面。

## 原话还在，为什么字段是空的

在可写的空白测试目录运行下面的命令。示例保留繁体原文，以便复现同一条规则。执行后会留下 `trial.sqlite3`，方便下次继续查。

```sh
python -m sumeru --db trial.sqlite3 record "負責人是小竹。後來換成小禾。" --project 展覽
python -m sumeru --db trial.sqlite3 search 小禾 --project 展覽 --lexical
python -m sumeru --db trial.sqlite3 timeline 負責人 --project 展覽
python -m sumeru --db trial.sqlite3 bundle --field 負責人 --project 展覽
```

| 查看位置 | 这个例子的结果 |
| --- | --- |
| `search` 的 `excerpt` | 两句原话都在，可以核对字符和字节位置。 |
| `timeline` 的 `values` | 显示 `[]`。后半句省略了“负责人”，程序把这次更正标为待确认。 |
| `bundle` 的 `context` | 只用“負責人”这个字段就能把两句一起交给模型，无需事先知道小禾的名字。 |

查不到时先检查项目、时间范围和收录状态。引文核对成功只说明原件里确实有这段话。说话人可能说错，模型也可能读错。涉及发货或工作交接时，请核实最新决定。

## 把记忆交给助手

- **先核对时间。** 事情何时生效和你何时得知，答案可能不同。用[双时间示例](docs/usage.md)还原当时的决定。遇到矛盾，保留双方的原话。
- **再核对出处。** 保留原始请求，交给模型前用 `verify_packet` 核对摘录。`complete` 为假表示资料不足。相似结果单独列出，需要核对后再引用。语义检索需要另装依赖并提供兼容的本地模型权重。
- **最后接入插件。** 在测试环境安装核心，设置 `SUMERU_HOME` 指向空目录，`SUMERU_PYTHON` 指向安装核心的 Python 可执行文件。复制[插件目录](integrations/hermes/README.md)中的 `sumeru-recall` 到测试用 Hermes 的 `plugins` 目录，启用后检查 `sumeru_recall` 工具。用虚构指令试一次撤销，确认对话压缩后还能看到“作廢”。只安装核心不会读取其他程序的聊天记录。

## 数据由你保管

默认目录为 `~/.sumeru`，可用 `SUMERU_HOME` 更换。示例中的 `--db` 只指定本次使用的单个数据库。原件可以还原，数据库没有内置加密。请单独保存备份，分享程序时不要附上自己的数据库。Hermes 使用远程模型时，摘录可能随请求一起发出去。

本版提供繁体中文、简体中文和英文说明。口语规则主要针对繁体中文，桌面界面以繁体中文为主。以下详细技术文档主要使用繁体中文。

[升级与备份](docs/four.md) · [架构](docs/architecture.md) · [开发与测试](CONTRIBUTING.md) · [问题反馈](SECURITY.md) · [版本历史](CHANGELOG.md) · [打包检查](docs/release.md)
