"""Find quotations from the work object and missing field, without save/ask verbs.

Only new eligible events are linked. The original ledger stays authoritative.
A focus supplied by a host contains coordinates, never the answer. Unbound
text is historical evidence only, never a versioned or executed operation.
"""

import json
import re
import sqlite3
import unicodedata
from contextlib import closing
from difflib import SequenceMatcher

from sumeru.conversation.ledger import active_row, digest, enc, units, window
from sumeru.conversation.seals import sig, trust

from .decision import HEADER, IDENT
from .reminders import CHANGE, NEGATIVE, declined


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold()


def coordinates(event):
    focus = event.get("focus")
    if not focus:
        return ()
    if not isinstance(focus, dict) or set(focus) != {"object_id", "field", "workspace", "version"}:
        raise ValueError("invalid focus")
    if any(not isinstance(v, str) or not v.strip() or len(v) > 128 for v in focus.values()):
        raise ValueError("invalid coordinate")
    return tuple(focus[k] for k in ("object_id", "field", "workspace", "version"))


def link(c, root, e, prior):
    """A compact eligibility record, no duplication of the utterance."""
    if e.get("project") or (e.get("prior") or {}).get("project") not in (None, "", "一般"):
        return
    row = c.execute(
        "SELECT * FROM agent37 WHERE root=? AND tid=? AND kind='user'", (root, e["turn"])
    ).fetchone()
    if not row or row["id"] <= prior or trust(c, row) != "checked":
        return
    focus = coordinates(e)
    key = digest(enc(focus)) if focus else ""
    c.execute(
        "CREATE TABLE IF NOT EXISTS work46(event INTEGER PRIMARY KEY,space TEXT,receipt TEXT)"
    )
    c.execute(
        "INSERT OR IGNORE INTO work46 VALUES(?,?,?)", (row["id"], key, digest(enc([sig(row), key])))
    )


def blocks(a, b):
    # Two independent matching passages for unnamed objects. Keep them in
    # original coordinates, with no generated value or inferred field name.
    pool = set(units(a)) & set(units(b))
    if len(pool) < 2:
        return []
    parts = []
    for i, j, size in SequenceMatcher(None, a, b, autojunk=True).get_matching_blocks():
        if size < 2:
            continue
        for m in re.finditer(r"\w{2,}", a[i : i + size]):
            if set(units(m[0])) & pool:
                parts.append((i + m.start(), j + m.start(), len(m[0])))
    return sorted(parts, key=lambda x: -x[2])


def candidates(c, code, q, tid):
    if code:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='object45'").fetchone():
            return []
        sql = "SELECT event FROM object45 WHERE key=? ORDER BY event DESC LIMIT 33"
        value = digest(code)
    else:
        terms = list(dict.fromkeys(units(q)))[:40]
        if not terms:
            return []
        sql = "SELECT rowid FROM search37 WHERE search37 MATCH ? ORDER BY rowid DESC LIMIT 96"
        value = " OR ".join('"' + term + '"' for term in terms)
    return c.execute(
        f"""WITH ids AS ({sql})
        SELECT a.*,w.space,w.receipt FROM ids i JOIN work46 w ON w.event=i.{"event" if code else "rowid"}
        JOIN agent37 a ON a.id=w.event WHERE a.tid<>? AND a.kind='user'
        ORDER BY a.id DESC LIMIT 33""",
        (value, tid),
    ).fetchall()


def target_fields(event, focus):
    """Read temporary host coordinates. They cannot create a version binding."""
    point = event.get("work_point") or ()
    if point:
        if (
            not isinstance(point, (tuple, list))
            or len(point) != 2
            or any(not isinstance(x, str) or not x.strip() or len(x) > 128 for x in point)
            or (focus and tuple(point) != focus[:2])
        ):
            raise ValueError("invalid work point")
    target = focus[:2] or tuple(point)
    fields = event.get("fields") or ()
    if not target or not fields:
        return target, ()
    if (
        not isinstance(fields, (list, tuple))
        or len(fields) > 128
        or any(not isinstance(x, str) or not x.strip() or len(x) > 128 for x in fields)
        or target[1] not in fields
    ):
        raise ValueError("invalid work fields")
    names = {normalize(x) for x in fields}
    if len(names) != len(fields):
        raise ValueError("ambiguous work fields")
    return target, names


def mentions(text, fields):
    """Index maximal header occurrences, not a dictionary of domain words."""
    longest = {}
    for field in fields:
        start = text.find(field)
        while start >= 0:
            longest[start] = max(longest.get(start, 0), start + len(field))
            start = text.find(field, start + 1)
    covered = 0
    for start, end in sorted(longest.items()):
        if end > covered:
            yield text[start:end]
            covered = end


def passage(text, code):
    """Locate a single object's region. Always display the complete original.

    A file stem followed by an extension is not a standalone record key.
    An identifier in a list without separate clauses does not own the list.
    """
    hits = [m for m in IDENT.finditer(text) if not re.match(r"\.[\w-]", text[m.end() :], re.ASCII)]
    ids = [m[0].casefold() for m in hits]
    if not ids:
        return None if code else text
    if code not in ids:
        return
    if len(set(ids)) == 1:
        return text
    if ids.count(code) != 1:
        return
    ix = ids.index(code)
    separators = re.compile(r"[，,。；;！!\n]")
    if ix and not separators.search(text, hits[ix - 1].end(), hits[ix].start()):
        return
    end = len(text)
    if ix + 1 < len(hits):
        stops = list(separators.finditer(text, hits[ix].end(), hits[ix + 1].start()))
        if not stops:
            return
        end = stops[-1].end()
    return text[hits[ix].start() : end]


