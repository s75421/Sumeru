"""Bound a work point to a *completed* native table read or a host-owned selection.

The caller binds the session, turn, local backend and requested artifact. Never
treat arbitrary tool responses, text inside a file or a model's proposed edits as a
selection. Nothing here installs hooks, maintains a cache or writes a file.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import re
import stat
import unicodedata
from pathlib import Path

MAX_BYTES = 192 * 1024
MAX_ROWS = 128
MAX_COLUMNS = 64
MAX_BODY = 4 * MAX_BYTES
FORMAT = {".json": "json", ".csv": "csv", ".tsv": "tsv"}
_FAIL = (
    ValueError,
    OSError,
    TypeError,
    KeyError,
    IndexError,
    csv.Error,
    OverflowError,
    RecursionError,
)
# This expresses a reference shape. It does not contain task vocabulary.
_CODE = re.compile(r"(?<![a-z0-9_-])[a-z][a-z0-9]{0,31}[-_][0-9][a-z0-9_-]*(?![a-z0-9_-])")


def _assert(condition):
    if not condition:
        raise ValueError("unbound work point")


def _norm(s):
    return unicodedata.normalize("NFKC", s).casefold()


def _label(x):
    return (
        type(x) is str
        and 0 < len(x) <= 128
        and bool(x.strip())
        and x.strip() == x
        and x.isprintable()
    )


def _unique(labels):
    return all(_label(x) for x in labels) and len({_norm(x) for x in labels}) == len(labels)


def _shape(rows, key):
    _assert(type(rows) in (list, tuple) and 0 < len(rows) <= MAX_ROWS)
    _assert(type(rows[0]) is dict and 2 <= len(rows[0]) <= MAX_COLUMNS)
    names = list(rows[0])
    _assert(_unique(names))
    if key is None:
        key = names[0]
    _assert(_label(key) and key in names)
    fields = [n for n in names if n != key]
    objects = []
    budget = MAX_BODY
    for row in rows:
        _assert(type(row) is dict and row.keys() == rows[0].keys())
        objects.append(row[key])
        for value in row.values():
            _assert(type(value) in (type(None), str, bool, int, float))
            if type(value) is str:
                budget -= len(value)
                _assert(budget >= 0)
            elif type(value) is float:
                _assert(math.isfinite(value))
    _assert(_unique(objects))
    return key, objects, fields


def _mentions(text, labels):
    """Keep only longest mentions on a shared span. Do not choose among separate mentions."""
    found = {}
    matches = 0
    for label in labels:
        token = _norm(label)
        i = text.find(token)
        while i >= 0:
            matches += 1
            _assert(matches <= 4096)
            j = i + len(token)
            if not (
                (
                    i
                    and token[0].isascii()
                    and token[0].isalnum()
                    and (text[i - 1].isascii() and text[i - 1].isalnum() or text[i - 1] in "_-")
                )
                or (
                    j < len(text)
                    and token[-1].isascii()
                    and token[-1].isalnum()
                    and (text[j].isascii() and text[j].isalnum() or text[j] in "_-")
                )
            ):
                if i not in found or found[i][0] < j:
                    found[i] = j, label
            i = text.find(token, i + 1)
    end = 0
    seen = set()
    for i in sorted(found):
        j, label = found[i]
        if j > end:
            seen.add(label)
            end = j
            if len(seen) > 1:
                break
    return seen


def _target(rows, shape, point, question, workspace, version):
    key, objects, fields = shape
    _assert(type(question) is str and len(question) <= 4096)
    text = _norm(question)
    mentioned = _mentions(text, objects)
    labels = _mentions(text, fields)
    _assert(len(mentioned) <= 1 and len(labels) <= 1)
    if point is not None:
        if type(point) is dict:
            _assert(set(point) == {"object_id", "field", "workspace", "version"})
            _assert(point["workspace"] == workspace and point["version"] == version)
            point = (point["object_id"], point["field"])
        _assert(type(point) in (list, tuple) and len(point) == 2)
        obj, col = point
        _assert(obj in objects and col in fields)
        _assert((not mentioned or obj in mentioned) and (not labels or col in labels))
    elif mentioned and labels:
        obj, col = next(iter(mentioned)), next(iter(labels))
        # One word embedded in another is not evidence for *both* axes.
        o, f = _norm(obj), _norm(col)
        _assert(o != f)
        if o in f:
            _assert(_mentions(text.replace(f, " "), [obj]))
        if f in o:
            _assert(_mentions(text.replace(o, " "), [col]))
    else:
        available = (
            (r[key], f)
            for r in rows
            for f in fields
            if (not mentioned or r[key] in mentioned)
            and (not labels or f in labels)
            and (r[f] is None or r[f] == "")
        )
        first = next(available, None)
        _assert(first is not None and next(available, None) is None)
        obj, col = first
    _assert(not (set(_CODE.findall(text)) - {_norm(obj), _norm(col)}))
    return [obj, col]


def from_rows(rows, *, workspace, version, key=None, point=None, question=""):
    """Use only a trusted host projection. The first column is the default row key.

    point is a host-provided pair on that projection, or a complete version-bound
    focus. A file's own JSON content can never set point. Returned items have no
    non-key cell values or row bodies. Treat all labels as untrusted data.
    """
    try:
        _assert(_label(workspace) and _label(version))
        shape = _shape(rows, key)
        key, objects, fields = shape
        pair = _target(rows, shape, point, question, workspace, version)
        focus = dict(object_id=pair[0], field=pair[1], workspace=workspace, version=version)
        return dict(
            focus=focus,
            work_point=pair,
            objects=objects,
            fields=fields,
            key=key,
            key_idx=list(rows[0]).index(key),
            format="table",
            path=None,
        )
    except _FAIL:
        return None


def _pairs(pairs):
    d = dict(pairs)
    _assert(len(d) == len(pairs))
    return d


def _parse(text, fmt):
    if fmt == "json":
        return json.loads(text, object_pairs_hook=_pairs)
    reader = csv.reader(
        io.StringIO(text, newline=""),
        delimiter="\t" if fmt == "tsv" else ",",
        strict=True,
    )
    header = next(reader, [])
    _assert(2 <= len(header) <= MAX_COLUMNS and _unique(header))
    rows = []
    for values in reader:
        _assert(len(rows) < MAX_ROWS and len(values) == len(header))
        rows.append(dict(zip(header, values)))
    return rows


def _drive_local(path):
    if os.name != "nt":
        return True
    import ctypes

    if not re.fullmatch("[A-Za-z]:", path.drive) or ":" in str(path)[2:]:
        return False
    if os.path.isreserved(path) if hasattr(os.path, "isreserved") else path.is_reserved():
        return False
    return ctypes.windll.kernel32.GetDriveTypeW(path.anchor) in (2, 3, 6)


def _stamp(st):
    _assert(stat.S_ISREG(st.st_mode) and st.st_size <= MAX_BYTES)
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]


def _read(path):
    _assert(type(path) is str and 0 < len(path) <= 2048)
    _assert(not path.replace("\\", "/").startswith("//"))
    p = Path(path)
    _assert(p.is_absolute() and ".." not in p.parts and p.suffix.lower() in FORMAT)
    _assert(_drive_local(p))
    # Do not walk through junctions/symlinks or hydrate offline placeholders.
    if os.name == "nt":
        for part in [*reversed(p.parents), p]:
            attrs = os.lstat(part).st_file_attributes
            _assert(not attrs & (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE))
    _assert(p.resolve(strict=True) == p)
    before = _stamp(p.stat())
    with p.open("rb") as stream:
        _assert(_stamp(os.fstat(stream.fileno())) == before)
        raw = stream.read(before[2] + 1)
        _assert(len(raw) == before[2] and _stamp(os.fstat(stream.fileno())) == before)
    _assert(before == _stamp(p.stat()))
    text = raw.decode("utf-8-sig")
    _assert("\0" not in text)
    fmt = FORMAT[p.suffix.lower()]
    workspace = hashlib.sha256(os.path.normcase(str(p)).encode("utf8")).hexdigest()
    version = hashlib.sha256(raw).hexdigest()
    return text, fmt, workspace, version, before


def _verified(tool_name, args, result, status):
    try:
        _assert(tool_name == "read_file" and status == "ok" and type(args) is dict)
        path = args["path"]
        _assert(type(path) is str)
        _assert(type(args.get("offset", 1)) is int and args.get("offset", 1) == 1)
        if type(result) is str:
            _assert(len(result) <= MAX_BODY)
            result = json.loads(result, object_pairs_hook=_pairs)
        _assert(
            type(result) is dict
            and not any(
                result.get(x)
                for x in (
                    "error",
                    "isError",
                    "truncated",
                    "is_binary",
                    "is_image",
                    "not_found",
                    "truncated_lines",
                    "truncated_by",
                    "next_offset",
                    "redacted",
                    "partial",
                    "already_read",
                )
            )
        )
        _assert(result.get("ok", True) is True and result.get("success", True) is True)
        _assert(type(result.get("total_lines")) is int and 0 < result["total_lines"] <= MAX_BYTES)
        if "limit" in args:
            _assert(type(args["limit"]) is int and args["limit"] >= result["total_lines"])
        _assert(type(result.get("content")) is str and len(result["content"]) <= MAX_BODY)
        text, fmt, workspace, version, stamp = _read(path)
        _assert(result.get("file_size", stamp[2]) == stamp[2])
        if "resolved_path" in result:
            _assert(Path(result["resolved_path"]) == Path(path))
        lines = text.splitlines()
        _assert(len(lines) == result["total_lines"])
        _assert(result["content"].split("\n") == [f"{n}|{line}" for n, line in enumerate(lines, 1)])
        rows = _parse(text, fmt)
        _assert(type(rows) is list and 0 < len(rows) <= MAX_ROWS)
        meta = {
            "workspace": workspace,
            "version": version,
            "path": path,
            "stamp": stamp,
            "format": fmt,
        }
        return meta, rows
    except _FAIL:
        return None


def observe_read(tool_name, args, result, status):
    """Bind complete native reads without guessing the next target.

    The caller retains this metadata only under the originating session and
    trusted artifact. It contains neither a selection nor the file's body.
    """
    verified = _verified(tool_name, args, result, status)
    return verified[0] if verified else None


def _key_at(rows, idx):
    _assert(type(rows) is list and 0 < len(rows) <= MAX_ROWS)
    _assert(type(rows[0]) is dict and type(idx) is int and 0 <= idx < len(rows[0]))
    return list(rows[0])[idx]


def _without_path(question, path):
    """Exclude path fragments from candidate object and field mentions."""
    if os.name != "nt":
        return question.replace(path, " ")
    # Preserve non-path text verbatim, including any slashes in user labels.
    pattern = re.escape(path.replace("\\", "/"))
    matches = re.finditer(pattern, question.replace("\\", "/"), flags=re.IGNORECASE)
    for match in reversed(list(matches)):
        question = question[: match.start()] + " " + question[match.end() :]
    return question


def _bound(meta, rows, question, selection, key_idx):
    try:
        path = meta["path"]
        _assert(type(question) is str and len(question) <= 4096)
        item = from_rows(
            rows,
            key=_key_at(rows, key_idx),
            workspace=meta["workspace"],
            version=meta["version"],
            point=selection,
            question=_without_path(question, path),
        )
        if item is not None:
            item.update(path=path, format=meta["format"], stamp=list(meta["stamp"]))
        return item
    except _FAIL:
        return None


def extract(tool_name, args, result, status, *, question="", selection=None, key_idx=0):
    """A complete native read, verified against the same current local bytes.

    selection comes from a host, never from args/result. The caller must establish
    the original user/task binding before taking any action on this information.
    """
    verified = _verified(tool_name, args, result, status)
    if not verified:
        return None
    return _bound(*verified, question, selection, key_idx)


def resume(meta, *, question="", selection=None, key_idx=0):
    """Use an observed artifact again only after validating its identity + bytes."""
    try:
        path = meta["path"]
        text, fmt, workspace, version, stamp = _read(path)
        _assert(fmt == meta["format"] and workspace == meta["workspace"])
        _assert(version == meta["version"] and stamp == meta["stamp"])
        return _bound(meta, _parse(text, fmt), question, selection, key_idx)
    except _FAIL:
        return None


def coordinates(path, sha256, row_idx, key_idx, col_idx):
    """Resolve a host-owned zero-based data row and physical column ordinals.

    CSV and TSV headers are not data rows. JSON requires the same key order
    across records when using physical coordinates. The digest covers raw bytes.
    """
    try:
        text, fmt, _, version, _ = _read(path)
        _assert(sha256 == version)
        rows = _parse(text, fmt)
        key = _key_at(rows, key_idx)
        col = _key_at(rows, col_idx)
        _assert(col != key and type(row_idx) is int and 0 <= row_idx < len(rows))
        _shape(rows, key)
        _assert(all(list(row) == list(rows[0]) for row in rows))
        return rows[row_idx][key], col
    except _FAIL:
        return None


def projection(item, *, exact=False):
    """Read the same local table for a host's independent verification."""
    try:
        text, fmt, workspace, version, stamp = _read(item["path"])
        _assert(fmt == item["format"] and workspace == item["focus"]["workspace"])
        if exact:
            _assert(stamp == item["stamp"] and version == item["focus"]["version"])
        rows = _parse(text, fmt)
        key, objects, fields = _shape(rows, item["key"])
        _assert(_key_at(rows, item["key_idx"]) == key)
        _assert(key == item["key"] and objects == item["objects"] and fields == item["fields"])
        _assert(item["work_point"] == [item["focus"]["object_id"], item["focus"]["field"]])
        _assert(item["work_point"][0] in objects and item["work_point"][1] in fields)
        return rows
    except _FAIL as exc:
        raise ValueError("unverifiable work projection") from exc


def current(item):
    try:
        projection(item, exact=True)
        return True
    except ValueError:
        return False
