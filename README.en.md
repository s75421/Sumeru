# Sumeru · 須彌芥

[繁體中文](README.md) · [简体中文](README.zh-Hans.md) · **English**

**Give an AI assistant a way to look up what was said. Keep the original within reach so you can check what it missed.**

You told your assistant, “Zhu was in charge. Later, Xiaohe took over.” After a long conversation gets compressed, the assistant remembers only Zhu. To spot the handover, you need **both sentences**.

Sumeru stores original records, sources and dates in its own local SQLite database. Search it yourself or pass a short, traceable excerpt to an assistant. When you switch models, keep the database and reconnect the tools. No model training is involved.

> **4.0.1 release candidate** · [Changes and test results](docs/4.0.1.en.md) · [Distribution notes](NOTICE.md)
>
> This guide covers the source and the Python wheel. The Windows portable build is under review for third-party redistribution. No open-source license has been selected for Sumeru.

## Try it in a minute

The core runs offline without a GPU, a model or Hermes. Use a separate Python 3.11 or 3.12 environment with SQLite FTS5, the trigram tokenizer and JSON support.

- For the desktop or command line, run these commands in the folder containing the wheel.
- For the Hermes adapter, tests and source, extract `Sumeru-4.0.1-source.zip`, enter `Sumeru` and replace the first command with `python -m pip install .`. A source install may download build tools.

```sh
python -m pip install ./sumeru_external_memory-4.0.1-py3-none-any.whl
python -m sumeru demo
```

Look for `"verified": true` and `[0, 18]`. The demo recovered the original Chinese sentence about a temporary pass. The range starts at character zero and ends just before character 18. The temporary database is removed on exit. If Tk is available, `python -m sumeru gui` opens the desktop app.

## See a complete quote next to an empty field

Run this in an empty, writable test directory. It leaves `trial.sqlite3` so you can revisit the example. The input stays in Traditional Chinese to exercise the same rules. The field `負責人` means “person in charge”. The speaker names 小竹 first and then replaces them with 小禾.

```sh
python -m sumeru --db trial.sqlite3 record "負責人是小竹。後來換成小禾。" --project 展覽
python -m sumeru --db trial.sqlite3 search 小禾 --project 展覽 --lexical
python -m sumeru --db trial.sqlite3 timeline 負責人 --project 展覽
python -m sumeru --db trial.sqlite3 bundle --field 負責人 --project 展覽
```

| Where to look | What to expect |
| --- | --- |
| `search` → `excerpt` | Both sentences, with character and byte offsets for the quote. |
| `timeline` → `values` | An empty list, `[]`. The second sentence omits the field name, so the change awaits review. |
| `bundle` → `context` | Both sentences are ready to show the model. You asked for the field without giving it either name. |

If a search misses, check the project, time range and whether the source was recorded. A verified quote establishes what the record says. The speaker could have been mistaken and the model may misread it. Confirm the latest decision before acting on it.

## Connect an assistant

- **Check the dates.** When a change took effect can differ from when you learned about it. The [two-clock example](docs/usage.md) reconstructs both views. Inspect each source if accounts conflict.
- **Keep the evidence.** Retain the original request and use `verify_packet` before passing a bundle to a model. An incomplete bundle needs a closer look. Similarity suggestions are separate leads. Semantic search requires optional dependencies and compatible local weights.
- **Test Hermes separately.** Install the core, set `SUMERU_HOME` to an empty test folder and `SUMERU_PYTHON` to the full path of that Python executable. Copy `sumeru-recall` from the [adapter folder](integrations/hermes/README.md) into the test profile's `plugins` directory, enable it and look for `sumeru_recall`. Revoke a fictional instruction and check whether the cancellation survives compression. Installing the core alone leaves other chat histories untouched.

## Your data

The default directory is `~/.sumeru`. Set `SUMERU_HOME` to change it or use `--db` for a single database. Stored originals can be recovered. There is no built-in database encryption. Keep backups separate and share clean distribution files only. If Hermes uses a remote model, retrieved text may travel with the request.

Guides are available in Traditional Chinese, Simplified Chinese and English. The desktop UI, most technical references and the automatic language rules primarily use Traditional Chinese.

[Python API example](docs/quickstart.md) · [Upgrades](docs/four.md) · [Architecture](docs/architecture.md) · [Tests](CONTRIBUTING.md) · [Reporting problems](SECURITY.md) · [Changelog](CHANGELOG.md) · [Packaging](docs/release.md)
