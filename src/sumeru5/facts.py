"""Project one authorized snapshot of original events onto explicitly scoped claims.

This module does no IO. The caller supplies the event identity, bytes decoded as
UTF-8, the trust boundary (e.g. tool receipts only), the project and time cut.
Source locations address the supplied text exactly. A digest identifies content,
not truth. Never infer an experimental scope from narrative proximity.
"""

from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import math
import re
from decimal import Decimal

KEY = ("run", "version", "scope", "metric", "unit")
FIELDS = {*KEY, "value", "status"}
VALUES = {"observed", "reported", "inferred"}
EMPTY = {"unknown", "not_run"}


def _token(value):
    """Type-sensitive equality, including bool versus zero."""
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    )


def _number(s):
    x = float(s)
    if not math.isfinite(x) or Decimal(str(x)) != Decimal(s):
        raise ValueError("unrepresentable number, use a quoted decimal")
    return x


def _unique(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("duplicate JSON field")
    return record


def _load(s):
    return json.loads(s, object_pairs_hook=_unique, parse_float=_number, parse_constant=_number)


def _key(row):
    if not isinstance(row, dict):
        raise ValueError("expected a record")
    values = tuple(row.get(k) for k in KEY)
    if not all(isinstance(v, str) and v.strip() for v in values):
        raise ValueError("incomplete scope")
    return values


def _source(event_id, text):
    if type(event_id) not in (int, str) or not str(event_id).strip():
        raise ValueError("event identity required")
    return dict(event_id=event_id, sha256=hashlib.sha256(text.encode()).hexdigest())


def _read_row(raw, ref, table=False):
    if not isinstance(raw, dict) or set(raw) - FIELDS or "value" not in raw:
        raise ValueError("invalid fact fields")
    key = _key(raw)
    val = raw["value"]
    if table:
        if val == "":
            val = None
        elif re.fullmatch(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[Ee][+-]?\d+)?", val):
            val = _load(val)
    status = raw.get("status", "unknown" if val is None else "observed")
    if (
        (val is None and status not in EMPTY)
        or (val is not None and status not in VALUES)
        or (val is not None and not isinstance(val, (bool, int, float, str)))
        or (isinstance(val, str) and not val.strip())
    ):
        raise ValueError("status and value do not agree")
    row = dict(zip(KEY, key), value=val, status=status, refs=[ref])
    _token(row).encode("utf8")  # reject isolated surrogates and non-finite numbers
    return row


def _md_split(line):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return [v.strip().replace("\\|", "|") for v in re.split(r"(?<!\\)\|", line)]


def _lines(text):
    lines = io.StringIO(text, newline="").readlines()
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    return lines, offsets


def tables(event_id, text):
    """Return display-only tables. Keep headers positional, including duplicates.

    The exact row can be read as text[ref['start']:ref['end']]. A malformed
    row is never padded or shifted into neighboring columns.
    """
    src = _source(event_id, text)
    lines, offsets = _lines(text)
    out = []

    def ref(start, end):
        return dict(src, start=offsets[start], end=offsets[end], line=start + 1, last_line=end)

    i = 0
    while i + 1 < len(lines):
        if "|" not in lines[i] or "|" not in lines[i + 1]:
            i += 1
            continue
        header = _md_split(lines[i])
        marks = _md_split(lines[i + 1])
        if (
            len(marks) != len(header)
            or len(header) < 2
            or not all(re.fullmatch(r":?-{3,}:?", mark) for mark in marks)
        ):
            i += 1
            continue
        table = dict(format="markdown", headers=header, header_ref=ref(i, i + 2), rows=[], gaps=[])
        i += 2
        while i < len(lines) and "|" in lines[i]:
            vals = _md_split(lines[i])
            if len(vals) == len(header):
                table["rows"].append(dict(cells=vals, ref=ref(i, i + 1)))
            else:
                table["gaps"].append(ref(i, i + 1))
            i += 1
        out.append(table)
    if out or len(lines) < 2:
        return out
    delim = "\t" if "\t" in lines[0] else ","
    if delim not in lines[0]:
        return []
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delim, strict=True)
    try:
        header = next(reader)
        if len(header) < 2:
            return []
        start = reader.line_num
        table = dict(
            format="csv" if delim == "," else "tsv",
            headers=header,
            header_ref=ref(0, start),
            rows=[],
            gaps=[],
        )
        for vals in reader:
            end = reader.line_num
            if len(vals) == len(header):
                table["rows"].append(dict(cells=vals, ref=ref(start, end)))
            elif vals:
                table["gaps"].append(ref(start, end))
            start = end
    except (csv.Error, StopIteration):
        return []
    return [table] if table["rows"] else []


