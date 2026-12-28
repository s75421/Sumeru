"""A verified user-selected local sheet can identify a single missing cell."""

import csv
import io
import json
import re
from pathlib import Path

from .client import dump, run, sha


def _table(raw, suffix):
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
    return [dict(zip(columns, row, strict=True)) for row in rows]


def locate(raw, suffix):
    table = _table(raw, suffix)
    if table:
        return _blank(table)


def _blank(table):
    blanks = [
        (row[next(iter(row))], name)
        for row in table
        for name, value in row.items()
        if value is None or value == ""
    ]
    if len(blanks) == 1:
        return blanks[0]


def readback(record, current_file):
    """Compare the originally requested local projection, even on zero writes."""
    from .watch import capture

    path, target, before, key = record["original_sheet"]
    try:
        if record.get("scene"):
            from .scene import projection

            after, _, _ = capture(lambda: projection(record["scene"]), key)
            if before[target] not in (sha("null"), sha('""')):
                if before == after:
                    return "source_unchanged", "讀回所選表格，各欄未變。"
                return "source_other", "已填過的表格有變化，未核實內容與更動者。"
        else:
            raw = current_file(path).removeprefix("\ufeff")
            if len(raw) > 32002:
                raise ValueError("changed scope")
            after, _, _ = capture(lambda: _table(raw, Path(path).suffix.lower()), key)
        if before == after:
            return "source_unchanged", "原表讀回與先前各欄相同，未見填入。"
        if set(before) == set(after) and all(before[k] == after[k] for k in before if k != target):
            if after[target] not in (sha("null"), sha('""')):
                return "source_filled", "原表的空格已填，其他欄值相同。內容與更動者未核實。"
        return "source_other", "原表另有變動，無法只核對原空格。"
    except (ValueError, KeyError, IndexError, TypeError, OSError, csv.Error, RecursionError):
        return "unverified", "無法讀回同一份原表，未核實。"


def sheet(record, session, tid, result, path, current_file, native_args=None):
    if (
        not record.get("can_select")
        or record.get("omit")
        or record.get("context")
        or record.get("decision")
        or record.get("selection")
        or record.get("original_sheet")
        or record.get("watch")
        or (record.get("scope") or {}).get("project") not in ("", None, "一般")
        or not path
        or not isinstance(path, str)
        or (record.get("platform") not in ("desktop", "tui") and path not in record["q"])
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
        if record.get("platform") in ("desktop", "tui"):
            from . import scene_link

            text = scene_link.view(record, session, tid, path, result, run, native_args)
            if text:
                payload["須彌芥原話"] = text
                return dump(payload)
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
        from .watch import capture

        table = _table(raw.removeprefix("\ufeff"), p.suffix.lower())
        pos = _blank(table) if table else None
        if not pos:
            return
        obj, field = pos
        try:
            before, fields, key = capture(lambda: table, None)
            record["original_sheet"] = path, pos, before, key
        except ValueError:
            fields = []
        request = dict(
            session=session,
            turn=tid,
            # A verified file location is not a second work object.
            text=record["q"].replace(path, " "),
            fields=fields,
            work_point=list(pos),
            focus=dict(object_id=obj, field=field, workspace=sha(path), version=sha(raw)),
        )
        response = run(dict(owner=record["owner"], work_view=request))
        if response.get("kind") == "work" and response.get("context"):
            payload["須彌芥原話"] = response["context"]
            record["selection"] = response["refs"]
            return dump(payload)
    except (ValueError, IndexError, RuntimeError, TypeError, OSError, csv.Error, RecursionError):
        return
