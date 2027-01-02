"""Pre-compaction rescue for the existing opt-in journal.

The SDK checkpoints an opaque journal locator on the first successful user
append. A new session may resolve it only through the existing committed
compression path. No transcript copies, replays or synthesized user turns.
The optional provider audits coverage, never promises a v2 checkpoint.
"""

import hashlib
import json
import re
import sqlite3
import zlib
from contextlib import closing
from pathlib import Path

from hermes_sdk.memory import MemoryProvider

from .client import DATA, LOG, PROFILE, dump, sha

_ROUTE = DATA / "compression37.sqlite3"
_HEX = re.compile("[0-9a-f]{64}")


def _open(path, mode="ro"):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=0.025)
    db.execute("pragma trusted_schema=off")
    return db


def _route(db, session):
    sid = sha(session)
    row = db.execute("SELECT root,epoch FROM path WHERE sid=?", (sid,)).fetchone()
    if not row or not _HEX.fullmatch(row[0]) or type(row[1]) is not int or row[1] < 0:
        raise ValueError("route unavailable")
    if row[0] != sid and not row[1]:
        raise ValueError("unconfirmed route")
    return row[0]


def _key(owner, root):
    return sha(dump(["journal504", str(PROFILE), owner, root]))


def _journal(owner, project):
    ident = sha("hermes:" + sha(owner + "|" + project))
    return DATA / "experience5" / (ident + ".sqlite3")


def project_for(record, session, default):
    """Resolve a session-only scope. Workspace scopes never use this registry."""
    try:
        with closing(_open(_ROUTE)) as db:
            db.execute("BEGIN")
            root = _route(db, session)
            key = _key(record["owner"], root)
            row = None
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='journal504'"
            ).fetchone():
                row = db.execute(
                    "SELECT project,instance,seal FROM journal504 WHERE k=?", (key,)
                ).fetchone()
        if not row:
            # A missing predecessor is a gap, never a reason to scan other journals.
            record["_rescue_new"] = key
            record["rescue504"] = "missing_predecessor" if root != sha(session) else "new"
            return default
        project, instance, seal = row
        if not _HEX.fullmatch(project) or seal != sha(dump([key, project, instance])):
            raise ValueError("invalid locator")
        if project != default:
            path = _journal(record["owner"], project)
            with closing(_open(path)) as prior:
                settings = dict(
                    prior.execute("SELECT k,v FROM settings WHERE k IN ('project','instance')")
                )
                if settings != {"instance": instance, "project": path.stem}:
                    raise ValueError("journal replaced")
        record["rescue504"] = "linked" if project != default else "local"
        return project
    except Exception as exc:
        record["rescue504"] = "unavailable"
        LOG.warning("Sumeru journal continuity unavailable %s", type(exc).__name__)
        return default


def confirm(record, scope, snapshot):
    """Called only after an accepted append. Rollback, never replace a competing binding."""
    key = record.pop("_rescue_new", None)
    if not key or record.get("omit"):
        return
    try:
        from .evidence import _enabled

        if not _enabled():
            return
        instance = snapshot.partition(".")[0]
        if not re.fullmatch("[0-9a-f]{32}", instance):
            raise ValueError("invalid instance")
        project = scope["project"]
        with closing(_open(_ROUTE, "rw")) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if key != _key(scope["owner"], _route(db, scope["session"])):
                raise ValueError("route changed")
            db.execute("""CREATE TABLE IF NOT EXISTS journal504(
                k TEXT PRIMARY KEY,project TEXT,instance TEXT,seal TEXT) WITHOUT ROWID""")
            seal = sha(dump([key, project, instance]))
            db.execute(
                "INSERT OR IGNORE INTO journal504 VALUES (?,?,?,?)", (key, project, instance, seal)
            )
            if db.execute("SELECT seal FROM journal504 WHERE k=?", (key,)).fetchone() != (seal,):
                raise ValueError("competing locator")
            if not _enabled():
                raise ValueError("paused")
        if record.get("rescue504") == "new":
            record["rescue504"] = "checkpointed"
    except Exception as exc:
        record["rescue504"] = "unavailable"
        LOG.warning("Sumeru journal checkpoint unavailable %s", type(exc).__name__)


def _passive(owner, session):
    """Verify only user records retained and sealed by the existing ledger."""
    with closing(_open(_ROUTE)) as routes:
        root = _route(routes, session)
    with closing(_open(DATA / "passive" / (owner + ".sqlite3"))) as db:
        db.execute("BEGIN")
        sql = """SELECT a.id,a.root,a.tid,a.kind,
                 CASE WHEN length(CAST(a.body AS blob))<=262144 THEN a.body END,
                 a.project,a.model,a.at,a.ev,s.hash
                 FROM agent37 a LEFT JOIN seal38 s ON s.id=a.id
                 WHERE a.root=? AND a.kind='user' ORDER BY a.id DESC LIMIT 33"""
        seen = {}
        rows = db.execute(sql, (root,)).fetchall()
        for row in rows[:32]:
            if row[4] is None or sha(dump(row[:-1])) != row[-1]:
                continue
            scope = db.execute(
                """SELECT json_extract(body,'$.sid') FROM agent37
                                  WHERE root=? AND tid=? AND kind='scope'""",
                (root, row[2]),
            ).fetchone()
            if (
                scope
                and scope[0]
                and db.execute(
                    "SELECT active FROM visibility WHERE sid=? ORDER BY tx DESC LIMIT 1", scope
                ).fetchone()
                != (1,)
            ):
                continue
            key = sha(json.loads(row[4])["text"])
            seen[key] = seen.get(key, 0) + 1
    return seen, len(rows) > 32


