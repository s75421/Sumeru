"""Project native receipts onto the small set of fields consumed by jobs.normalize."""

import hashlib
import json
import math
import re

from .client import dump
from .receipt504 import INDEX_BUDGET, index_counts, project_counts

_LARGE = 200_000
_MAX_JSON = 8 * 1024 * 1024
_MAX_ROWS = 256
_MAX_PACKET = 96_000
_JOB = ("job_id", "ticket", "task_id", "run_id", "batch_id")
_ATTEMPT = ("attempt_id", "attempt")
_JOB_KEY = _JOB + _ATTEMPT
_VALID_ID = re.compile(r"[\w.:-]{1,180}")
_OTHER_ID = (
    "session_id",
    "yielded_session_id",
    "subagent_id",
    "child_subagent_id",
    "child_id",
    "delegation_id",
    "parent_id",
    "id",
)
_IDENTITY = _JOB_KEY + _OTHER_ID
_ARGS = _IDENTITY + ("action", "process_id", "path", "mode", "background")
_FLAGS = (
    "ok",
    "success",
    "isError",
    "is_error",
    "blocked",
    "cancelled",
    "canceled",
    "active",
    "running",
    "awaiting_input",
    "awaiting_approval",
    "submitted",
    "queued",
    "partial",
    "incomplete",
    "truncated",
)
_LIFETIME = (
    "life",
    "retired",
    "closed",
    "revoked",
    "voided",
    "archived",
    "superseded",
    "expired",
    "discarded",
    "deleted",
    "source_instance",
    "generation_id",
    "expires_at",
)
_STATE = (
    _FLAGS
    + _LIFETIME
    + ("state", "status", "job_status", "completed", "scheduled", "exit_code", "returncode")
)
_JOB_FIELDS = (
    _JOB_KEY
    + _STATE
    + (
        "action",
        "observed_at",
        "completed_at",
        "version",
        "tool_version",
        "engine",
        "title",
    )
)
_FIELDS = (
    _JOB_FIELDS
    + _OTHER_ID
    + (
        "mode",
        "task_index",
        "exit_reason",
        "completion_reason",
        "process_running",
        "pid",
        "bytes_written",
        "audit_active",
        "audit",
        "job",
        "phase",
        "pages",
        "exported",
        "score",
    )
)
_PATH = ("path", "progress", "album", "gallery", "report", "artifact", "output_path", "file")
_CHILD = ("subagents", "results", "inline_results", "refused", "subagent_ids", "units")
_GROUPS = {
    "terminal": ("processes",),
    "process_manage": ("processes",),
    "task_handoff": ("options", "choose"),
    "delegate_task": _CHILD,
    "async_delegation": _CHILD,
}


def fingerprint(result):
    """Hash exactly the old UTF-8 receipt representation, without a second full dump."""
    digest = hashlib.sha256()
    chunks = (
        (result,)
        if isinstance(result, str)
        else json.JSONEncoder(ensure_ascii=False, separators=(",", ":")).iterencode(result)
    )
    size = 0
    for chunk in chunks:
        size += len(chunk)
        for offset in range(0, len(chunk), 65536):
            digest.update(chunk[offset : offset + 65536].encode("utf8"))
    return digest.hexdigest(), size


