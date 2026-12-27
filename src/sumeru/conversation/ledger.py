"""Hermes continuity ledger. Only verified compactions and accepted handoffs can join histories."""

import hashlib
import json
import re
import sqlite3
import time
import unicodedata
from contextlib import closing


def enc(o):
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def digest(v):
    return hashlib.sha256(v.encode()).hexdigest()


def db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=2)
    con.row_factory = sqlite3.Row
    return con


def shortcut(data, e):
    """Store only opaque session lineage. Per-owner ledgers never share data."""
    sid = e["session"]
    key = digest(sid)
    with closing(db(data / "compression37.sqlite3")) as con, con:
        con.execute(
            "CREATE TABLE IF NOT EXISTS path(sid TEXT PRIMARY KEY,root TEXT,epoch INTEGER,updated REAL)"
        )
        con.execute("BEGIN IMMEDIATE")
        prior = e.get("old") or sid
        row = con.execute("SELECT * FROM path WHERE sid=?", (digest(prior),)).fetchone()
        root, epoch = (row["root"], row["epoch"]) if row else (digest(prior), 0)
        con.execute("create table if not exists anon37(root text primary key, original text)")
        if e.get("kind") == "compact":
            saved = con.execute("select * from path where sid=?", (key,)).fetchone()
            if saved and saved["root"] != root:
                return {"status": "unlinked"}
            con.execute(
                "insert or ignore into anon37 values(?,?)", (root, digest("session:" + prior))
            )
            con.execute(
                "insert or replace into path values(?,?,?,?)", (key, root, epoch + 1, time.time())
            )
        elif not row:
            con.execute("insert into path values(?,?,?,?)", (key, root, epoch, time.time()))
    return root, epoch


def anonymous(data, session):
    default = digest("session:" + session)
    file = data / "compression37.sqlite3"
    if not file.exists():
        return default
    with closing(db(file)) as c:
        record = c.execute(
            "select a.original from path p join anon37 a on a.root=p.root where p.sid=?",
            (digest(session),),
        ).fetchone()
        return record[0] if record else default


def init(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS agent37(id integer primary key,root text,at real,tid text,kind text,body text,model text,project text,ev text unique);
    CREATE INDEX IF NOT EXISTS idx37 ON agent37(root,kind,id);
    CREATE TABLE IF NOT EXISTS linked37(dest text primary key,src text,upto integer,code text);
    CREATE TABLE IF NOT EXISTS children37(root text,sid text,ref text,primary key(root,sid));
    CREATE TABLE IF NOT EXISTS accepted37(code text primary key,dest text,at_event integer,mode text);
    CREATE TABLE IF NOT EXISTS offers37(code text primary key,src text,upto integer,mode text);
    CREATE TABLE IF NOT EXISTS seen37(root text,tid text,epoch integer,sources text,primary key(root,tid));
    CREATE INDEX IF NOT EXISTS tid37 ON agent37(root,tid,kind);
    CREATE INDEX IF NOT EXISTS idx42_project ON agent37(project,kind,id);
    CREATE INDEX IF NOT EXISTS idx37_activity ON agent37(root,id);
    CREATE VIRTUAL TABLE IF NOT EXISTS search37 USING fts5(words);
    """)


def units(s):
    words = re.findall("[a-z0-9_]{2,}|[一-鿿]+", unicodedata.normalize("NFKC", s).lower())
    return [
        t
        for w in words
        for t in ([w] if w.isascii() else [w[i : i + 2] for i in range(len(w) - 1)])
        if t
        not in (
            "我的",
            "那個",
            "說的",
            "之前",
            "你說",
            "我說",
            "剛剛",
            "幫我",
            "我有",
            "一個",
            "那個",
            "先不",
            "上次",
            "最後",
            "前面",
            "這個",
            "多少",
            "什麼",
            "已經",
            "現在",
            "到底",
            "你要",
            "我要",
            "你的",
            "那一",
            "你的",
            "這次",
            "記得",
            "一下",
            "怎麼",
            "有沒",
            "沒有",
            "給我",
            "還有",
            "講的",
            "我們",
            "接著",
            "還是",
            "哪個",
            "請問",
            "的是",
            "的那",
            "那份",
            "剛才",
            "先把",
            "你幫",
            "繼續",
            "可以",
            "原本",
        )
    ]


def push(c, root, e, k, obj, tag=""):
    key = digest(enc([root, e["turn"], k, tag]))
    cur = c.execute(
        "insert or ignore into agent37(root,at,tid,kind,body,model,project,ev) values(?,?,?,?,?,?,?,?)",
        (root, time.time(), e["turn"], k, enc(obj), e.get("model", ""), e.get("project", ""), key),
    )
    if cur.rowcount and k in ("user", "assistant"):
        c.execute(
            "insert into search37(rowid,words) values(?,?)",
            (cur.lastrowid, " ".join(units(obj["text"])[:30000])),
        )
    return cur.lastrowid if cur.rowcount else 0


def window(c, root):
    rows = [(root, 2**62)]
    while len(rows) < 8:
        item = c.execute("select * from linked37 where dest=?", (rows[-1][0],)).fetchone()
        if not item or item["src"] in [t[0] for t in rows]:
            break
        rows.append((item["src"], min(rows[-1][1], item["upto"])))
    return rows


def history(c, scope, k, limit=64, q="", prior=""):
    rows = []
    for r, n in scope:
        args = [r, k, n, prior]
        sql = "select * from agent37 where root=? and kind=? and id<=? and tid<>? "
        rows.extend(c.execute(sql + "order by id desc limit ?", (*args, limit)))
        keys = list(dict.fromkeys(units(q)))[:32]
        if keys:
            rows.extend(
                c.execute(
                    sql
                    + "and id in (select rowid from search37 where search37 match ?) order by id desc limit 64",
                    (*args, " OR ".join('"' + t + '"' for t in keys)),
                )
            )
    out = sorted({x["id"]: x for x in rows}.values(), key=lambda x: x["id"])
    if k not in ("user", "assistant", "scope", "jobs"):
        return out
    return [x for x in out if active_row(c, x)]


def active_row(c, x):
    linked = c.execute(
        "select json_extract(body,'$.sid') from agent37 where root=? and tid=? and kind='scope'",
        (x["root"], x["tid"]),
    ).fetchone()
    if not linked or not linked[0]:
        return True
    result = c.execute(
        "select active from visibility where sid=? order by tx desc limit 1", (linked[0],)
    ).fetchone()
    return bool(result and result[0])