class RescueMemoryProvider(MemoryProvider):
    """Optional API v1 coverage audit. No transcript or replay crosses the provider boundary."""

    name = "sumeru-recall"

    def is_available(self):
        return True

    def get_tool_schemas(self):
        return []

    def initialize(self, session_id, **kwargs):
        from .hooks import owner

        self._home = kwargs.get("hermes_home")
        self._platform = kwargs.get("platform")
        self._principal = kwargs.get("user_id")
        self.session = session_id
        self.last_rescue = {"status": "idle"}
        self.bound = None
        platform = kwargs.get("platform")
        home = kwargs.get("hermes_home")
        if (
            home
            and Path(home).resolve() == PROFILE
            and platform in ("desktop", "tui", "cli")
            and (kwargs.get("agent_context") or "primary") == "primary"
            and not kwargs.get("parent_session_id")
        ):
            self.bound = owner(platform, kwargs.get("user_id"), session_id)

    def on_session_switch(self, new_session_id, **kwargs):
        # A new session is not proof that the previous principal still owns it.
        if (
            self.bound
            and not kwargs.get("reset")
            and not kwargs.get("user_id")
            and not self._principal
            and self._platform in ("desktop", "cli", "tui")
            and kwargs.get("parent_session_id") in (None, "", self.session)
        ):
            kwargs.setdefault("hermes_home", self._home)
            kwargs.setdefault("platform", self._platform)
            kwargs.pop("parent_session_id", None)
        self.initialize(new_session_id, **kwargs)

    def on_pre_compress(self, messages):
        """Check a bounded tail against active journal digests; no raw fallback."""
        from .evidence import _enabled
        from .handoff import _local_profile, paused

        self.last_rescue = {"status": "unavailable"}
        try:
            if not self.bound or not self.session or paused() or not _local_profile():
                return ""
            if not _enabled() or self.bound.startswith("cli-"):
                seen, limited = _passive(self.bound, self.session)
                return self._sample(messages, seen, limited, "ledger")
            rec = {"owner": self.bound}
            local = sha(dump([str(PROFILE), "session", self.session]))
            project = project_for(rec, self.session, local)
            if rec.get("rescue504") not in ("linked", "local"):
                return ""
            path = _journal(self.bound, project)
            with closing(_open(path)) as db:
                db.execute("BEGIN")
                # Bound the *source* window before checking role or retirement.
                # A forgotten event is removed from event and cannot be counted.
                rows = db.execute("""SELECT e.sha,e.kind,e.id,e.session
                         FROM event e ORDER BY e.id DESC LIMIT 97""").fetchall()
                seen = {}
                budget = 2 * 1024 * 1024
                with closing(_open(_ROUTE)) as paths:
                    paths.execute("BEGIN")
                    root = _route(paths, self.session)
                    for value, kind, rowid, sid in rows[:96]:
                        if (
                            kind != "user"
                            or db.execute(
                                "SELECT 1 FROM retired WHERE old_id=?", (rowid,)
                            ).fetchone()
                        ):
                            continue
                        if _route(paths, sid) != root:
                            continue
                        blob = db.execute(
                            "SELECT n,buf FROM raw WHERE sha=? AND n BETWEEN 0 AND ? AND length(buf)<=262144",
                            (value, min(budget, 262144)),
                        ).fetchone()
                        if not blob:
                            continue
                        n, buf = blob
                        budget -= n
                        decoder = zlib.decompressobj()
                        content = decoder.decompress(buf, n + 1)
                        if (
                            not decoder.eof
                            or decoder.unused_data
                            or len(content) != n
                            or hashlib.sha256(content).hexdigest() != value
                        ):
                            continue
                        seen[value] = seen.get(value, 0) + 1
            return self._sample(messages, seen, len(rows) > 96, "journal")
        except Exception as exc:
            LOG.warning("Sumeru pre-compression audit unavailable %s", type(exc).__name__)
        return ""

    def _sample(self, messages, seen, limited, basis):
        checked = matched = 0
        for item in reversed(messages[-96:]):
            if not isinstance(item, dict) or item.get("role") != "user":
                continue
            checked += 1
            text = item.get("content")
            if isinstance(text, str) and 0 < len(text) <= 65536:
                key = sha(text)
                if seen.get(key, 0):
                    seen[key] -= 1
                    matched += 1
        self.last_rescue = dict(
            status="sampled" if checked and matched == checked else "gap",
            checked=checked,
            digest_matches=matched,
            bounded=limited or len(messages) > 96,
            basis=basis,
        )
        if matched < checked:
            LOG.info("Sumeru pre-compression source gap %d/%d", checked - matched, checked)
        return ""
