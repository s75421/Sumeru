"""Append-only experience journal. One database per project, one transaction per batch."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import time
import unicodedata
import uuid
import zlib
from contextlib import contextmanager
from functools import wraps
from pathlib import Path

from .life503 import ID32, MAX_FILES, STATES, View, instant

BASE = 5_000_000_000_000
KINDS = {
    "user",
    "assistant",
    "source",
    "tool",
    "result",
    "tool_call",
    "tool_result",
    "gap",
    "note",
    "correction",
    "retire",
    "decision",
    "observation",
    "close",
}
FIELDS = (
    "kind",
    "at",
    "source",
    "tool",
    "call",
    "turn",
    "coverage",
    "phase",
    "status",
    "topic",
    "object",
    "version",
    "run",
    "scope",
)
_MAX_BODY = 128 * 1024
BINDINGS = ("scope", "tool", "object", "run", "version")


def _bindings(values):
    if values is None:
        return {}
    if type(values) is not dict or any(
        k not in BINDINGS or not isinstance(v, str) or not v.strip() for k, v in values.items()
    ):
        raise ValueError("expected nonempty exact work identifiers")
    return dict(values)


def _bound_sql(keys):
    """Keys are a static whitelist. SQLite only selects prospective matches."""
    if not set(keys).issubset(BINDINGS):
        raise ValueError("invalid identifier")
    return " AND ".join(f"coalesce(json_extract(e.meta,'$.{k}'),'')=?" for k in keys)


def projected(fn):
    @wraps(fn)
    def wrapper(db, *args, **kwargs):
        with db.projection():
            return fn(db, *args, **kwargs)

    return wrapper


def _free_text(meta):
    # A bound object has its own namespace. Never reinterpret an unrelated
    # hash or another tool's job number as an unscoped task reference.
    return meta.get("life") != "lesson" and not (meta.get("object") and meta.get("tool"))


def _work_key(meta):
    """A stop, a failure or just an object id cannot retire another run."""
    parts = [meta.get(field, "") for field in ("scope", "tool", "object", "run")]
    if all(x.strip() for x in parts):
        return digest(jsonline(parts))
    return ""


def _lifecycle(db, meta, ev):
    # Only explicitly supplied tags change the seal. Replaying a pre-503
    # record must keep exactly the same serialized metadata and digest.
    if "life" in ev:
        if not isinstance(ev["life"], str) or ev["life"] not in STATES:
            raise ValueError("invalid memory lifetime")
        meta["life"] = ev["life"]
    if "expires_at" in ev or ev.get("life") == "temporary":
        raw = ev.get("expires_at")
        instant(raw)
        meta["expires_at"] = raw
    if "depends_on" in ev:
        ids = ev["depends_on"]
        if type(ids) is not list or len(ids) > 8:
            raise ValueError("at most 8 local evidence ids")
        normalized = []
        for sid in ids:
            if type(sid) not in (int, str) or not re.fullmatch(r"[1-9][0-9]{0,31}", str(sid)):
                raise ValueError("invalid evidence id")
            db.local_id(sid)
            if str(sid) not in normalized:
                normalized.append(str(sid))
        meta["depends_on"] = normalized


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS raw(sha TEXT PRIMARY KEY, n INTEGER NOT NULL, buf BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS event(
 id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, k TEXT NOT NULL,
 seen INTEGER NOT NULL, kind TEXT NOT NULL, turn TEXT NOT NULL, tool TEXT NOT NULL,
 topic TEXT NOT NULL, prefix TEXT NOT NULL, sha TEXT NOT NULL REFERENCES raw,
 parent INTEGER NOT NULL, meta TEXT NOT NULL, seal TEXT NOT NULL, UNIQUE(session,k));
CREATE INDEX IF NOT EXISTS titles ON event(prefix,id DESC);
CREATE INDEX IF NOT EXISTS versioned ON event(topic,id DESC);
CREATE INDEX IF NOT EXISTS episode ON event(session,turn,id);
CREATE INDEX IF NOT EXISTS stream ON event(session,id);
CREATE INDEX IF NOT EXISTS usage ON event(tool,id DESC);
CREATE INDEX IF NOT EXISTS kind ON event(kind,id DESC);
CREATE INDEX IF NOT EXISTS lineage ON event(parent,id);
CREATE INDEX IF NOT EXISTS copies ON event(sha);
CREATE VIRTUAL TABLE IF NOT EXISTS grams USING fts5(tokens,tokenize='ascii');
CREATE TABLE IF NOT EXISTS state(session TEXT PRIMARY KEY, cursor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS retired(old_id INTEGER, by_id INTEGER, PRIMARY KEY(old_id,by_id));
CREATE TABLE IF NOT EXISTS tombstone(session TEXT, k TEXT, PRIMARY KEY(session,k));
"""


