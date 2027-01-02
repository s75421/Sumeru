"""Opt-in 5.0 journal for typed, local Hermes turns. No prompt or output transforms."""

import atexit
import re
from datetime import datetime, timezone

from . import channels, handoff
from .client import DATA, LOG, PROFILE, Client, dump, sha

WORKER = Client("sumeru5.hermes", retry=False)
atexit.register(WORKER.close)
ENABLED = DATA / "experience5.enabled"
_BINDING = "_experience5"
_LABEL = re.compile(r"[a-zA-Z0-9_.:-]{1,128}")


def _enabled():
    return ENABLED.is_file() and not handoff.paused() and handoff._local_profile()


def _ask(scope, op, **params):
    request = dict(scope, op=op, data=str(DATA), **params)
    packet = WORKER.ask(dump(request).encode("utf8"), 0.8 if op == "append" else 2)
    if not isinstance(packet, dict):
        raise ValueError("invalid journal packet")
    if op == "append" and packet.get("status") != "ok":
        raise ValueError("append unconfirmed")
    return packet


def _append(scope, kind, text="", *, tool="", call="", status=""):
    origin = {
        "user": "turn.before_start",
        "assistant": "turn.reply_ready",
        "tool_result": "tools.finished",
    }[kind]
    event = dict(
        key=sha(dump([scope["session"], scope["turn"], kind, call])),
        kind=kind,
        turn=scope["turn"],
        at=datetime.now(timezone.utc).isoformat(),
        source="hermes://" + origin,
        phase="final_answer" if kind == "assistant" else "",
        coverage="metadata" if kind == "tool_result" else "text",
        text=text,
        tool=tool,
        call=call,
        status=status,
    )
    return _ask(scope, "append", events=[event])


def begin(record, session, sender, workspace):
    """Bind once at turn start. Never derive a shared scope from model or question text."""
    try:
        if record.get("omit") or record.get("platform") not in ("desktop", "tui"):
            return
        if not _enabled() or channels.structured(record["q"]):
            return
        turn = record["tid"]
        if not all(isinstance(v, str) and 0 < len(v) <= 256 for v in (session, turn)):
            return
        if record["q"].lstrip().split(maxsplit=1)[0].casefold() == "/private":
            return
        # A local profile is shared by its users. Without both a sender and a
        # host-supplied work selection, leave even named projects session-local.
        from . import rescue504

        shared = bool(sender and workspace)
        anchor = ["workspace", workspace] if shared else ["session", session]
        project = sha(dump([str(PROFILE), *anchor]))
        if not shared:
            project = rescue504.project_for(record, session, project)
        scope = dict(
            owner=record["owner"],
            project=project,
            session=session,
            turn=turn,
        )
        packet = _append(scope, "user", record["q"])
        snapshot = packet.get("snapshot")
        if not isinstance(snapshot, str) or not snapshot:
            raise ValueError("missing pre-turn snapshot")
        record[_BINDING] = scope, snapshot
        if not shared:
            rescue504.confirm(record, scope, snapshot)
    except Exception as exc:
        LOG.warning("Experience journal unavailable %s", type(exc).__name__)


def abandon(record):
    if record:
        record.pop(_BINDING, None)


def _bound(record):
    if not record or _BINDING not in record:
        return None
    if record.get("omit") or not _enabled():
        abandon(record)
        return None
    return record[_BINDING]


def finished(record, event):
    """Copy only the SDK's status and opaque identifiers, never arguments or output."""
    try:
        if not record or not event.turn_id or event.turn_id != record.get("tid"):
            return
        binding = _bound(record)
        if not binding:
            return
        tool, call = event.tool_name, event.tool_call_id
        if not _LABEL.fullmatch(tool or "") or not _LABEL.fullmatch(call or ""):
            return
        if tool.startswith("sumeru_"):
            return
        status = event.status if _LABEL.fullmatch(event.status or "") else "observed"
        _append(binding[0], "tool_result", tool=tool, call=call, status=status)
    except Exception as exc:
        LOG.warning("Experience tool status unavailable %s", type(exc).__name__)


def reply(record, event):
    try:
        if not event.turn_id or not record or event.turn_id != record.get("tid"):
            return
        binding = _bound(record)
        abandon(record)
        if binding and not channels.structured(event.assistant_response):
            _append(binding[0], "assistant", event.assistant_response)
    except Exception as exc:
        LOG.warning("Experience reply unavailable %s", type(exc).__name__)


def lookup(record, mode, query, sid):
    """The SDK supplies identity. A tool argument can never choose scope or snapshot."""
    try:
        binding = _bound(record)
        if not binding:
            return dump(dict(status="unavailable", detail="本輪無已啟用的本機工作經歷快照"))
        scope, snapshot = binding
        if mode == "recall" and not sid and isinstance(query, str) and query.strip():
            packet = _ask(scope, mode, query=query, at=snapshot)
        elif mode in ("trace", "episode", "tables") and sid:
            packet = _ask(scope, mode, sid=str(sid), at=snapshot)
        else:
            return dump(
                dict(
                    status="invalid",
                    detail="recall 用 query，trace、episode、tables 用 evidence_id",
                )
            )
        return dump(packet)
    except Exception as exc:
        LOG.warning("Experience lookup unavailable %s", type(exc).__name__)
        return dump(dict(status="unavailable", detail="工作經歷查詢未完成"))
