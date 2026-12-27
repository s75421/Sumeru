# Sumeru in one minute

Sumeru stores original bytes in a local SQLite database. It can trace a quote,
show what was known at a particular time and retain conflicting accounts.
The language rules primarily target Traditional Chinese. This release has no
selected open-source license. See [distribution notes](../NOTICE.md).

From the repository root, use Python 3.11 or 3.12 with SQLite FTS5, trigram and JSON support.

```sh
python -m pip install .
python -m sumeru demo
python -m sumeru selftest
```

The demo uses temporary files. To save data, set `SUMERU_HOME` before startup
or accept the default directory `~/.sumeru`. Keep it outside your source checkout.

```python
from tempfile import TemporaryDirectory
from sumeru import Memory

with TemporaryDirectory() as folder, Memory(root=folder) as memory:
    text = "The handover form is in the green binder."
    item = memory.call("record", text=text, project="Gallery", index=False)
    hit = memory.call("search", query="binder", project="Gallery", semantic=False)["hits"][0]
    a, b = hit["chars"]
    assert hit["verified"] and text[a:b] == hit["excerpt"]
    print(item["id"], hit["excerpt"])
```

Offsets are zero-based and half-open. A verified quote matches the source.
The author may still be wrong. A search miss does not prove absence.
Use `timeline` with explicit claims for corrections. See the [worked example](usage.md).

The optional [Hermes adapter](../integrations/hermes/README.md) ships with
the source archive and the separate portable test build. Installing the wheel will not activate it. Local ONNX
weights and personal databases are excluded from distribution.