def digest(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def scope(cwd):
    p = Path(cwd)
    if not p.is_absolute() or not p.is_dir():
        raise ValueError("expected an existing absolute project directory")
    p = p.resolve(strict=True)
    for folder in (p, *p.parents):
        if (folder / ".git").exists():
            p = folder
            break
    return "codex.local." + digest(os.path.normcase(str(p).removeprefix("\\\\?\\")))


def stamp():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds")


def fold(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def jsonline(obj):
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def grams(key):
    # Exact 2/3-character substrings, also across punctuation and script boundaries.
    for n in (2, 3):
        for i in range(len(key) - n + 1):
            yield "x" + key[i : i + n].encode().hex()

    for i in range(len(key) - 2):
        if not key[i].isascii() and not key[i + 2].isascii():
            yield "g" + (key[i] + key[i + 2]).encode().hex()


def tokens(key):
    n = min(3, len(key))
    return list(
        dict.fromkeys("x" + key[i : i + n].encode().hex() for i in range(len(key) - n + 1))
    )[:24]


def contains(text, needle):
    left = r"(?<![a-z0-9])" if needle[0].isascii() and needle[0].isalnum() else ""
    right = r"(?![a-z0-9])" if needle[-1].isascii() and needle[-1].isalnum() else ""
    return re.search(left + re.escape(needle) + right, text) is not None


def excerpt(text, needle, cap=420):
    """Always return offsets in the original, never in a normalized copy."""
    pos = text.find(needle)
    if pos < 0 and needle:
        target = fold(needle)
        at = fold(text).find(target)
        if at < 0:
            return None
        lo, hi = 0, len(text)
        while lo < hi:
            m = (lo + hi) // 2
            if len(fold(text[:m])) <= at:
                lo = m + 1
            else:
                hi = m
        pos = max(0, lo - 2)
    start = max(0, pos - min(90, cap // 3))
    if pos + len(needle) > start + cap:
        start = max(0, pos)
    if needle and fold(needle) not in fold(text[start : start + cap]):
        # Do not present an abbreviated window as an exact contiguous quote.
        return None
    return [start, min(len(text), start + cap)], text[start : start + cap]


class Journal:
    # Maintenance also constructs a journal around a writable connection.
    _reader = False

    def __init__(self, root, project, timeout=0.6, *, reader=False):
        if not project or not isinstance(project, str):
            raise ValueError("empty project")
        self.project = project
        self._reader = reader
        self.life = View()
        self._life_memo = {}
        self._projecting = False
        self.life_partial = False
        self.path = Path(root) / (digest(project) + ".sqlite3")
        self.fingerprint = None
        if reader and self.path.exists():
            before = self._signature()
            detached = not any(before[1:])
            if detached:
                self.fingerprint = before
            uri = self.path.resolve().as_uri() + "?mode=ro" + ("&immutable=1" if detached else "")
            self.db = sqlite3.connect(uri, uri=True, timeout=timeout)
            self.db.execute("BEGIN")
        elif reader:
            self.db = sqlite3.connect(":memory:")
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(self.path, timeout=timeout)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.execute("PRAGMA temp_store=MEMORY")
        if not self.db.execute("PRAGMA user_version").fetchone()[0]:
            self.db.execute("PRAGMA journal_mode=WAL")
            schema = SCHEMA
            if sqlite3.sqlite_version_info >= (3, 43, 0):
                schema = schema.replace(
                    "tokenize='ascii'",
                    "tokenize='ascii',content='',contentless_delete=1,detail=none",
                )
            self.db.executescript("BEGIN IMMEDIATE;\n" + schema)
            with self.db:
                self.db.execute(
                    "INSERT OR IGNORE INTO settings VALUES ('project',?)", (digest(project),)
                )
                self.db.execute(
                    "INSERT OR IGNORE INTO settings VALUES ('instance',?)", (uuid.uuid4().hex,)
                )
                self.db.execute("PRAGMA user_version=500")
        settings = dict(self.db.execute("SELECT k,v FROM settings"))
        if (
            settings["project"] != digest(project)
            or self.db.execute("PRAGMA user_version").fetchone()[0] != 500
        ):
            self.db.close()
            raise ValueError("wrong journal or schema")
        self.instance = settings["instance"]
        self.base = (5 * 10**16 + int(self.instance[:13], 16)) * 10**11

    def local_id(self, sid):
        n = int(sid) - self.base
        if not 0 < n < 10**11:
            raise LookupError("foreign event or invalid id")
        return n

    def _signature(self):
        def sig(p):
            try:
                x = p.stat()
                return (x.st_dev, x.st_ino, x.st_mtime_ns, x.st_size)
            except FileNotFoundError:
                return None

        return tuple(sig(Path(str(self.path) + end)) for end in ("", "-wal", "-journal"))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.db.close()
        if self.fingerprint and self.fingerprint != self._signature() and not a[0]:
            raise sqlite3.OperationalError("snapshot changed during read")

    def freeze(self):
        last = self.db.execute(
            "SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name='event'),0)"
        ).fetchone()[0]
        return self.instance + "." + str(last)

    def cutoff(self, token=None):
        instance, at = (token or self.freeze()).split(".")
        if (
            instance != self.instance
            or not at.isdigit()
            or int(at) > int(self.freeze().split(".")[1])
        ):
            raise ValueError("invalid snapshot for this project")
        return int(at)

    def cursor(self, session):
        r = self.db.execute("SELECT cursor FROM state WHERE session=?", (session,)).fetchone()
        return json.loads(r[0]) if r else None

    def append(self, session, events, *, cursor=None, previous=None, commit_guard=None):
        if not session or not isinstance(session, str):
            raise ValueError("missing session")
        ids = []
        self._life_memo.clear()
        self._valid_leaves = set()
        self._catalog_ready = False
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if cursor is not None and self.cursor(session) != previous:
                raise ValueError("concurrent cursor change")
            for ev in events:
                ids.append(self._put(session, ev))
            if cursor is not None:
                self.db.execute(
                    "INSERT OR REPLACE INTO state VALUES (?,?)", (session, jsonline(cursor))
                )
            if commit_guard and not commit_guard():
                raise InterruptedError("source paused or enrollment changed")
        return ids

    def _put(self, session, ev):
        k, text = ev["key"], ev["text"]
        if not k or not isinstance(k, str) or not isinstance(text, str) or ev["kind"] not in KINDS:
            raise ValueError("invalid event")
        if self.db.execute(
            "SELECT 1 FROM tombstone WHERE session=? AND k=?", (session, digest(k))
        ).fetchone():
            return None
        meta = {f: ev.get(f, "") for f in FIELDS}
        if not all(isinstance(v, str) for v in meta.values()):
            raise ValueError("metadata must be strings")
        _lifecycle(self, meta, ev)
        packed = jsonline(meta)
        sha = digest(text)
        parent = self.local_id(ev["supersedes"]) if ev.get("supersedes") else 0
        prior = self.db.execute(
            "SELECT * FROM event WHERE session=? AND k=?", (session, k)
        ).fetchone()
        if prior:
            if (sha, packed, parent) != (prior["sha"], prior["meta"], prior["parent"]):
                raise ValueError("event key conflict")
            self._check(prior)
            return self.base + prior["id"]
        for dep in meta.get("depends_on", ()):
            if not self.db.execute(
                "SELECT 1 FROM event WHERE id=?", (self.local_id(dep),)
            ).fetchone():
                raise ValueError("missing dependency")
        if parent:
            if not self.db.execute("SELECT 1 FROM event WHERE id=?", (parent,)).fetchone():
                raise ValueError("unknown predecessor")
            if ev["kind"] not in ("correction", "decision", "retire", "close"):
                raise ValueError("explicit correction or closure required")
        title = fold(meta["topic"])
        if meta["kind"] == "note" and not 2 <= len(title) <= 80:
            raise ValueError("missing or excessive note title")
        seen = time.time_ns() // 1000
        seal = digest(jsonline([self.instance, session, k, seen, sha, parent, packed]))
        raw = text.encode()
        prior_raw = self.db.execute("SELECT n,buf FROM raw WHERE sha=?", (sha,)).fetchone()
        if prior_raw is None:
            self.db.execute(
                "INSERT INTO raw VALUES (?,?,?)", (sha, len(raw), zlib.compress(raw, 3))
            )
        else:
            try:
                valid = prior_raw[0] == len(raw) and zlib.decompress(prior_raw[1]) == raw
            except zlib.error:
                valid = False
            if not valid:
                raise ValueError("shared original damaged; cursor unchanged")
        rid = self.db.execute(
            """INSERT INTO event(session,k,seen,kind,turn,tool,topic,prefix,sha,parent,meta,seal)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                session,
                k,
                seen,
                meta["kind"],
                meta["turn"],
                meta["tool"],
                title,
                title[:2],
                sha,
                parent,
                packed,
                seal,
            ),
        ).lastrowid
        if parent:
            self.db.execute("INSERT INTO retired VALUES (?,?)", (parent, rid))
        if meta["kind"] in ("retire", "close") and _work_key(meta):
            self._record_close(meta, rid)
        if meta["kind"] == "note":
            prev = self._prior_note(title, rid, meta)
            if prev:
                self.db.execute("INSERT INTO retired VALUES (?,?)", (prev["id"], rid))
        self._index(rid, text)
        from . import catalog

        if not getattr(self, "_catalog_ready", False):
            catalog.install(self.db)
            self._catalog_ready = True
        catalog.index_event(self.db, rid, dict(meta, session=session, key=k))
        return self.base + rid

    def _prior_note(self, title, rid, meta):
        # Title alone identifies an unbound note. A bound note belongs to
        # exactly one recorded contract. Repair and append use the same key.
        row = self.db.execute(
            """SELECT e.* FROM event AS e INDEXED BY versioned
            WHERE e.topic=? AND e.kind='note' AND e.id<? AND json_valid(e.meta)
            AND """
            + _bound_sql(BINDINGS)
            + " ORDER BY e.id DESC LIMIT 1",
            (title, rid, *(meta.get(k, "") for k in BINDINGS)),
        ).fetchone()
        if row:
            self._verified_meta(row)
        return row

    def _index(self, rid, text):
        self.db.execute(
            "INSERT INTO grams(rowid,tokens) VALUES (?,?)",
            (rid, " ".join(dict.fromkeys(grams(fold(text))))),
        )

    def _verified_meta(self, row):
        meta = json.loads(row["meta"])
        if not isinstance(meta, dict):
            raise ValueError("metadata integrity")
        seal = digest(
            jsonline(
                [
                    self.instance,
                    row["session"],
                    row["k"],
                    row["seen"],
                    row["sha"],
                    row["parent"],
                    row["meta"],
                ]
            )
        )
        if (
            seal != row["seal"]
            or any(row[f] != meta[f] for f in ("kind", "tool", "turn"))
            or fold(meta["topic"]) != row["topic"]
        ):
            raise ValueError("metadata integrity")
        return meta

    def _check(self, row):
        meta = self._verified_meta(row)
        r = self.db.execute("SELECT n,buf FROM raw WHERE sha=?", (row["sha"],)).fetchone()
        if not r:
            raise ValueError("missing original")
        raw = zlib.decompress(r["buf"])
        if len(raw) != r["n"] or hashlib.sha256(raw).hexdigest() != row["sha"]:
            raise ValueError("original integrity")
        return raw.decode(), meta

    def _view(self, row, needle="", cap=420, full=False):
        text, meta = self._check(row)
        match = excerpt(text, needle, cap)
        if match is None:
            return None
        offsets, quote = match
        out = dict(
            meta,
            sid=self.base + row["id"],
            key=row["k"],
            session=row["session"],
            recorded_us=row["seen"],
            sha256=row["sha"],
            chars=offsets,
            excerpt=quote,
            verified=True,
            verified_scope="original_bytes_only",
            supersedes=self.base + row["parent"] if row["parent"] else None,
            length=len(text),
            truncated=len(text) > len(quote),
            area="workspace",
            evidence="historical",
        )
        if full:
            out["text"] = text
        return out

    def trace(self, sid, *, at=None):
        row = self.db.execute(
            "SELECT * FROM event WHERE id=? AND id<=?", (self.local_id(sid), self.cutoff(at))
        ).fetchone()
        if row is None:
            raise LookupError("no such evidence at snapshot")
        return self._view(row, full=True)

    def _record_close(self, meta, rid):
        # Keep only a scope hash and retirement watermark, like the per-id
        # retired table. Erasing a closure's prose must not revive old work.
        self.db.execute("""CREATE TABLE IF NOT EXISTS retired_work503(
            family TEXT PRIMARY KEY, first_id INTEGER NOT NULL) WITHOUT ROWID""")
        self.db.execute(
            """INSERT INTO retired_work503 VALUES (?,?)
            ON CONFLICT(family) DO UPDATE SET first_id=min(first_id,excluded.first_id)""",
            (_work_key(meta), rid),
        )

    def _family_closed(self, meta, n):
        family = _work_key(meta)
        if not family:
            return False
        if not self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='retired_work503'"
        ).fetchone():
            return False
        return bool(
            self.db.execute(
                "SELECT 1 FROM retired_work503 WHERE family=? AND first_id<=?", (family, n)
            ).fetchone()
        )

    @contextmanager
    def projection(self, *, live=False):
        """A live marker caps discovery, never hides subsequent withdrawals.

        Explicit historical reads retain their original as-of semantics. Only
        retirement checks use the newer watermark. Never quote newer events.
        """
        if self._projecting:
            old = self._life_floor
            if live:
                self._life_floor = self.cutoff()
            try:
                yield self.life
            finally:
                self._life_floor = old
            return
        self._life_memo.clear()
        self._valid_leaves = set()
        self._life_floor = self.cutoff() if live else 0
        self.life.cache.clear()
        self.life.roots.clear()
        self.life.probes = 0
        self.life_partial = False
        self._life_bytes = 4 * 1024 * 1024
        self._projecting = True
        try:
            yield self.life
        finally:
            self._projecting = False
            self._valid_leaves.clear()

    def life_reason(self, r, n, *, verify_body=False):
        """Current usability only. Evidence bytes and history remain accessible."""
        if not self._projecting:
            with self.projection():
                return self.life_reason(r, n, verify_body=verify_body)
        n = max(n, self._life_floor)
        key = (n, r["id"], r["seal"], verify_body)
        if key not in self._life_memo:
            if len(self._life_memo) >= 512:
                self._life_memo.clear()
            try:
                self._life_memo[key] = self._life_check(r, n, 0, {}, verify_body=verify_body)
            except (LookupError, TypeError, ValueError, zlib.error, RecursionError):
                self.life_partial = True
                self._life_memo[key] = "unverified"
        return self._life_memo[key]

    def _screen(self, text):
        reason = self.life.text_reason(text)
        if (
            reason
            or self.life.probes < MAX_FILES
            or self.life.local is None
            or not isinstance(text, str)
        ):
            return reason
        # An uncached identifier beyond the bounded probe window has never
        # been checked. Don't mistake exhausted capacity for a clean receipt.
        src = self.life.local
        if src:
            for m in ID32.finditer(text):
                key = src.key(m[0], "", "")
                if key and (src, key) not in self.life.cache:
                    self.life_partial = True
                    return "unverified"
        return ""

    def _life_check(self, r, n, depth, checked, *, verify_body=False):
        rid = r["id"]
        if depth > 8 or len(checked) >= 64:
            self.life_partial = True
            return "dependency_unverified"
        if rid in checked:
            return checked[rid]
        checked[rid] = "dependency_unverified"
        # Share only verified leaves inside a pinned SQLite read transaction.
        # Visiting an edge still counts against the depth and node ceilings.
        # A top-level candidate can skip full-body checks. Never reuse such a
        # check as verification of a required source.
        cacheable = depth and self.db.in_transaction and self._reader
        if cacheable:
            leaf = (n, rid, r["seal"])
            if leaf in self._valid_leaves:
                checked[rid] = ""
                return ""
        if r["kind"] in ("retire", "close", "gap"):
            return "closed" if r["kind"] != "gap" else "gap"
        if self.db.execute(
            "SELECT 1 FROM retired WHERE old_id=? AND by_id<=? LIMIT 1", (rid, n)
        ).fetchone():
            return "superseded"
        meta = self._verified_meta(r)
        if meta.get("version") == "recovered":
            return "recovered"
        reason = self.life.meta_reason(meta)
        if reason:
            return reason
        lesson = meta.get("life") == "lesson"
        if depth and lesson:
            return "lesson"
        if not lesson and self._family_closed(meta, n):
            return "closed"
        # Check the whole free-text source within the projection budget.
        scan = _free_text(meta) and self.life.local is not None
        if scan:
            reason = self._screen(meta["topic"])
            if reason:
                return reason
        if depth or scan or verify_body:
            size = self.db.execute("SELECT n FROM raw WHERE sha=?", (r["sha"],)).fetchone()
            if not size:
                return "missing_original"
            if depth and size[0] > _MAX_BODY:
                self.life_partial = True
                return "dependency_unverified"
            if depth or verify_body or size[0] >= 32:
                if size[0] > self._life_bytes:
                    self.life_partial = True
                    return "dependency_unverified" if depth else "unverified"
                self._life_bytes -= size[0]
                text, _ = self._check(r)
                reason = self._screen(text) if scan else ""
                if reason:
                    return reason
        for dep in meta.get("depends_on", ()):
            parent = self.local_id(dep)
            if not 0 < parent < rid:
                return "dependency_unverified"
            row = self.db.execute("SELECT * FROM event WHERE id=?", (parent,)).fetchone()
            if not row:
                return "dependency_missing"
            try:
                reason = self._life_check(row, n, depth + 1, checked)
            except (LookupError, TypeError, ValueError, KeyError, zlib.error, RecursionError):
                self.life_partial = True
                return "dependency_unverified"
            if reason:
                return reason if reason.startswith("dependency_") else "dependency_" + reason
        checked[rid] = ""
        if (
            cacheable
            and not meta.get("depends_on")
            and not meta.get("expires_at")
            and len(self._valid_leaves) < 512
        ):
            self._valid_leaves.add(leaf)
        return ""

    def _quote_ok(self, view):
        return not _free_text(view) or not self._screen(view["excerpt"])

    def _eligible(self, r, n, history, exclude):
        if exclude and (r["session"], r["turn"]) == exclude:
            return False
        if history:
            return True
        return not self.life_reason(r, n)

    @projected
    def lookup(
        self,
        q,
        *,
        at=None,
        limit=3,
        history=False,
        exclude=None,
        intent="search",
        refs=(),
        titles=True,
        role=None,
        max_scan=None,
        bindings=None,
    ):
        """Discover candidates. A lexical hit never authorizes a quote, action or preference."""
        n = self.cutoff(at)
        required = _bindings(bindings)

        def matches(row):
            if not required:
                return True
            try:
                meta = json.loads(row["meta"])
                if not isinstance(meta, dict):
                    raise ValueError("metadata integrity")
            except (ValueError, TypeError, RecursionError):
                self.life_partial = True
                return False
            return all(meta.get(k) == v for k, v in required.items())

        if not 1 <= limit <= 100:
            raise ValueError("limit")
        if intent in {"skip", "edit", "unrelated", "no_recall", "no_store"}:
            return []
        if intent == "continue":
            if len(set(refs)) != 1:
                return []
            r = self.db.execute(
                "SELECT * FROM event WHERE id=? AND id<=?", (self.local_id(refs[0]), n)
            ).fetchone()
            if (
                not r
                or (role and r["kind"] != role)
                or not matches(r)
                or not self._eligible(r, n, False, exclude)
            ):
                return []
            # A frozen citation can identify the old task, never revive it.
            latest = self.cutoff()
            if latest != n and not self._eligible(r, latest, False, exclude):
                return []
            v = self._view(r)
            return [v] if v.get("life") != "lesson" and self._quote_ok(v) else []
        if intent != "search":
            raise ValueError("invalid intent")
        key = fold(q)
        if not 2 <= len(key) <= 4096:
            return []
        if max_scan is None and not history:
            max_scan = max(512, 8 * limit)
        out = {}

        def candidates(ids, params):
            # A frequent word in other jobs should not consume all candidate
            # slots. Match bindings in SQLite before fetching full rows. Limit
            # posting-list work independently. A sentinel reports truncation.
            if not required:
                raise ValueError("bindings required")
            ceiling = 8192
            sql = (
                """WITH probe(id) AS MATERIALIZED ("""
                + ids
                + """ LIMIT ?),
                tail(id) AS (SELECT id FROM probe ORDER BY id DESC LIMIT 1 OFFSET ?)
                SELECT e.*, e.id IS (SELECT id FROM tail) AS overflow504
                FROM probe p JOIN event e ON e.id=p.id
                WHERE e.id IS (SELECT id FROM tail) OR
                CASE WHEN json_valid(e.meta) THEN """
                + _bound_sql(required)
                + """ ELSE 0 END
                ORDER BY e.id DESC"""
            )
            for candidate in self.db.execute(
                sql, (*params, ceiling + 1, ceiling, *required.values())
            ):
                if candidate["overflow504"]:
                    self.life_partial = True
                    break
                yield candidate

        def take(row, term):
            if role and row["kind"] != role:
                return
            if row["id"] in out or not matches(row) or not self._eligible(row, n, history, exclude):
                return
            if row["topic"] and term == row["topic"] and not contains(key, term):
                return
            if (
                row["kind"] == "note"
                and term == key
                and key in row["topic"]
                and not contains(row["topic"], key)
            ):
                return
            view = self._view(row, term)
            if not view and row["topic"] and row["topic"] == fold(term):
                view = self._view(row)
                view["matched_on"] = "topic"
            if view and (history or self._quote_ok(view)):
                out[row["id"]] = view

        if titles and not history:
            direct = (
                candidates(
                    "SELECT id FROM event WHERE topic=? AND id<=? ORDER BY id DESC", (key, n)
                )
                if required
                else self.db.execute(
                    "SELECT * FROM event WHERE topic=? AND id<=? ORDER BY id DESC", (key, n)
                )
            )
            for i, row in enumerate(direct):
                if i >= max_scan:
                    self.life_partial = True
                    break
                take(row, key)
                if len(out) >= limit or (row["kind"] == "note" and out):
                    break
            if out:
                return list(out.values())
        if titles:
            # Probe prefixes of the actual query, never a window of recent subjects.
            remaining = max_scan

            def subjects(field, group):
                nonlocal remaining
                idx = "versioned" if field == "topic" else "titles"
                sql = (
                    f"SELECT * FROM event INDEXED BY {idx} WHERE {field} IN ("
                    + ",".join("?" * len(group))
                    + ") AND id<=?"
                )
                if remaining is None:
                    sql += " AND instr(?,topic)>0 ORDER BY length(topic) DESC,id DESC"
                    return self.db.execute(sql, (*group, n, key))
                if remaining <= 0:
                    self.life_partial = True
                    return ()
                # Bound the index scan *before* sorting by length. A single
                # heavily revised title must not sort the whole archive.
                rows = self.db.execute(sql + " LIMIT ?", (*group, n, remaining + 1))
                found = []
                for r in rows:
                    if not remaining:
                        self.life_partial = True
                        break
                    remaining -= 1
                    if field == "topic" or r["topic"] in key:
                        found.append(r)
                return sorted(found, key=lambda r: (len(r["topic"]), r["id"]), reverse=True)

            if len(key) <= 64:
                names = sorted(
                    {
                        key[i:j]
                        for i in range(len(key) - 1)
                        for j in range(i + 2, len(key) + 1)
                        if (
                            not (
                                key[j - 1].isascii()
                                and key[j - 1].isalnum()
                                and j < len(key)
                                and key[j].isascii()
                                and key[j].isalnum()
                            )
                            and not (
                                i
                                and key[i - 1].isascii()
                                and key[i - 1].isalnum()
                                and key[i].isascii()
                                and key[i].isalnum()
                            )
                        )
                    }
                )
                for j in range(0, len(names), 400):
                    group = names[j : j + 400]
                    for r in subjects("topic", group):
                        take(r, r["topic"])
                        if len(out) >= limit:
                            return list(out.values())
                prefixes = []
            else:
                prefixes = sorted({key[i : i + 2] for i in range(len(key) - 1)})
            for j in range(0, len(prefixes), 400):
                group = prefixes[j : j + 400]
                for r in subjects("prefix", group):
                    take(r, r["topic"])
                    if len(out) >= limit:
                        return list(out.values())
        if len(key) <= 420:
            sql = """SELECT e.* FROM grams g JOIN event e ON e.id=g.rowid
                   WHERE grams MATCH ? AND g.rowid<=? ORDER BY g.rowid DESC"""
            params = (" AND ".join(tokens(key)), n)
            rows = (
                candidates(
                    "SELECT rowid FROM grams WHERE grams MATCH ? AND rowid<=? ORDER BY rowid DESC",
                    params,
                )
                if required and not history
                else self.db.execute(sql, params)
            )
            for i, row in enumerate(rows):
                if max_scan is not None and i >= max_scan:
                    self.life_partial = True
                    if not out and not history and not required and self._life_bytes > 0:
                        # Dense runs of spent leases and retired revisions should
                        # not crowd an older, still valid instruction out of view.
                        # Seek from the first untested id. The inner query limits
                        # the index walk *before* filtering. No full archive scan.
                        # Inexpensive omissions here are hints only. Every result
                        # must pass the same integrity and eligibility checks.
                        spare = """WITH probe(id) AS MATERIALIZED (
                            SELECT rowid FROM grams WHERE grams MATCH ? AND rowid<=?
                            ORDER BY rowid DESC LIMIT 2048)
                            SELECT e.* FROM probe p JOIN event e ON e.id=p.id
                            WHERE e.kind NOT IN ('gap','close','retire')
                            AND NOT EXISTS (SELECT 1 FROM retired r WHERE r.old_id=e.id AND r.by_id<=?)
                            AND coalesce(json_extract(e.meta,'$.life'),'') NOT IN
                                ('disputed','disproved','retired','superseded','closed')
                            AND coalesce(julianday(json_extract(e.meta,'$.expires_at')),1e8)
                                >= julianday('now','-1 second')
                            ORDER BY e.id DESC LIMIT 32"""
                        for candidate in self.db.execute(
                            spare, (" AND ".join(tokens(key)), row["id"], n)
                        ):
                            take(candidate, key)
                            if len(out) >= limit:
                                break
                    break
                take(row, key)
                if len(out) >= limit:
                    break
        return list(out.values())

    def episode(self, sid, *, at=None, radius=6):
        """Visible conversation around a citation. Do not infer a causal edge from proximity."""
        if not 0 <= radius <= 25:
            raise ValueError("radius")
        x = self.trace(sid, at=at)
        n = self.cutoff(at)
        params = (x["session"], x["turn"], n, self.local_id(sid), radius)

        def side(oper, order):
            return list(
                self.db.execute(
                    f"""SELECT * FROM event WHERE session=? AND turn=? AND id<=?
             AND id {oper} ? AND kind NOT IN ('tool_call','tool_result','tool','result')
             AND coalesce(json_extract(meta,'$.version'),'')<>'recovered' ORDER BY id {order} LIMIT ?""",
                    params,
                )
            )

        rows = (
            side("<", "DESC")[::-1]
            + [self.db.execute("SELECT * FROM event WHERE id=?", (self.local_id(sid),)).fetchone()]
            + side(">", "ASC")
        )
        if len(rows) > 1:
            tools = self.db.execute(
                """SELECT * FROM event WHERE session=? AND turn=? AND id BETWEEN ? AND ?
                AND kind IN ('tool_call','tool_result','tool','result') AND coalesce(json_extract(meta,'$.version'),'')<>'recovered' ORDER BY id LIMIT 24""",
                (x["session"], x["turn"], rows[0]["id"], rows[-1]["id"]),
            )
            rows = sorted({r["id"]: r for r in [*rows, *tools]}.values(), key=lambda r: r["id"])
        return [self._view(row, cap=550) for row in rows]

    def crossed(self, hit, other, cutoff, exclude):
        """Test the bounded interval for a gap or an intervening change of work."""
        lo, hi = sorted((self.local_id(hit["sid"]), int(other)))
        if hi == lo:
            return False
        fields = ("object", "topic", "scope", "run")
        tags = {k: hit.get(k) for k in fields}
        end = self.db.execute(
            "SELECT meta FROM event WHERE id=? AND session=? AND id<=?",
            (other, hit["session"], cutoff),
        ).fetchone()
        if not end:
            return True
        endpoint = json.loads(end[0])
        for k in fields:
            if endpoint[k] and tags[k] and tags[k] != endpoint[k]:
                return True
            tags[k] = tags[k] or endpoint[k]
        if hi == lo + 1:
            return False
        rows = self.db.execute(
            """SELECT * FROM event INDEXED BY stream
            WHERE session=? AND id>? AND id<? ORDER BY id LIMIT 193""",
            (hit["session"], lo, hi),
        )
        for i, row in enumerate(rows):
            if i >= 192 or row["kind"] == "gap":
                return True
            if exclude == (row["session"], row["turn"]):
                continue
            meta = json.loads(row["meta"])
            if not any(meta[k] for k in fields) or not self._eligible(row, cutoff, False, exclude):
                continue
            for k in fields:
                if meta[k] and tags[k] and tags[k] != meta[k]:
                    return True
                tags[k] = tags[k] or meta[k]
        return False

    @projected
    def followups(self, sid, *, at=None, exclude=None):
        """Show the first later exchange, without declaring it agreement or correction."""
        cutoff = self.cutoff(at)
        x = self.trace(sid, at=at)
        from .continuity import _long_pause

        rows = self.db.execute(
            """SELECT e.*,raw.n AS size FROM event e INDEXED BY stream
                LEFT JOIN raw ON raw.sha=e.sha WHERE session=? AND id>? AND id<=?
                ORDER BY id LIMIT 192""",
            (x["session"], self.local_id(sid), cutoff),
        )
        out = []
        for r in rows:
            if r["kind"] == "gap" or (r["session"], r["turn"]) == exclude:
                break
            if r["kind"] not in (
                "user",
                "assistant",
                "correction",
                "decision",
            ) or not self._eligible(r, cutoff, False, exclude):
                continue
            if r["size"] is None or r["size"] > 131072:
                break
            v = self._view(r, cap=125)
            if (
                self.crossed(x, r["id"], cutoff, exclude)
                or any(v[k] and x[k] and v[k] != x[k] for k in ("object", "topic", "run", "scope"))
                or (v["turn"] != x["turn"] and _long_pause(x["at"], v["at"]))
            ):
                break
            if v["coverage"] in ("metadata", "gap", "summary"):
                continue
            out.append(
                dict(
                    sid=v["sid"],
                    kind=v["kind"],
                    excerpt=v["excerpt"],
                    chars=v["chars"],
                    truncated=v["truncated"],
                    relation="later_message_not_verified_as_correction",
                )
            )
            if len(out) == 2:
                break
        return out

    @projected
    def neighbours(self, sid, *, at=None, exclude=None):
        """Pointers only. A later turn in the same session can change the subject."""
        snap = at or self.freeze()
        x = self.trace(sid, at=snap)
        cutoff = self.cutoff(snap)
        rid = self.local_id(sid)
        out = {}
        for where, op, order in (("previous", "<", "DESC"), ("next", ">", "ASC")):
            low, high = (1, rid - 1) if op == "<" else (rid + 1, cutoff)
            rows = self.db.execute(
                f"""SELECT * FROM event INDEXED BY stream
                WHERE session=? AND id BETWEEN ? AND ? ORDER BY id {order} LIMIT 192""",
                (x["session"], low, high),
            )
            for r in rows:
                if r["kind"] == "gap":
                    break
                if r["turn"] == x["turn"] or r["kind"] not in ("user", "assistant"):
                    continue
                if not self._eligible(r, cutoff, False, exclude):
                    continue
                out[where] = dict(
                    sid=self.base + r["id"], kind=r["kind"], relation="same_session_other_turn"
                )
                break
        return out

    @projected
    def adjacent(self, sid, *, at=None, exclude=None):
        """Nearest actual messages, including same-turn bursts. Return pointers, not claims."""
        n = self.cutoff(at)
        x = self.trace(sid, at=at)
        out = {}
        for name, op, order in (("previous", "<", "DESC"), ("next", ">", "ASC")):
            rid = self.local_id(sid)
            low, high = (1, rid - 1) if op == "<" else (rid + 1, n)
            rows = self.db.execute(
                f"""SELECT * FROM event INDEXED BY stream
                WHERE session=? AND id BETWEEN ? AND ? ORDER BY id {order} LIMIT 64""",
                (x["session"], low, high),
            )
            for r in rows:
                if r["kind"] == "gap":
                    break
                if r["kind"] in ("user", "assistant") and self._eligible(r, n, False, exclude):
                    out[name] = dict(
                        sid=self.base + r["id"],
                        kind=r["kind"],
                        same_turn=bool(x["turn"] and x["turn"] == r["turn"]),
                    )
                    break
        return out

    @projected
    def clues(self, q, *, at=None, exclude=None, role=None, limit=3):
        """Separate, bounded lexical leads. No semantic equivalence or automatic citation."""
        key = fold(q)
        if not 2 <= len(key) <= 24 or any(ch.isdigit() for ch in key):
            return []
        n = self.cutoff(at)
        anchors = list(
            dict.fromkeys(key[i : i + 2] for i in range(len(key) - 1) if " " not in key[i : i + 2])
        )
        terms = ["x" + s.encode().hex() for s in anchors]
        if len(key) == 2 and not key[0].isascii() and not key[1].isascii():
            terms = ["g" + key.encode().hex()]
        if not terms or (len(key) == 2 and terms[0].startswith("x")):
            return []
        rows = self.db.execute(
            """SELECT e.* FROM grams g JOIN event e ON e.id=g.rowid
               WHERE grams MATCH ? AND g.rowid<=? ORDER BY g.rowid DESC LIMIT 48""",
            (" OR ".join(terms), n),
        )
        out = []
        for row in rows:
            if (role and row["kind"] != role) or not self._eligible(row, n, False, exclude):
                continue
            original, meta = self._check(row)
            if row["kind"] not in ("user", "assistant") or meta["coverage"] in (
                "summary",
                "metadata",
                "gap",
            ):
                continue
            body = fold(original)
            found = [s for s in anchors if s in body]
            if len(key) == 2:
                match = re.search(re.escape(key[0]) + r"[^\s]" + re.escape(key[1]), body)
                if not match:
                    continue
                found = [match.group()]
            elif not found or len(found) * 2 < len(anchors):
                continue
            v = self._view(row, found[0], cap=180)
            if v and self._quote_ok(v):
                out.append(
                    (
                        len(found),
                        dict(
                            sid=v["sid"],
                            kind=v["kind"],
                            chars=v["chars"],
                            excerpt=v["excerpt"],
                            matched=found,
                            basis="partial_lexical_match_only",
                        ),
                    )
                )
        return [v for _, v in sorted(out, key=lambda x: -x[0])[:limit]]

    def recent_turn(self, session):
        r = self.cursor(session)
        if not r:
            return None
        turn = r["reader"].get("turn")
        return (session, turn) if turn and not r["reader"].get("completed") else None

    @projected
    def related(self, tool, *, at=None, limit=3, exclude=None):
        if not tool or not 1 <= limit <= 20:
            return []
        n = self.cutoff(at)
        out = []
        seen = set()
        for i, r in enumerate(
            self.db.execute(
                "SELECT * FROM event WHERE tool=? AND id<=? ORDER BY id DESC", (tool, n)
            )
        ):
            if i >= 512:
                self.life_partial = True
                break
            if not self._eligible(r, n, False, exclude):
                continue
            pair = (r["session"], r["turn"], json.loads(r["meta"])["call"])
            if pair in seen:
                continue
            view = self._view(r)
            if not self._quote_ok(view):
                continue
            seen.add(pair)
            out.append(view)
            if len(out) == limit:
                break
        return out

    def call_chain(self, sid, *, at=None):
        x = self.trace(sid, at=at)
        if not x["call"]:
            return []
        rows = self.db.execute(
            "SELECT * FROM event WHERE session=? AND turn=? AND id<=? ORDER BY id",
            (x["session"], x["turn"], self.cutoff(at)),
        )
        return [self._view(row) for row in rows if json.loads(row["meta"])["call"] == x["call"]]

    def rebuild(self):
        self._life_memo.clear()
        self._valid_leaves = set()
        with self.db:
            self.db.execute("DELETE FROM grams")
            for r in self.db.execute("SELECT * FROM event"):
                text, meta = self._check(r)
                self._index(r["id"], text)
                if r["kind"] in ("retire", "close") and _work_key(meta):
                    self._record_close(meta, r["id"])
        return self.stats()

    def stats(self):
        counts = dict(self.db.execute("SELECT kind,count(*) FROM event GROUP BY kind"))
        raw, n, z = self.db.execute(
            "SELECT count(*),coalesce(sum(n),0),coalesce(sum(length(buf)),0) FROM raw"
        ).fetchone()
        indexed = self.db.execute("SELECT count(*) FROM grams").fetchone()[0]
        return dict(
            counts=counts,
            events=sum(counts.values()),
            originals=raw,
            bytes=n,
            compressed_bytes=z,
            indexed=indexed,
            frozen=self.freeze(),
            on_disk=sum(
                f.stat().st_size for f in self.path.parent.glob(self.path.name + "*") if f.is_file()
            ),
        )

    def export(self, *, at=None):
        for row in self.db.execute(
            "SELECT * FROM event WHERE id<=? ORDER BY id", (self.cutoff(at),)
        ):
            yield self._view(row, full=True)

    def forget(self, sid):
        """Logical erasure; replay of the same source id is explicitly suppressed."""
        self._life_memo.clear()
        self._valid_leaves = set()
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute(
                "SELECT * FROM event WHERE id=?", (self.local_id(sid),)
            ).fetchone()
            if not row:
                raise LookupError("no such event")
            if row["kind"] == "gap":
                from .recovery import forget_link

                forget_link(self, row["id"])
            self.db.execute(
                "INSERT INTO tombstone VALUES (?,?)", (row["session"], digest(row["k"]))
            )
            self.db.execute("DELETE FROM grams WHERE rowid=?", (row["id"],))
            self.db.execute("DELETE FROM event WHERE id=?", (row["id"],))
            self.db.execute(
                "DELETE FROM raw WHERE sha=? AND NOT EXISTS(SELECT 1 FROM event WHERE sha=?)",
                (row["sha"], row["sha"]),
            )
        return True
