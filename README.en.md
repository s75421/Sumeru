# Sumeru · 須彌芥　·　Mount Sumeru in a mustard seed

[繁體中文](README.md) · [简体中文](README.zh-Hans.md) · **English**

**Store the originals outside the model. Bring back a short, traceable excerpt to pick up where you left off.**

> Compatibility guidance for 4.7. Keep the old patch off 5.1 installations. **Running Hermes with LCM, Chronicle or other memory plugins?** Some setups can repeat writes after compaction or break JSON automation by adding text. Test on a copy first. [Check versions, diagnostics, optional fixes and rollback](docs/hermes-compatibility.en.md)

[Interactive guide](https://s75421.github.io/Sumeru/#en/0) · [Download 5.1.0](https://github.com/s75421/Sumeru/releases/tag/v5.1.0) · [Tests and release notes](docs/5.1.en.md) · [Licensing](NOTICE.md)

**5.1.0 · Three tasks scheduled, four completed. Can you rely on that report?** Sumeru flags conflicting counts and keeps the evidence. Progress stays unconfirmed even if the tool reports success.

A clean install starts with an empty memory store. Connecting Hermes and enabling the additional full-text journal are separate choices. [Research history and limits](docs/5.1.en.md)

> Back up data, disconnect the old Hermes integration, close the old app and uninstall it. Reinstall in the same folder to reuse retained data, reconnect one adapter and restart Hermes. A new folder requires manual migration.

Sumeru is an independent local memory store. Search records yourself, call the Python API or let Hermes retrieve evidence during a conversation. The SQLite core works offline without a GPU or language model. Keep your database and reconnect your tools when you change models.

> 5.1.0 Windows preview. The desktop and language rules focus on Traditional Chinese. An open-source license has yet to be chosen. The Windows installer is self-signed by the project.

[Windows setup](https://github.com/s75421/Sumeru/releases/download/v5.1.0/Sumeru-5.1.0-Setup-x64.exe) · [Earlier video guide](https://s75421.github.io/Sumeru/Sumeru-en.mp4) · [Historical 4.7 results](docs/4.7.md) · [Report a problem](https://github.com/s75421/Sumeru/issues/new?template=trial.yml)

## New in 5.0 · Follow a quote back to the conversation

“Three samples passed.” Can you ship the whole batch? Look up the record by ID to see who said it and what came next. If the host also supplies structured records, compare the run, version, scope, metric and unit. With no evidence for the full batch, its result stays unknown.

- **Explore the journal.** After installing the Python package, run `python -m sumeru5 --help`. The new journal stores its records separately from the existing memory store.
- **Connect Hermes.** Journal capture is off by default. Check your data directory before running `python -m sumeru5.hermes --enable`. The existing `sumeru_recall` tool can search for a quote, trace a source by ID, show surrounding messages or compare table entries.
- **Control capture.** Enabling the journal can save original text from new conversations. The existing pause setting still applies. Use `--disable` to stop capture and keep existing records. The public package installs no Codex watcher and does not import old chats automatically.

[5.0 setup, examples and synthetic tests](docs/5.0.en.md) · [Historical 4.7 Hermes and Qwen 4 trials](docs/4.7.md)

### Did the file actually change?

You chose a grey dashed fold line for a print job. Later you ask the assistant to fill the gap. Version 4.7 presents historical quotes separately from the current selection, keeping source numbers in the audit trail. The model can still skip the edit.

- **Standard Hermes integration** can flag unverified operations on the work-quote path. For a supported sheet with one empty cell it can reopen the original and report the observed change. Two snapshots cannot attribute the edit to a specific actor or detect edits that were undone in between.
- **An editor with a readback integration** can report an unchanged document even when the assistant says “saved.” Matching the submitted value still leaves its meaning unverified.
- **Developer probes** change the approved value in a copy and check that the result follows. Changing a neighbouring item should leave that result intact. These [offline probes](docs/work-probes.md) never replay live operations.

[Integration scope](integrations/hermes/README.md) · [Measurements and failure cases](docs/4.7.md)

## What can I trace in 4.7?

- **Say what you decided.** In a connected Hermes chat, say “Use linen for the FX-783 lining.” In a new chat with the same identity, ask “What goes in the FX-783 lining field?” A shared ID and overlapping text can bring back your original words without a request to remember. Reused IDs, similar names and abbreviations can mislead retrieval.
- **Start with a blank cell.** Give Hermes the full local path of a small CSV, TSV or JSON table. When Hermes reads it, Sumeru can match the sole blank to a unique [supported ID](integrations/hermes/README.md) such as FX-783 in column one and the column name after checking the actual file. Sumeru does not fill or approve the value. The [application interface](docs/workcontext.md) also supports explicit object, field and revision coordinates.

> **Before connecting**　Ordinary messages can surface in later chats. The new index does not backfill old messages. Natural-language opt-outs can fail. Pause Sumeru capture before sensitive work. Hermes keeps its own history independently.
- **A change since selection.** Save a selection in a CSV, edit and sort it, then reopen it. The desktop compares the selected field with the original savepoint and flags changed or missing cells. Your file stays untouched.
- **A missing requirement.** Apps using [lineage](docs/lineage.md) can report checks on the request, draft and delivered file. A missing receipt means unverified. A confirmed omission gives you a first known gap and a list of possibly affected outputs.
- **Did an extra sentence help?** [Paired trials](docs/experience.md) track gains and regressions for a matched input along with costs and reviewer version. Your app supplies actual results. Sumeru never launches extra inference, repeats work or trains a model by itself.

[Usage, measurements and limitations](docs/4.7.md) · [Previous 4.6 results](docs/4.6.md)


### Can you find both boxes after a sort?

Open a CSV in **工作存檔**. Choose the stable box ID column, select K-01 and K-02 and click **保存選取**. Sort the original file and click **還原並核對**. Both boxes ship on Wednesday, so the date is shared. Their destinations differ. You get both districts. Changed or missing rows need a fresh check.

[Try a three-row example](docs/workpane.md) · [Connect a Python tool](docs/workspace.md)

The app saves complete selected rows locally, separately from personal vaults. Copy the handoff text yourself to share it with Hermes. There is no desktop monitoring. Separately, the Hermes plugin can replay up to four earlier user messages and brief acknowledgements under the same project heading when exact lookup falls short. A model may still guess or misread the evidence.

### Bring back the correction after a long Hermes chat

“Change A-484 to 1,234 units.” Then, “Cancel that revision.” Remembering just the number could ship the wrong order. Click **Find A-484** in the startup tab to retrieve the three original quotes from a temporary vault. No model needed.

1. Install and open Sumeru. If you already use native Windows Hermes, select your profile, click **Connect Hermes** and confirm the paths.
2. After the sorting check passes, restart any running Hermes session yourself. Try fictional data first. Use **Disconnect** before uninstalling and restart Hermes after disconnecting.
3. Try a correction across chats. Send `【打樣校對】T-22 的代稱是山風。` then `【打樣校對】更正，T-22 的代稱換成海浪。` In a new chat under the same identity and profile, ask `【打樣校對】幫我看一下 T-22 的代稱是什麼？` The new alias is 海浪. This parser focuses on Traditional Chinese.

The adapter can save new chats and some tool results locally. Retrieved excerpts may reach your configured model provider. Sumeru never restarts Hermes for you.

**Which sentence matters?** Sumeru removes a correction and adds older alternatives back individually before the model sees the evidence. Select the personal vault and open 驗收回執 → 查看記憶取捨 to inspect event numbers and source excerpts. A change in evidence cannot predict every model error.

**Check the file even after a confident reply.** For supported one-row CSV manifests, the adapter can reopen the file after Hermes writes it and compare source path, byte count and digest. A tool acknowledgement alone cannot earn a pass. See the [three-way evaluation and limits](docs/4.7.md).

**Before or after a correction?** Try `【晚班排程】P-56 交給小文接。` followed by `【晚班排程】P-56 改成阿信。` Ask `【晚班排程】P-56 到底誰接？` in another chat under the same identity. The short record gives 阿信. Ask `【晚班排程】更改前 P-56 交給誰？` for 小文. A bare 之前 (“previously”) defaults to the latest assignment, which may differ from your intent. General replay still needs a project header across chats. Explicit reminders with object codes use their own index.

**The record arrived but the model said it didn't know.** Open 驗收回執 → 查看記憶取捨 to compare the source with the response status. For some ordinary questions the adapter appends a separate source note to an abstention and keeps the original answer. Recognized exact-format requests omit that note. A literal mention can be a denial. The rules cover a subset of Traditional Chinese and can miss new phrasing or resolve a reference incorrectly.

**Try a field from your own work.** Record `【Packaging】P-13 Edge Type = single` and `【Packaging】P-13 Edge Type changed to double`. Ask `【Packaging】What is P-13 Edge Type?` The field comes from the evidence. There is no list of edge types. The vocabulary for interpreting relationships is limited, especially outside Traditional Chinese. Rephrasing, multiple objects or a nickname may break the match. [Check your own examples offline](docs/transfer.md).

![Sumeru 4.4 · Hermes](https://s75421.github.io/Sumeru/Sumeru-en.png)

## Where the name comes from

The idea began in a conversation with GPT about memory. Conversations and documents keep growing, but a model can read only so much at once. Could a tiny mustard seed hold an entire mountain?

An early draft, *Sumeru Context Space v0.1*, called this image 芥子納須彌. Mount Sumeru stands for the records you keep. The seed is a small reference that leads back to them. Give the assistant a short excerpt now and open the original when you need to check it.

Our goal is to help even a modest assistant show its work. Quote the record, show conflicting accounts side by side and say what remains unknown.

## The box number is correct. Can you ship it?

After the conversation was compressed, the user asked for the box number for A-484 on the new sheet. The adapter returned three excerpts in order. Look at the last one.

1. The old sheet lists both A-4841 and A-484. The latter maps to 0333.
2. The new sheet lists 1234 for A-484.
3. **Cancel the new sheet. Void the whole thing. Do not ship yet.**

1234 appears in the record, but the sheet was canceled. No one reinstated the old sheet. Ask which one is valid before shipping. This example uses simulated Hermes events and the actual adapter and worker. It checks the input to the model. No model answered the question. [Reproduce the handover](tests/test_hermes.py)

Without the cancellation, an obsolete number can look current. An extra sheet with a similar code can send the reader to the wrong row. Sumeru uses rules to select excerpts and flag risks. The rules can miss context.

## Try it locally

### Windows x64

[Download the Windows x64 installer](https://github.com/s75421/Sumeru/releases/download/v5.1.0/Sumeru-5.1.0-Setup-x64.exe) · [Checksum (SHA-256)](https://github.com/s75421/Sumeru/releases/download/v5.1.0/Sumeru-5.1.0-SHA256.txt)

Windows 10/11 x64 setup includes Python. The installer and first-run page are trilingual. Other desktop tabs use Traditional Chinese.

**Self-signed by the project.** The installer has a SHA-256 Authenticode signature and a timestamp. Windows may report an unknown publisher. No public certificate authority has verified this identity. Compare the certificate fingerprint and file checksum. You do not need to install the certificate.

Signing certificate SHA-256 (DER)　`BCDD8E53DFAB43E13D34F972C65F65E1143A3137931640E49C315B10D8BC475A`

1. Choose a language and folder. Standard installation offers desktop shortcuts and optional sign-in startup. Pick **Folder only** for local shortcuts only.
2. Click **Finish** to open the app. Closing the window leaves it running. Use **Stop** before uninstalling.
3. Records stay under `data` in the selected folder after uninstall. Reinstall there to reuse them. Back up before deleting the folder.

### Python for developers and other platforms

Use an empty test folder and a Python 3.11 or 3.12 virtual environment. SQLite needs FTS5, the trigram tokenizer and JSON support.

- **Desktop or terminal**　Download the wheel and run the commands below in its folder. For the desktop interface, install Tk and run `python -m sumeru gui`.
- **Hermes or tests**　Extract `Sumeru-5.1.0-source.zip`, enter `Sumeru` and replace the first command with `python -m pip install .`. Building from source may require downloads.

```sh
python -m pip install ./sumeru_external_memory-5.1.0-py3-none-any.whl
python -m sumeru demo
```

Look for `"verified": true` and `[0, 18]`. The demo found the exact text and its offsets, then removed its temporary data. The next example saves a new sheet and a cancellation in `trial.sqlite3`. The input is in Traditional Chinese.

```sh
python -m sumeru --db trial.sqlite3 record "新表，代碼 A-484 的箱號是 1234。" --project 交接
python -m sumeru --db trial.sqlite3 record "新表取消，整份作廢，先不要出貨。" --project 交接
python -m sumeru --db trial.sqlite3 bundle --project 交接 --query 新表
```

Look in `context` for both `1234` and `作廢` (void). This literal query finds both records because each contains `新表` (new sheet).

## What if two people disagree and space is tight?

One person named Xiaozhu as the lead. Another named Xiaohe. We changed only the character budget for the same project and field.

- **5 characters**　The system returns an empty excerpt and asks for more space. Both records remain in the vault. `complete=false`
- **900 characters**　Both statements appear, marked as conflicting. You can check each source before choosing a lead. `complete=true`

This budget counts characters. `complete` covers the selected excerpts only. Keep the original request and pass it to `verify_packet` for a fresh check.

## Which correction can fill the field automatically?

These two Traditional Chinese examples have the same intended handover. Only the first repeats the field name.

- “負責人是小竹。更正，負責人改成小禾。”　“Xiaozhu is the lead. Correction, the lead is now Xiaohe.” The field contains Xiaohe. The source is retrievable.
- “負責人是小竹。後來換成小禾。”　“Xiaozhu is the lead. Xiaohe took over later.” The field stays empty. Looking up 負責人 still retrieves both sentences.

Of 96 fixed Traditional Chinese cases, 32 required a name. Sumeru filled 20 correctly and missed 12. All 64 other fields stayed blank as expected. No wrong names were returned. All 12 missed cases retained the quote. This tests field extraction before any model answers. [Tests and release notes](docs/4.0.1.en.md)

## The local vault

| Task | What you can do | Reference |
| --- | --- | --- |
| **Recover a file or trace a quote** | Import and export original bytes by record ID. Text hits include character ranges and byte offsets when available. A filename alone cannot verify the contents of an image. | [`import · trace · export`](tests/test_preflight.py) |
| **Reconstruct what was known** | A February handover was recorded in March. Set the effective date and the knowledge cutoff separately to explain why the earlier roster was used. | [`timeline · valid · known`](docs/usage.md) |
| **Separate copies from conflicting reports** | Group records using origin, content and source family. Retain competing accounts. Three forwards may share one source. Independence still needs review. | [`evidence · timeline`](src/sumeru/vault/core.py) |
| **Revise tags without losing the old ones** | Apply tags using term rules, revise them by hand, inspect past revisions or restore one. The original text stays intact. | [`taxonomy · versions`](tests/test_memory.py) |
| **Search several vaults or browse research notes** | Limit the search by project and subject or search across vaults. The desktop research pane indexes selected Markdown and text folders. Local BGE or E5 weights and optional dependencies add semantic retrieval to text and tag search. | [`search · across · index`](docs/usage.md) |
| **Fit context without losing corrections** | Set a character budget for excerpts. Conversation rules flag possible omissions and distracting sentences. They cannot predict how every model will respond. | [`bundle · forecast`](src/sumeru/context/selection.py) |
| **Catch omissions in a text index** | Rescan current originals in scope to detect missed literal matches. Keep the request to verify a bundle again. Broad checks cost more time and cannot recover records never saved. | [`corroborate · verify_packet`](tests/test_preflight.py) |
| **Audit and maintain the vault** | Compare a checkpoint, rebuild text indexes or back up the selected SQLite database. Back up other personal vaults, continuity data, external files and models separately. | [`checkpoint · audit · rebuild · backup`](docs/four.md) |

## Advanced interfaces and optional Hermes adapter

| Task | What you can do | Reference |
| --- | --- | --- |
| **Carry context across Hermes sessions** | The adapter can process messages, tool results, tasks and compaction events. Pause capture and automatic context separately. Some questions can be skipped. Keep a separate transcript if every turn matters. | [`sumeru_recall · post_compaction`](integrations/hermes/README.md) |
| **Reuse a method and recompute the result** | Supported table operations include lookup, checks, comparison, sorting and rank changes. A verified sort can become a template for a new table with reordered columns. The test rejects duplicate keys. | [`compile_template · apply_template`](tests/test_hermes.py) |
| **See where a model struggled** | When checkable deliverables exist, review outcomes by model and task specification. Past failures can prompt targeted checks. Records and methods carry over, but a new model needs its own evaluation. | [`receipts · limits · performance`](src/sumeru/conversation/focus.py) |

### Reuse a method

Sort T (25) and A (4) by amount, lowest first. The result is `A → T`. Reuse the checked method on a new sheet with swapped columns, U (4) and F (2). It recomputes `F → U`. This works for a specified operation. It does not demonstrate general learning.

### Manual source install for Hermes (skip this with Windows setup)

1. Before starting a test profile, set `SUMERU_HOME` to an empty folder and `SUMERU_PYTHON` to the full path of the Python executable with Sumeru installed.
2. Copy the entire `integrations/hermes/sumeru-recall` directory from the source archive into the profile’s `plugins` directory. Enable it and check that `sumeru_recall` is available.
3. Try the fictional handover. After compaction, check the retrieved context for `作廢`. Evaluate the assistant’s answer separately.

The core alone does not monitor chats. Use separate data directories for different people. A host without sender IDs can share one identity across users.

## Scope, privacy and limits

For the Windows installer, back up `data` inside the chosen folder. For the Python package, the default directory is `~/.sumeru`. Set `SUMERU_HOME` to move it or `--db` to pick a single database. Databases have no built-in encryption. Remote models may receive the excerpts you send. Keep private databases out of shared packages.

A verified excerpt shows what a source said. The speaker may be wrong. Sumeru cannot guarantee that a model will follow instructions, that every detail survives compaction or that more records improve performance.

## Further reading

Most technical references below are in Traditional Chinese. The Python quickstart is in English.

[Python API](docs/quickstart.md) · [Time and semantic search](docs/usage.md) · [Hermes setup](integrations/hermes/README.md) · [Upgrades](docs/four.md) · [Architecture](docs/architecture.md) · [Testing](CONTRIBUTING.md) · [Reporting issues](SECURITY.md) · [Changelog](CHANGELOG.md) · [Packaging](docs/release.md)
