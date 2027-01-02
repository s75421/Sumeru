"""Hermes observation gaps. Never replay tools or save argument/result bodies here."""

import collections
import re
import sqlite3
import threading
import time
from contextlib import closing

from . import passive506
from .client import DATA, LOG, dump, sha

_LOCK = threading.RLock()
_PENDING = collections.OrderedDict()
_COUNTS = collections.Counter()
_IDS = ("job_id", "ticket", "task_id", "run_id", "batch_id")
_TYPES = {
    "terminal": "process",
    "process_manage": "process",
    "delegate_task": "child",
    "async_delegation": "child",
    "task_handoff": "handoff",
    "read_file": "file",
    "write_file": "file",
    "patch": "file",
}
_FIELDS = {
    "process": ("session_id", "yielded_session_id"),
    "child": ("subagent_id", "child_subagent_id", "child_id"),
    "handoff": ("id",),
    "file": (),
}
_KEY = re.compile(r"[\w.:-]{1,180}")
_LIMIT = 128


def count(reason, amount=1):
    with _LOCK:
        _COUNTS[reason] += amount
        n = _COUNTS[reason]
    # Do not leak parameters or flood the host log.
    if not (n & (n - 1)):
        LOG.warning("Sumeru receipt coverage %s (%d)", reason, n)


def _id(value):
    if type(value) is int and value.bit_length() <= 512:
        value = str(value)
    if type(value) is str and len(value) <= 256:
        value = value.strip()
    return value if type(value) is str and _KEY.fullmatch(value) else ""


def ref(args, tool=""):
    if type(args) is dict:
        kind = _TYPES.get(tool, "job")
        key = next((v for k in _FIELDS.get(kind, _IDS) if (v := _id(args.get(k)))), "")
        return key
    return ""


def _skip(rec):
    return (
        not rec
        or rec.get("omit")
        or rec.get("private")
        or rec.get("_collision")
        or re.match(r"(?i)^\s*/private(?:\s|$)", rec.get("q") or "")
        or (DATA / "passive-paused").exists()
    )


def _capture(rec, event, op):
    if not rec or rec.get("_coverage_stopped"):
        return
    if _skip(rec):
        with _LOCK:
            rec.pop("_calls506", None)
            rec.pop("_open_receipts", None)
            rec["_coverage_stopped"] = True
        return
    tool = event.tool_name
    if type(tool) is not str or not tool or tool.startswith("sumeru_"):
        return
    tid, session = event.turn_id, event.session_id
    task = getattr(event, "task_id", None)
    if (
        not tid
        or tid != rec.get("tid")
        or not session
        or rec.get("_interrupted")
        or (task and rec.get("task") and task != rec["task"])
    ):
        return
    request = getattr(event, "api_request_id", None) or ""
    call = event.tool_call_id or ""
    if type(request) is not str or len(request) > 512:
        count("unbound_identifier")
        request = ""
    if not all(type(k) is str and len(k) <= 512 for k in (call, tool, session)):
        count("unbound_identifier")
        return
    args = getattr(event, "args", None)
    item = ref(args, tool)
    sig = passive506.fingerprint(args)
    # A large JSON body can still have an explicit, stable work reference.
    # Keep that comparison independent from generic call correlation.
    key = request, call
    issue = False
    with _LOCK:
        if rec.get("_coverage_stopped"):
            return
        state = rec.get("_calls506")
        if state is None:
            project = (rec.get("scope") or {}).get("project")
            state = rec["_calls506"] = (
                session,
                rec.get("owner"),
                project,
                passive506.Watch(_LIMIT),
            )
        sid, owner, project, watch = state
        if (
            sid != session
            or owner != rec.get("owner")
            or project != (rec.get("scope") or {}).get("project")
        ):
            # A compaction alias or scope transition is not proof of a missing reply.
            rec.pop("_calls506", None)
            rec.pop("_open_receipts", None)
            rec["_coverage_stopped"] = True
            count("coverage_binding_changed")
            return
        active = rec.setdefault("_open_receipts", {})
        prior = active.get(key)
        outcome = watch.step((op, request or -1, call or -1, tool, sig))
        if op == "return" and call:
            # The named-object budget is independent of the generic call budget.
            if not request:
                ambiguous = [k for k in active if k[1] == call and k[0]]
            elif ("", call) in active:
                ambiguous = [("", call)]
            else:
                ambiguous = []
            for k in ambiguous:
                active.pop(k, None)
        if prior and outcome != "ambiguous" and (tool != prior[0] or (item and item != prior[1])):
            # Do not infer a missing object outcome from inconsistent references.
            active.pop(key, None)
            count("object_conflict")
        elif prior:
            active.pop(key, None)
        elif op == "start" and item and call and outcome in ("open", "partial"):
            if len(active) < _LIMIT:
                active[key] = (tool, item, session, time.time())
            else:
                count("object_capacity")
        elif op == "return" and not call:
            issue = True
    if not call and op == "start":
        count("missing_call")
    if issue:
        ids = args if item else getattr(event, "result", None)
        failed(rec, session, tid, tool, "", ids, "missing_call")


def started(rec, event):
    try:
        _capture(rec, event, "start")
    except Exception:
        count("diagnostic_start_error")


def returned(rec, event):
    try:
        _capture(rec, event, "return")
    except Exception:
        count("diagnostic_return_error")


