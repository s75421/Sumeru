"""A rebuildable, versioned pair of indexes and an append receipt for each source."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

from .chinese import norm, tokens
from .integrity import FACT, SOURCE, require, seal, sha


def terms(body):
    return " ".join(tokens(body))


def create_indexes(db):
    # Keep the normalized text and deduplicated terms separately for cross-checks.
    db.execute("CREATE VIRTUAL TABLE literal4 USING fts5(body,tokenize='trigram',detail=none)")
    db.execute("CREATE TABLE terms4(id integer primary key, terms text not null)")
    db.execute(
        "CREATE VIRTUAL TABLE lex USING fts5(terms,content='terms4',content_rowid='id',tokenize='unicode61')"
    )
    db.execute("CREATE INDEX IF NOT EXISTS scoped4 ON source(project,subject,seen,id)")
    db.execute("CREATE INDEX IF NOT EXISTS origin4 ON source(project,family)")
    db.execute("CREATE INDEX IF NOT EXISTS parent4 ON source(parent)")
    db.execute("CREATE INDEX IF NOT EXISTS uri4 ON source(project,subject,uri,id)")
    db.execute("CREATE INDEX IF NOT EXISTS facts4 ON fact(sid,field)")
    db.execute("CREATE INDEX IF NOT EXISTS revisions4 ON revision(action,id)")


def write_piece(db, pid, body):
    folded = norm(body)
    db.execute("insert into literal4(rowid,body) values(?,?)", (pid, folded))
    token_text = terms(folded)
    db.execute("insert into terms4 values(?,?)", (pid, token_text))
    db.execute("insert into lex(rowid,terms) values(?,?)", (pid, token_text))


def inventory(m, sid):
    """Only include immutable fields. A migration can refine a derived byte map."""
    rows = m.db.execute("select id,lo,hi,digest,legacy from piece where sid=? order by id", (sid,))
    pieces = [tuple(r) for r in rows]
    require(pieces, "缺少原件片段")
    facts = [
        tuple(r) for r in m.db.execute("select id,seal from fact where sid=? order by id", (sid,))
    ]
    return sha([sid, m.source(sid)["seal"], pieces, facts])


def register(m, sid, origin):
    previous = m.one("select chain from manifest4 order by sid desc limit 1") or ""
    digest = inventory(m, sid)
    chain = sha([previous, sid, digest, origin])
    m.db.execute("insert into manifest4 values(?,?,?,?)", (sid, digest, origin, chain))
    m.db.execute("insert or replace into config values('s4_head',?)", (chain,))


def verify_sources(m, *, migrating=False, rebuild=False):
    prev = ""
    count = 0
    for src in m.db.execute("select * from source order by id"):
        sid = src["id"]
        require(seal(src, SOURCE) == src["seal"], f"原件資料不符 #{sid}")
        _, txt = m.decode(src)
        if not migrating:
            item = m.row("select * from manifest4 where sid=?", sid)
            require(item and item["digest"] == inventory(m, sid), f"原件清單不符 #{sid}")
            prev = sha([prev, sid, item["digest"], item["origin"]])
            require(prev == item["chain"], f"收錄順序或原件有缺漏 #{sid}")
        for r in m.db.execute("select * from fact where sid=?", (sid,)):
            require(
                r["seal"] == seal(r, FACT)
                and 0 <= r["lo"] < r["hi"] <= len(txt)
                and (r["value"] is None or r["value"] in txt[r["lo"] : r["hi"]]),
                f"欄位引文不符 #{sid}",
            )
        covered = 0
        for p in m.db.execute("select * from piece where sid=? order by lo,hi", (sid,)):
            require(not txt[covered : p["lo"]].strip(), f"片段未涵蓋部分原文 #{sid}")
            covered = max(covered, p["hi"])
            body = txt[p["lo"] : p["hi"]]
            require(
                0 <= p["lo"] <= p["hi"] <= len(txt)
                and sha(body.encode()) == p["digest"]
                and body[:128] == p["brief"],
                f"原文定位不符 #{sid}",
            )
            if rebuild:
                write_piece(m.db, p["id"], body)
            else:
                require(
                    m.one("select terms from terms4 where id=?", p["id"]) == terms(body),
                    f"分詞索引不符 #{p['id']}",
                )
                require(
                    m.one("select body from literal4 where rowid=?", p["id"]) == norm(body),
                    f"文字索引缺漏 #{p['id']}",
                )
            count += 1
        require(not txt[covered:].strip(), f"片段未涵蓋原文末尾 #{sid}")
        if migrating:
            register(m, sid, "legacy")
    if not migrating:
        require(
            (m.one("select body from config where name='s4_head'") or "") == prev, "收錄尾端有缺漏"
        )
        require(
            m.one("select count(*) from manifest4") == m.one("select count(*) from source"),
            "原件數目不符",
        )
    require(
        m.one("select count(*) from terms4") == count
        and m.one("select count(*) from literal4") == count,
        "索引片段總數不符",
    )
    return count


def verify_indexes(m):
    """SQLite compares the full posting lists against independently regenerated input."""
    for table in ("literal4", "lex"):
        try:
            m.db.execute(f"insert into {table}({table},rank) values('integrity-check',1)")
        except sqlite3.DatabaseError as exc:
            name = getattr(exc, "sqlite_errorname", "") or "SQLITE_ERROR"
            if name == "SQLITE_CORRUPT_VTAB":
                raise ValueError(f"{table} 全文索引不符，先保留備份並核對原件再重建。") from exc
            if name.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")):
                reason = "資料庫使用中，稍後再試"
            elif name.startswith("SQLITE_READONLY"):
                reason = "此檢查需要可寫的資料庫快照"
            else:
                reason = "請先檢查資料庫與執行環境"
            raise ValueError(f"{table} 全文索引檢查未完成，{reason}（{name}）。") from exc


def rebuild(m, migrating=False):
    with m.atomic():
        db = m.db
        if migrating:
            db.execute(
                "create table manifest4(sid integer primary key, digest text not null, origin text not null, chain text not null)"
            )
        db.execute("drop table if exists lex")
        db.execute("drop table if exists terms4")
        db.execute("drop table if exists literal4")
        create_indexes(db)
        count = verify_sources(m, migrating=migrating, rebuild=True)
        verify_indexes(m)
        db.execute("pragma user_version=400")
        return {"ok": True, "pieces": count, "rebuilt": ["lex", "literal4"]}


def initialize(m):
    if m.one("pragma user_version") == 400:
        return
    with m.atomic():
        if m.one("pragma user_version") == 400:
            return
        if m.one("select count(*) from source"):
            raise ValueError("這是舊版資料庫。用 migrate 將原庫複製至新的 4.0 檔案，原件不會改寫。")
        rebuild(m, migrating=True)


def migrate(source, destination):
    import uuid
    from contextlib import closing

    from .core import Store
    from .maintenance import check

    src = Path(source).resolve(strict=True)
    dst = Path(destination).resolve()
    require(not dst.exists(), "目標已存在，請指定新檔")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with (
            closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as original,
            closing(sqlite3.connect(tmp)) as copy,
        ):
            require(
                original.execute("pragma user_version").fetchone()[0] == 300,
                "只可匯入結構版本 300 的舊庫",
            )
            original.backup(copy)
        with Store(tmp, upgrade=True) as m:
            result = check(m, deep=True)
            require(result["ok"], "移轉驗證失敗")
            m.db.execute("pragma wal_checkpoint(truncate)")
            m.db.execute("pragma journal_mode=delete")
        # A link publishes the completed file without replacing a concurrent destination.
        import os

        if os.name == "nt":
            # Windows rename refuses to overwrite. This also supports exFAT.
            tmp.rename(dst)
        else:
            dst.hardlink_to(tmp)
        return result
    finally:
        tmp.unlink(missing_ok=True)


def checkpoint(m):
    """Streaming snapshot of immutable evidence and historical relationships, excluding caches."""
    h = hashlib.sha256()
    with m.atomic(False):
        tables = [
            ("manifest4", "sid"),
            ("visibility", "sid,tx"),
            ("link", "a,b,kind"),
            ("revision", "id"),
            ("assignment", "sid,rev"),
            ("labels", "sid,rev,tag"),
        ]
        for name in ("agent37", "seal38"):
            if m.one("select 1 from sqlite_master where type='table' and name=?", name) and m.one(
                "select count(*) from " + name
            ):
                tables.append((name, "id"))
        for table, order in tables:
            h.update(table.encode())
            for row in m.db.execute(f"select * from {table} order by {order}"):
                h.update(bytes.fromhex(sha(list(row))))
        for r in m.db.execute("select piece,model,digest from vector order by piece,model"):
            h.update(bytes.fromhex(sha(list(r))))
        return {
            "version": 2,
            "sources": m.one("select count(*) from source"),
            "digest": h.hexdigest(),
        }