def extract(event_id, text, *, columns=None, issues=None):
    """Read a JSON document or a scoped table. No IO or semantic guessing.

    columns maps source column names to canonical names. issues, if passed,
    receives invalid-row diagnostics. JSON references use RFC 6901 pointers.
    """
    src = _source(event_id, text)
    columns = columns or {}
    result = []

    def issue(ref, reason):
        if issues is not None:
            issues.append(dict(ref=ref, reason=reason))

    def accept(raw, ref, table=False):
        try:
            if columns and isinstance(raw, dict):
                raw = _unique([(columns.get(k, k), v) for k, v in raw.items()])
            result.append(_read_row(raw, ref, table))
        except (ValueError, TypeError, OverflowError):
            issue(ref, "invalid_record")

    if text.lstrip().startswith(("{", "[")):
        try:
            doc = _load(text)
        except (ValueError, OverflowError, RecursionError):
            issue(src, "invalid_json")
            return []
        prefix = ""
        if isinstance(doc, dict) and set(doc) == {"facts"}:
            doc = doc["facts"]
            prefix = "/facts"
        if isinstance(doc, list):
            for i, raw in enumerate(doc):
                accept(raw, dict(src, pointer=f"{prefix}/{i}"))
        else:
            accept(doc, dict(src, pointer=prefix))
        return result
    for table in tables(event_id, text):
        keys = table["headers"]
        if len(set(keys)) != len(keys):
            issue(table["header_ref"], "duplicate_heading")
            continue
        for gap in table["gaps"]:
            issue(gap, "wrong_cell_count")
        for row in table["rows"]:
            accept(dict(zip(keys, row["cells"])), row["ref"], True)
    return result


def _requests(requests):
    wanted = []
    used = set()
    for q in requests:
        key = _key(q)
        if set(q) != set(KEY):
            raise ValueError("requests must contain only identity fields")
        if key in used:
            raise ValueError("duplicate question")
        used.add(key)
        wanted.append(key)
    return wanted


def _index(facts):
    groups, identities, addresses = {}, {}, {}
    for f in facts:
        key = _key(f)
        (ref,) = f["refs"]
        if _token(_read_row({k: f[k] for k in FIELDS}, ref)) != _token(f):
            raise ValueError("invalid fact")
        eid, digest = ref["event_id"], ref["sha256"]
        if identities.setdefault(eid, digest) != digest:
            raise ValueError("one event identity bound to different content")
        addr = _token(ref)
        answer = _token([f["status"], f["value"]])
        if addresses.setdefault(addr, (key, answer)) != (key, answer):
            raise ValueError("inconsistent source row")
        group = groups.setdefault(key, {})
        group.setdefault(answer, {})[addr] = ref
    return groups


def resolve(facts, requests=None):
    """Produce deterministic, scope-exact rows with no implicit arithmetic."""
    groups = _index(facts)
    keys = sorted(groups) if requests is None else _requests(requests)
    rows = []
    for key in keys:
        options = groups.get(key, {})
        alternatives = []
        for token in sorted(options):
            status, value = json.loads(token)
            refs = [dict(options[token][r]) for r in sorted(options[token])]
            alternatives.append(dict(value=value, status=status, refs=refs))
        row = dict(zip(KEY, key))
        if not alternatives:
            row.update(status="unknown", value=None, refs=[])
        elif len(alternatives) == 1:
            row.update(alternatives[0])
        else:
            row.update(
                status="conflict",
                value=None,
                alternatives=alternatives,
                refs=[dict(r) for a in alternatives for r in a["refs"]],
            )
        rows.append(row)
    return rows


