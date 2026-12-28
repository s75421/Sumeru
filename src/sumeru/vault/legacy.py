"""Import the document library only. Never opens a writable connection to the source."""

import contextlib
import hashlib
import json
import shutil
import sqlite3
import tempfile
import time
import zlib
from pathlib import Path

from .integrity import require, sha
from .models import BGE_VERSION, E5_VERSION


def identity(row):
    return sha(
        json.dumps(
            [row["chunk_id"], row["doc_id"], row["raw_sha256"], row["source"], row["text_content"]],
            ensure_ascii=False,
        ).encode()
    )


def clone(src, tmp):
    for _ in range(3):
        pairs = [(Path(str(src) + x), tmp / (src.name + x)) for x in ("", "-wal")]

        def stamp(f):
            if not f.exists():
                return None
            with f.open("rb") as fp:
                return hashlib.file_digest(fp, "sha256").hexdigest()

        try:
            for f, g in pairs:
                if f.is_file():
                    shutil.copyfile(f, g)
                elif g.exists():
                    g.unlink()
            if all(stamp(f) == stamp(g) for f, g in pairs):
                return sqlite3.connect(tmp / src.name)
        except OSError:
            pass
        time.sleep(0.3)
    raise RuntimeError("來源更新中，本次未匯入")


def sync(store, root, progress=None):
    root = Path(root)
    if not (root / "data/sumeru.sqlite3").is_file():
        raise FileNotFoundError("找不到早期文件庫 data/sumeru.sqlite3")
    db = store.db
    stats = dict(new=0, updated=0, existing=0, vector=0, skipped=0)
    with tempfile.TemporaryDirectory(dir=store.path.parent) as tmp, contextlib.ExitStack() as stack:
        src = stack.enter_context(
            contextlib.closing(clone(root / "data/sumeru.sqlite3", Path(tmp)))
        )
        src.row_factory = sqlite3.Row
        vp = root / "standalone/vectors.sqlite3"
        vec = stack.enter_context(contextlib.closing(clone(vp, Path(tmp)))) if vp.exists() else None
        docs = src.execute(
            "select d.*,r.raw_relpath from documents d join raw_objects r on d.raw_sha256=r.sha256 order by d.id"
        )
        # One commit per library snapshot. Interrupted synchronisation leaves no partially visible generation.
        with store.atomic():
            previous = {
                r[0]: r[1]
                for r in db.execute(
                    "select uid,id from source where kind='library' and uid like 'v01:%'"
                )
            }
            # A file now managed by the current vault keeps its own visibility timeline.
            # Include withdrawn successors: a historical import must not revive their ancestor.
            protected = set()
            protected_uris = set()
            for (sid,) in db.execute(
                "select id from source where kind='library' and uid glob 'boot47:*'"
            ):
                row = store.source(sid)
                protected.add(row["family"])
                protected_uris.add(row["uri"])
            seen = set()
            for i, d in enumerate(docs, 1):
                doc = d["id"]
                uid = (
                    "v01:"
                    + str(doc)
                    + ":"
                    + d["raw_sha256"]
                    + ":"
                    + d["transform_version"]
                    + ":"
                    + sha(d["source_key"])
                )
                active = d["is_current"]
                seen.add(uid)
                if "v01:" + sha(d["source_key"]) in protected or d["source"] in protected_uris:
                    stats["skipped"] += 1
                    continue
                if uid in previous:
                    sid = previous[uid]
                    stats["existing"] += 1
                    require(
                        store.source(sid)["text_sha"] == sha(d["text_content"].encode()),
                        "舊文件文字版本衝突",
                    )
                    if active != store.one(
                        "select active from visibility where sid=? order by tx desc limit 1", sid
                    ):
                        db.execute(
                            "insert into visibility values(?,?,?)", (sid, store.tick(), active)
                        )
                        stats["updated"] += 1
                    if not active:
                        continue
                    count = store.one("select count(*) from piece where sid=?", sid)
                    cached = store.one(
                        "select count(*) from vector v join piece p on p.id=v.piece where p.sid=? and v.model=?",
                        sid,
                        E5_VERSION,
                    )
                    if count == cached:
                        continue
                else:
                    rawpath = (root / "data" / d["raw_relpath"]).resolve()
                    require(rawpath.is_relative_to((root / "data/raw").resolve()), "來源路徑不符")
                    b = zlib.decompress(rawpath.read_bytes())
                    require(sha(b) == d["raw_sha256"], "舊原件校驗失敗")
                    text = d["text_content"]
                    spans = []
                    for c in src.execute(
                        "select * from chunks where doc_id=? order by ordinal", (doc,)
                    ):
                        left_index = c["char_start"]
                        raw = text[left_index : c["char_end"]]
                        st = left_index + len(raw) - len(raw.lstrip())
                        body = c["text_content"]
                        spans.append((st, st + len(body), body, c["id"]))
                    result = store.add(
                        text,
                        raw=b,
                        uid=uid,
                        kind="library",
                        uri=d["source"],
                        project="舊文件庫",
                        subject="文件",
                        family="v01:" + sha(d["source_key"]),
                        observed=round(d["fetched_at"] * 1e6),
                        spans=spans,
                        active=active,
                        legacy=True,
                        meta={
                            "document": doc,
                            "previous": d["supersedes_id"],
                            "transform": d["transform_version"],
                            "title": d["title"],
                        },
                    )
                    sid = result["id"]
                    stats["new"] += 1
                if progress and i % 20 == 0:
                    progress(i, stats.copy())
                if not active or vec is None:
                    continue
                pids = {
                    r[0]: r[1]
                    for r in db.execute("select legacy,id from piece where sid=?", (sid,))
                }
                for r in src.execute(
                    "select c.id chunk_id,c.doc_id,c.text_content,d.raw_sha256,d.source from chunks c join documents d on d.id=c.doc_id where doc_id=?",
                    (doc,),
                ):
                    key = identity(r)
                    for version, dim in ((E5_VERSION, 384), (BGE_VERSION, 512)):
                        item = vec.execute(
                            "select data,h from vec where version=? and k=?", (version, key)
                        ).fetchone()
                        if not item:
                            continue
                        data, digest = item
                        if (
                            not data
                            or len(data) % (4 * dim)
                            or sha(version.encode() + key.encode() + data) != digest
                        ):
                            stats["skipped"] += 1
                            continue
                        pid = pids[r["chunk_id"]]
                        db.execute(
                            "insert or ignore into vector values(?,?,?,?)",
                            (pid, version, data, sha(str(pid).encode() + version.encode() + data)),
                        )
                        stats["vector"] += 1
            for uid in previous.keys() - seen:
                sid = previous[uid]
                if store.one(
                    "select active from visibility where sid=? order by tx desc limit 1", sid
                ):
                    db.execute("insert into visibility values(?,?,0)", (sid, store.tick()))
                    stats["updated"] += 1
    from .positions import refresh_mapping

    stats["mapped"] = refresh_mapping(store)
    return stats
