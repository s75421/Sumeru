"""Bounded, session-visible receipt index. Never edit, copy or delete ledger bodies."""

import json
import re
import time
from functools import lru_cache

from .jobs import _stamp
from .ledger import active_row, digest, enc
from .life503 import View


def index(c, event, rows):
    witnesses = [
        (event, i, row["ref"])
        for i, row in enumerate(rows)
        if row.get("ref")
        and (row.get("retirement") or "expires_at" in row)
        and row.get("kind") == "job"
        and row.get("gap") in (None, "", "reduced")
    ]
    if not witnesses or not event:
        return
    item = c.execute("SELECT root,ev,project,body FROM agent37 WHERE id=?", (event,)).fetchone()
    seal = digest(enc(list(item)))
    c.execute("""CREATE TABLE IF NOT EXISTS retired503(
        root TEXT,ref TEXT,space TEXT,tool TEXT,origin INTEGER,pos INTEGER,seal TEXT,
        PRIMARY KEY(root,ref,space,tool,origin,pos)) WITHOUT ROWID""")
    c.executemany(
        "INSERT OR IGNORE INTO retired503 VALUES(?,?,?,?,?,?,?)",
        [
            (item["root"], ref, item["project"] or "一般", rows[pos]["tool"], n, pos, seal)
            for n, pos, ref in witnesses
        ],
    )


class Guard:
    """One view per retrieval, using the caller's connection and exact handoff bounds."""

    def __init__(self, c, scope, view=None):
        self.c, self.scope = c, scope
        self.view = view if view is not None else View()
        self.cache = {}
        # An event can be a large list with many terminal items. Decode it
        # once within this request, without caching across visibility changes.
        self._packet = lru_cache(maxsize=6)(lambda num: Guard._read(c, num))
        self.at = time.time()
        self.available = (
            c.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='retired503'"
            ).fetchone()
            is not None
        )

    @staticmethod
    def _read(c, num):
        hit = c.execute(
            """SELECT root,ev,project,body,tid FROM agent37
            WHERE id=? AND kind='jobs'""",
            (num,),
        ).fetchone()
        if not hit or not active_row(c, hit):
            return None
        return hit["root"], digest(enc(list(hit)[:4])), json.loads(hit["body"])["rows"]

    def _lookup(self, ref, workspace="", tool=""):
        if not self.available:
            return ()
        key = (ref, workspace, tool)
        if key in self.cache:
            return self.cache[key]
        out = []
        for root, cutoff in self.scope:
            # Do not scan the 180-receipt history or assume the last delivery wins.
            sql = "SELECT origin,pos,seal,space,tool FROM retired503 WHERE root=? AND ref=? AND origin<=?"
            args = [root, ref, cutoff]
            if workspace:
                sql += " AND space=?"
                args.append(workspace)
            if tool:
                sql += " AND tool=?"
                args.append(tool)
            entries = self.c.execute(sql + " ORDER BY space, tool, origin, pos LIMIT 17", args)
            for i, (num, pos, seal, space, owner) in enumerate(entries):
                if i == 16:
                    # An exhausted bound is uncertainty, never permission to resume.
                    out.append((workspace, tool, "", "", "uncertain"))
                    break
                packet = self._packet(num)
                if not packet:
                    continue
                if packet[:2] != (root, seal) or not 0 <= pos < len(packet[2]):
                    out.append((space, owner, "", "", "uncertain"))
                    continue
                row = packet[2][pos]
                reason = row.get("retirement")
                until = _stamp(row.get("expires_at"))
                if not reason and until is not None and until <= self.at:
                    reason = "expired"
                if reason and row.get("ref") == ref:
                    out.append(
                        (
                            space,
                            row.get("tool", ""),
                            row.get("source_instance", ""),
                            row.get("generation_id", ""),
                            reason,
                        )
                    )
        self.cache[key] = out
        return out

    def reason(self, row):
        ref = row.get("ref")
        if not ref or row.get("kind", "job") != "job":
            return ""
        space, tool = row.get("workspace") or "一般", row.get("tool", "")
        if row.get("retirement"):
            return row["retirement"]
        if reason := self.view.reason(ref, tool, space):
            return reason
        for project, owner, src, generation, reason in self._lookup(ref, space, tool):
            if project and project != space or owner and owner != tool:
                continue
            if src and row.get("source_instance") and src != row["source_instance"]:
                continue
            if generation and row.get("generation_id") and generation != row["generation_id"]:
                continue
            return reason
        return (
            "expired" if (ts := _stamp(row.get("expires_at"))) is not None and ts <= self.at else ""
        )

    def text(self, text, workspace=""):
        if not isinstance(text, str) or not text:
            return ""
        if reason := self.view.text_reason(text):
            return reason
        if self.available:
            # Text lacks a tool binding. Neither common words nor bare numbers
            # may suppress a quotation. Check code-like literals in one index probe.
            keys = set()
            for match in re.finditer(r"[A-Za-z0-9_]+(?:[-.][A-Za-z0-9_]+)*", text):
                key = match[0]
                if (
                    3 <= len(key) <= 180
                    and (len(key) >= 5 or "-" in key or "_" in key)
                    and re.search("[0-9]", key)
                    and re.search("[A-Za-z]", key)
                ):
                    keys.add(key)
            if keys:
                values = sorted(keys, key=lambda k: (-len(k), k))[:128]
                sql = (
                    "SELECT DISTINCT ref FROM retired503 WHERE root=? AND origin<=? AND ref IN ("
                    + ",".join("?" * len(values))
                    + ")"
                )
                for root, cutoff in self.scope:
                    for (key,) in self.c.execute(sql, (root, cutoff, *values)):
                        hits = self._lookup(key, workspace)
                        if hits:
                            return hits[0][-1]
        return ""
