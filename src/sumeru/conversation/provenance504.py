"""Small, owner-local source directory. Addresses, never additional conversation bodies.
The lookup may only quote a historical receipt. It does not join sessions or authorize actions.
"""

import json
import re

from .ledger import active_row, digest, window
from .retirement import Guard
from .seals import sig, trust

# Don't infer an object from an ordinal, short hex prefix, digit count, filename or path.
CODE = re.compile(r"(?<![A-Za-z0-9_.:/\\-])[A-Za-z0-9_-]{5,128}(?![A-Za-z0-9_.:/\\-])")


def codes(q):
    if not isinstance(q, str) or len(q) > 4096:
        return set()
    return {
        key
        for key in CODE.findall(q)
        if re.fullmatch(r"[0-9a-fA-F]{32}", key)
        or (
            re.search("[A-Za-z]", key)
            and re.search("[0-9]", key)
            and not re.fullmatch("[a-fA-F0-9]+", key)
        )
    }


def advance(c):
    # No retrospective attestation. Only new calls are sealed at ingestion.
    return c.execute("SELECT 1 FROM sqlite_master WHERE name='refs504'").fetchone() is not None


def bound_turn(c, root, tid):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='bounds504'").fetchone():
        return False
    return (
        c.execute(
            """SELECT 1 FROM agent37 a JOIN bounds504 b ON a.id=b.origin
        WHERE a.root=? AND a.tid=? AND a.kind='user' AND b.bound=1 LIMIT 1""",
            (root, tid),
        ).fetchone()
        is not None
    )


def push(c, root, e, k, obj, tag=""):
    from .ledger import push as append

    num = append(c, root, e, k, obj, tag)
    if num and k == "user":
        c.execute("CREATE TABLE IF NOT EXISTS bounds504(origin INTEGER PRIMARY KEY,bound INTEGER)")
        c.execute(
            "INSERT OR IGNORE INTO bounds504 VALUES(?,?)",
            (num, int(bool(e.get("focus") or e.get("no_cross")))),
        )
    if not num or k != "jobs":
        return num
    c.execute("""CREATE TABLE IF NOT EXISTS refs504(
      token TEXT, origin INTEGER, seal TEXT, PRIMARY KEY(token,origin)) WITHOUT ROWID""")
    c.execute("CREATE TABLE IF NOT EXISTS received504(origin INTEGER PRIMARY KEY,seal TEXT)")
    c.execute(
        "CREATE TABLE IF NOT EXISTS retired504(token TEXT,origin INTEGER,seal TEXT,PRIMARY KEY(token,origin)) WITHOUT ROWID"
    )
    row = c.execute("SELECT * FROM agent37 WHERE id=?", (num,)).fetchone()
    seal = sig(row)
    c.execute("INSERT OR REPLACE INTO received504 VALUES(?,?)", (num, seal))
    if e.get("no_cross") or e.get("focus") or bound_turn(c, root, e["turn"]):
        return num
    keys = {
        r.get("ref") for r in obj.get("rows", ()) if r.get("ref") and r["ref"] in codes(r["ref"])
    }
    c.executemany(
        "INSERT OR IGNORE INTO refs504 VALUES(?,?,?)", [(digest(k), num, seal) for k in keys]
    )
    retired = {
        r.get("ref") for r in obj.get("rows", ()) if r.get("retirement") or r.get("expires_at")
    }
    c.executemany(
        "INSERT OR IGNORE INTO retired504 VALUES(?,?,?)",
        [(digest(k), num, seal) for k in keys & retired],
    )
    return num


def visible_source(c, r):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='received504'").fetchone():
        return True
    seen = c.execute("SELECT seal FROM received504 WHERE origin=?", (r["id"],)).fetchone()
    return not seen or seen[0] == sig(r)


