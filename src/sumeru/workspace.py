"""Event-based work savepoints for applications with persistent object IDs.

The caller supplies the changes. No desktop hooks, file edits or model calls.
One database may contain multiple independent (actor, workspace) streams.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

_APP_ID = 0x53574B31  # SWK1
_MAX_SEQ = (1 << 63) - 1
_MAX_CANDIDATES = 32


def _text(s, label, max_bytes=512):
    if not isinstance(s, str) or not s.strip() or "\0" in s or len(s.encode()) > max_bytes:
        raise ValueError(f"invalid {label}")
    return s


def _encode(value):
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False
    )


def _fields(fields):
    if not isinstance(fields, dict) or len(fields) > 96:
        raise ValueError("expected a dictionary of up to 96 fields")
    for key, value in fields.items():
        _text(key, "field")
        if type(value) not in (str, int, float, bool, type(None)):
            raise ValueError("expected scalar fields")
    blob = _encode(fields)
    if len(blob.encode()) > 16384:
        raise ValueError("field snapshot exceeds 16 KiB")
    return blob


class Workspace:
    """A local event journal. Open one connection per thread and per scope.

    Record object snapshots in observation order, publishing a fresh version
    on change. A selection points at the exact revisions visible at capture.
    """

    def __init__(self, path, *, actor: str, workspace: str):
        _text(actor, "actor")
        _text(workspace, "workspace", 2048)
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        db = self._db = sqlite3.connect(path, isolation_level=None, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA cache_size=-1024")
            db.execute("PRAGMA synchronous=FULL")
            if db.execute("PRAGMA application_id").fetchone()[0] == 0:
                self._initialize()
            if (
                db.execute("PRAGMA application_id").fetchone()[0] != _APP_ID
                or db.execute("PRAGMA user_version").fetchone()[0] != 1
            ):
                raise ValueError("expected a Sumeru workspace database")
            db.execute("PRAGMA journal_mode=WAL")
            pair = (actor, workspace)
            sql = "SELECT id FROM scopes WHERE actor=? AND workspace=?"
            row = db.execute(sql, pair).fetchone()
            if row is None:
                db.execute("INSERT OR IGNORE INTO scopes(actor,workspace) VALUES(?,?)", pair)
                row = db.execute(sql, pair).fetchone()
            self._scope = row[0]
        except BaseException:
            db.close()
            raise

    def _initialize(self):
        with self.batch():
            if self._db.execute("PRAGMA application_id").fetchone()[0]:
                return
            if (
                self._db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
                or self._db.execute("PRAGMA user_version").fetchone()[0]
            ):
                raise ValueError("expected an empty workspace database")
            self._db.execute(
                """CREATE TABLE scopes (
                    id INTEGER PRIMARY KEY, actor TEXT NOT NULL, workspace TEXT NOT NULL,
                    UNIQUE(actor,workspace))"""
            )
            self._db.execute(
                """CREATE TABLE events (
                    seq INTEGER PRIMARY KEY, scope INTEGER NOT NULL, kind TEXT NOT NULL,
                    name TEXT NOT NULL, version TEXT, source TEXT NOT NULL,
                    data TEXT, origin INTEGER)"""
            )
            self._db.execute("CREATE INDEX by_key ON events(scope,kind,name,seq)")
            self._db.execute("CREATE INDEX by_stream ON events(scope,seq)")
            self._db.execute(f"PRAGMA application_id={_APP_ID}")
            self._db.execute("PRAGMA user_version=1")

    def __enter__(self):
        return self

    def close(self):
        self._db.close()

    def __exit__(self, *args):
        self.close()

    @contextmanager
    def _transaction(self, write=False):
        if self._db.in_transaction:
            yield
            return
        self._db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield
            self._db.execute("COMMIT")
        except BaseException:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise

    @contextmanager
    def batch(self):
        """Commit a group of events together. A failed block rolls back the group."""
        if self._db.in_transaction:
            raise ValueError("nested batches are not supported")
        with self._transaction(write=True):
            yield self

    def _latest(self, kind, name, at):
        return self._db.execute(
            """SELECT * FROM events WHERE scope=? AND kind=? AND name=? AND seq<=?
               ORDER BY seq DESC LIMIT 1""",
            (self._scope, kind, name, at),
        ).fetchone()

    def _append(self, kind, name, version, source, data, origin=None):
        _text(source, "source", 2048)
        return self._db.execute(
            """INSERT INTO events(scope,kind,name,version,source,data,origin)
               VALUES(?,?,?,?,?,?,?)""",
            (self._scope, kind, name, version, source, data, origin),
        ).lastrowid

    def _record(self, object_id, version, source, data):
        _text(object_id, "object id")
        _text(version, "version")
        with self._transaction(write=True):
            prev = self._latest("object", object_id, _MAX_SEQ)
            origin = None
            if prev and prev["version"] == version and (prev["data"] is None) == (data is None):
                if prev["data"] != data:
                    raise ValueError("changed fields require a new version")
                if prev["source"] == source:
                    return prev["seq"]
                # A new source can confirm the same revision after a reorder.
                origin = prev["origin"] or prev["seq"]
            return self._append("object", object_id, version, source, data, origin)

    def put(self, object_id: str, *, version: str, fields: dict, source: str) -> int:
        """Publish the complete projected fields for a single object, not a whole file."""
        return self._record(object_id, version, source, _fields(fields))

    def delete(self, object_id: str, *, version: str, source: str) -> int:
        """Record a deletion in the host application, preserving earlier observations."""
        return self._record(object_id, version, source, None)

    def select(self, ids, *, source: str) -> int:
        """Capture all plausible stable IDs. Pass an empty sequence to clear focus."""
        if not isinstance(ids, (list, tuple)) or len(ids) > _MAX_CANDIDATES:
            raise ValueError(f"expected up to {_MAX_CANDIDATES} object IDs")
        for name in ids:
            _text(name, "object id")
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate object ID")
        return self._append("selection", "", None, source, _encode(ids))

    def _candidate(self, name, field, selection, at):
        then = self._latest("object", name, selection)
        now = self._latest("object", name, at)
        value = None
        if not now:
            state = "missing"
        elif now["data"] is None:
            state = "deleted"
        elif not then or (now["origin"] or now["seq"]) != (then["origin"] or then["seq"]):
            # Reusing an old ID and version after deletion cannot revive old focus.
            state = "stale"
        else:
            state = "current"
            if field is not None:
                value = json.loads(now["data"]).get(field)
                if value is None or (isinstance(value, str) and not value.strip()):
                    value = None
                    state = "unknown"
        return {
            "id": name,
            "state": state,
            "value": value,
            "version": now and now["version"],
            "event": now and now["seq"],
            "source": now and now["source"],
            "selected_version": then and then["version"],
            "selected_event": then and then["seq"],
            "selected_source": then and then["source"],
        }

    def _cursor(self, seq):
        if type(seq) is not int or not 0 <= seq <= _MAX_SEQ:
            raise ValueError("invalid event ID")
        if (
            seq
            and not self._db.execute(
                "SELECT 1 FROM events WHERE seq=? AND scope=?", (seq, self._scope)
            ).fetchone()
        ):
            raise ValueError("event is outside this stream")
        return seq

    def resolve(self, field: str | None = None, *, at: int | None = None) -> dict:
        """Project one field across all candidate objects in one consistent snapshot."""
        if field is not None:
            _text(field, "field")
        with self._transaction():
            end = self._cursor(at) if at is not None else _MAX_SEQ
            sel = self._latest("selection", "", end)
            options = [
                self._candidate(name, field, sel["seq"], end)
                for name in (json.loads(sel["data"]) if sel else [])
            ]
            value = None
            if not options:
                state = "empty"
            elif any(o["state"] in {"missing", "deleted", "stale"} for o in options):
                state = "stale"
            elif any(o["state"] == "unknown" for o in options):
                state = "alternatives"
            elif len(options) == 1:
                state, value = "selected", options[0]["value"]
            elif field is not None and len({_encode(o["value"]) for o in options}) == 1:
                state, value = "common", options[0]["value"]
            else:
                state = "alternatives"
            return {
                "state": state,
                "field": field,
                "value": value,
                "candidates": options,
                "selection": sel and sel["seq"],
                "source": sel and sel["source"],
            }

    def remember(self, name: str, *, field: str, value, source: str) -> int:
        """Store a declarative assignment, without binding it to a particular object."""
        _text(name, "template name")
        _text(field, "field")
        return self._append("template", name, None, source, _fields({field: value}))

    def propose(self, name: str) -> dict:
        """Bind a template to exactly one current object. Never execute it."""
        _text(name, "template name")
        with self._transaction():
            template = self._latest("template", name, _MAX_SEQ)
            if not template:
                raise KeyError(name)
            ((field, value),) = json.loads(template["data"]).items()
            result = self.resolve(field)
            result["template"] = {"event": template["seq"], "source": template["source"]}
            result["proposal"] = None
            if result["state"] == "selected":
                target = result["candidates"][0]
                result["proposal"] = {
                    "id": target["id"],
                    "version": target["version"],
                    "field": field,
                    "value": value,
                }
            return result

    def events(self, *, after: int = 0, limit: int = 20) -> list[dict]:
        """Return an ordered, bounded page, including the original source references."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be from 1 to 100")
        rows = self._db.execute(
            """SELECT seq,kind,name,version,source,data FROM events
               WHERE scope=? AND seq>? ORDER BY seq LIMIT ?""",
            (self._scope, self._cursor(after), limit),
        )
        return [dict(row, data=json.loads(row["data"]) if row["data"] else None) for row in rows]