def decode(result):
    if isinstance(result, dict):
        return result, ""
    if not isinstance(result, str):
        return {}, "incomplete"
    if len(result) > _MAX_JSON:
        return {}, "incomplete"
    if not result.lstrip().startswith(("{", "[")):
        return {}, "incomplete"

    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError("ambiguous JSON object")
        return data

    try:
        data = json.loads(result, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return {}, "invalid"
    return (data, "") if isinstance(data, dict) else ({}, "incomplete")


def _path(value):
    if isinstance(value, dict):
        value = value.get("path")
    if isinstance(value, str) and len(value) <= 1024 and value.isprintable():
        return value


def _error(value):
    # Keep error classes used by jobs._failure, never an arbitrary diagnostic.
    if isinstance(value, str):
        for pattern in (
            "找不到正式工單|查無案號|no process with id",
            "stale receipt",
            "模型設定已變更",
            "timed out|timeout",
        ):
            match = re.search(pattern, value, re.I)
            if match:
                return match[0].lower()
    return bool(value)


def project(tool, args, data, size, issue):
    """A missing/ambiguous identity is never guessed or truncated into a valid ID."""
    groups = _GROUPS.get(tool, ("jobs",))
    generic = tool not in _GROUPS and tool not in ("read_file", "write_file", "patch")
    args = args if isinstance(args, dict) else {}
    gap = "reduced" if size > _LARGE else ""
    indexed = []
    tracked = any(k in d for d in (args, data) for k in _JOB)
    # Ordinary non-job tools may return plain text. A known job still needs an
    # explicit negative observation when its body cannot be decoded.
    if issue and (issue == "invalid" or tracked or tool in _GROUPS or gap):
        gap = issue

    def scalars(src, keys):
        nonlocal gap
        dst = {}
        for key in keys:
            if key not in src:
                continue
            v = src[key]
            if generic and key in _JOB_KEY and v is not None:
                if type(v) is int and v.bit_length() <= 512:
                    dst[key] = v
                elif isinstance(v, str) and len(v) <= 256 and _VALID_ID.fullmatch(v.strip()):
                    dst[key] = v.strip()
                else:
                    gap = "incomplete"
            elif generic and key in _FLAGS and v is not None and type(v) is not bool:
                gap = "incomplete"
            elif v is None or type(v) is bool or type(v) is int and v.bit_length() <= 512:
                dst[key] = v
            elif type(v) is float and math.isfinite(v):
                dst[key] = v
            elif isinstance(v, str) and len(v) <= (1024 if key == "path" else 256):
                dst[key] = v.encode("utf8", "replace").decode("utf8")
            elif (
                key in _STATE
                or key in _IDENTITY
                or key
                in ("observed_at", "completed_at", "version", "tool_version", "engine", "action")
            ):
                gap = "incomplete"
        return dst

    def row(src, ordinal=0):
        nonlocal gap
        out = scalars(src, _JOB_FIELDS if generic else _FIELDS)
        if generic and any(k in src for k in _JOB):
            indexed.append((ordinal, src, out))
            counts = project_counts(src)
            if counts:
                out["sumeru_counts"] = counts
        if "error" in src:
            out["error"] = _error(src["error"])
        for key in _PATH:
            path = _path(src.get(key))
            if path:
                out[key] = path
        for key in ("missing", "missing_files", "open"):
            if key in src:
                value = src[key]
                out[key] = (
                    [None] * len(value)
                    if isinstance(value, list) and len(value) <= _MAX_ROWS
                    else bool(value)
                )
        if src.get("truncated") and generic:
            gap = "truncated"
        if groups == _CHILD:
            checks = src.get("checks")
            if isinstance(checks, dict):
                changed, runs = checks.get("files_changed"), checks.get("runs")
                sub = out["checks"] = {"root": _path(checks.get("root"))}
                if isinstance(changed, list):
                    sub["files_changed"] = [_path(p) for p in changed[:5]]
                    sub["files_changed"].extend([None] * (min(len(changed), _MAX_ROWS) - 5))
                if isinstance(runs, list):
                    if len(runs) > _MAX_ROWS:
                        gap = "incomplete"
                    sub["runs"] = [
                        scalars(r, ("current", "passed"))
                        for r in runs[:_MAX_ROWS]
                        if isinstance(r, dict)
                    ]
            indexes = src.get("task_indexes")
            if isinstance(indexes, list):
                if len(indexes) > _MAX_ROWS:
                    gap = "incomplete"
                out["task_indexes"] = [
                    i for i in indexes[:_MAX_ROWS] if type(i) is int and i.bit_length() <= 64
                ]
        return out

    filtered, raw = scalars(args, _ARGS), row(data)
    # Include room for list keys and separators. Only serialized projections, never
    # the original object or its unbounded children, count against this wire budget.
    budget = _MAX_PACKET - 256 - len(dump(raw)) - len(dump(filtered))
    for key in groups:
        values = data.get(key)
        if not isinstance(values, list):
            continue
        entries = raw[key] = []
        if len(values) > _MAX_ROWS:
            gap = "incomplete"
        for ordinal, value in enumerate(values[:_MAX_ROWS], 1):
            if key == "subagent_ids":
                item = scalars({"subagent_id": value}, ("subagent_id",)).get("subagent_id")
            elif isinstance(value, dict):
                outside = gap
                if generic:
                    gap = ""
                item = row(value, ordinal)
                if generic:
                    if gap:
                        item["sumeru_parse"] = "incomplete"
                    gap = outside
            else:
                # Preserve ordinals in mixed lists.
                item = None
                gap = "incomplete"
            budget -= len(dump(item)) + 1
            if budget < 0:
                gap = "incomplete"
                break
            entries.append(item)
    if (
        generic
        and tracked
        and not any(k in raw for k in _STATE + ("error", "jobs", "missing", "missing_files"))
    ):
        gap = gap if gap in ("invalid", "truncated") else "incomplete"
    if gap in ("invalid", "incomplete", "truncated"):
        raw["sumeru_parse"] = "incomplete"
    elif indexed:
        # Lower priority than the legacy typed fields and list positions. An
        # optional index can never evict a subject or grow the wire envelope.
        left = min(INDEX_BUDGET, budget)
        omitted = 0
        for ordinal, src, out in indexed:
            index = index_counts(src, left - 24)
            if index is None:
                omitted |= 1 << ordinal
            elif index:
                out["sumeru_index504"] = index
                left -= 24 + len(dump(index))
        if omitted:
            # At most 257 bits, within the 256-character envelope reserve.
            # A missing optional index must not invalidate the job itself.
            raw["sumeru_index_omitted"] = omitted
    return filtered, raw, gap