def other_retirement(guard, row):
    ref = row.get("ref", "")
    if not ref or ref not in codes(ref) or not advance(guard.c):
        return ""
    key = (
        ref,
        row.get("tool"),
        row.get("workspace"),
        row.get("source_instance"),
        row.get("generation_id"),
    )
    if not hasattr(guard, "other504"):
        guard.other504 = {}
    if key in guard.other504:
        return guard.other504[key]
    if len(guard.other504) >= 32:
        return "uncertain"
    reason = ""
    here = {r for r, n in guard.scope}
    for idx, (n, seal) in enumerate(
        guard.c.execute(
            "SELECT origin,seal FROM retired504 WHERE token=? ORDER BY origin DESC LIMIT 33",
            (digest(ref),),
        )
    ):
        if idx == 32:
            reason = "uncertain"
            break
        r = guard.c.execute("SELECT * FROM agent37 WHERE id=?", (n,)).fetchone()
        if not r or r["kind"] != "jobs" or sig(r) != seal:
            reason = "uncertain"
            break
        if r["root"] in here or (r["project"] or "一般") != key[2] or not active_row(guard.c, r):
            continue
        for item in json.loads(r["body"]).get("rows", ()):
            if item.get("ref") != ref or item.get("tool") != key[1]:
                continue
            if any(
                item.get(f) and row.get(f) and item[f] != row[f]
                for f in ("source_instance", "generation_id")
            ):
                continue
            if (
                item.get("retirement")
                or item.get("expires_at")
                and Guard(guard.c, [(r["root"], n)]).reason(dict(item, workspace=key[2]))
            ):
                reason = "retired_or_expired_elsewhere"
                break
        if reason:
            break
    guard.other504[key] = reason
    return reason


def prior_job(c, root, e, ready):
    from .continuity import job_context
    from .jobs import _intent, unrelated_request

    q = e.get("text", "")
    keys = codes(q)
    if (
        not ready
        or len(keys) != 1
        or e.get("no_cross")
        or e.get("focus")
        or e.get("omit")
        or unrelated_request(q)
        or _intent(q)[0] not in ("unknown", "check")
    ):
        return
    ref = next(iter(keys))
    space = e.get("project") or (e.get("prior") or {}).get("project") or "一般"
    rows = c.execute(
        "SELECT origin,seal FROM refs504 WHERE token=? ORDER BY origin DESC LIMIT 17",
        (digest(ref),),
    ).fetchall()
    if not rows or len(rows) > 16:
        return
    identity = set()
    local = {r for r, n in window(c, root)}
    for num, seal in rows:
        item = c.execute("SELECT * FROM agent37 WHERE id=?", (num,)).fetchone()
        if (
            not item
            or item["kind"] != "jobs"
            or sig(item) != seal
            or not active_row(c, item)
            or (item["project"] or "一般") != space
            or item["root"] in local
        ):
            return
        obj = json.loads(item["body"])
        if not obj.get("call") or not re.fullmatch("[a-f0-9]{64}", obj.get("sha") or ""):
            return
        for j in obj["rows"]:
            if j.get("ref") != ref:
                continue
            if j.get("kind") != "job" or j.get("action") == "list":
                return
            identity.add(
                (
                    item["root"],
                    j.get("tool"),
                    j.get("source_instance"),
                    j.get("generation_id"),
                    j.get("version"),
                )
            )
    if len(identity) != 1:
        return
    other, tool, *_ = next(iter(identity))
    if not tool:
        return
    # Resolve using ONLY that root, not its parents, and never import conversation excerpts.
    scope = [(other, rows[0][0])]
    packet = job_context(c, scope, q, space, Guard(c, scope))
    hits = (packet or {}).get("過去工單", [])
    if len(hits) != 1:
        return
    entry = hits[0]
    if (
        entry.get("ref") != ref
        or entry.get("tool") != tool
        or entry.get("error") not in (None, "", "missing")
        or entry.get("gap") not in (None, "", "reduced")
        or entry.get("state") in ("unknown", "failed", "timeout")
        or entry.get("acceptance") == "rejected"
    ):
        return
    # No unsolicited file paths, free-form titles or tool-generated instructions.
    brief = {
        k: entry[k]
        for k in (
            "ref",
            "tool",
            "kind",
            "state",
            "event_id",
            "version",
            "attempt_id",
            "acceptance",
            "facts504",
            "trace504",
        )
        if k in entry
    }
    return {
        "過去工單": [brief],
        "提示": "同一個人庫、同專案、完整編號的跨對話歷史回條。僅供回查，清單僅計所見。現況及操作需另核對。",
    }


