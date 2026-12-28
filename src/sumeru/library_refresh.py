"""Bounded local file refresh for already enrolled, currently visible library versions."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from sumeru.vault.core import Store

SECONDS = 12
MAX_BYTES = 32 << 20
MAX_CHANGED_BYTES = 2 << 20
MAX_UPDATES = 12
MAX_FILES = 1024
ACTIVE = """select id,uri,family from source s where kind='library'
 and (select active from visibility where sid=s.id order by tx desc limit 1)=1"""
SCOPE = ("project", "subject", "actor", "session", "kind", "uri", "family")


class Deferred(Exception):
    pass


def _stamp(path):
    st = path.stat()
    if not stat.S_ISREG(st.st_mode) or path.resolve(strict=True) != path or st.st_nlink != 1:
        raise Deferred
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def _read(path, limit):
    stamp = _stamp(path)
    if stamp[2] > limit:
        raise Deferred
    with path.open("rb") as f:
        raw = f.read(limit + 1)
    if len(raw) != stamp[2] or _stamp(path) != stamp:
        raise Deferred
    return raw, stamp


def _local(p):
    p = Path(p)
    if not p.is_absolute() or str(p).startswith(("//", "\\\\")) or ".." in p.parts:
        raise ValueError("local path")
    if os.name == "nt" and (not re.fullmatch("[a-zA-Z]:", p.drive) or ":" in str(p)[2:]):
        raise ValueError("unexpected path")
    return p


def _config(policy):
    pins = {}

    def load(path):
        raw, stamp = _read(path, 4 << 20)
        pins[path] = (raw, stamp)
        doc = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(doc, dict):
            raise TypeError("invalid schema")
        return doc

    cfg = load(_local(policy))
    managed = cfg["managed_notes"]
    root = _local(managed["directory"])
    manifest = load(policy.with_name("sources.json"))
    cat = load(_local(managed["catalog"]))
    if (
        cfg.get("schema_version") != 1
        or cfg.get("watch_known_parents") is not False
        or root not in [_local(d) for d in cfg["watch_dirs"]]
        or managed.get("schedule") != "windows_boot_once"
        or cat["version"] != 1
        or _local(cat["root"]) != root
        or root.resolve(strict=True) != root
        or not isinstance(cat["entries"], list)
        or not cat["entries"]
    ):
        raise ValueError("policy")
    approved = {}
    for e in cat["entries"]:
        name, digest = e["filename"], e["sha256"]
        p = root / name
        if (
            not name
            or p.name != name
            or p.parent != root
            or p in approved
            or p.suffix.lower() != ".txt"
            or not re.fullmatch("[0-9a-f]{64}", digest)
        ):
            raise ValueError("catalog")
        approved[p] = digest
    return manifest, root, approved, pins


def _local_uri(uri):
    parsed = urlsplit(uri)
    if parsed.scheme != "file" or parsed.netloc or parsed.query or parsed.fragment:
        raise Deferred
    p = _local(url2pathname(parsed.path))
    if p.as_uri() != uri or p.suffix.lower() not in {".json", ".txt", ".md"}:
        raise Deferred
    return p


def _write(store, row, p, raw, stamp, digest, pins, stop):
    text = raw.decode("utf-8-sig")
    if not text.strip() or "\0" in text:
        raise Deferred
    if p.suffix.lower() == ".json":
        json.loads(text)
    with store.atomic():
        visible = store.db.execute(
            ACTIVE + " and (family=? or uri=?)", (row["family"], row["uri"])
        ).fetchall()
        if (
            len(visible) != 1
            or visible[0][0] != row["id"]
            or dict(store.source(row["id"])) != dict(row)
        ):
            raise Deferred
        store.decode(row)
        if stop():
            raise Deferred
        observed = time.time_ns() // 1000
        result = store.add(
            raw=raw,
            text=text,
            uid=f"boot47:{row['id']}:{digest}",
            **{k: row[k] for k in SCOPE},
            observed=observed,
            claims=[],
            links=[("前版", row["id"])],
            meta={
                "origin": "boot47",
                "previous_sid": row["id"],
                "mtime_ns": stamp[3],
                "title": json.loads(row["meta"]).get("title", p.name),
            },
        )
        new = store.source(result["id"])
        if result.get("duplicate") or new["sha"] != digest or store.decode(new)[0] != raw:
            raise Deferred
        store.db.execute("insert into visibility values(?,?,0)", (row["id"], new["seen"]))
        if (
            _read(p, len(raw)) != (raw, stamp)
            or any(_read(q, len(data[0])) != data for q, data in pins.items())
            or stop()
        ):
            raise Deferred


def refresh(bank: Path, policy: Path, *, dry_run=False, paused=lambda: False) -> dict:
    """Return old sids in changed. Keep raw history. Skip failures without guessing."""
    out = {"checked": 0, "updated": 0, "missing": 0, "errors": 0, "deferred": 0, "changed": []}
    deadline = time.monotonic() + SECONDS

    def stop():
        return paused() or time.monotonic() >= deadline

    try:
        if stop():
            out["deferred"] = 1
            return out
        bank = _local(bank)
        _stamp(bank)
        manifest, root, approved, pins = _config(Path(policy))
        mode = "ro" if dry_run else "rw"
        with closing(
            sqlite3.connect(
                bank.as_uri() + "?mode=" + mode,
                uri=True,
                timeout=0.12,
                isolation_level=None,
            )
        ) as c:
            c.row_factory = sqlite3.Row
            c.execute("pragma foreign_keys=on")
            if (
                c.execute("pragma user_version").fetchone()[0] != 400
                or c.execute("pragma journal_mode").fetchone()[0] != "wal"
            ):
                raise ValueError("unexpected bank")
            if not dry_run:
                c.execute("pragma synchronous=full")
            # Adopt the validated connection to avoid schema creation and long busy waits.
            store = Store.__new__(Store)
            store.db, store.path = c, bank
            rows = list(c.execute(ACTIVE + " order by id limit ?", (MAX_FILES + 1,)))
            if len(rows) > MAX_FILES:
                out["deferred"] = len(rows)
                return out
            counts = Counter(r["uri"] for r in rows)
            budget = MAX_BYTES
            for index, r in enumerate(rows):
                if stop():
                    out["deferred"] += len(rows) - index
                    break
                out["checked"] += 1
                try:
                    row = store.source(r["id"])
                    uri = row["uri"]
                    entry = manifest.get(uri)
                    if (
                        counts[uri] != 1
                        or not isinstance(entry, dict)
                        or entry.get("missing") is not False
                        or not row["uid"].startswith(("v01:", "boot47:"))
                        or not row["family"].startswith("v01:")
                    ):
                        raise Deferred
                    p = _local_uri(uri)
                    managed = p.is_relative_to(root)
                    if managed and p not in approved:
                        raise Deferred
                    raw, stamp = _read(p, min(65536 if managed else 16 << 20, budget))
                    budget -= len(raw)
                    digest = hashlib.sha256(raw).hexdigest()
                    if managed and digest != approved[p]:
                        raise Deferred
                    if digest == row["sha"]:
                        continue
                    out["changed"].append(row["id"])
                    if (
                        len(raw) > MAX_CHANGED_BYTES
                        or len(out["changed"]) > MAX_UPDATES
                        or time.time_ns() - stamp[3] < 2_000_000_000
                        or stop()
                    ):
                        raise Deferred
                    if not dry_run:
                        _write(store, row, p, raw, stamp, digest, pins, stop)
                        out["updated"] += 1
                except FileNotFoundError:
                    out["missing"] += 1
                except (Deferred, sqlite3.OperationalError):
                    out["deferred"] += 1
                except (
                    OSError,
                    ValueError,
                    TypeError,
                    sqlite3.Error,
                    KeyError,
                    RuntimeError,
                ):
                    out["errors"] += 1
    except (
        Deferred,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        sqlite3.Error,
        RuntimeError,
        AttributeError,
    ):
        out["errors"] += 1
    return out
