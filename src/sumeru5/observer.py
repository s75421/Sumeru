"""Opt-in per-installation local capture. Entry points never read old message bodies."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import uuid
from collections import Counter
from pathlib import Path

from .capture import identify, read_batch
from .journal import Journal, digest, scope, stamp

# Only explicit memory controls at the start of an utterance. Other text is evidence.
# Exact structured controls are also available without a natural-language guess.
_PRIVATE = re.compile(
    r"^(?:/private(?:\s|$)|(?:請|麻煩)?(?:先)?(?:(?:這次|這段|這輪|以下|這句|接下來)(?:對話|內容|訊息)?[，, ]*)?"
    r"(?:不要|別|不准|禁止|不用|請勿)(?:幫我|再)?(?:保存|存檔|儲存|記住|記錄|紀錄|寫入記憶|存入記憶|留存|存(?=這|本輪|以下))"
    r"|"
    r"(?:do not|don't) (?:save|remember|store|record) (?:this|the following)\b)",
    re.I,
)


def private(text):
    return bool(_PRIVATE.match(text.strip()))


def blocked_reason(state):
    """Expose stable codes only. Never guess why an old cursor was blocked."""
    if not state or not state.get("blocked"):
        return ""
    reason = state.get("blocked_reason")
    if reason in (
        "oversized_unresolved",
        "oversized_message",
        "boundary",
        "private_turn",
        "unreadable_record",
    ):
        return reason
    return "unattributed" if state["blocked"] == "unattributed" else "blocked_turn"


def save(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + uuid.uuid4().hex + ".tmp")
    try:
        with tmp.open("xb") as f:
            f.write(json.dumps(obj, ensure_ascii=False).encode())
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def load(path):
    return json.loads(Path(path).read_bytes())


def paths(root):
    # Metadata of local session files only. Exclude reparse points before descending.
    dirs = [Path(root)]
    for size in (4, 2, 2):
        dirs = [
            p
            for d in dirs
            for p in d.iterdir()
            if p.name.isdigit()
            and len(p.name) == size
            and not p.is_symlink()
            and not getattr(p, "is_junction", lambda: False)()
            and p.is_dir()
        ]
    for d in dirs:
        for p in d.glob("rollout-*.jsonl"):
            if not p.is_symlink() and not getattr(p.lstat(), "st_file_attributes", 0) & 0x400:
                yield p


def enable(home, root):
    """Fresh lower bound for both first opt-in and resume. Do not replay a pause."""
    home, root = Path(home), Path(root)
    sizes = {}
    for p in paths(root):
        try:
            st = p.stat()
            sizes[p.name] = [st.st_size, st.st_ino]
        except FileNotFoundError:
            continue
    obj = dict(epoch=uuid.uuid4().hex, since=stamp(), start=sizes)
    save(home / "enrollment.json", obj)
    return dict(since=obj["since"], prior_files=len(sizes))


def instant(text):
    d = dt.datetime.fromisoformat(text)
    if d.tzinfo is None:
        raise ValueError("timezone required")
    return d.timestamp()


def key_path(home):
    return Path(home) / "enrollment.json"


def _bind(home, session, project):
    """Do not replay into a different bank if the host repository root changes."""
    home = Path(home)
    target = home / "bindings" / digest(session)
    expected = digest(project)
    if not target.exists():
        for p in (home / "projects").glob("*.sqlite3"):
            if p.stem == expected:
                continue
            if p.is_symlink() or p.resolve() != p.absolute():
                raise ValueError("unexpected bank path")
            conn = sqlite3.connect(p.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.1)
            try:
                if conn.execute("SELECT 1 FROM state WHERE session=?", (session,)).fetchone():
                    raise ValueError("project changed")
            finally:
                conn.close()
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("x", encoding="ascii") as out:
                out.write(expected)
        except FileExistsError:
            pass
    if target.read_text("ascii") != expected:
        raise ValueError("project changed")


def sync_one(
    home, root, path, config, *, budget=1048576, can_write=lambda: True, commit_guard=lambda: True
):
    session, cwd = identify(root, path)
    project = scope(cwd)
    initial = config["start"].get(path.name)
    if initial and initial[1] != path.stat().st_ino:
        raise ValueError("file identity changed since enrollment")
    since = instant(config["since"])
    _bind(home, session, project)
    with Journal(Path(home) / "projects", project) as db:
        old = db.cursor(session)
        resume = old if old and old["epoch"] == config["epoch"] else None
        cursor = resume["reader"] if resume else None
        offset = None if resume or not initial else initial[0]
        blocked = resume["blocked"] if resume else ""
        reason = blocked_reason(resume)
        stale = (resume or {}).get("stale_turn", "")
        if blocked == "unattributed" and "blocked_reason" not in resume:
            # A pre-5.0.6 reader may still carry the previous public turn
            # across an unknown gap. Never use that cursor to open a turn.
            if cursor.get("turn"):
                stale = digest(cursor["turn"])
            cursor = dict(cursor, turn="", pairs=[], ids=[], calls={}, uncertain_turn=True)
        closed = set((old or {}).get("private_turns", []))
        if blocked and blocked != "unattributed":
            closed.add(digest(blocked))
        events, new, stats = read_batch(
            root,
            path,
            session,
            cwd,
            cursor,
            max_bytes=budget,
            start_offset=offset,
            tool_output=False,
            recover_large=True,
        )
        batch = []
        skipped = 0
        for e in events:
            if e.pop("_uncertain_turn", False) and blocked:
                closed.add(digest(e["turn"]))
            if e["kind"] == "user" and private(e["text"]):
                blocked = e.get("turn") or "unattributed"
                reason = "private_turn"
                if blocked != "unattributed":
                    closed.add(digest(blocked))
            if e["kind"] != "gap":
                try:
                    if instant(e["at"]) < since:
                        continue
                except (TypeError, ValueError, OverflowError):
                    e = dict(
                        key=e["key"],
                        source=e["source"],
                        kind="gap",
                        text="",
                        turn=e["turn"],
                        coverage="gap",
                        status="unverified_timestamp",
                    )
                    stats["gaps"] += 1
            turn = e.get("turn") or "unattributed"
            if e["kind"] == "gap" and e["status"] in {
                "oversized_unresolved",
                "oversized_message",
                "boundary",
                "unreadable_record",
            }:
                stale = e.pop("_stale_turn", "") or stale
                hidden = e.pop("_closed_turn", "")
                if hidden:
                    closed.add(hidden)
                if blocked and (
                    blocked == turn or turn == "unattributed" or blocked == "unattributed"
                ):
                    if turn == "unattributed":
                        blocked = turn
                    skipped += 1
                    continue
                blocked = turn
                reason = e["status"]
                if not e.get("turn"):
                    e["turn"] = e["key"]
                batch.append(e)
                continue
            if turn != "unattributed" and digest(turn) in closed:
                skipped += 1
                continue
            if e["kind"] == "user":
                if private(e["text"]):
                    blocked = turn
                elif turn != blocked and turn != "unattributed" and digest(turn) != stale:
                    blocked = ""
                    reason = ""
                    stale = ""
            if blocked:
                if turn != "unattributed" and e["kind"] == "assistant":
                    closed.add(digest(turn))
                skipped += 1
                continue
            if not e.get("turn"):
                # Unattributed items must not share an episode across turns.
                e["turn"] = e["key"]
            batch.append(e)
        if blocked:
            new["ids"] = []
            new["pairs"] = []
            new["calls"] = {}
            new["aliases"] = {}
        cur = dict(
            reader=new,
            epoch=config["epoch"],
            blocked=blocked,
            blocked_reason=reason,
            stale_turn=stale,
            private_turns=sorted(closed),
            gaps=(resume or {}).get("gaps", 0) + stats["gaps"],
            withheld=(resume or {}).get("withheld", 0) + skipped,
        )
        if not can_write() or load(key_path(home))["epoch"] != config["epoch"]:
            return dict(state="paused")

        def allowed():
            return (
                commit_guard()
                and not (Path(home).parent / "paused").exists()
                and not (Path(home) / "stop").exists()
                and not (Path(home) / "held").exists()
                and load(key_path(home))["epoch"] == config["epoch"]
            )

        try:
            ids = db.append(session, batch, cursor=cur, previous=old, commit_guard=allowed)
        except InterruptedError:
            return dict(state="paused")
        return dict(
            state="synced",
            saved=sum(i is not None for i in ids),
            withheld=skipped,
            offset=new["offset"],
            **stats,
        )


def supervise(home, root, paused, *, interval=3):
    """One local writer. An OS lock dies with its process, including abrupt exits."""
    home, root = Path(home), Path(root)
    lock = sqlite3.connect(home / "owner.sqlite3", timeout=0.02)
    try:
        lock.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError:
        lock.close()
        return
    try:
        seen = {}
        current = None
        counters = Counter()
        last = 0
        worker = None
        if (home / "maintenance-config.json").is_file():
            from .maintenance import Coordinator

            worker = Coordinator(home, root, paused)
        while key_path(home).exists() and not (home / "stop").exists():
            try:
                if paused():
                    if not (home / "held").exists():
                        save(home / "held", dict(at=stamp()))
                    time.sleep(interval)
                    continue
                if (home / "held").exists():
                    enable(home, root)
                    (home / "held").unlink(missing_ok=True)
                config = load(key_path(home))
                if config["epoch"] != current:
                    seen = {k: v[0] for k, v in config["start"].items()}
                    current = config["epoch"]
                budget = 4 * 1024 * 1024
                backlog = False
                errors = {}
                for path in paths(root):
                    if budget < 1024 * 1024:
                        backlog = True
                        break
                    try:
                        size = path.stat().st_size
                        if seen.get(path.name) == size:
                            continue
                        estimate = min(budget, 1024 * 1024)
                        out = sync_one(
                            home,
                            root,
                            path,
                            config,
                            budget=estimate,
                            can_write=lambda: not paused(),
                            commit_guard=lambda: not paused(),
                        )
                        if out["state"] != "synced":
                            break
                        budget -= out["bytes"] + out.get("inspected_bytes", 0)
                        seen[path.name] = out["offset"]
                        backlog |= bool(out["pending"] and out["bytes"] >= estimate)
                        counters.update(
                            {
                                k: out[k]
                                for k in (
                                    "saved",
                                    "gaps",
                                    "withheld",
                                    "large_projected",
                                    "large_excluded",
                                )
                            }
                        )
                    except (OSError, ValueError, sqlite3.Error, KeyError, RuntimeError) as exc:
                        if str(exc) == "unsupported session metadata":
                            seen[path.name] = size
                            counters["unsupported"] += 1
                        else:
                            errors[digest(path.name)[:12]] = (
                                "scope_changed"
                                if str(exc) == "project changed"
                                else type(exc).__name__
                            )
                if worker is not None and (
                    not backlog or time.monotonic() - worker.last_publish > 60
                ):
                    worker.tick()
                if time.monotonic() - last >= 12:
                    save(
                        home / "observer.json",
                        dict(
                            at=stamp(),
                            pid=os.getpid(),
                            counts=counters,
                            errors=errors,
                            backlog=backlog,
                            maintenance=bool(worker),
                            protocol=2,
                        ),
                    )
                    last = time.monotonic()
                time.sleep(0.4 if backlog else interval)
            except (OSError, ValueError, sqlite3.Error, KeyError):
                time.sleep(interval)
    finally:
        lock.close()


def ensure_running(home, script):
    home = Path(home)
    if not key_path(home).exists() or (home / "stop").exists():
        return
    for check, age in [("observer.json", 35), ("launch.json", 15)]:
        try:
            if time.time() - (home / check).stat().st_mtime < age:
                return
        except FileNotFoundError:
            pass
    save(home / "launch.json", dict(at=stamp()))
    exe = Path(sys.executable).with_name("pythonw.exe") if os.name == "nt" else Path(sys.executable)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    subprocess.Popen(
        [str(exe), "-I", "-B", "-X", "utf8", str(script), "observe"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        cwd=home,
        creationflags=flags,
    )
