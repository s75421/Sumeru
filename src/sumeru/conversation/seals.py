"""Record original-turn checksums and distinguish missing seals from mismatches."""

import hashlib
import json


def sig(r):
    return hashlib.sha256(
        json.dumps(
            [r[f] for f in ("id", "root", "tid", "kind", "body", "project", "model", "at", "ev")],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def stamp(c, root, tid, kind, text, prior):
    # No backfill. Never confer an original seal on replayed or imported content.
    row = c.execute(
        "SELECT * FROM agent37 WHERE root=? AND tid=? AND kind=?", (root, tid, kind)
    ).fetchone()
    if not row or row["id"] <= prior or json.loads(row["body"]).get("text") != text:
        return
    c.execute("CREATE TABLE IF NOT EXISTS seal38(id INTEGER PRIMARY KEY,hash TEXT)")
    c.execute("INSERT OR IGNORE INTO seal38 VALUES(?,?)", (row["id"], sig(row)))


def trust(c, r):
    if not c.execute("select 1 from sqlite_master where name='seal38'").fetchone():
        return "legacy"
    seal = c.execute("SELECT hash FROM seal38 WHERE id=?", (r["id"],)).fetchone()
    if not seal:
        return "legacy"
    return "checked" if seal[0] == sig(r) else "damaged"