def _proof(row):
    """Expand the answer into one claim per original address for direct checking."""
    claims = {}
    top_refs = row["refs"]
    conflict = row["status"] == "conflict"
    if set(row) != FIELDS | ({"refs", "alternatives"} if conflict else {"refs"}):
        raise ValueError("unexpected answer shape")
    if not isinstance(top_refs, list):
        raise ValueError("missing refs")
    if conflict and (row["value"] is not None or len(row["alternatives"]) < 2):
        raise ValueError("conflicts need at least two original alternatives")
    if not top_refs:
        if row["status"] != "unknown" or row["value"] is not None:
            raise ValueError("unsupported answer without a source")
        return {}
    versions = set()
    for part in row.get("alternatives", [row]):
        if conflict and set(part) != {"status", "value", "refs"}:
            raise ValueError("unexpected alternative")
        if not isinstance(part["refs"], list) or not part["refs"]:
            raise ValueError("uncited alternative")
        claim = _token([part["status"], part["value"]])
        if claim in versions:
            raise ValueError("duplicate alternative")
        versions.add(claim)
        for ref in part["refs"]:
            address = _token(ref)
            if address in claims:
                raise ValueError("duplicate citation")
            claims[address] = claim
    if len(top_refs) != len(claims) or {_token(r) for r in top_refs} != claims.keys():
        raise ValueError("mismatched conflict citations")
    return claims


def verify(facts, claims, requests=None):
    """Compare a candidate machine-readable answer with trusted source facts.

    Pass the original requested keys separately to check omissions and scope.
    Expands proposed answers into one assertion per source row. This path
    deliberately never calls resolve or its grouping helper. Ordering is
    irrelevant. Bare prose is intentionally unsupported.
    """
    errors = []
    try:
        expected, seen_events, seen_refs = {}, {}, {}
        for fact in facts:
            key = _key(fact)
            (ref,) = fact["refs"]
            digest, event = ref["sha256"], ref["event_id"]
            if seen_events.setdefault(event, digest) != digest:
                raise ValueError("changed source identity")
            if set(fact) != FIELDS | {"refs"}:
                raise ValueError("invalid source shape")
            if fact["status"] not in (EMPTY if fact["value"] is None else VALUES):
                raise ValueError("invalid source status")
            address = _token(ref)
            if seen_refs.setdefault(address, _token(fact)) != _token(fact):
                raise ValueError("one source ref changed")
            expected.setdefault(key, {})[address] = _token([fact["status"], fact["value"]])
        wanted = set(_requests(requests)) if requests is not None else set(expected)
        seen = set()
        for i, row in enumerate(claims):
            key = _key(row)
            if key in seen:
                errors.append(dict(row=i, reason="duplicate"))
            seen.add(key)
            if key not in wanted:
                errors.append(dict(row=i, reason="wrong_scope"))
                continue
            src = expected.get(key, {})
            actual = _proof(row)
            if actual != src:
                reason = "wrong_source" if actual.keys() != src.keys() else "wrong_result"
                errors.append(dict(row=i, reason=reason))
        if requests is not None:
            for key in sorted(wanted - seen):
                errors.append(dict(reason="missing", request=dict(zip(KEY, key))))
        if not seen:
            errors.append(dict(reason="empty"))
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        errors.append(dict(reason="invalid_input"))
    return dict(ok=not errors, errors=errors)


def verify_sources(events, claims, requests, *, columns=None):
    """Re-parse original receipts independently of any cached fact projection.

    events is an iterable of (event_id, text) for the authorized structured
    source set. An unparseable source makes the comparison incomplete.
    """
    facts, issues = [], []
    for eid, text in events:
        parsed = extract(eid, text, columns=columns, issues=issues)
        if not parsed:
            issues.append(dict(event_id=eid, reason="unreadable_source"))
        facts.extend(parsed)
    if issues or not facts:
        return dict(ok=False, errors=issues or [dict(reason="no_sources")])
    return verify(facts, claims, requests)


def _cell(v):
    text = html.escape(str(v), quote=False).replace("\r", "\\r").replace("\n", "\\n")
    return re.sub(r"[\\|*\x60\[\]~]|(?<!\w)_|_(?!\w)", lambda m: "&#%d;" % ord(m[0]), text)


def _label(ref):
    place = "#" + ref["pointer"] if "pointer" in ref else " L" + str(ref["line"])
    return f"{ref['event_id']}{place}@{ref['sha256'][:12]}"


def render(rows):
    """Render deterministic Markdown from resolved rows, without model rewriting."""
    lines = [
        "| run | version | scope | metric | unit | status | value | refs |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        for alt in row.get("alternatives", [row]):
            status = alt["status"]
            if row["status"] == "conflict":
                status = "conflict / " + status
            value = _token(alt["value"]) if alt["value"] is not None else "—"
            refs = ", ".join(_label(ref) for ref in alt["refs"]) or "—"
            cells = (*_key(row), status, value, refs)
            lines.append("| " + " | ".join(_cell(v) for v in cells) + " |")
    return "\n".join(lines)
