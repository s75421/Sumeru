"""Small numeric observations shared by the Hermes hook and the isolated worker.

Only literal counts and cardinalities of approved arrays cross the hook boundary.
No templates, names, diagnostics, generated instructions or arbitrary nested values.
"""

import hashlib
import itertools
import re

_COUNTS = (
    "total",
    "scheduled",
    "completed",
    "pending",
    "processed",
    "remaining",
    "failed",
    "succeeded",
    "passed",
    "skipped",
    "retried",
    "rejected",
    "warnings",
    "errors",
    "queued_count",
    "running_count",
    "pending_count",
    "completed_count",
    "failed_count",
    "missing_count",
    "success_count",
    "error_count",
    "retry_count",
    "attempt_count",
    "rows_read",
    "rows_written",
    "bytes_read",
    "bytes_written",
    "records_processed",
    "總數",
    "已完成",
    "待處理",
    "待驗",
    "待補",
    "缺件",
    "失敗",
    "已通過",
    "已略過",
)
# Only documented units: a shared stem on arbitrary custom fields is not
# evidence of equivalence. Collection sizes and unrelated metrics stay separate.
_ALIASES = tuple((k, k + "_count") for k in _COUNTS if k + "_count" in _COUNTS)
_PEERS = (
    ("pending", "pending_count"),
    ("failed", "failed_count"),
    ("completed", "completed_count", "scheduled"),
)
INDEX_BUDGET = 8192
_INDEX_MAX = (INDEX_BUDGET - 24 - 1) // 69  # 64 hex, quotes, colon, digit, comma
_SCAN_LIMIT = 512
_ARRAYS = (
    "pending_items",
    "missing_items",
    "failed_items",
    "retry_items",
    "pending_ids",
    "failed_ids",
    "missing_ids",
    "待驗項目",
    "缺件清單",
)


def count(v):
    return type(v) is int and 0 <= v <= 2**53 - 1


def _numeric(src):
    return {k: src[k] for k in _COUNTS if k in src and count(src[k])}


def _invalid_peer(*scopes):
    # Never silently select the surviving integer after dropping a contradictory
    # numeric peer. Keep booleans (e.g. completed=True) outside count semantics.
    for group in _PEERS:
        valid = invalid = False
        for src in scopes:
            for key in group:
                if key not in src:
                    continue
                value = src[key]
                if count(value):
                    valid = True
                elif type(value) in (int, float):
                    invalid = True
        if valid and invalid:
            return True
    return False


def project_counts(src):
    """Convert arrays to cardinalities once. Never interpret a slice as a total."""
    nested, metrics = src.get("counts"), src.get("metrics")
    if (
        _invalid_peer(src, nested if isinstance(nested, dict) else {})
        or isinstance(metrics, dict)
        and _invalid_peer(metrics)
    ):
        return {"欄位待核": True}
    out = _numeric(src)
    for key in ("counts", "metrics"):
        if isinstance(src.get(key), dict) and (fields := _numeric(src[key])):
            out[key] = fields
    for key in _ARRAYS:
        if isinstance(src.get(key), list):
            out[key] = len(src[key])
    return out


_TOKENS = re.compile(
    r"「([^」\r\n]{1,96})」|『([^』\r\n]{1,96})』|\"([^\"\r\n]{1,96})\"|"
    r"\x60([^\x60\r\n]{1,96})\x60|(?<![a-zA-Z0-9_.-])([a-zA-Z_][a-zA-Z0-9_.-]{0,95})(?![a-zA-Z0-9_.-])"
)
_NAME = re.compile(r"[\w.:-]{1,96}")


def _token(kind, name):
    return hashlib.sha256((kind + "\x00" + name).encode("utf8")).hexdigest()


def index_counts(src, budget=INDEX_BUDGET - 24):
    """All eligible observations or None for an incomplete scope, never a prefix.

    Count the exact compact ASCII JSON size. No names or raw arrays persist.
    Check the dictionary size before iteration, so permuting a large object
    cannot change which facts are considered covered.
    """
    keys = {}
    left = budget - 1
    for kind, fields in (("array", src), ("counts", src.get("counts"))):
        if not isinstance(fields, dict):
            continue
        if len(fields) > _SCAN_LIMIT:
            return None
        for name, value in fields.items():
            if not isinstance(name, str) or not 0 < len(name) <= 96 or not name.isprintable():
                continue
            if name.startswith("sumeru_") or name in ("facts504", "index504", "trace504"):
                continue
            if kind == "array" and isinstance(value, list):
                number = len(value)
            elif kind == "counts" and count(value) and _NAME.fullmatch(name):
                number = value
            else:
                continue
            left -= 68 + len(str(number))
            if left < 0 or len(keys) >= _INDEX_MAX:
                return None
            keys[_token(kind, name)] = number
    return dict(sorted(keys.items())) if len(keys) > 1 else keys


