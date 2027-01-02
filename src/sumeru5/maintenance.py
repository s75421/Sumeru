"""Bounded incremental checks for the local installation. No model, network, or text in receipts."""

from __future__ import annotations

import json
import re
import sqlite3
import time
import zlib
from pathlib import Path

from . import catalog
from .journal import Journal, _work_key, fold, grams, jsonline, stamp
from .life503 import View

KEY = "maintenance.v1"
REVIEW_INTERVAL = 24 * 3600
ROW_CAP = 512 * 1024


def open_bank(path):
    """Maintenance never derives a project from a text query or creates an empty bank."""
    p = Path(path).absolute()
    if (
        not re.fullmatch(r"[a-f0-9]{64}\.sqlite3", p.name)
        or not p.is_file()
        or p.is_symlink()
        or p.resolve() != p
        or getattr(p.lstat(), "st_file_attributes", 0) & 0x400
    ):
        raise ValueError("unsafe path")
    c = sqlite3.connect(p.as_uri() + "?mode=rw", uri=True, timeout=0.04)
    try:
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA secure_delete=ON")
        c.execute("PRAGMA cache_size=-1536")
        if c.execute("pragma user_version").fetchone()[0] != 500:
            raise ValueError("wrong schema")
        ids = dict(c.execute("SELECT k,v FROM settings WHERE k in ('instance','project')"))
        if ids.get("project") != p.stem or not re.fullmatch(
            "[a-f0-9]{32}", ids.get("instance", "")
        ):
            raise ValueError("wrong bank")
        obj = Journal.__new__(Journal)
        obj.life, obj._life_memo, obj._projecting = View(), {}, False
        obj.db, obj.path, obj.instance, obj.project, obj.fingerprint = (
            c,
            p,
            ids["instance"],
            None,
            None,
        )
        obj.base = (5 * 10**16 + int(obj.instance[:13], 16)) * 10**11
        return obj
    except BaseException:
        c.close()
        raise


def exists(c, table):
    return (
        c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        is not None
    )


def _state(c):
    row = c.execute("SELECT v FROM settings WHERE k=?", (KEY,)).fetchone()
    return (
        json.loads(row[0])
        if row
        else {
            "high": 0,
            "until": 0,
            "review": 0,
            "rounds": 0,
            "last_cycle": 0,
            "rows_checked": 0,
            "indexes_fixed": 0,
            "classified": 0,
        }
    )


def _gap_totals(c):
    total = c.execute("SELECT count(*) FROM event WHERE kind='gap'").fetchone()[0]
    summary = {"recorded": total, "repaired": 0, "excluded": 0, "forgotten": 0}
    if total and exists(c, "sm5_recovery"):
        for status, count in c.execute(
            "SELECT outcome,count(*) FROM sm5_recovery GROUP BY outcome"
        ):
            if status in ("repaired", "excluded", "forgotten"):
                summary[status] = count
    summary["pending"] = max(
        0, total - summary["repaired"] - summary["excluded"] - summary["forgotten"]
    )
    return summary


