# Using Sumeru alongside other Hermes memory plugins

[繁體中文](hermes-compatibility.md) · [简体中文](hermes-compatibility.zh-Hans.md) · [English](hermes-compatibility.en.md)

**Protect the workflow that already works.** If you only search originals in the Sumeru desktop app, you can skip this kit. For Hermes, choose only the relevant fixes below. The 4.7.0 installer does not include these changes.

[Download the separate kit (unsigned ZIP)](https://raw.githubusercontent.com/s75421/Sumeru/9b91155b80b65854a39607b75c268d1e23a0bdb3/compat/Sumeru-Hermes-4.7-compat.zip) · [Inspect code and test excerpts](https://github.com/s75421/Sumeru/tree/9b91155b80b65854a39607b75c268d1e23a0bdb3/compat/source)

SHA-256 `a77a68c343c6aad253a0f19832e584819fe19b8a9d8593e2e0fcb2c71c6e3b3d`

| Symptom | First check | Optional patch |
| --- | --- | --- |
| LCM repeats part of a conversation after compaction | Compare message order before and after in a disposable profile. Preserve the originals, including intentional repeats. | `lcm` |
| Chronicle and Sumeru both say “linen”, or one says “cotton” | Trace each quote to its source. Check for corrections and withdrawals. | `sumeru` and `chronicle` |
| A correct reply breaks the next program | Compare the exact string the caller received with the raw reply. | `sumeru` |
| After a reminder only “fill it in” comes back | Compare the original decision, later corrections and the actual file. | `sumeru` |
| The parent knows something the child missed | Inspect what the child received and which service and model saw it. | `sumeru`, quote sharing off by default |
| A legacy tool sees different data or you use another plugin | Isolate each plugin and trace every lookup to its store. | Run the comparison below first. Only patch matching components. |

## A quick trial before connecting

1. Use a blank test profile, separate data directories and fictional inputs. Copying `sumeru-link.json` can point back to real data. Closing the desktop app may leave the plugin running. Pausing Sumeru leaves other memory providers active.
2. Keep model, settings and questions fixed. Run Hermes alone, with Sumeru, with the other plugin, then with both. Reset the fixtures each time. Avoid replaying real writes or payments.
3. Try “Use linen for the FX-783 lining”, “Fill in the FX-783 lining”, then repeat the request. Change the value to cotton. Withdraw the decision without giving a replacement. Check for stale answers. Try another user, a similar ID and an unrelated child task. These are illustrative translations. Test in the language your setup actually uses.
4. Trigger compaction. Inspect storage, model input, raw reply, final caller output and the resulting file separately. A short summary or “saved” cannot prove success. Say the same thing twice on purpose and check that both occurrences survive.
5. Feed a fixed reply `{"ok":true}` through the pipeline. Compare exact strings, keys and types. Include whitespace, newlines, JSONL, short replies, errors and stream termination. Even a well-intended note can break a parser. Isolate workflows that require exact output in a profile without output rewrites.

**For other plugins**, identify the active `context.engine`, `memory.provider` and enabled hooks. LCM compresses context, Chronicle can recall past material and Sumeru can supply excerpts and verification receipts. They may insert text independently. Two copies of one statement may share a single source.

**Check legacy routing.** Older `sumeru-catalog` tools, aliases or custom integrations may bypass the current connection. Put a different fictional marker in each of two test stores. Query via desktop, tools and child tasks separately. If a marker crosses over, check the loaded code, link settings and database path. Correct custom routes, restart and repeat. This kit leaves custom tools alone.

## Scope and evidence

- **Sumeru 4.7.0** at [8ceb110](https://github.com/s75421/Sumeru/commit/8ceb110a42251e0c7cdaedb090542bbd7ed4e3f1). Use a source tree or a complete Windows x64 installation. Standalone wheel installs and customized trees are outside the target.
- **Hermes Agent [1.1.1](https://github.com/NousResearch/hermes-agent/commit/4f19896848cf7d09d934ec99c12f1c2e6c7de6ec) with [Hermes-LCM 0.20.0](https://github.com/stephenschoettler/hermes-lcm/commit/49e99a272d2d461e5c90732e7ef2bc20e96f0826)**. In one example, compaction reduced 31 messages to 6. Session close supplied the original 31. Resuming at the shorter offset left 56 stored messages. This reproduced with Sumeru absent. The fix reconciles the offset only when session, sequence and identifying data match. It leaves existing history alone.
- **[Chronicle 5.12.0](https://github.com/indigokarasu/chronicle-agent-context-and-memory/commit/3c6a473556a4ad2a53275bbfcd1823d00c9e08b8)**. Patch both plugins in the same profile's plugin directory and run them in the same process. Recognized identical single-line quotes and prior receipts get a note. Both texts remain visible. The kit does not decide which claim is true. Expired, unmatched or automated paths may show no note.

| Isolated test | Baseline | With relevant patch |
| --- | ---: | ---: |
| LCM, 48 forced compaction cases, 3,052 messages expected | 4,813 stored | 3,052 matched in order |
| Correct value in excerpt after second request, 147 cases | 29 | 108 |
| Correct value after rephrasing, 12 additional cases | 0 | 12 |
| Selected upstream LCM tests on Windows | 67/68 | 67/68 |

Clean baselines, synthetic conversations and fixed summaries. An upstream externalized payload metadata test encountered a directory access error on Windows in both runs. Initial retrieval still missed 39 of 147. These numbers measure storage or excerpt retrieval. A model can still answer incorrectly. Other releases may behave differently or already have fixes. Coverage is limited to the scenarios tested.

## Using the kit

Check upstream for newer fixes first. Keep your installation if versions or fingerprints differ. Avoid downgrading to fit this optional, experimental kit. There is no automatic update. Extract the ZIP and run the relevant commands from its folder with Python 3.11 or newer. Substitute paths to **test copies**. The patch tool uses the standard library.

The first three commands only inspect files. The optional fourth requires PyYAML. It reads configuration and plugin declarations without importing plugins. It cannot confirm which hooks actually ran. Overlaps are clues.

```sh
python -I -B compat.py sumeru "../Sumeru"
python -I -B compat.py lcm "../hermes-lcm"
python -I -B compat.py chronicle "../chronicle"
python -I -B check_profile.py "../test-profile"
```

**Only when applying changes**, back up programs, configuration and data, finish active work and stop the hosts. Disconnect Windows Sumeru from every profile first and check whether a previous plugin was restored. Overwriting `plugins/sumeru-recall` inside a connected profile can break the disconnect fingerprint check. Connecting twice will not refresh an existing copy.

```sh
python -I -B compat.py sumeru "../Sumeru" --apply
python -I -B compat.py lcm "../hermes-lcm" --apply
python -I -B compat.py chronicle "../chronicle" --apply
```

Select only the components you need. Point to the Sumeru root with `integrations` and either `src` or `runtime`, the LCM folder containing `engine.py`, or the Chronicle folder containing `provider.py`. The tool checks SHA-256 for specific files. It cannot validate the whole installation, running processes or all custom links. It leaves Hermes core, settings, databases and models alone and starts no services. When using source, make sure the runtime uses the patched source. Other wheel installations remain unchanged.

Reconnect, restart the hosts and repeat the trial in a fresh conversation. Keep one active Sumeru integration. Check dependencies before moving older copies outside plugin discovery. Preserve legacy databases. The kit does not migrate them or reconfigure other workflows.

### Automation and child tasks

- CLI, API, scheduled and unknown program channels preserve the reply and tool results received by Sumeru. Interactive chat preserves recognized structured replies such as JSON but can annotate tool results. For automation over desktop, Telegram or web chat, set `SUMERU_VERBATIM=1` for the Hermes process before launch to preserve both. Memory can still affect the prompt. Other plugins may still change the result.
- For a prior verification receipt, the same user can call `sumeru_recall` next turn with `{"needed_fact":"check previous turn","last_audit":true}`. Only the latest eligible turn in the same process is available for up to 15 minutes. A missing receipt proves nothing.
- Child quote sharing is off by default. Check that the child's provider may receive that information before setting `SUMERU_SHARE_QUOTE=1` for the process. A matched first delegation can receive a quote once within 120 seconds. Resumed, unmatched or separate-process children may miss it. Remove the variables and restart to opt out.

### Offline checks and rollback

```sh
python -I -B -S reproduce_lcm.py "../hermes-lcm"
python -I -B test_chronicle_link.py "../Sumeru/integrations/hermes/sumeru-recall/chronicle_link.py"
```

The first check uses native LCM storage and compaction in a temporary directory with a substitute host and fixed summary. Exit 0 indicates a match, 1 a reproduced mismatch and 2 an unknown baseline or inconclusive run. The second checks the handoff only. It cannot certify the entire Chronicle integration.

To roll back, stop the hosts, disconnect Sumeru first and replace `--apply` with `--undo` for each component you changed. Only known files are restored. Files created by the kit are removed only if still identical. Use your offline backup after an unrecognized partial update, edit or power interruption. Reconnect and retest in a new conversation. Undoing code leaves memories created during the experiment in place.

Retest after any update. Report versions, fictional examples and expected versus actual results. Keep credentials, conversations, link settings, full paths, databases and full logs private.

## Verifying this supplement

The ZIP is unsigned. Compare its SHA-256 against the [compatibility guide on GitHub](https://github.com/s75421/Sumeru/blob/main/docs/hermes-compatibility.en.md) before use. On Windows, run `Get-FileHash .\Sumeru-Hermes-4.7-compat.zip -Algorithm SHA256`. The archive contains reviewable file deltas in `changes.json`, LCM and Chronicle test excerpts and both upstream MIT license notices. See [NOTICE](https://github.com/s75421/Sumeru/blob/main/NOTICE.md) for Sumeru's own licensing status. This supplement is maintained by the Sumeru project.
