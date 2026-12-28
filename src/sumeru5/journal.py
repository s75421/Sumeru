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
from pathlib import Path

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
    def __init__(self, root, project, timeout=0.6, *, reader=False):
        if not project or not isinstance(project, str):
            raise ValueError("empty project")
        self.project = project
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

    def append(self, session, events, *, cursor=None, previous=None):
        if not session or not isinstance(session, str):
            raise ValueError("missing session")
        ids = []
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
        if not self.db.execute("SELECT 1 FROM raw WHERE sha=?", (sha,)).fetchone():
            self.db.execute(
                "INSERT INTO raw VALUES (?,?,?)", (sha, len(raw), zlib.compress(raw, 3))
            )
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
        if meta["kind"] == "note":
            prev = self.db.execute(
                "SELECT id FROM event INDEXED BY versioned WHERE topic=? AND kind='note' AND id<? ORDER BY id DESC LIMIT 1",
                (title, rid),
            ).fetchone()
            if prev:
                self.db.execute("INSERT INTO retired VALUES (?,?)", (prev[0], rid))
        self._index(rid, text)
        return self.base + rid

    def _index(self, rid, text):
        self.db.execute(
            "INSERT INTO grams(rowid,tokens) VALUES (?,?)",
            (rid, " ".join(dict.fromkeys(grams(fold(text))))),
        )

    def _check(self, row):
        meta = json.loads(row["meta"])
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

    def _eligible(self, r, n, history, exclude):
        if exclude and (r["session"], r["turn"]) == exclude:
            return False
        if history:
            return True
        if r["kind"] in ("retire", "close", "gap"):
            return False
        return not self.db.execute(
            "SELECT 1 FROM retired WHERE old_id=? AND by_id<=? LIMIT 1", (r["id"], n)
        ).fetchone()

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
    ):
        """Discover candidates. A lexical hit never authorizes a quote, action or preference."""
        n = self.cutoff(at)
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
            return (
                [self._view(r)]
                if r and (not role or r["kind"] == role) and self._eligible(r, n, history, exclude)
                else []
            )
        if intent != "search":
            raise ValueError("invalid intent")
        key = fold(q)
        if not 2 <= len(key) <= 4096:
            return []
        out = {}

        def take(row, term):
            if role and row["kind"] != role:
                return
            if row["id"] in out or not self._eligible(row, n, history, exclude):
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
            if view:
                out[row["id"]] = view

        if titles and not history:
            direct = self.db.execute(
                "SELECT * FROM event WHERE topic=? AND id<=? ORDER BY id DESC", (key, n)
            )
            for row in direct:
                take(row, key)
                if len(out) >= limit or (row["kind"] == "note" and out):
                    break
            if out:
                return list(out.values())
        if titles:
            # Probe prefixes of the actual query, never a window of recent subjects.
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
                    sql = (
                        "SELECT * FROM event WHERE topic IN ("
                        + ",".join("?" * len(group))
                        + ") AND id<=? ORDER BY length(topic) DESC,id DESC"
                    )
                    for r in self.db.execute(sql, (*group, n)):
                        take(r, r["topic"])
                        if len(out) >= limit:
                            return list(out.values())
                prefixes = []
            else:
                prefixes = sorted({key[i : i + 2] for i in range(len(key) - 1)})
            for j in range(0, len(prefixes), 400):
                group = prefixes[j : j + 400]
                sql = (
                    "SELECT * FROM event WHERE prefix IN ("
                    + ",".join("?" * len(group))
                    + ") AND id<=? AND instr(?,topic)>0 ORDER BY length(topic) DESC,id DESC"
                )
                for r in self.db.execute(sql, (*group, n, key)):
                    take(r, r["topic"])
                    if len(out) >= limit:
                        return list(out.values())
        if len(key) <= 420:
            sql = """SELECT e.* FROM grams g JOIN event e ON e.id=g.rowid
                   WHERE grams MATCH ? AND g.rowid<=? ORDER BY g.rowid DESC"""
            for row in self.db.execute(sql, (" AND ".join(tokens(key)), n)):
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
             ORDER BY id {order} LIMIT ?""",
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
                AND kind IN ('tool_call','tool_result','tool','result') ORDER BY id LIMIT 24""",
                (x["session"], x["turn"], rows[0]["id"], rows[-1]["id"]),
            )
            rows = sorted({r["id"]: r for r in [*rows, *tools]}.values(), key=lambda r: r["id"])
        return [self._view(row, cap=550) for row in rows]

    def followups(self, sid, *, at=None, exclude=None):
        """Show the first later exchange, without declaring it agreement or correction."""
        rows = self.db.execute(
            """SELECT * FROM event WHERE session=? AND id>? AND id<=?
                AND kind IN ('user','assistant','correction','decision','close','retire')
                ORDER BY id LIMIT 2""",
            (self.trace(sid, at=at)["session"], self.local_id(sid), self.cutoff(at)),
        )
        return [
            dict(
                sid=self.base + r["id"],
                kind=r["kind"],
                excerpt=self._view(r, cap=125)["excerpt"],
                relation="later_message_not_verified_as_correction",
            )
            for r in rows
            if not exclude or (r["session"], r["turn"]) != exclude
        ]

    def neighbours(self, sid, *, at=None, exclude=None):
        """Pointers only. A later turn in the same session can change the subject."""
        snap = at or self.freeze()
        x = self.trace(sid, at=snap)
        p = (x["session"], x["turn"], self.cutoff(snap), self.local_id(sid))
        out = {}
        for where, op, order in (("previous", "<", "DESC"), ("next", ">", "ASC")):
            rows = self.db.execute(
                f"""SELECT * FROM event INDEXED BY stream
                WHERE session=? AND turn<>? AND id<=? AND id {op} ? AND kind IN ('user','assistant')
                ORDER BY id {order} LIMIT 1""",
                p,
            )
            r = rows.fetchone()
            if r and not (exclude and (r["session"], r["turn"]) == exclude):
                out[where] = dict(
                    sid=self.base + r["id"], kind=r["kind"], relation="same_session_other_turn"
                )
        return out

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
            if v:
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

    def related(self, tool, *, at=None, limit=3, exclude=None):
        if not tool or not 1 <= limit <= 20:
            return []
        n = self.cutoff(at)
        out = []
        seen = set()
        for r in self.db.execute(
            "SELECT * FROM event WHERE tool=? AND id<=? ORDER BY id DESC", (tool, n)
        ):
            pair = (r["session"], r["turn"], json.loads(r["meta"])["call"])
            if pair in seen or not self._eligible(r, n, False, exclude):
                continue
            seen.add(pair)
            out.append(self._view(r))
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
        with self.db:
            self.db.execute("DELETE FROM grams")
            for r in self.db.execute("SELECT * FROM event"):
                self._index(r["id"], self._check(r)[0])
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
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute(
                "SELECT * FROM event WHERE id=?", (self.local_id(sid),)
            ).fetchone()
            if not row:
                raise LookupError("no such event")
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
