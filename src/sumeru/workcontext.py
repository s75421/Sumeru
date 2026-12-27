"""Record attributed evidence and query one missing input at the point of work.

No command execution, action selection, file reading or language inference.
A session is one WorkContext instance. Only explicit durable events are saved.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing, nullcontext
from pathlib import Path
from uuid import uuid4

from .workspace import _APP_ID, _MAX_SEQ, Workspace, _encode, _text


def _key(object_id, version, field, artifact_id):
    _text(object_id, "object ID")
    _text(version, "version")
    _text(field, "field")
    if artifact_id is not None:
        _text(artifact_id, "original artifact ID")
    return _encode([artifact_id, object_id])


def _value(v):
    if type(v) not in (str, int, float, bool, type(None)) or len(_encode(v).encode()) > 8192:
        raise ValueError("expected a small scalar read-back")
    return v


def _seq(row):
    return row["seq"] if row else None


def _epoch(row):
    return (row["origin"] or row["seq"]) if row else None


def _overlay(live, head):
    if not live:
        return None
    data = json.loads(live["data"])
    if data["base"] != _epoch(head):
        return None
    if head and live["version"] != head["version"] and data["seen_head"] != _seq(head):
        return None
    return data


class _Journal(Workspace):
    """Use the workspace journal's transaction, event, scope and paging primitives."""

    def head(self, key):
        return self._db.execute(
            "SELECT * FROM events WHERE scope=? AND kind=? ORDER BY seq DESC LIMIT 1",
            (self._scope, key),
        ).fetchone()

    def current(self, key, field):
        head = self.head(key)
        if head is None:
            return None, None
        row = self._latest(key, field, _MAX_SEQ)
        if row and row["seq"] < _epoch(head):
            row = None
        return head, row

    def push(self, key, version, field, source, data, previous):
        epoch = _epoch(previous) if previous and previous["version"] == version else None
        # Reuse a version boundary without copying any previous field's text.
        self._db.execute("CREATE INDEX IF NOT EXISTS context_head ON events(scope,kind,seq)")
        return self._append(key, field, version, source, _encode(data), origin=epoch)


