"""Project a single explicitly enrolled Codex transcript onto visible events.

No file discovery by content, transcript modification, subprocess or storage.
Commit the returned cursor together with its events. On error retain the old
cursor. A cursor from a different file must never silently restart at zero.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import stat
import uuid
from pathlib import Path

_HEADER_MAX = 262144
_NAME = re.compile(r"rollout-\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d-([0-9a-f-]{36})\.jsonl")
_TOKEN = re.compile(rb'"(?:[^"\\\x00-\x1f]++|\\.)*+"|[][{}"]')
_SPACE = re.compile(rb"[ \t\r\n]*")
_FIELD = re.compile(rb'"([A-Za-z0-9_-]+)"\s*:\s*')
_ID = re.compile(r"[-\w.:/]{1,256}")
_STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _items(raw, array=False):
    """Yield byte slices. Never deserialize unselected strings or nested data."""
    pos = _SPACE.match(raw).end()
    opening, closing = (91, 93) if array else (123, 125)
    if raw[pos] != opening:
        raise ValueError("shape")
    pos = _SPACE.match(raw, pos + 1).end()
    while raw[pos] != closing:
        name = None
        if not array:
            match = _FIELD.match(raw, pos)
            if not match:
                raise ValueError("field")
            name = match[1].decode("ascii")
            pos = match.end()
        start = pos
        if raw[pos] in (91, 123, 34):
            depth = 0
            for token in _TOKEN.finditer(raw, pos):
                mark = raw[token.start()]
                if mark == 34 and token.end() == token.start() + 1:
                    raise ValueError("string")
                if mark in (91, 123):
                    depth += 1
                elif mark in (93, 125):
                    depth -= 1
                if depth == 0:
                    pos = token.end()
                    break
            else:
                raise ValueError("unterminated")
        else:
            while raw[pos] not in b" \r\n\t,}]":
                pos += 1
            if raw[start:pos] not in (b"true", b"false", b"null"):
                float(raw[start:pos])
        yield name, raw[start:pos]
        pos = _SPACE.match(raw, pos).end()
        if raw[pos] == closing:
            break
        if raw[pos] != 44:
            raise ValueError("separator")
        pos = _SPACE.match(raw, pos + 1).end()
        if raw[pos] == closing:
            raise ValueError("trailing comma")
    if raw[pos + 1 :].strip():
        raise ValueError("trailing data")


def _obj(raw):
    obj = {}
    for key, value in _items(raw):
        if key in obj:
            raise ValueError("duplicate field")
        obj[key] = value
    return obj


def _string(obj, key, default=""):
    raw = obj.get(key, b"null")
    if raw == b"null":
        return default
    if not raw.startswith(b'"'):
        raise ValueError("string expected")
    value = json.loads(raw)
    value.encode("utf-8")
    return value


def _tag(obj, name):
    value = _string(obj, name)
    return value if _ID.fullmatch(value) else ""


def _no_links(path):
    if not path.is_absolute() or ".." in path.parts or str(path).startswith("\\\\"):
        raise ValueError("local absolute path required")
    for entry in [*reversed(path.parents), path]:
        info = entry.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("link or reparse point")
    return info


def _find(root, session):
    # Only inspect date folders derived from the requested UUID. No recursive
    # search or fallback to another project when the requested session is gone.
    sid = uuid.UUID(session)
    if str(sid) != session or sid.version != 7:
        raise ValueError("provide explicit transcript path")
    day = dt.datetime.fromtimestamp((sid.int >> 80) / 1000, dt.timezone.utc).date()
    candidates = []
    for delta in (0, -1, 1):
        directory = root / (day + dt.timedelta(days=delta)).strftime("%Y/%m/%d")
        try:
            _no_links(directory)
        except FileNotFoundError:
            continue
        candidates.extend(directory.glob("rollout-*-" + session + ".jsonl"))
    if len(candidates) != 1:
        raise ValueError("missing or ambiguous transcript")
    return candidates[0]


def _local(cwd):
    path = os.fspath(cwd).removeprefix("\\\\?\\")
    if not os.path.isabs(path) or path.startswith("\\\\"):
        raise ValueError("local cwd required")
    return os.path.normcase(os.path.normpath(path))


@contextlib.contextmanager
def _open(root, path):
    path = Path(path)
    if not path.is_relative_to(root):
        raise ValueError("outside session directory")
    match = _NAME.fullmatch(path.name)
    if not match or str(uuid.UUID(match[1])) != match[1]:
        raise ValueError("unexpected transcript name")
    before = _no_links(path)
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise ValueError("regular private file required")
    with path.open("rb") as f:
        info = os.fstat(f.fileno())
        if not os.path.samestat(before, info) or not os.path.samestat(info, _no_links(path)):
            raise ValueError("file changed during open")
        line = f.readline(_HEADER_MAX)
        if not line.endswith(b"\n"):
            raise ValueError("incomplete or oversized session header")
        try:
            header = _obj(line)
            if _string(header, "type") != "session_meta":
                raise ValueError("expected session metadata")
            meta = _obj(header["payload"])
            sid, cwd = _string(meta, "id"), _string(meta, "cwd")
            if sid != match[1] or not _local(cwd):
                raise ValueError("session mismatch")
            if (
                _string(meta, "source") not in ("vscode", "cli", "exec", "appServer", "app_server")
                or _string(meta, "thread_source", "user") != "user"
                or any(
                    meta.get(k, b"null") != b"null"
                    for k in (
                        "forked_from_id",
                        "parent_thread_id",
                        "parent_session_id",
                        "agent_role",
                    )
                )
            ):
                raise ValueError("not a direct session")
        except (KeyError, IndexError, ValueError):
            raise ValueError("unsupported session metadata") from None
        identity = _digest(f"{info.st_dev}:{info.st_ino}:{path}:".encode() + line)
        yield f, sid, cwd, identity, len(line)


def identify(root, path):
    with _open(root, path) as (_, sid, cwd, _, _):
        return sid, cwd


def _guard(f, offset):
    f.seek(max(0, offset - 128))
    piece = f.read(min(128, offset))
    if len(piece) != min(128, offset):
        raise ValueError("truncated")
    return _digest(piece), piece.endswith(b"\n")


def _cursor(f, identity, offset):
    guard, whole = _guard(f, offset)
    return dict(
        file=identity,
        offset=offset,
        guard=guard,
        turn="",
        calls={},
        pairs=[],
        ids=[],
        skip="" if whole else "boundary",
        skip_from=offset,
    )


def enroll(root, path):
    """Choose the file's current end as the lower bound for future capture."""
    with _open(root, path) as (f, sid, cwd, identity, _):
        return sid, cwd, _cursor(f, identity, os.fstat(f.fileno()).st_size)