def health(j, local=False):
    c = j.db
    state = _state(c)
    high = state["high"]
    tail = int(j.freeze().split(".")[-1])
    issue_counts = {}
    if exists(c, "sm5_problem"):
        issue_counts = dict(c.execute("SELECT code,count(*) FROM sm5_problem GROUP BY code"))
    remaining = c.execute("SELECT count(*) FROM event WHERE id>?", (high,)).fetchone()[0]
    gaps = _gap_totals(c)
    report = {
        "schema": 1,
        "status": "attention"
        if issue_counts or gaps["pending"]
        else "pending"
        if remaining or state["until"] or not state.get("checked_at")
        else "ok",
        "last_check": state.get("checked_at"),
        "checked_through": high,
        "latest_id": tail,
        "new_pending": remaining,
        "review_active": bool(state["until"]),
        "cycles": state["rounds"],
        "checked_total": state["rows_checked"],
        "index_repairs": state["indexes_fixed"],
        "catalog_writes": state["classified"],
        "problems": issue_counts,
        "gaps": gaps,
    }
    if local:
        report["snapshot"] = j.freeze()
        report["class_counts"] = (
            dict(c.execute("SELECT role,count(*) FROM catalog_v1 GROUP BY role"))
            if exists(c, "catalog_v1")
            else {}
        )
        report["gaps"]["details"] = []
        if gaps["recorded"]:
            extra = (
                "r.outcome,r.reason,r.repair_id" if exists(c, "sm5_recovery") else "NULL,NULL,NULL"
            )
            join = "LEFT JOIN sm5_recovery r ON r.gap_id=e.id" if exists(c, "sm5_recovery") else ""
            for row in c.execute(
                f"SELECT e.id,{extra} FROM event e {join} WHERE e.kind='gap' ORDER BY e.id DESC LIMIT 20"
            ):
                report["gaps"]["details"].append(
                    dict(
                        sid=str(j.base + row[0]),
                        outcome=row[1] or "pending",
                        reason=row[2],
                        repair_sid=str(j.base + row[3]) if row[3] else None,
                    )
                )
    return report


def _search_ok(c, rid, text, *, start=0, window=None):
    # One FTS5 column, one occurrence per normalized token. Count plus exact membership catches
    # replacing a record with a different one even when row counts are unchanged.
    expected = list(dict.fromkeys(grams(fold(text))))
    count = c.execute("SELECT sz FROM grams_docsize WHERE id=?", (rid,)).fetchone()
    if not count:
        return False
    n = 0
    for byte in count[0]:
        n = (n << 7) | (byte & 127)
    if len(expected) != n:
        return False
    stop = min(n, start + window) if window else n
    for i in range(start, stop, 96):
        phrase = " AND ".join(expected[i : min(i + 96, stop)])
        if not c.execute(
            "SELECT 1 FROM grams WHERE rowid=? AND grams MATCH ?", (rid, phrase)
        ).fetchone():
            return False
    return True if stop >= n else None


def _lineage(j, row, st):
    c = j.db
    parent = row["parent"]
    if not parent and row["kind"] == "note":
        prior = j._prior_note(row["topic"], row["id"], j._verified_meta(row))
        if prior:
            parent = prior["id"]
    if (
        not parent
        or c.execute(
            "SELECT 1 FROM retired WHERE old_id=? AND by_id<=?", (parent, row["id"])
        ).fetchone()
    ):
        return
    prior = c.execute("SELECT * FROM event WHERE id=?", (parent,)).fetchone()
    if prior is not None:
        j._check(prior)
        c.execute("INSERT OR IGNORE INTO retired VALUES (?,?)", (parent, row["id"]))
        st["indexes_fixed"] += 1


def _check_row(j, row, st, field):
    c = j.db
    rid = row["id"]
    try:
        if (row["rawsize"] or 0) > ROW_CAP:
            raise OverflowError
        text, meta = j._check(row)
        if (
            meta["kind"] in ("retire", "close")
            and _work_key(meta)
            and not j._family_closed(meta, rid)
        ):
            j._record_close(meta, rid)
            st["indexes_fixed"] += 1
        _lineage(j, row, st)
    except (ValueError, zlib.error, KeyError, TypeError, OverflowError) as exc:
        code = "over_check_budget" if isinstance(exc, OverflowError) else "source_integrity"
        c.execute("INSERT OR REPLACE INTO sm5_problem VALUES(?,?)", (rid, code))
        return True
    slot = "partial_" + field
    progress = st.get(slot, {})
    offset = progress.get("offset", 0) if progress.get("seal") == row["seal"] else 0
    valid = _search_ok(c, rid, text, start=offset, window=6144)
    if valid is None:
        st[slot] = dict(seal=row["seal"], offset=offset + 6144)
        return False
    st.pop(slot, None)
    if c.execute("SELECT 1 FROM sm5_problem WHERE id=?", (rid,)).fetchone():
        c.execute("DELETE FROM sm5_problem WHERE id=?", (rid,))
    if row["prefix"] != row["topic"][:2]:
        c.execute("UPDATE event SET prefix=? WHERE id=?", (row["topic"][:2], rid))
        st["indexes_fixed"] += 1
    if not valid:
        c.execute("DELETE FROM grams WHERE rowid=?", (rid,))
        j._index(rid, text)
        if not _search_ok(c, rid, text):
            raise sqlite3.DatabaseError("failed derived readback")
        st["indexes_fixed"] += 1
    record = dict(meta, session=row["session"], key=row["k"])
    if not catalog.index_matches(c, rid, record) and catalog.index_event(c, rid, record):
        st["classified"] += 1
    if not catalog.index_matches(c, rid, record):
        raise sqlite3.DatabaseError("failed category readback")
    return True