class WorkContext:
    """Ask by stable scope, object, version and field. Use one instance per session.

    Versions are opaque. A change starts a fresh object revision in observation order.
    The application is responsible for supplying the current original identifiers.
    """

    def __init__(self, path, *, actor: str, project: str):
        self._actor = _text(actor, "actor")
        self._project = _text(project, "project")
        self._workspace = _text(_encode(["work-context/1", project]), "workspace", 2048)
        self._path = Path(path).resolve() if path is not None else None
        self._memory = _Journal(":memory:", actor=actor, workspace=self._workspace)
        self._memory._db.execute("PRAGMA temp_store=MEMORY")
        self._session = uuid4().hex
        self._disk = None
        self._closed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self._memory.close()
        if self._disk is not None:
            self._disk.close()
        self._closed = True

    def _store(self, lifetime, *, create=False):
        if self._closed:
            raise ValueError("closed work context")
        if lifetime == "session":
            return self._memory
        if lifetime != "durable":
            raise ValueError("expected session or durable")
        if self._disk is not None:
            return self._disk
        path = self._path
        if create and path is None:
            raise ValueError("durable storage needs a path")
        if path is not None and path.is_file() and path.stat().st_size:
            # Check the context-specific index before admitting an existing file.
            # Volatile operations must not create a persistent actor/project scope.
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                if (
                    db.execute("PRAGMA application_id").fetchone()[0] != _APP_ID
                    or not db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='index' AND name='context_head' AND tbl_name='events'"
                    ).fetchone()
                ):
                    raise ValueError("expected a Sumeru WorkContext database")
                if (
                    not create
                    and not db.execute(
                        "SELECT 1 FROM scopes WHERE actor=? AND workspace=?",
                        (self._actor, self._workspace),
                    ).fetchone()
                ):
                    return None
        elif not create:
            return None
        self._disk = _Journal(path, actor=self._actor, workspace=self._workspace)
        return self._disk

    def _scope(self, object_id, version, field, artifact_id):
        return dict(
            actor=self._actor,
            project=self._project,
            artifact_id=artifact_id,
            object_id=object_id,
            version=version,
            field=field,
        )

    def _change(self, op, object_id, version, field, source, quote, lifetime, artifact_id):
        key = _key(object_id, version, field, artifact_id)
        _text(source, "source", 2048)
        if op == "record" or quote is not None:
            _text(quote, "quote", 8192)
        store = self._store(lifetime, create=True)
        data = dict(op=op, quote=quote, object_id=object_id, artifact_id=artifact_id)
        if lifetime == "session":
            durable = self._store("durable")
            with durable._transaction() if durable else nullcontext():
                head, row = durable.current(key, field) if durable else (None, None)
            # Keep the durable baseline in RAM so a later permanent revision wins.
            data.update(base=_epoch(head), base_field=_seq(row), seen_head=_seq(head), reset=None)
        else:
            head = None
        with store.batch():
            prev = store.head(key)
            if lifetime == "session":
                overlay = _overlay(prev, head)
                if not overlay:
                    prev = None
                elif prev["version"] != version:
                    # Reusing a version tag must not revive older durable fields.
                    data["reset"] = _seq(head)
                else:
                    data["reset"] = overlay["reset"]
            seq = store.push(key, version, field, source, data, prev)
        return dict(
            **self._scope(object_id, version, field, artifact_id),
            event=seq,
            lifetime=lifetime,
            op=op,
        )

    def record(
        self,
        object_id: str,
        *,
        version: str,
        field: str,
        quote: str,
        source: str,
        lifetime="session",
        artifact_id=None,
    ):
        """Declare the exact quotation for this field, superseding earlier declarations."""
        return self._change(
            "record", object_id, version, field, source, quote, lifetime, artifact_id
        )

    def withdraw(
        self,
        object_id: str,
        *,
        version: str,
        field: str,
        source: str,
        quote=None,
        lifetime="session",
        artifact_id=None,
    ):
        """Append a withdrawal. Prior records remain in the same history."""
        return self._change(
            "withdraw", object_id, version, field, source, quote, lifetime, artifact_id
        )

    def _active(self, key, field, disk):
        head, row = disk.current(key, field) if disk else (None, None)
        live, shadow = self._memory.current(key, field)
        overlay = _overlay(live, head)
        if overlay:
            if not head or live["version"] != head["version"]:
                return live, shadow, "session"
            if shadow and json.loads(shadow["data"])["base_field"] == _seq(row):
                return live, shadow, "session"
            if row and overlay["reset"] and _seq(row) <= overlay["reset"]:
                return live, None, "session"
        return head, row, "durable"

    def need(self, object_id: str, *, version: str, field: str, missing: bool, artifact_id=None):
        """Resolve one caller-identified gap without selecting by display names or topic."""
        key = _key(object_id, version, field, artifact_id)
        if type(missing) is not bool or self._closed:
            raise ValueError("expected missing flag and open context")
        answer = dict(
            **self._scope(object_id, version, field, artifact_id),
            state="present",
            current_version=None,
            evidence=None,
        )
        if not missing:
            return answer
        disk = self._store("durable")
        with disk._transaction() if disk else nullcontext():
            head, row, lifetime = self._active(key, field, disk)
        answer["current_version"] = head and head["version"]
        if head and head["version"] != version:
            answer["state"] = "stale"
        elif not row:
            answer["state"] = "missing"
        else:
            data = json.loads(row["data"])
            if data["op"] == "withdraw":
                answer["state"] = "withdrawn"
            else:
                answer["state"] = "evidence"
                answer["evidence"] = dict(
                    quote=data["quote"],
                    source=row["source"],
                    version=version,
                    event=row["seq"],
                    lifetime=lifetime,
                )
                if lifetime == "session":
                    answer["evidence"]["session"] = self._session
        return answer

    def observe(self, *, focus: dict, before, after, source: str, lifetime="session"):
        """Link a read-back to the exact live evidence. Never evaluate or execute the change."""
        if (
            not isinstance(focus, dict)
            or focus.get("state") != "evidence"
            or not isinstance(focus.get("evidence"), dict)
        ):
            raise ValueError("a need result with evidence is required")
        _text(source, "read-back source", 2048)
        data = dict(op="observe", before=_value(before), after=_value(after))
        # Do not promote transient content through a persistent receipt.
        if lifetime == "durable" and focus["evidence"].get("lifetime") != "durable":
            raise ValueError("cannot persist a session observation")
        store = self._store(lifetime)
        if not store:
            raise ValueError("unknown durable evidence")
        disk = self._store("durable")
        with disk._transaction(write=lifetime == "durable") if disk else nullcontext():
            args = {k: focus.get(k) for k in ("object_id", "version", "field", "artifact_id")}
            active = self.need(**args, missing=True)
            if _encode(active) != _encode(focus):
                raise ValueError("stale or mismatched focus")
            data.update(**args, evidence=active["evidence"])
            seq = store._append(
                "observation", args["field"], args["version"], source, _encode(data)
            )
        return dict(event=seq, lifetime=lifetime, source=source, **data)

    def events(self, *, lifetime="durable", after=0, limit=20):
        """Read a page of declarations, withdrawals and separate observations."""
        store = self._store(lifetime)
        if not store:
            if (
                type(after) is not int
                or after != 0
                or type(limit) is not int
                or not 1 <= limit <= 100
            ):
                raise ValueError("invalid cursor or limit")
            return []
        page = []
        for r in store.events(after=after, limit=limit):
            data = r["data"]
            for internal in ("base", "base_field", "seen_head", "reset"):
                data.pop(internal, None)
            page.append(
                dict(
                    data,
                    event=r["seq"],
                    field=r["name"],
                    source=r["source"],
                    version=r["version"],
                    lifetime=lifetime,
                    actor=self._actor,
                    project=self._project,
                )
            )
        return page


def execute_context(path, payload):
    """One explicit operation, or a short sequence of session-only operations."""
    if not isinstance(payload, dict):
        raise ValueError("expected a work context request")
    request = payload.copy()
    actor = request.pop("actor")
    project = request.pop("project")
    multi = "steps" in request
    steps = request.pop("steps") if multi else [request]
    if multi and (request or not isinstance(steps, list) or not 1 <= len(steps) <= 64):
        raise ValueError("expected 1..64 session steps")
    results = []
    with WorkContext(path, actor=actor, project=project) as ctx:
        methods = {
            "record": ctx.record,
            "withdraw": ctx.withdraw,
            "need": ctx.need,
            "observe": ctx.observe,
            "events": ctx.events,
        }
        for step in steps:
            if not isinstance(step, dict):
                raise ValueError("expected a step object")
            args = step.copy()
            op = args.pop("op")
            if op not in methods:
                raise ValueError("unknown work context operation")
            if op != "need":
                if "lifetime" not in args:
                    raise ValueError("specify session or durable lifetime")
                if multi and args["lifetime"] != "session":
                    raise ValueError("steps accept only session events")
                if args["lifetime"] == "durable" and path is None:
                    raise ValueError("durable events require --db")
            if op == "observe" and multi and args.get("focus") == "previous":
                if not results:
                    raise ValueError("no preceding need result")
                args["focus"] = results[-1]
            results.append(methods[op](**args))
    return results if multi else results[0]