def finish_turn(rec):
    if not rec:
        return
    with _LOCK:
        state = rec.pop("_calls506", None)
        items = rec.pop("_open_receipts", {})
        rec["_coverage_stopped"] = True
    if _skip(rec):
        return
    report = None
    if state:
        sid, owner, project, watch = state
        if owner != rec.get("owner") or project != (rec.get("scope") or {}).get("project"):
            return
        try:
            report = watch.report()
            if report:
                for reason, n in report["counts"].items():
                    # Existing ledger path also counts named missing objects.
                    if reason == "missing_return":
                        n -= len(items)
                    if reason != "missing_call" and n > 0:
                        count(reason, n)
                if not rec.get("no_cross"):
                    passive506.submit(DATA, owner, sid, project, report, count)
        except Exception:
            count("diagnostic_finish_error")
    for (request, call), (tool, item, session, started_at) in items.items():
        failed(
            rec,
            session,
            rec["tid"],
            tool,
            call,
            {},
            "missing_return",
            immediate=False,
            item=item,
            at=started_at,
            request=request,
        )
    if items:
        flush(rec.get("owner"))
    return report


def failed(
    rec, session, tid, tool, call, args, reason, *, immediate=True, item="", at=None, request=""
):
    """A failure of the memory path says nothing about the work's actual outcome."""
    if _skip(rec):
        return
    owner = rec.get("owner", "")
    item = item or ref(args, tool)
    count(reason)
    if not (
        session
        and tid == rec.get("tid")
        and item
        and _id(tool)
        and re.fullmatch("[a-z0-9_-]{1,20}-[0-9a-f]{24}", owner)
    ):
        return
    project = (rec.get("scope") or {}).get("project") or "一般"
    if type(project) is not str or len(project) > 512:
        count("unbound_gap")
        return
    # Carry the originating project across retries. Keep 5.0.5 general keys.
    identity = [owner, session, tid, tool, call, item, reason] + ([request] if request else [])
    if project != "一般":
        identity.append({"project": project})
    key = sha(dump(identity))
    gap = (
        owner,
        sha(session),
        tid,
        tool,
        item,
        reason,
        at or time.time(),
        time.monotonic(),
        project,
    )
    with _LOCK:
        _PENDING.setdefault(key, gap)
        if len(_PENDING) > _LIMIT:
            _PENDING.popitem(last=False)
            count("fallback_capacity")
    if immediate:
        flush(owner)


def flush(owner):
    """On failure only. Use existing, visible turn bindings. Never create an owner or DB."""
    with _LOCK:
        batch = [(k, g) for k, g in _PENDING.items() if g[0] == owner]
    if not batch or (DATA / "passive-paused").exists():
        return
    try:
        route = DATA / "compression37.sqlite3"
        path = DATA / "passive" / (owner + ".sqlite3")
        with (
            closing(
                sqlite3.connect(route.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.01)
            ) as aux,
            closing(
                sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=0.01)
            ) as c,
            c,
        ):
            retained = set()
            c.execute("begin")
            for key, entry in batch:
                _, sid, tid, tool, item, reason, at, queued = entry[:8]
                expected = entry[8] if len(entry) > 8 else "一般"
                link = aux.execute("select root from path where sid=?", (sid,)).fetchone()
                root = link[0] if link else None
                turns = (
                    root
                    and c.execute(
                        "select project from agent37 where root=? and tid=? and kind='user' limit 2",
                        (root, tid),
                    ).fetchall()
                )
                if not turns:
                    if time.monotonic() - queued < 120:
                        retained.add(key)
                    else:
                        count("unbound_gap")
                    continue
                # Match active_row semantics. Ignore deleted turns and unverifiable owners.
                scopes = c.execute(
                    "select project,json_extract(body,'$.sid'),json_extract(body,'$.project') "
                    "from agent37 where root=? and tid=? and kind='scope' limit 2",
                    (root, tid),
                ).fetchall()
                scope = scopes[0] if scopes else None
                # Legacy user rows can be blank until scope resolution. Every
                # explicit project must agree, including the scope payload.
                explicit = {
                    x
                    for x in (turns[0][0], scope and scope[0], scope and scope[2])
                    if x is not None and x != ""
                }
                if len(turns) != 1 or len(scopes) > 1 or (explicit or {"一般"}) != {expected}:
                    count("gap_project_mismatch")
                    continue
                if scope and scope[1]:
                    visible = c.execute(
                        "select active from visibility where sid=? order by tx desc limit 1",
                        (scope[1],),
                    ).fetchone()
                    if not visible or not visible[0]:
                        continue
                project = expected
                row = dict(
                    ref=item,
                    tool=tool,
                    kind=_TYPES.get(tool, "job"),
                    state="unknown",
                    label="回條缺口，結果待查",
                    action="observe",
                    acceptance="unknown",
                    error="incomplete_receipt",
                    gap=reason,
                )
                body = dump(dict(rows=[row], tool=tool, call="gap:" + key, sha="", gap=reason))
                c.execute(
                    "insert or ignore into agent37(root,at,tid,kind,body,model,project,ev) "
                    "values(?,?,?,'jobs',?,'',?,?)",
                    (root, at, tid, body, project, key),
                )
        with _LOCK:
            for key, _ in batch:
                if key not in retained:
                    _PENDING.pop(key, None)
    except (OSError, sqlite3.Error):
        count("ledger_unavailable")


def pending(owner, session, rows):
    with _LOCK:
        if not _PENDING:
            return False
        key = sha(session)
        for g in _PENDING.values():
            if g[0] != owner or g[1] != key:
                continue
            kind = _TYPES.get(g[3], "job")
            expected = g[8] if len(g) > 8 else "一般"
            if any(
                r.get("ref") == g[4]
                and r.get("kind") == kind
                and (not r.get("project") or r["project"] == expected)
                and (kind != "job" or r.get("tool") == g[3])
                for r in rows
            ):
                return True
        return False