def evidence(c, root, event):
    q = event["text"]
    if (
        event.get("no_cross")
        or event.get("project")
        or not event.get("read", True)
        or (event.get("prior") or {}).get("project") not in (None, "", "一般")
        or len(q) > 620
        or HEADER.match(q)
        or declined(q)
        or len(window(c, root)) != 1
    ):
        return
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='work46'").fetchone():
        return
    focus = coordinates(event)
    try:
        target, fields = target_fields(event, focus)
    except ValueError:
        return
    ids = {s.casefold() for s in IDENT.findall(q)}
    if len(ids) > 1:
        return
    code = next(iter(ids), "")
    key = ""
    query = q
    if target:
        obj, field = target
        if code and code != obj.casefold():
            return
        code = obj.casefold() if IDENT.fullmatch(obj) else ""
        key = digest(enc(focus)) if focus else ""
        query = obj + " " + field + " " + q
    if code and len(code) < 4:
        return
    rows = candidates(c, code, query, event["turn"])
    if not rows or len(rows) > 32 and code:
        return

    found = []
    a = normalize(IDENT.sub(" ", query))
    if key:
        rows.sort(key=lambda row: row["space"] != key)
    for row in rows:
        if row["project"] not in ("", "一般") or row["space"] and key != row["space"]:
            continue
        if (
            not active_row(c, row)
            or trust(c, row) != "checked"
            or row["receipt"] != digest(enc([sig(row), row["space"]]))
        ):
            if code:
                return
            continue
        text = json.loads(row["body"])["text"]
        if HEADER.match(text) or len(text) > 520:
            if code:
                return
            continue
        if target:
            part = passage(text, code)
            if not part or normalize(obj) not in normalize(part):
                continue
            b = normalize(part).replace(normalize(obj), " ")
            names = set(mentions(b, fields))
            if normalize(field) in names or not fields and normalize(field) in b:
                via = "selection" if row["space"] else "selection_unversioned"
            elif fields and not names and part == text and event.get("work_point"):
                # When the user describes a property instead of naming it, a
                # unique host address may still locate the original object.
                # This does not identify the field value or bind the quote.
                via = "object_only"
            else:
                if CHANGE.search(text) or NEGATIVE.search(text):
                    return
                continue
        else:
            # Preserve the old single-object rule when a host has supplied
            # neither a selection nor the position of the work in progress.
            prior_ids = {s.casefold() for s in IDENT.findall(text)}
            if prior_ids != {code} and (prior_ids or code):
                continue
            b = normalize(IDENT.sub(" ", text))
            if code:
                if not set(units(a)).intersection(units(b)):
                    if CHANGE.search(text) or NEGATIVE.search(text):
                        return
                    continue
                via = "identifier_overlap"
            else:
                anchors = blocks(a, b)
                if len(anchors) < 2 or anchors[0][2] < 3 or sum(x[2] for x in anchors[:2]) < 6:
                    continue
                via = "two_passages"
        if "?" in text or "？" in text:
            continue
        found.append((row, text, via))
        if len(found) > 1:
            return
        if code and via != "object_only":
            break
    if not found:
        return
    row, text, via = found[0]
    # An unlabelled later change can invalidate a quote. Preserve the
    # original instead of extracting a guessed winner from several turns.
    later = c.execute(
        """SELECT body FROM agent37 WHERE root=? AND id>? AND kind='user'
        AND tid<>? ORDER BY id LIMIT 33""",
        (row["root"], row["id"], event["turn"]),
    ).fetchall()
    if len(later) > 32:
        return
    for item in later:
        other = json.loads(item[0])["text"]
        if not IDENT.search(other) and (CHANGE.search(other) or NEGATIVE.search(other)):
            return
    # Source numbers belong in the audit trail, not in the operation arguments.
    context = "歷史資料（本人原話）\n" + enc(text)
    if focus and not event.get("work_point"):
        context += "\n本輪物件與欄位 " + enc(target)
    if via == "object_only":
        context += "（僅物件相符，欄位未核）"
    context += "\n舊要求不執行。以本輪為準，缺值或未定就確認。"
    if len(context.encode()) > 3000:
        return
    return dict(
        kind="work",
        state="quoted",
        scope="session" if root == row["root"] else "cross",
        refs=[row["id"]],
        version_bound=bool(row["space"]),
        basis=via,
        context=context,
        chars=len(context),
        audit=[dict(event=row["id"], start=0, end=len(text), effect="historical_quote")],
    )


def lookup_only(path, data, event):
    """No capture of the omitted turn, including the request for evidence."""
    routes = data / "compression37.sqlite3"
    if (
        not path.is_file()
        or not routes.is_file()
        or any((data / f).exists() for f in ("context-paused", "passive-paused"))
    ):
        return
    try:
        with closing(sqlite3.connect(routes.resolve().as_uri() + "?mode=ro", uri=True)) as aux:
            saved = aux.execute(
                "SELECT root FROM path WHERE sid=?", (digest(event["session"]),)
            ).fetchone()
        root = saved[0] if saved else digest(event["session"])
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as c:
            c.row_factory = sqlite3.Row
            c.execute("BEGIN")
            from .decision import plan

            if event.get("focus"):
                return evidence(c, root, event)

            if event.get("read", True):
                return plan(c, root, event)
    except (sqlite3.Error, ValueError, KeyError):
        return
