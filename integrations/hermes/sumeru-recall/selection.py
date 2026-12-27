"""A verified user-selected local sheet can identify a single missing cell."""

import csv
import io
import json
import re
from pathlib import Path

from .client import dump, run, sha


def locate(raw, suffix):
    if suffix == ".json":

        def unique(pairs):
            d = dict(pairs)
            if len(d) != len(pairs):
                raise ValueError("duplicate field")
            return d

        rows = json.loads(raw, object_pairs_hook=unique)
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            return
        columns = list(rows[0])
        if any(not isinstance(r, dict) or list(r) != columns for r in rows):
            return
        rows = [list(r.values()) for r in rows]
    elif suffix in (".csv", ".tsv"):
        columns, *rows = csv.reader(
            io.StringIO(raw), delimiter="\t" if suffix == ".tsv" else ",", strict=True
        )
    else:
        return
    if (
        not rows
        or len(columns) < 2
        or len(set(columns)) != len(columns)
        or any(not name.strip() or len(name) > 128 for name in columns)
        or any(len(r) != len(columns) for r in rows)
    ):
        return
    # First column must be a unique object key, never a row number guessed
    # from output ordering. Unstructured files do not supply selections.
    keys = [r[0] for r in rows]
    if any(
        not isinstance(k, str) or not re.fullmatch(r"[a-zA-Z]{1,12}[-_]\d[\w-]{0,20}", k, re.ASCII)
        for k in keys
    ):
        return
    if len({k.casefold() for k in keys}) != len(rows):
        return
    blanks = [
        (r[0], name)
        for r in rows
        for name, value in zip(columns, r, strict=True)
        if value is None or value == ""
    ]
    if len(blanks) == 1:
        return blanks[0]


def sheet(record, session, tid, result, path, current_file):
    if (
        not record.get("can_select")
        or record.get("omit")
        or record.get("context")
        or record.get("decision")
        or record.get("selection")
        or (record.get("scope") or {}).get("project") not in ("", None, "一般")
        or not path
        or not isinstance(path, str)
        or path not in record["q"]
    ):
        return
    try:
        payload = json.loads(result)
        if (
            not isinstance(payload, dict)
            or any(payload.get(k) for k in ("truncated", "error", "is_binary"))
            or "須彌芥原話" in payload
        ):
            return
        p = Path(path)
        if p.anchor.startswith("\\\\") or p.suffix.lower() not in (".csv", ".json", ".tsv"):
            return
        raw = current_file(path).replace("\r\n", "\n").removesuffix("\n")
        if len(raw) > 32000:
            return
        lines = raw.splitlines()
        if (
            not lines
            or len(lines) != payload.get("total_lines")
            or payload.get("content", "").splitlines()
            != [f"{n}|{line}" for n, line in enumerate(lines, 1)]
        ):
            return
        pos = locate(raw.removeprefix("\ufeff"), p.suffix.lower())
        if not pos:
            return
        obj, field = pos
        request = dict(
            session=session,
            turn=tid,
            text=record["q"],
            focus=dict(object_id=obj, field=field, workspace=sha(path), version=sha(raw)),
        )
        response = run(dict(owner=record["owner"], work_view=request))
        if response.get("kind") == "work" and response.get("context"):
            payload["須彌芥原話"] = response["context"]
            record["selection"] = response["refs"]
            return dump(payload)
    except (ValueError, IndexError, RuntimeError, TypeError, OSError, csv.Error, RecursionError):
        return