def sweep(j, *, limit=72, budget=0.075, can_write=lambda: True, review=False):
    """Cursor and repairs commit together. Freeze the high end of a review before new writes."""
    if not can_write():
        return {"status": "paused"}
    c = j.db
    start = time.monotonic()
    if not 1 <= limit <= 512 or not 0 < budget <= 5:
        raise ValueError("invalid budget")

    def cancel():
        if not can_write():
            raise InterruptedError("paused")

    before = _state(c)
    if (
        not review
        and before.get("checked_at")
        and not before["until"]
        and 0 <= time.time() - before["last_cycle"] < REVIEW_INTERVAL
        and int(j.freeze().split(".")[-1]) == before["high"]
        and exists(c, "catalog_v1")
    ):
        return dict(health(j), checked=0, elapsed_ms=round(1000 * (time.monotonic() - start), 2))
    with c:
        c.execute("BEGIN")
        cancel()
        missing = not exists(c, "catalog_v1")
        catalog.install(c)
        c.execute(
            "CREATE TABLE IF NOT EXISTS sm5_problem(id INTEGER PRIMARY KEY REFERENCES event(id) ON DELETE CASCADE,code TEXT NOT NULL)"
        )
        st = _state(c)
        tail = int(j.freeze().split(".")[-1])
        if st["high"] > tail or st["until"] > tail:
            raise ValueError("regressed sequence")
        now = time.time()
        if not st["until"] and (
            review or missing or now - st["last_cycle"] >= REVIEW_INTERVAL or now < st["last_cycle"]
        ):
            st["until"] = st["high"]
            st["review"] = 0
            if not st["until"]:
                st["last_cycle"] = now
        checked = 0
        # Share each slice between new arrivals and a rolling check of older events.
        for field, bound in (("high", tail), ("review", st["until"])):
            if not bound or st[field] >= bound:
                continue
            quota = max(1, limit // 2) if field == "high" and st["until"] else limit - checked
            if quota < 1:
                continue
            rows = c.execute(
                """SELECT e.*,r.n AS rawsize FROM event e LEFT JOIN raw r ON r.sha=e.sha
                            WHERE e.id>? AND e.id<=? ORDER BY e.id LIMIT ?""",
                (st[field], bound, quota),
            )
            used = 0
            for row in rows:
                if checked and time.monotonic() - start >= budget:
                    break
                cancel()
                if not _check_row(j, row, st, field):
                    break
                checked += 1
                used += 1
                st[field] = row["id"]
            else:
                if used < quota:
                    st[field] = bound
        if st["until"] and st["review"] >= st["until"]:
            st.update(until=0, review=0, last_cycle=now, rounds=st["rounds"] + 1)
        st["rows_checked"] += checked
        st["checked_at"] = stamp()
        cancel()
        c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (KEY, jsonline(st)))
    return dict(
        health(j),
        checked=checked,
        elapsed_ms=round(1000 * (time.monotonic() - start), 2),
    )


def step(path, home=None, root=None, *, can_write=lambda: True, budget=0.075, review=False):
    with open_bank(path) as j:
        if not can_write():
            return {"status": "paused"}
        result = None
        if home and root and _gap_totals(j.db)["pending"]:
            from .recovery import repair

            result = repair(j, home, root, limit=1, can_write=can_write)
        report = sweep(j, budget=budget, review=review, can_write=can_write)
        if result:
            report["recovery"] = result
        return report