def _body(payload, meta, kind):
    provenance = []
    if "content_item_metadata" in meta and meta["content_item_metadata"] != b"null":
        for _, item in _items(meta["content_item_metadata"], True):
            if item == b"null":
                provenance.append("")
                continue
            source = _obj(item).get("provenance", b"null")
            provenance.append("" if source == b"null" else _string(_obj(source), "type"))
    expected = "input_text" if kind == "user" else "output_text"
    chunks, partial = [], False
    for i, (_, item) in enumerate(_items(payload["content"], True)):
        part = _obj(item)
        if _string(part, "type") != expected:
            partial = True
            continue
        if kind == "user" and (i >= len(provenance) or provenance[i] != "user"):
            partial = True
            continue
        if (
            kind == "assistant"
            and i < len(provenance)
            and provenance[i] not in ("", "assistant", "model")
        ):
            partial = True
            continue
        chunks.append(_string(part, "text"))
    return "".join(chunks), "text_parts" if partial else "text"


def _visible(kind, payload, row_meta, meta):
    """Reject replay and synthetic provenance even on legacy event feeds."""
    if _string(payload, "phase") not in ("", "commentary", "final_answer"):
        return False
    if _string(payload, "channel") not in ("", "commentary", "final"):
        return False
    if _string(payload, "recipient") not in ("", "all", "user"):
        return False
    allowed = {"user"} if kind == "user" else {"assistant", "model"}
    for obj in (payload, row_meta, meta):
        if any(obj.get(k) == b"true" for k in ("replay", "is_replay", "synthetic")):
            return False
        for k in ("source", "provenance", "role"):
            raw = obj.get(k, b"null")
            if raw == b"null":
                continue
            source = _string(_obj(raw), "type") if raw.startswith(b"{") else _string(obj, k)
            if source not in allowed:
                return False
    return True