def turn_reason(c, source, guard):
    # A withdrawal is a reason to withhold an ambiguous derived answer.
    # Sharing a turn is never enough to *confirm* that answer.
    if source["kind"] in ("assistant", "user"):
        if trust(c, source) == "damaged":
            return "damaged"
        text = json.loads(source["body"]).get("text", "")
        why = guard.text(text, source["project"] or "一般")
        if why:
            return why
    rows = c.execute(
        """SELECT * FROM agent37 WHERE root=? AND tid=? AND kind='jobs'
                      ORDER BY id DESC LIMIT 17""",
        (source["root"], source["tid"]),
    ).fetchall()
    if len(rows) > 16:
        return "ambiguous"
    for r in rows:
        if not visible_source(c, r):
            return "damaged"
        if not active_row(c, r):
            return "inactive"
        if not any(r["root"] == s and r["id"] <= until for s, until in guard.scope):
            continue
        for item in json.loads(r["body"]).get("rows", ()):
            why = guard.reason(dict(item, workspace=r["project"] or "一般"))
            if why:
                return why
            if why := other_retirement(guard, dict(item, workspace=r["project"] or "一般")):
                return why
    return ""


def recollect(c, root, e):
    """Address short first-party excerpts, not generated replies or unrelated last turns.
    A word match is a way of finding the original. Never infer a value or a new permission.
    """
    from ..context.reminders import ASK, declined
    from .jobs import unrelated_request
    from .ledger import units

    q = e.get("text", "")
    if (
        len(q) > 480
        or not ASK.search(q)
        or declined(q)
        or unrelated_request(q)
        or codes(q)
        or e.get("no_cross")
        or e.get("focus")
        or e.get("omit")
    ):
        return
    space = e.get("project") or (e.get("prior") or {}).get("project") or "一般"
    if len(window(c, root)) != 1:
        return
    query = list(dict.fromkeys(units(q)))[:16]
    if len(query) < 3:
        return
    # Work in the visible chat only, or an explicitly named project with no workspace binding.
    shared = space != "一般" and space in q
    matches = " OR ".join('"' + s + '"' for s in query)
    hits = c.execute(
        "SELECT rowid FROM search37 WHERE search37 MATCH ? ORDER BY rowid DESC LIMIT 33", (matches,)
    ).fetchall()
    if len(hits) > 32:
        return
    candidates = []
    for (num,) in hits:
        r = c.execute(
            """SELECT * FROM agent37 WHERE id=? AND kind='user' AND tid<>?
                    AND length(CAST(body AS BLOB))<2400""",
            (num, e["turn"]),
        ).fetchone()
        if not r or (r["project"] or "一般") != space or (r["root"] != root and not shared):
            continue
        if (
            not c.execute("SELECT 1 FROM sqlite_master WHERE name='bounds504'").fetchone()
            or not c.execute(
                "SELECT 1 FROM bounds504 WHERE origin=? AND bound=0", (num,)
            ).fetchone()
        ):
            return
        msg = json.loads(r["body"]).get("text", "")
        if len(msg) > 400 or not msg or re.search("[?？]", msg):
            continue
        common = set(query).intersection(units(msg))
        if len(common) < 3 or not any(
            len(s) >= 4 and s.casefold() in msg.casefold()
            for s in (q[i : i + 4] for i in range(len(q) - 3))
        ):
            continue
        if not active_row(c, r) or trust(c, r) != "checked":
            return
        if (
            c.execute("SELECT 1 FROM sqlite_master WHERE name='work46'").fetchone()
            and c.execute("SELECT 1 FROM work46 WHERE event=? AND space<>''", (num,)).fetchone()
        ):
            return
        if turn_reason(c, r, Guard(c, window(c, r["root"]))):
            return
        candidates.append((r, msg))
    if len(candidates) != 1:
        return
    row, text = candidates[0]
    if c.execute(
        "SELECT 1 FROM agent37 WHERE root=? AND kind='user' AND id>? AND tid<>? LIMIT 1",
        (row["root"], row["id"], e["turn"]),
    ).fetchone():
        return
    return {
        "本人歷史原話": text,
        "來源編號": row["id"],
        "用途": "僅回答當時說法，非目前指令或已查證事實。",
    }
