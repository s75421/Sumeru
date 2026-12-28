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


def sync_one(home, root, path, config, *, budget=1048576, can_write=lambda: True):
    session, cwd = identify(root, path)
    project = scope(cwd)
    initial = config["start"].get(path.name)
    if initial and initial[1] != path.stat().st_ino:
        raise ValueError("file identity changed since enrollment")
    since = instant(config["since"])
    with Journal(Path(home) / "projects", project) as db:
        old = db.cursor(session)
        resume = old if old and old["epoch"] == config["epoch"] else None
        cursor = resume["reader"] if resume else None
        offset = None if resume or not initial else initial[0]
        blocked = resume["blocked"] if resume else ""
        events, new, stats = read_batch(
            root,
            path,
            session,
            cwd,
            cursor,
            max_bytes=budget,
            start_offset=offset,
            tool_output=False,
        )
        batch = []
        skipped = 0
        for e in events:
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
            if e["kind"] == "user":
                if private(e["text"]):
                    blocked = turn
                elif turn != blocked and turn != "unattributed":
                    blocked = ""
            if turn == blocked or blocked == "unattributed" or (blocked and turn == "unattributed"):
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
            gaps=(resume or {}).get("gaps", 0) + stats["gaps"],
            withheld=(resume or {}).get("withheld", 0) + skipped,
        )
        if not can_write() or load(key_path(home))["epoch"] != config["epoch"]:
            return dict(state="paused")
        ids = db.append(session, batch, cursor=cur, previous=old)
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
                        )
                        if out["state"] != "synced":
                            break
                        budget -= out["bytes"]
                        seen[path.name] = out["offset"]
                        backlog |= bool(out["pending"] and out["bytes"] >= estimate)
                        counters.update({k: out[k] for k in ("saved", "gaps", "withheld")})
                    except (OSError, ValueError, sqlite3.Error, KeyError, RuntimeError) as exc:
                        if str(exc) == "unsupported session metadata":
                            seen[path.name] = size
                            counters["unsupported"] += 1
                        else:
                            errors[digest(path.name)[:12]] = type(exc).__name__
                if time.monotonic() - last >= 12:
                    save(
                        home / "observer.json",
                        dict(
                            at=stamp(),
                            pid=os.getpid(),
                            counts=counters,
                            errors=errors,
                            backlog=backlog,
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
