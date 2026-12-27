"""Evidence handoffs recorded by an application, with no model or file execution."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path

_APP = 0x534C4E31  # SLN1
_SCHEMA = (
    """CREATE TABLE scopes (
        id INTEGER PRIMARY KEY, actor TEXT NOT NULL, workspace TEXT NOT NULL,
        UNIQUE(actor,workspace))""",
    """CREATE TABLE nodes (
        id INTEGER PRIMARY KEY, scope INTEGER NOT NULL REFERENCES scopes,
        object TEXT NOT NULL, version TEXT NOT NULL, stage TEXT NOT NULL,
        source TEXT NOT NULL, digest TEXT, inputs TEXT NOT NULL, uses TEXT NOT NULL,
        fingerprint BLOB NOT NULL, created_ns INTEGER NOT NULL,
        UNIQUE(scope,object,version,stage))""",
    """CREATE TABLE pins (
        node INTEGER NOT NULL REFERENCES nodes, name TEXT NOT NULL,
        origin INTEGER NOT NULL REFERENCES nodes, value TEXT, state TEXT NOT NULL,
        receipt TEXT, first_missing INTEGER, first_unverified INTEGER,
        PRIMARY KEY(node,name)) WITHOUT ROWID""",
    # The empty name indexes physical dependencies irrespective of pin selection.
    """CREATE TABLE edges (
        parent INTEGER NOT NULL REFERENCES nodes, name TEXT NOT NULL,
        child INTEGER NOT NULL REFERENCES nodes, PRIMARY KEY(parent,name,child)
        ) WITHOUT ROWID""",
)
_MAX = 64


def _text(v, label, size=512):
    if not isinstance(v, str) or not v.strip() or "\0" in v or len(v.encode()) > size:
        raise ValueError(f"invalid {label}")
    return v


def _node(n):
    if type(n) is not int or not 0 < n < 2**63:
        raise ValueError("expected a positive integer node id")
    return n


def _json(v):
    return json.dumps(v, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _array(v):
    if not isinstance(v, (tuple, list)) or len(v) > _MAX:
        raise ValueError("expected up to 64 entries")
    return v


def _labels(v):
    if v is None:
        return {}
    if not isinstance(v, dict) or len(v) > _MAX:
        raise ValueError("expected up to 64 keys")
    for name in v:
        _text(name, "label", 128)
    return v


def _validate(inputs, required, receipts, uses):
    ids = [_node(n) for n in _array(inputs)]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate input")
    required, receipts = _labels(required), _labels(receipts)
    for value in required.values():
        if type(value) is str:
            _text(value, "value", 8192)
        elif type(value) not in (int, float, bool, type(None)):
            raise ValueError("expected a scalar value")
    for check in receipts.values():
        if len(_array(check)) != 2 or check[0] not in ("confirmed", "missing", "unverified"):
            raise ValueError("expected a (status, evidence reference) receipt")
        _text(check[1], "receipt", 2048)
    if uses is None:
        uses = {}
    if not isinstance(uses, dict) or len(uses) > len(ids):
        raise ValueError("expected a mapping of inputs to labels")
    narrowed = {}
    for parent, keys in uses.items():
        if _node(parent) not in ids:
            raise ValueError("selector for an unknown input")
        names = sorted(_text(k, "label", 128) for k in _array(keys))
        if len(names) != len(set(names)):
            raise ValueError("duplicate selector")
        narrowed[parent] = names
    return ids, required, receipts, narrowed


class Lineage:
    """Immutable, scoped dependency records. Use a separate SQLite file per installation.

    Node IDs refer to committed entries in this file. Caller-supplied observations
    are not independently evaluated. Every output needs its own receipts.
    """

    def __init__(self, path, *, actor: str, workspace: str):
        scope = (_text(actor, "actor"), _text(workspace, "workspace", 2048))
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        db = self._db = sqlite3.connect(path, isolation_level=None, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA cache_size=-1024")
            db.execute("PRAGMA synchronous=FULL")
            if not db.execute("PRAGMA application_id").fetchone()[0]:
                with self.batch():
                    self._initialize()
            if (
                db.execute("PRAGMA application_id").fetchone()[0] != _APP
                or db.execute("PRAGMA user_version").fetchone()[0] != 1
            ):
                raise ValueError("expected a Sumeru lineage database")
            db.execute("PRAGMA journal_mode=WAL")
            sql = "SELECT id FROM scopes WHERE actor=? AND workspace=?"
            row = db.execute(sql, scope).fetchone()
            if row is None:
                db.execute("INSERT OR IGNORE INTO scopes(actor,workspace) VALUES(?,?)", scope)
                row = db.execute(sql, scope).fetchone()
            self._scope = row[0]
        except BaseException:
            db.close()
            raise

    def _initialize(self):
        db = self._db
        if db.execute("PRAGMA application_id").fetchone()[0]:
            return
        if (
            db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            or db.execute("PRAGMA user_version").fetchone()[0]
        ):
            raise ValueError("expected an empty database")
        for stmt in _SCHEMA:
            db.execute(stmt)
        db.execute(f"PRAGMA application_id={_APP}")
        db.execute("PRAGMA user_version=1")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self._db.close()

    @contextmanager
    def batch(self):
        """Commit the batch together. Only use returned IDs after commit."""
        db = self._db
        if db.in_transaction:
            raise ValueError("nested batches are not supported")
        db.execute("BEGIN IMMEDIATE")
        try:
            yield self
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise

    def _get(self, n):
        row = self._db.execute(
            "SELECT * FROM nodes WHERE scope=? AND id=?", (self._scope, _node(n))
        ).fetchone()
        if row is None:
            raise ValueError("unknown node in this scope")
        return row

    def _inherit(self, inputs, uses):
        # Each selected edge carries exactly the named declarations. A diamond
        # may merge histories of the same declaration, never unrelated homonyms.
        pins = {}
        edges = []
        for parent in inputs:
            self._get(parent)
            rows = self._db.execute(
                "SELECT name,origin,first_missing,first_unverified FROM pins WHERE node=?",
                (parent,),
            )
            choices = {r["name"]: r for r in rows}
            edges.append((parent, ""))
            for name in uses.get(parent, choices):
                if name not in choices:
                    raise ValueError("unknown input label")
                row = choices[name]
                if name not in pins:
                    pins[name] = [row["origin"], None, None]
                prev = pins[name]
                if prev[0] != row["origin"]:
                    raise ValueError("conflicting origins; scope inputs or use distinct labels")
                for i, field in enumerate(("first_missing", "first_unverified"), 1):
                    n = row[field]
                    if n is not None and (prev[i] is None or n < prev[i]):
                        prev[i] = n
                edges.append((parent, name))
                if len(pins) > _MAX or len(edges) > 1024:
                    raise ValueError("too many dependencies")
        return pins, edges

    def record(
        self,
        object_id: str,
        *,
        version: str,
        stage: str,
        source: str,
        inputs=(),
        required=None,
        receipts=None,
        uses=None,
        digest=None,
    ) -> int:
        """Append one output. Repeating the same declaration returns the original ID.

        Inputs are ordered IDs. By default every input pin is in scope.
        uses={input_id: [labels]} narrows individual edges. required introduces
        new baseline declarations. receipts only apply to inherited labels.
        """
        key = (
            self._scope,
            _text(object_id, "object"),
            _text(version, "version"),
            _text(stage, "stage"),
        )
        _text(source, "source", 2048)
        if digest is not None and (
            not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)
        ):
            raise ValueError("expected a lowercase SHA-256 digest")
        ids, required, receipts, uses = _validate(inputs, required, receipts, uses)
        raw = _json([source, digest, ids, required, receipts, uses]).encode()
        if len(raw) > 65536:
            raise ValueError("record exceeds 64 KiB")
        stamp = hashlib.sha256(raw).digest()
        db = self._db
        existing = db.execute(
            "SELECT id,fingerprint FROM nodes WHERE scope=? AND object=? AND version=? AND stage=?",
            key,
        ).fetchone()
        if existing is not None:
            if existing["fingerprint"] != stamp:
                raise ValueError("changed output requires a new version")
            return existing["id"]
        inherited, edges = self._inherit(ids, uses)
        if not receipts.keys() <= inherited.keys():
            raise ValueError("receipt outside input scope")
        if required.keys() & inherited.keys() or len(required) + len(inherited) > _MAX:
            raise ValueError("duplicate or excessive requirements")
        # Inputs are append-only and point backwards. A savepoint guards writes
        # even if the caller catches an exception inside a larger batch.
        db.execute("SAVEPOINT entry")
        try:
            cur = db.execute(
                """INSERT OR IGNORE INTO nodes
                (scope,object,version,stage,source,digest,inputs,uses,fingerprint,created_ns)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (*key, source, digest, _json(ids), _json(uses), stamp, time.time_ns()),
            )
            if cur.rowcount == 0:
                # Another writer may have committed this revision since lookup.
                row = db.execute(
                    """SELECT id FROM nodes WHERE scope=? AND object=? AND version=? AND stage=?
                       AND fingerprint=?""",
                    (*key, stamp),
                ).fetchone()
                if row is None:
                    raise ValueError("changed output requires a new version")
                n = row[0]
            else:
                n = cur.lastrowid
                db.executemany("INSERT INTO edges VALUES(?,?,?)", ((p, k, n) for p, k in edges))
                data = [
                    (n, k, n, _json(v), "confirmed", source, None, None)
                    for k, v in required.items()
                ]
                for k, (origin, missing, unchecked) in inherited.items():
                    state, receipt = receipts.get(k, ("unverified", None))
                    if state == "missing" and missing is None:
                        missing = n
                    if state == "unverified" and unchecked is None:
                        unchecked = n
                    data.append((n, k, origin, None, state, receipt, missing, unchecked))
                db.executemany("INSERT INTO pins VALUES(?,?,?,?,?,?,?,?)", data)
            db.execute("RELEASE entry")
            return n
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK TO entry")
                db.execute("RELEASE entry")
            raise

    def audit(self, node: int, *, against: int | None = None) -> dict:
        """Inspect current receipts and earliest recorded gaps on included paths."""
        row = dict(self._get(node))
        del row["scope"], row["fingerprint"]
        row["inputs"] = json.loads(row["inputs"])
        row["uses"] = {int(k): v for k, v in json.loads(row["uses"]).items()}
        pins = {}
        for r in self._db.execute(
            """SELECT p.name,p.origin,p.state,p.receipt,p.first_missing,p.first_unverified,
                          root.value,n.source FROM pins AS p
                   JOIN pins AS root ON root.node=p.origin AND root.name=p.name
                   JOIN nodes AS n ON n.id=p.origin WHERE p.node=? ORDER BY p.name""",
            (node,),
        ):
            item = dict(r)
            item["value"] = json.loads(item["value"])
            pins[item.pop("name")] = item
        untracked = []
        if against is not None:
            self._get(against)
            expected = self._db.execute(
                "SELECT name,origin FROM pins WHERE node=? ORDER BY name", (against,)
            )
            untracked = [k for k, origin in expected if pins.get(k, {}).get("origin") != origin]
        states = {p["state"] for p in pins.values()}
        state = "confirmed" if pins else "empty"
        if "unverified" in states or untracked:
            state = "unverified"
        if "missing" in states:
            state = "missing"
        return dict(**row, state=state, pins=pins, untracked=untracked)

    def impact(self, node: int, *, pin: str | None = None, limit: int = 100) -> dict:
        """Return a bounded breadth-first shortlist of potentially affected outputs."""
        if type(limit) is not int or not 1 <= limit <= 4096:
            raise ValueError("limit must be between 1 and 4096")
        name = "" if pin is None else _text(pin, "label", 128)
        db = self._db
        own = not db.in_transaction
        if own:
            db.execute("BEGIN")
        try:
            self._get(node)
            if (
                name
                and not db.execute(
                    "SELECT 1 FROM pins WHERE node=? AND name=?", (node, name)
                ).fetchone()
            ):
                raise ValueError("unknown label")
            seen = {node}
            queue = deque([node])
            result = []
            while queue:
                rows = db.execute(
                    "SELECT child FROM edges WHERE parent=? AND name=? ORDER BY child",
                    (queue.popleft(), name),
                )
                for (child,) in rows:
                    if child in seen:
                        continue
                    if len(result) == limit:
                        return dict(nodes=result, truncated=True)
                    seen.add(child)
                    queue.append(child)
                    result.append(child)
            return dict(nodes=result, truncated=False)
        finally:
            if own:
                db.execute("ROLLBACK")
