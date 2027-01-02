"""Revisit only sealed Codex bookmarks. Never import a transcript or overwrite history."""

from __future__ import annotations

import os
import re
import sqlite3
import time
import zlib
from pathlib import Path

from . import capture as cap
from .journal import digest, scope

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sm5_recovery(
    gap_id INTEGER PRIMARY KEY REFERENCES event(id) ON DELETE CASCADE,
    outcome TEXT NOT NULL CHECK(outcome IN ('repaired','excluded','pending','forgotten')),
    reason TEXT NOT NULL,
    repair_id INTEGER UNIQUE REFERENCES event(id) ON DELETE SET NULL,
    checked_us INTEGER NOT NULL,
    retry_after INTEGER NOT NULL)
"""
_FORGET = """
CREATE TRIGGER IF NOT EXISTS sm5_forget_repair BEFORE DELETE ON event
WHEN EXISTS(SELECT 1 FROM sm5_recovery WHERE repair_id=OLD.id)
BEGIN
    UPDATE sm5_recovery SET outcome='forgotten', reason='forgotten', repair_id=NULL,
      retry_after=0 WHERE repair_id=OLD.id;
END
"""
_BOOKMARK = re.compile(r"codex://([a-f0-9-]{36})/([0-9]{1,19})-([0-9]{1,19})")
_ONE_HOUR = 3_600_000_000


def _exists(c):
    return bool(
        c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sm5_recovery'"
        ).fetchone()
    )


def _put_key(original):
    return digest("recovery-v1/" + original)


def forget_link(db, gap_id):
    """Called within the same transaction as forgetting the original gap."""
    c = db.db
    if not _exists(c):
        return
    link = c.execute(
        "SELECT g.k,g.session,r.* FROM sm5_recovery s JOIN event g ON g.id=s.gap_id "
        "JOIN event r ON r.id=s.repair_id WHERE s.gap_id=?",
        (gap_id,),
    ).fetchone()
    if not link:
        return
    # Never use an unauthenticated foreign key to erase unrelated evidence.
    rid = link["id"]
    row = c.execute("SELECT * FROM event WHERE id=?", (rid,)).fetchone()
    _, meta = db._check(row)
    if (
        row["session"] != link["session"]
        or row["k"] != _put_key(link["k"])
        or meta["version"] != "recovered"
        or meta["run"] != f"gap/{gap_id}"
    ):
        raise ValueError("unverified recovery link")
    c.execute("INSERT OR IGNORE INTO tombstone VALUES(?,?)", (row["session"], digest(row["k"])))
    c.execute("DELETE FROM grams WHERE rowid=?", (rid,))
    c.execute("DELETE FROM event WHERE id=?", (rid,))
    c.execute(
        "DELETE FROM raw WHERE sha=? AND NOT EXISTS(SELECT 1 FROM event WHERE sha=?)",
        (row["sha"], row["sha"]),
    )


def _skip(reason):
    return "excluded", reason, None


def _hold(reason):
    return "pending", reason, None


def _matching_call(db, gap, call, begin):
    """Only a unique, earlier, independently sealed call can identify a late receipt."""
    if not call:
        return None
    rows = list(
        db.db.execute(
            "SELECT * FROM event WHERE session=? AND turn=? AND kind IN ('tool_call','tool_result') "
            "AND json_extract(meta,'$.call')=? LIMIT 2",
            (gap["session"], gap["turn"], call),
        )
    )
    if len(rows) != 1 or rows[0]["kind"] != "tool_call" or rows[0]["id"] >= gap["id"]:
        return None
    text, meta = db._check(rows[0])
    source = _BOOKMARK.fullmatch(meta["source"])
    if (
        text
        or not source
        or source[1] != gap["session"]
        or not meta["tool"]
        or int(source[3]) > begin
        or rows[0]["k"] != digest(meta["source"])
    ):
        return None
    return meta["tool"]


def _resolve(db, gap, root, config, state):
    from .observer import instant, private

    text, meta = db._check(gap)
    if text or meta["coverage"] != "gap" or gap["k"] != digest(meta["source"]):
        return _hold("invalid_bookmark")
    if meta["status"] == "boundary":
        return _skip("enrollment_boundary")
    if meta["status"] not in {"oversized", "oversized_unresolved", "oversized_message"}:
        return _hold("unverified_record")
    mark = _BOOKMARK.fullmatch(meta["source"])
    if not mark or mark[1] != gap["session"]:
        return _hold("invalid_bookmark")
    session = mark[1]
    if not state or state["epoch"] != config["epoch"]:
        return _skip("different_enrollment")
    if state.get("blocked") in {gap["turn"], "unattributed"} or digest(gap["turn"]) in state.get(
        "private_turns", []
    ):
        return _hold("privacy_context")
    start, end = int(mark[2]), int(mark[3])
    reader = state["reader"]
    if end > reader["offset"]:
        return _hold("future_range")
    path = cap._find(root, session)
    initial = config["start"].get(path.name)
    if initial and start < initial[0]:
        return _skip("enrollment_boundary")
    with cap._open(root, path) as (f, sid, cwd, identity, header):
        if sid != session or digest(scope(cwd)) != db.path.stem:
            return _hold("foreign_scope")
        if (
            reader["file"] != identity
            or initial
            and initial[1] != os.fstat(f.fileno()).st_ino
            or cap._guard(f, reader["offset"])[0] != reader["guard"]
        ):
            return _hold("source_changed")
        raw = cap._record(f, start, end, header)
        obj = cap._obj(raw)
        timestamp = cap._string(obj, "timestamp")
        if not cap._STAMP.fullmatch(timestamp):
            return _hold("unverified_timestamp")
        if instant(timestamp) < instant(config["since"]):
            return _skip("before_enrollment")
        if cap._string(obj, "type") == "compacted":
            return _skip("excluded_compaction")
        trial = dict(calls={}, turn=gap["turn"], pairs=[], ids=[])
        event = cap._project(raw, trial, False, cwd)
        if event is None:
            return _skip("outside_capture")
        if not gap["turn"] or gap["turn"] == gap["k"] or event["turn"] != gap["turn"]:
            return _hold("unverified_turn")
        if event["kind"] == "tool_result":
            tool = _matching_call(db, gap, event["call"], start)
            if not tool:
                return _hold("unverified_call")
            event.update(tool=tool, coverage="metadata", text="")
            reason = "tool_metadata"
        elif event["kind"] in ("user", "assistant"):
            if private(event["text"]):
                return _skip("private")
            # A path/range is not a seal. Old unsealed text must never be
            # resurrected from a subsequently edited file of the same size.
            if not meta.get("object") or meta["object"] != cap._digest(raw):
                return _hold("unsealed_message")
            prior = db.db.execute(
                "SELECT 1 FROM event WHERE session=? AND turn=? AND kind=? AND sha=? LIMIT 1",
                (session, gap["turn"], event["kind"], digest(event["text"])),
            ).fetchone()
            if prior:
                return _skip("already_visible")
            reason = "visible_text"
        else:
            return _hold("unverified_request")
        if (
            not os.path.samestat(os.fstat(f.fileno()), cap._no_links(path))
            or cap._guard(f, reader["offset"])[0] != reader["guard"]
        ):
            return _hold("source_changed")
    event.update(
        source=meta["source"], key=_put_key(gap["k"]), version="recovered", run=f"gap/{gap['id']}"
    )
    return "repaired", reason, event


def _allowed(home, can_write):
    return (
        can_write()
        and not any(p.exists() for p in (home / "held", home / "stop", home.parent / "paused"))
        and (home / "enrollment.json").is_file()
    )


def _due(c, limit, now):
    if not _exists(c):
        return list(
            c.execute(
                "SELECT e.* FROM event e JOIN state s USING(session) "
                "WHERE e.kind='gap' ORDER BY e.id LIMIT ?",
                (limit,),
            )
        )
    return list(
        c.execute(
            "SELECT e.* FROM event e JOIN state s USING(session) LEFT JOIN sm5_recovery r ON e.id=r.gap_id "
            "WHERE e.kind='gap' AND (r.gap_id IS NULL OR (r.outcome='pending' AND r.retry_after<=?)) "
            "ORDER BY e.id LIMIT ?",
            (now, limit),
        )
    )


def repair(db, home, root, *, limit=1, can_write=lambda: True):
    """Bounded Codex-only tick. All filesystem checks run outside the write lock."""
    from .observer import load

    report = dict(scanned=0, repaired=0, excluded=0, pending=0, forgotten=0, reasons={})
    if not 1 <= limit <= 128:
        raise ValueError("invalid gap budget")
    home, root = Path(home), Path(root)
    c = db.db
    if (
        db.path.parent != home / "projects"
        or not c.execute(
            "SELECT 1 FROM settings WHERE k='project' AND v=?", (db.path.stem,)
        ).fetchone()
        or not c.execute("SELECT 1 FROM event WHERE kind='gap' LIMIT 1").fetchone()
    ):
        return report
    gaps = _due(c, limit, time.time_ns() // 1000)
    if not gaps or not _allowed(home, can_write):
        return report
    cfg_path = home / "enrollment.json"
    cap._no_links(cfg_path)
    config = load(cfg_path)
    cfg_stat = cfg_path.stat()
    for gap in gaps:
        if not _allowed(home, can_write):
            break
        state = db.cursor(gap["session"])
        if not state:
            continue
        try:
            outcome, reason, event = _resolve(db, gap, root, config, state)
        except FileNotFoundError:
            outcome, reason, event = _hold("missing_source")
        except cap._Oversized:
            outcome, reason, event = _hold("over_budget")
        except (
            ValueError,
            RuntimeError,
            sqlite3.Error,
            UnicodeError,
            IndexError,
            KeyError,
            TypeError,
            OverflowError,
            OSError,
            RecursionError,
            zlib.error,
        ):
            outcome, reason, event = _hold("unverified_source")
        if not _allowed(home, can_write):
            break
        now = time.time_ns() // 1000
        with c:
            c.execute("BEGIN IMMEDIATE")
            if (
                not _allowed(home, can_write)
                or not os.path.samestat(cfg_stat, cfg_path.stat())
                or load(cfg_path)["epoch"] != config["epoch"]
            ):
                break
            if (
                db.cursor(gap["session"]) != state
                or not c.execute(
                    "SELECT 1 FROM event WHERE id=? AND seal=?", (gap["id"], gap["seal"])
                ).fetchone()
            ):
                continue
            c.execute(_SCHEMA)
            c.execute(_FORGET)
            current = c.execute(
                "SELECT outcome,retry_after FROM sm5_recovery WHERE gap_id=?", (gap["id"],)
            ).fetchone()
            if current and (current[0] != "pending" or current[1] > now):
                continue
            linked = None
            if event is not None:
                sid = db._put(gap["session"], event)
                if sid is None:
                    outcome, reason = "forgotten", "forgotten"
                else:
                    linked = sid - db.base
            c.execute(
                "INSERT OR REPLACE INTO sm5_recovery"
                "(gap_id,outcome,reason,repair_id,checked_us,retry_after) VALUES(?,?,?,?,?,?)",
                (
                    gap["id"],
                    outcome,
                    reason,
                    linked,
                    now,
                    now + _ONE_HOUR if outcome == "pending" else 0,
                ),
            )
            if not _allowed(home, can_write) or not os.path.samestat(cfg_stat, cfg_path.stat()):
                c.rollback()
                break
        report["scanned"] += 1
        report[outcome] += 1
        report["reasons"][reason] = report["reasons"].get(reason, 0) + 1
    return report
