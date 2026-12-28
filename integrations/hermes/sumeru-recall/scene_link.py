"""A single completed user-named local read may inform the next turn, never another owner."""

import json
import os
import re
import threading
import time
from collections import OrderedDict

from . import scene
from .client import DATA, dump
from .watch import capture

_pending = OrderedDict()
_consumed = OrderedDict()
_lock = threading.RLock()
_MAX_AGE = 120


def _paused():
    return (DATA / "passive-paused").exists() or (DATA / "context-paused").exists()


def enabled(rec):
    return rec.get("platform") in ("desktop", "tui") and not rec.get("watch") and not _paused()


def named(q, path):
    if type(path) is not str or not path or len(path) > 2048:
        return False
    if len(q) > 4096:
        return False
    text = q.replace("/", "\\").casefold()
    normalized = path.replace("/", "\\").casefold()
    split = text.split(normalized)
    if len(split) != 2 or re.search(r"[a-z]:\\|\\\\", "".join(split)):
        return False
    before, after = split
    return (not before or not re.match(r"[a-z0-9_.\\]", before[-1])) and (
        not after
        or after[0].isspace()
        or after[0] in "'\"。！？，；、,;!?()[]{}「」【】）〉》"
        or after == "."
    )


def drop(session, turn_id=None):
    with _lock:
        previous = _pending.get(session)
        if previous and (turn_id is None or previous[2] == turn_id):
            _pending.pop(session, None)


def _same(meta, other):
    # A pathname alone cannot identify a replacement file. stamp carries
    # device, file identity, size, and modification time. version covers bytes.
    return (
        meta["workspace"] == other["workspace"]
        and meta["version"] == other["version"]
        and meta["stamp"] == other["stamp"]
    )


def rebind(old_session_id, session_id, *, linked):
    """Move, never duplicate, a pending read after committed Hermes compaction.

    No file read or lease extension on compaction. The receiving turn still has
    to prove owner, age, document identity, contents, and a unique target.
    """
    old = old_session_id or session_id
    valid = bool(session_id and linked is True and not _paused())
    with _lock:
        entry = _pending.pop(old, None)
        if not valid:
            _pending.pop(session_id, None)
            return
        if not entry or not 0 <= time.monotonic() - entry[0] <= _MAX_AGE:
            return
        if entry[3].get("taking"):
            return
        dest = _pending.get(session_id)
        if dest and 0 <= time.monotonic() - dest[0] <= _MAX_AGE:
            # Two active workspaces must not silently merge on a route change.
            if entry[1:3] != dest[1:3] or not _same(entry[3], dest[3]):
                _pending.pop(session_id, None)
            return
        _pending[session_id] = entry


def finished(rec, *, session_id="", tool_name="", args=None, result=None, status="", **kw):
    if not session_id or not rec or rec.get("abandoned"):
        return
    path = args.get("path") if type(args) is dict else None
    # Tool order does not identify the active document. Secondary references,
    # observations and skill receipts cannot nominate a table or extend age.
    # Unknown side effects are checked against disk at use, not inferred from
    # tool text. A native editor call explicitly ends this observation.
    table = type(path) is str and os.path.splitext(path)[1].lower() in scene.FORMAT
    bound = rec.get("scene")
    writing = tool_name in ("write_file", "patch")
    if bound and (
        writing
        or rec.get("omit")
        or (table and os.path.normcase(path) != os.path.normcase(bound["path"]))
    ):
        rec["scene_invalid"] = True
    if tool_name != "read_file" or not table:
        with _lock:
            prev = _pending.get(session_id)
        if not prev:
            return
        if (
            rec.get("omit")
            or prev[1:3] != (rec.get("owner"), rec.get("tid"))
            or writing
            or (table and not named(rec["q"], path))
            or not enabled(rec)
        ):
            with _lock:
                if _pending.get(session_id) is prev:
                    _pending.pop(session_id, None)
        return
    if bound and (status != "ok" or not scene.current(bound)):
        rec["scene_invalid"] = True
    meta = None
    if (
        not rec.get("omit")
        and rec.get("can_select")
        and enabled(rec)
        and (rec.get("scope") or {}).get("project") in (None, "", "一般")
        and named(rec["q"], path)
    ):
        meta = scene.observe_read(tool_name, args, result, status)
    with _lock:
        if rec.get("abandoned"):
            return
        prev = _pending.get(session_id)
        if prev and meta and prev[1:3] == (rec["owner"], rec["tid"]) and _same(prev[3], meta):
            # Duplicate completions may arrive after the user has clicked.
            # Retain the original read time, including across compaction.
            return
        if prev or not meta:
            _pending.pop(session_id, None)
            rec["multiple_reads"] = True
        if meta and not rec.get("multiple_reads"):
            meta["read_at"] = time.time()
            _pending[session_id] = (time.monotonic(), rec["owner"], rec["tid"], meta)
            while len(_pending) > 96:
                _pending.popitem(last=False)


