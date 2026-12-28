"""Passive per-turn skill evidence. No request edits, retries, tool calls or disk writes.

A native catalogue, completed skill_view, a matching tool result in the outbound
snapshot and a response to that attempt are four different observations. None
certifies that a model used the skill or completed the user's work.
"""

import hashlib
import json
import threading

_LOCK = threading.RLock()
_KEY = "_skill_receipts"
_LIMIT = 16
_MAX_TEXT = 128 * 1024
_MAX_SCAN = 96


def _digest(value):
    return hashlib.sha256(value.encode("utf8")).digest()


def _label(value):
    return (
        isinstance(value, str)
        and 0 < len(value) <= 256
        and value.isprintable()
        and value.strip() == value
    )


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _obj(value, limit=_MAX_TEXT):
    if isinstance(value, str) and len(value) <= limit:
        value = json.loads(value, object_pairs_hook=_unique)
    return value if type(value) is dict else {}


def _body(payload, name):
    body = payload.get("content")
    if (
        payload.get("success") is True
        and payload.get("name") == name
        and not any(
            payload.get(k) for k in ("error", "truncated", "file", "file_path", "setup_needed")
        )
        and payload.get("status") != "unchanged"
        and type(body) is str
        and len(body) <= _MAX_TEXT
        and body.strip()
    ):
        return _digest(body)


def finished(
    record,
    *,
    session_id="",
    turn_id="",
    tool_call_id="",
    tool_name="",
    args=None,
    result=None,
    status="",
    **kw,
):
    """Call only from Hermes tools.finished. A name in user text cannot open a receipt."""
    if tool_name not in ("skills_list", "skill_view") or not record or record.get("omit"):
        return
    try:
        if not _label(session_id) or not _label(turn_id) or record.get("tid") != turn_id:
            return
        if tool_name == "skills_list":
            payload = _obj(result, 256 * 1024)
            rows = payload.get("skills")
            if (
                status != "ok"
                or payload.get("success") is not True
                or payload.get("error")
                or type(rows) is not list
                or len(rows) > 1024
            ):
                return
            names = frozenset(
                _digest(r["name"]) for r in rows if type(r) is dict and _label(r.get("name"))
            )
            with _LOCK:
                record.setdefault(_KEY, {})["listed"] = names
            return
        if type(args) is not dict or args.get("file_path") or not _label(args.get("name")):
            return
        name = args["name"]
        data = _obj(result) if status == "ok" else {}
        body = _body(data, name)
        if body:
            state = "read"
        elif status != "ok" or data.get("error") or data.get("success") is False:
            state = "failed"
        elif data.get("status") == "unchanged" and data.get("name") == name:
            state = "cached_reference"
        else:
            state = "unverified"
        with _LOCK:
            receipt = record.setdefault(_KEY, {})
            views = receipt.setdefault("views", {})
            # Repeated IDs or overflowing the observation budget cannot confer new evidence.
            if not _label(tool_call_id):
                receipt["unlinked"] = True
                return
            if tool_call_id in views:
                views[tool_call_id]["ambiguous"] = True
                return
            if len(views) >= _LIMIT:
                receipt["overflow"] = True
                return
            views[tool_call_id] = dict(
                session=session_id, turn=turn_id, body=body, state=state, name=name
            )
    except Exception:
        return


def _matching(messages, views):
    """Require one real assistant call followed by its exact returned skill within this user turn."""
    if type(messages) is not list:
        return set()
    start = max(0, len(messages) - _MAX_SCAN)
    idx = next(
        (
            i
            for i in range(len(messages) - 1, start - 1, -1)
            if type(messages[i]) is dict and messages[i].get("role") == "user"
        ),
        None,
    )
    if idx is None:
        return set()
    seen = set()
    result_ids = set()
    matched = set()
    budget = 4 * _MAX_TEXT
    for msg in messages[idx + 1 :]:
        if type(msg) is not dict:
            return set()
        if msg.get("role") == "assistant":
            calls = msg.get("tool_calls") or []
            if type(calls) is not list or len(calls) > 64:
                return set()
            for call in calls:
                if type(call) is not dict:
                    return set()
                cid = call.get("id")
                if cid not in views:
                    continue
                if cid in seen:
                    return set()
                fn = call.get("function")
                if type(fn) is not dict or fn.get("name") != "skill_view":
                    return set()
                args = _obj(fn.get("arguments"), 4096)
                if args.get("name") != views[cid]["name"] or args.get("file_path"):
                    return set()
                seen.add(cid)
        elif msg.get("role") == "tool":
            cid = msg.get("tool_call_id")
            if cid not in views:
                continue
            if cid not in seen or cid in result_ids or msg.get("name") not in (None, "skill_view"):
                return set()
            result_ids.add(cid)
            raw = msg.get("content")
            if type(raw) is not str or len(raw) > _MAX_TEXT:
                continue
            budget -= len(raw)
            if budget < 0:
                return set()
            if _body(_obj(raw), views[cid]["name"]) == views[cid]["body"]:
                matched.add(cid)
    return matched


def _observe(record, event, completed):
    if not record or record.get("omit") or _KEY not in record:
        return
    ident = event.api_request_id
    if not _label(ident) or not event.turn_id or event.turn_id != record.get("tid"):
        return
    with _LOCK:
        receipt = record[_KEY]
        views = {
            k: v
            for k, v in receipt.get("views", {}).items()
            if v["body"]
            and not v.get("ambiguous")
            and (v["session"], v["turn"]) == (event.session_id, event.turn_id)
        }
        if not views:
            return
        if completed:
            for cid in receipt.pop("attempts", {}).get(ident, ()):
                if cid in views:
                    views[cid]["answered"] = True
            return
        # Hermes performs physical retries sequentially. A retry supersedes the pending attempt.
        receipt.pop("attempts", None)
    ids = _matching(event.request_messages, views)
    if ids:
        with _LOCK:
            receipt["attempts"] = {ident: ids}
            for cid in ids:
                views[cid]["visible"] = True


def _event(event, completed):
    try:
        if not event.session_id or not event.turn_id:
            return
        from .hooks import turn

        record = turn(session_id=event.session_id, turn_id=event.turn_id)
        if not record or _KEY not in record or record.get("omit"):
            return
        from .handoff import paused

        if not paused():
            _observe(record, event, completed)
    except Exception:
        return


def attach(plugin):
    from hermes_sdk import model

    @plugin.on(model.request.started)
    def started(ctx, event):
        _event(event, False)

    @plugin.on(model.request.finished)
    def received(ctx, event):
        _event(event, True)


def summary(record):
    """Detached metadata only, suitable for the existing last_audit channel."""
    if not record or record.get("omit") or _KEY not in record:
        return {}
    with _LOCK:
        receipt = record[_KEY]
        listed = receipt.get("listed")
        results = []
        for v in receipt.get("views", {}).values():
            seen = bool(v.get("visible")) and not v.get("ambiguous")
            results.append(
                {
                    "name": v["name"],
                    "catalogued": True if listed and _digest(v["name"]) in listed else None,
                    "view": "unverified" if v.get("ambiguous") else v["state"],
                    "request_snapshot": "visible" if seen else "unverified",
                    "response": "observed" if seen and v.get("answered") else "unverified",
                }
            )
        return {
            "catalog_count": len(listed) if listed is not None else None,
            "views": results,
            "incomplete": bool(receipt.get("overflow") or receipt.get("unlinked")),
            "task_acceptance": "independent",
        }