def _project(raw, c, include_output, cwd):
    """Project actual conversation turns, never instructions or tool arguments."""
    obj = _obj(raw)
    origin = _string(obj, "type")
    if origin == "session_meta":
        raise RuntimeError("unexpected second session")
    if origin == "turn_context":
        p = _obj(obj["payload"])
        if "cwd" in p and _local(_string(p, "cwd")) != _local(cwd):
            raise RuntimeError("different working directory")
        turn = _tag(p, "turn_id") or c["turn"]
        if turn != c["turn"]:
            c.update(turn=turn, pairs=[], ids=[], calls={})
        return
    if origin not in ("event_msg", "response_item"):
        return
    p = _obj(obj["payload"])
    typ = _tag(p, "type")
    meta = _obj(p.get("internal_chat_message_metadata_passthrough", b"{}"))
    turn = _tag(meta, "turn_id") or _tag(p, "turn_id") or c["turn"]
    if origin == "event_msg" and typ == "task_started":
        c.update(turn=turn, pairs=[], ids=[], calls={})
        return
    if origin == "event_msg" and typ in ("task_complete", "turn_aborted"):
        c.update(turn="", pairs=[], ids=[], calls={})
        return
    ts = _string(obj, "timestamp")
    event = dict(
        turn=turn,
        at=ts if _STAMP.fullmatch(ts) else "",
        text="",
        phase="",
        tool="",
        call="",
        status="",
        coverage="text",
    )
    if origin == "event_msg" and typ in ("user_message", "agent_message"):
        role = "user" if typ == "user_message" else "assistant"
        if not _visible(role, p, _obj(obj.get("metadata", b"{}")), meta):
            return
        event.update(kind=role, text=_string(p, "message"), phase=_tag(p, "phase"))
        if any(p.get(k, b"null") not in (b"null", b"[]") for k in ("images", "local_images")):
            event["coverage"] = "text_parts"
    elif origin == "response_item" and typ == "message":
        role, phase = _string(p, "role"), _string(p, "phase")
        row_meta = _obj(obj.get("metadata", b"{}"))
        if role not in ("user", "assistant") or not _visible(role, p, row_meta, meta):
            return
        if role == "user" and "content_item_metadata" not in meta:
            # Legacy deployments provide event_msg.user_message. A response
            # item role alone is not proof: injected context can have role=user.
            return
        retained = _obj(row_meta.get("retained_source", b"{}"))
        if retained:
            rid = _obj(retained["id"])
            if _tag(rid, "turn_id") != turn or _tag(rid, "role") != role:
                return
            if c["turn"] and turn and c["turn"] != turn:
                return
        text, coverage = _body(p, meta, role)
        if retained.get("complete") == b"false":
            coverage = "visible_text"
        event.update(kind=role, text=text, phase=phase, coverage=coverage)
    elif origin == "response_item" and typ in (
        "function_call",
        "custom_tool_call",
        "web_search_call",
    ):
        call = _tag(p, "call_id") or _tag(p, "id")
        tool = ".".join(filter(None, (_tag(p, "namespace"), _tag(p, "name")))) or typ
        if call and typ != "web_search_call":
            c["calls"][call] = tool
            if len(c["calls"]) > 128:
                del c["calls"][next(iter(c["calls"]))]
        event.update(
            kind="tool_call", tool=tool, call=call, status="requested", coverage="metadata"
        )
    elif origin == "response_item" and typ in ("function_call_output", "custom_tool_call_output"):
        call = _tag(p, "call_id")
        event.update(
            kind="tool_result",
            tool=c["calls"].pop(call, ""),
            call=call,
            status=_tag(p, "status") or "observed",
            coverage="metadata",
        )
        if include_output is True and p.get("output", b"").startswith(b'"'):
            event.update(text=_string(p, "output"), coverage="visible_output")
        elif include_output is True and p.get("output", b"").startswith(b"["):
            parts = [_obj(part) for _, part in _items(p["output"], True)]
            event.update(
                text="".join(
                    _string(part, "text")
                    for part in parts
                    if _tag(part, "type") in ("input_text", "text", "output_text")
                ),
                coverage="visible_output_parts",
            )
    else:
        return
    if event["kind"] in ("user", "assistant"):
        if not event["text"]:
            return
        mid = _tag(p, "id")
        if mid:
            key = _digest(json.dumps([origin, mid, event["text"]]).encode())
            if key in c.get("ids", []):
                return
        # A late observer can miss task_started or turn_context. A visible
        # direct user event can establish the next turn, unlike an old replay.
        if turn and c["turn"] and turn != c["turn"] and event["kind"] == "user":
            c.update(turn=turn, pairs=[], ids=[], calls={})
        if mid:
            c["ids"] = c.get("ids", [])[-63:] + [key]
        # Duplicate representations are paired one-to-one. Repeated messages
        # from the same stream remain distinct even when their text is equal.
        sig = _digest(json.dumps([event["kind"], event["text"]]).encode())
        mirror = ["response_item" if origin == "event_msg" else "event_msg", sig]
        if mirror in c["pairs"]:
            c["pairs"].remove(mirror)
            return
        c["pairs"] = c["pairs"][-31:] + [[origin, sig]]
    if turn and not c["turn"]:
        c["turn"] = turn
    return event