class Coordinator:
    """Invoked by the single existing Codex observer, off the interactive path."""

    def __init__(self, home, root, paused):
        self.home, self.root, self.paused = Path(home), Path(root), paused
        self.tasks = []
        self.next_at = 0
        self.legacy_due = 0
        self.turn = 0
        self.receipts = {}
        self.last_publish = 0
        self.state = self.home / "maintenance"
        self.config = self.home / "maintenance-config.json"
        self.disabled = None

    def allowed(self):
        return (
            not self.paused()
            and not (self.disabled and self.disabled.exists())
            and self.config.is_file()
            and (self.home / "enrollment.json").is_file()
            and not any((self.home / n).exists() for n in ("stop", "held", "maintenance-off"))
        )

    def todo(self):
        from .observer import load

        cfg = load(self.config)
        if cfg.get("schema") != 1:
            raise ValueError("unsupported config")
        spine = Path(cfg["memory3"])
        self.disabled = spine / "maintenance47/disabled"
        if not self.allowed():
            self.tasks = []
            return []
        tasks = [("codex", p) for p in sorted((self.home / "projects").glob("*.sqlite3"))]
        if (spine / "experience5.enabled").is_file():
            tasks.extend(("hermes", p) for p in sorted((spine / "experience5").glob("*.sqlite3")))
        if time.monotonic() >= self.legacy_due:
            self.legacy_due = time.monotonic() + 30
            for name, folder in [
                ("legacy", spine),
                ("handoff", self.home.parent / "data/standalone/memory3"),
            ]:
                if (folder / "vault.sqlite3").exists() and not (
                    folder / "maintenance47/disabled"
                ).exists():
                    tasks.insert(0, (name, folder))
        return tasks

    def perform(self, kind, p):
        if kind in ("legacy", "handoff"):
            import legacy_maintenance

            res = legacy_maintenance.step(p, self.state / kind, budget=0.10, can_write=self.allowed)
            if res.get("status") == "partial":
                self.legacy_due = min(self.legacy_due, time.monotonic() + 6)
            return res
        if kind == "hermes":
            return step(
                p,
                can_write=lambda: (
                    self.allowed() and (p.parent.parent / "experience5.enabled").is_file()
                ),
            )
        return step(p, self.home, self.root, can_write=self.allowed)

    def tick(self, *, force=False):
        from .observer import save

        now = time.monotonic()
        if not force and now < self.next_at:
            return
        if not self.allowed():
            self.next_at = now + 5
            return
        tag = "cycle"
        try:
            if not self.tasks:
                self.tasks = self.todo()[::-1]
                self.turn += 1
                valid = {name + ":" + p.stem for name, p in self.tasks}
                self.receipts = {
                    k: v
                    for k, v in self.receipts.items()
                    if k in valid or k in {"legacy:memory3", "handoff:memory3"}
                }
            started = time.monotonic()
            while self.tasks and time.monotonic() - started < 0.12:
                name, p = self.tasks.pop()
                tag = name + ":" + p.stem
                result = self.perform(name, p)
                result["at"] = stamp()
                self.receipts[tag] = result
        except Exception as exc:
            self.receipts[tag] = {
                "status": "error",
                "type": type(exc).__name__,
                "at": stamp(),
            }
        try:
            if not self.tasks or time.monotonic() - self.last_publish >= 12:
                snapshot = dict(
                    schema=1,
                    at=stamp(),
                    cycle=self.turn,
                    remaining=len(self.tasks),
                    banks=self.receipts,
                )
                if self.allowed():
                    save(self.state / "report.json", snapshot)
                self.last_publish = time.monotonic()
        except (OSError, ValueError):
            pass
        todo = any(v.get("new_pending") or v.get("review_active") for v in self.receipts.values())
        self.next_at = now + (2 if self.tasks or todo else 15)
        if self.legacy_due > now:
            self.next_at = min(self.next_at, self.legacy_due)