def resolve(meta, q, session, *, follow=False):
    cell = None
    key = 0
    signal = DATA / "hermes-cell.json"
    try:
        with signal.open("rb") as f:
            point = json.loads(f.read(1025))
        if point.get("path_id") == meta["workspace"] and 0 <= time.time() - point["at"] <= _MAX_AGE:
            if meta["version"] != point["version"]:
                return
            ticket = (point["owner"], point["at"])
            if type(ticket[0]) is not str or type(ticket[1]) not in (int, float):
                return
            if follow and point["at"] < meta["read_at"]:
                return
            with _lock:
                if ticket in _consumed:
                    return
                _consumed[ticket] = True
                while len(_consumed) > 256:
                    _consumed.popitem(last=False)
                if any(
                    sid != session and _same(now[3], meta) and time.monotonic() - now[0] <= _MAX_AGE
                    for sid, now in _pending.items()
                ):
                    return
            key = point["key"]
            cell = scene.coordinates(
                meta["path"], meta["version"], point["row"], key, point["column"]
            )
            if not cell:
                return
    except FileNotFoundError:
        pass
    except (ValueError, OSError, TypeError, KeyError, AttributeError, RecursionError):
        return
    item = scene.resume(meta, question=q, selection=cell, key_idx=key)
    if not item:
        return
    if follow:
        # A stale table's sole blank alone cannot direct a later conversation.
        text = scene._without_path(q, meta["path"]).casefold()
        if any(x in text for x in (":\\", ":/", ".csv", ".tsv", ".json")):
            return
        if not cell and not any(x.casefold() in text for x in item["work_point"]):
            return
    return item


def take(session, rec, allow):
    # Keep the association visible while resolving a desktop click, including
    # to competing sessions. No lock is held during filesystem reads.
    with _lock:
        prev = _pending.get(session)
        if not prev or prev[3].get("taking"):
            return
        prev[3]["taking"] = True
    try:
        ts, owner, turn, meta = prev
        if (
            not allow
            or rec["owner"] != owner
            or rec["tid"] == turn
            or not 0 <= time.monotonic() - ts <= _MAX_AGE
            or not enabled(rec)
        ):
            return
        item = resolve(meta, rec["q"], session, follow=True)
        with _lock:
            if _pending.get(session) is not prev:
                return
        if not item:
            rec["unbound_sheet"] = meta["path"]
        return item
    finally:
        with _lock:
            if _pending.get(session) is prev:
                _pending.pop(session, None)


def hints(item):
    return dict(
        work_point=item["work_point"],
        fields=item["fields"],
        objects=item["objects"],
        verified_path=item["path"],
    )


def bind(rec, item):
    before, _, key = capture(lambda: scene.projection(item, exact=True), item["key"])
    pos = tuple(item["work_point"])
    rec["scene"] = item
    rec["original_sheet"] = item["path"], pos, before, key
    return (
        "本輪工作位置（編號、欄位） "
        + dump(list(pos))
        + "。這只是位置。若本輪要填，先核對原話是否確定這一格的值。有值就用工具寫，成功才回報。缺值或已撤回就直接回覆，回覆字樣不是欄值。"
    )


def view(rec, session, tid, path, result, run, native_args=None):
    if (
        rec.get("multiple_reads")
        or rec.get("scene_invalid")
        or not enabled(rec)
        or not named(rec["q"], path)
    ):
        return
    meta = scene.observe_read("read_file", native_args or {"path": path}, result, "ok")
    if not meta:
        return
    item = resolve(meta, rec["q"], session)
    if not item:
        return
    note = bind(rec, item)
    request = dict(
        session=session,
        turn=tid,
        text=scene._without_path(rec["q"], path),
        focus=item["focus"],
        **hints(item),
    )
    packet = run(dict(owner=rec["owner"], work_view=request))
    if packet.get("kind") == "work" and packet.get("context") and scene.current(item):
        rec["selection"] = packet["refs"]
        rec["scene_evidence"] = packet["context"]
        return packet["context"] + "\n" + note