def read_batch(
    root,
    path,
    session,
    cwd,
    cursor=None,
    *,
    max_bytes=524288,
    max_events=128,
    tool_output=False,
    tail=False,
    start_offset=None,
):
    """Return events, next cursor and stats from one bounded incremental pass."""
    if not 1 <= max_bytes <= 4194304 or not 1 <= max_events <= 8192:
        raise ValueError("invalid batch budget")
    if sum([cursor is not None, tail, start_offset is not None]) > 1:
        raise ValueError("choose cursor, tail or starting offset")
    path = _find(Path(root), session) if path is None else Path(path)
    if not path.name.endswith("-" + session + ".jsonl"):
        raise ValueError("session mismatch")
    with _open(root, path) as (f, sid, actual, identity, header):
        if sid != session or _local(actual) != _local(cwd):
            raise ValueError("session or cwd mismatch")
        size = os.fstat(f.fileno()).st_size
        if cursor is None:
            start = size if tail else (start_offset or header)
            if not header <= start <= size:
                raise ValueError("invalid starting offset")
            c = _cursor(f, identity, start)
        else:
            c = dict(cursor, calls=dict(cursor["calls"]), pairs=list(cursor["pairs"]))
            start = c["offset"]
            if (
                c["file"] != identity
                or not header <= start <= size
                or _guard(f, start)[0] != c["guard"]
            ):
                raise ValueError("transcript rotated or truncated")
        f.seek(start)
        block = f.read(min(size - start, max_bytes))
        pos, events, gaps, waiting = 0, [], 0, False
        while pos < len(block) and len(events) < max_events:
            end = block.find(b"\n", pos)
            if end == -1:
                if c["skip"] or pos == 0 and len(block) == max_bytes:
                    if not c["skip"]:
                        c["skip_from"] = start + pos
                    c["skip"] = c["skip"] or "oversized"
                    pos = len(block)
                else:
                    waiting = size == start + len(block)
                break
            begin = c["skip_from"] if c["skip"] else start + pos
            raw = block[pos:end]
            pos = end + 1
            gap, c["skip"] = c["skip"], ""
            if not gap:
                try:
                    event = _project(raw, c, tool_output, actual)
                except (ValueError, IndexError, KeyError, UnicodeError, RecursionError):
                    gap = "unreadable_record"
                except RuntimeError:
                    raise ValueError("session changed") from None
            if gap:
                gaps += 1
                event = dict(
                    kind="gap",
                    text="",
                    status=gap,
                    coverage="gap",
                    at="",
                    tool="",
                    call="",
                    phase="",
                    turn=c["turn"],
                )
            if event:
                source = f"codex://{sid}/{begin}-{start + pos}"
                event.update(source=source, key=_digest(source.encode()))
                events.append(event)
        c["offset"] = start + pos
        if os.fstat(f.fileno()).st_size < size or _guard(f, start)[0] != c["guard"]:
            raise ValueError("transcript changed during read")
        c["guard"] = _guard(f, c["offset"])[0]
        return (
            events,
            c,
            dict(
                bytes=len(block),
                events=len(events),
                gaps=gaps,
                pending=size - c["offset"],
                skipped_fragment=bool(c["skip"]),
                waiting_for_newline=waiting,
            ),
        )