def terms(text):
    """Exact query literals only. Never enumerate names or match a prefix or suffix."""
    result = {}
    for match in itertools.islice(_TOKENS.finditer(text[:4096]), 32):
        key = match[match.lastindex]
        if not key.isprintable():
            continue
        for kind, label in (("array", "本回條清單長度"), ("counts", "本回條明示counts")):
            result[_token(kind, key)] = (label, key)
    return result


def projection(index, requested):
    if not isinstance(index, dict) or len(index) > _INDEX_MAX:
        return {}
    found = {}
    for digest, (label, name) in requested.items():
        if count(value := index.get(digest)):
            found.setdefault(label, {})[name] = value
    return found


def extract(raw, rows, gap):
    """Separate the private index from normalized rows and verify the ordinal binding."""
    if gap not in (None, "", "reduced") or not isinstance(raw, dict):
        return {}
    index = {}
    for pos, row in enumerate(rows[:256]):
        if (
            row.get("kind") != "job"
            or not row.get("ref")
            or row.get("error") not in (None, "", "missing")
            or row.get("retirement")
            or row.get("gap") not in (None, "", "reduced")
            or row.get("facts504", {}).get("欄位待核")
        ):
            continue
        source = raw
        if n := row.get("ordinal"):
            group = raw.get("jobs")
            if not isinstance(group, list) or type(n) is not int or not 1 <= n <= len(group):
                continue
            source = group[n - 1]
        if not isinstance(source, dict) or source.get("truncated") or raw.get("truncated"):
            continue
        source_index = source.get("sumeru_index504")
        if not isinstance(source_index, dict) or not 1 <= len(source_index) <= _INDEX_MAX:
            continue
        if all(
            isinstance(k, str) and re.fullmatch("[0-9a-f]{64}", k) and count(v)
            for k, v in source_index.items()
        ):
            index[str(pos)] = source_index
    return index


def conflicting(values):
    """Top-level and counts share the receipt scope. Metrics have their own."""
    nested = values.get("counts")
    if isinstance(nested, dict):
        if any(k in values and values[k] != n for k, n in nested.items()):
            return True
        values = {**values, **nested}
    for bucket in (values, values.get("metrics")):
        if isinstance(bucket, dict) and any(
            a in bucket and b in bucket and bucket[a] != bucket[b] for a, b in _ALIASES
        ):
            return True
    return False


def completion_state(values, state):
    """Disprove a full job only within the existing scheduled/completed unit.

    Callers check contradictory aliases independently. Neither metrics nor
    a generic total is evidence about this stage's scheduled work.
    """
    if state not in ("completed", "unknown"):
        return state, ""
    nested = values.get("counts")
    if not isinstance(nested, dict):
        nested = {}
    total = values.get("scheduled")
    if not count(total):
        total = nested.get("scheduled")
    if not count(total):
        return state, ""
    for scope in (values, nested):
        for key in ("completed", "completed_count"):
            done = scope.get(key)
            if count(done):
                if done > total:
                    return "unknown", "state_conflict"
                if done < total:
                    state = "partial"
    return state, ""


def facts(src, ordinal):
    """Validate the wire shape again. Direct callers can also pass native receipts."""
    wire = src.get("sumeru_counts")
    if not isinstance(wire, dict):
        wire = project_counts(src)
    if wire.get("欄位待核") is True:
        return {"欄位待核": True}
    out = _numeric(wire)
    for k in ("counts", "metrics"):
        if isinstance(wire.get(k), dict) and (values := _numeric(wire[k])):
            out[k] = values
    if conflicting(out):
        return {"欄位待核": True}
    for k in _ARRAYS:
        if count(wire.get(k)):
            out[k] = wire[k]
    if ordinal:
        out["清單位置"] = ordinal
        out["範圍"] = "僅此列，非總盤點"
    return out
