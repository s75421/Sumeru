"""Measure one explicitly named artifact. No discovery, prompts or persistent writes.

CSV uses a unique, nonempty header and fixed-width records, excluding the header.
JSON counts members of a top-level object or elements of a top-level array.
Only the measurement is witnessed. The supplied model attribution is a claim.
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
import time
from contextlib import ExitStack
from pathlib import Path

_IDENTITY = ("case", "item", "task", "attempt", "model")
_KEYS = {*_IDENTITY, "path", "metric", "claim", "sha256"}
_MAX = 8 * 1024 * 1024
_LIMITS = {"bytes": _MAX, "sha256": _MAX, "csv-rows": _MAX, "json-items": 1024 * 1024}
_DEVICE = re.compile(r"CON|CONIN\$|CONOUT\$|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³]", re.I)


def _text(value, limit=140):
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or not value.isprintable()
        or len(value) > limit
    ):
        raise ValueError("expected nonempty printable text")
    return value


def _digest(value):
    if type(value) is not str or not re.fullmatch("[a-fA-F0-9]{64}", value):
        raise ValueError("expected SHA-256 hex digest")
    return value.lower()


def _hash(parts):
    raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _parts(path):
    parts = _text(path, 512).replace("\\", "/").split("/")
    for part in parts:
        if (
            not part
            or part.endswith((".", " "))
            or re.search(r'[<>:"|?*]', part)
            or _DEVICE.fullmatch(part.partition(".")[0].rstrip())
        ):
            raise ValueError("expected a relative artifact path with ordinary components")
    return parts


def _plain(info, directory):
    test = stat.S_ISDIR if directory else stat.S_ISREG
    if (
        not test(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or (not directory and info.st_nlink != 1)
    ):
        raise ValueError("expected ordinary local directories and a single-link file")


def _snapshot(info):
    _plain(info, False)
    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns if os.name != "nt" else None,
    )


def _windows(stack, path):
    # Pin each directory before opening the next. Never follow a reparse point,
    # open an alternate data stream or allow a writer during the measurement.
    import ctypes
    import msvcrt
    from ctypes import wintypes as w

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    if not re.fullmatch(r"[a-zA-Z]:", path.drive) or kernel.GetDriveTypeW(path.anchor) not in (
        2,
        3,
    ):
        raise ValueError("expected a local project")
    create = kernel.CreateFileW
    create.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    create.restype = w.HANDLE
    attrs = kernel.GetFileInformationByHandleEx
    attrs.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
    attrs.restype = w.BOOL
    kernel.CloseHandle.argtypes = [w.HANDLE]
    for item in (*reversed(path.parents), path):
        directory = item != path
        # OPEN_EXISTING | FILE_FLAG_OPEN_REPARSE_POINT, BACKUP_SEMANTICS for directories.
        handle = create(
            str(item),
            0x80 if directory else 0x80000000,
            3 if directory else 1,
            None,
            3,
            0x00200000 | (0x02000000 if directory else 0),
            None,
        )
        if handle == w.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            tag = (w.DWORD * 2)()
            if not attrs(handle, 9, tag, ctypes.sizeof(tag)):  # FileAttributeTagInfo
                raise ctypes.WinError(ctypes.get_last_error())
            if (
                tag[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or bool(tag[0] & stat.FILE_ATTRIBUTE_DIRECTORY) != directory
            ):
                raise ValueError("reparse point or unexpected file type")
            if directory:
                stack.callback(kernel.CloseHandle, handle)
            else:
                return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            kernel.CloseHandle(handle)
            raise


def _posix(stack, path):
    parent = None
    for item in path.parts[:-1]:
        parent = os.open(item, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        stack.callback(os.close, parent)
    return os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)


def _read(root, location, limit):
    if not isinstance(root, Path) or not root.is_absolute() or ".." in root.parts:
        raise ValueError("expected an absolute local project root")
    path = root.joinpath(*location)
    with ExitStack() as stack:
        fd = (_windows if os.name == "nt" else _posix)(stack, path)
        stack.callback(os.close, fd)
        before = _snapshot(os.fstat(fd))
        if before[2] > limit:
            raise ValueError("artifact exceeds the metric size limit")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(before[2] + 1)
        if (
            len(raw) != before[2]
            or _snapshot(os.fstat(fd)) != before
            or _snapshot(path.lstat()) != before
        ):
            raise ValueError("artifact changed during measurement")
        for item in path.parents:
            _plain(item.lstat(), True)
        return raw


def _unique(pairs):
    names = dict(pairs)
    if len(names) != len(pairs):
        raise ValueError("duplicate JSON member")
    return names


def _invalid(_):
    raise ValueError("invalid JSON number")


def _number(value):
    parsed = float(value)
    return parsed if math.isfinite(parsed) else _invalid(value)


def _check_depth(text):
    # Bound nesting before json.loads. Interpreter recursion limits vary.
    depth = 0
    quoted = escaped = False
    for ch in text:
        if escaped:
            escaped = False
        elif quoted and ch == "\\":
            escaped = True
        elif ch == '"':
            quoted = not quoted
        elif not quoted and ch in "[{":
            depth += 1
            if depth > 128:
                raise ValueError("JSON nesting exceeds measurement limit")
        elif not quoted and ch in "]}":
            depth -= 1


def _measure(raw, metric, digest):
    if metric == "bytes":
        return len(raw)
    if metric == "sha256":
        return digest
    text = raw.decode("utf-8-sig")
    if metric == "json-items":
        _check_depth(text)
        items = json.loads(
            text, object_pairs_hook=_unique, parse_constant=_invalid, parse_float=_number
        )
        if type(items) not in (dict, list):
            raise ValueError("expected a JSON object or array")
        return len(items)
    if "\0" in text:
        raise ValueError("invalid CSV")
    records = csv.reader(io.StringIO(text, newline=""), strict=True)
    header = [v.strip() for v in next(records, [])]
    if not header or not all(header) or len(set(header)) != len(header):
        raise ValueError("expected one nonempty unique CSV header")
    count = 0
    for row in records:
        if len(row) != len(header):
            raise ValueError("unexpected CSV row width")
        count += 1
    return count


def capture(root: Path, data: dict) -> dict:
    """Return one bounded observation for proof file. No bytes or absolute paths escape."""
    if type(data) is not dict or set(data) != _KEYS:
        raise ValueError("invalid artifact request keys")
    identity = {k: _text(data[k]) for k in _IDENTITY}
    metric = _text(data["metric"])
    if metric not in _LIMITS:
        raise ValueError("unknown measurement")
    expected = _digest(data["sha256"])
    claim = data["claim"]
    if metric == "sha256":
        claim = _digest(claim)
    elif type(claim) is not int or not 0 <= claim < 2**63:
        raise ValueError("expected a nonnegative integer")
    parts = _parts(data["path"])
    try:
        raw = _read(root, parts, _LIMITS[metric])
    except OSError:
        raise ValueError("artifact unavailable or changed") from None
    digest = hashlib.sha256(raw).hexdigest()
    if digest != expected:
        raise ValueError("artifact version differs from the requested SHA-256")
    try:
        observed = _measure(raw, metric, digest)
    except (UnicodeError, csv.Error, RecursionError, json.JSONDecodeError):
        raise ValueError("malformed or oversized artifact data") from None
    rule = metric + "/v1"
    row = dict(
        **identity,
        field=metric,
        rule=rule,
        input=digest,
        claim=claim,
        method="artifact",
        location="/".join(parts),
        verdict="",
    )
    return dict(
        **row,
        source=_hash(["artifact-claim/v1", row]),
        stamp=time.time_ns() // 1000,
        observed=observed,
        witness=_hash(["artifact-measurement/v1", rule, digest, observed]),
    )
