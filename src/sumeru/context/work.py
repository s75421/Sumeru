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

from .decision import CANCEL, HEADER, IDENT, LABEL, REPLACE
from .reminders import CHANGE, NEGATIVE, declined
from .workscope import Scope

# Keep the retrieval budget independent from the number of words put into
# the prompt. Repeated questions are easy to verify but are not new evidence.
OBJECT_WINDOW = 256
MAX_QUOTES = 16
MAX_BODY = 16384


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


def candidates(c, code, q, tid, row_name=""):
    if code:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='object45'").fetchone():
            return []
        sql = (
            f"SELECT event FROM object45 WHERE key=? ORDER BY event DESC LIMIT {OBJECT_WINDOW + 1}"
        )
        value = digest(code)
    else:
        # In a verified scene, every eligible source must mention the same
        # row. Search its indexed units together before applying the recency
        # limit. Otherwise frequent headers and request words displace older
        # exact matches. Do not require field words in paraphrased sources.
        keys = list(dict.fromkeys(units(row_name)))[:40] if row_name else []
        terms = keys or list(dict.fromkeys(units(q)))[:40]
        if not terms:
            return []
        sql = "SELECT rowid FROM search37 WHERE search37 MATCH ? ORDER BY rowid DESC LIMIT 96"
        value = (" AND " if keys else " OR ").join('"' + term + '"' for term in terms)
    return c.execute(
        f"""WITH ids AS ({sql})
        SELECT a.id,a.root,a.at,a.tid,a.kind,
          CASE WHEN length(CAST(a.body AS BLOB)) <= {MAX_BODY} THEN a.body END AS body,
          a.model,a.project,a.ev,w.space,w.receipt
        FROM ids i JOIN work46 w ON w.event=i.{"event" if code else "rowid"}
        JOIN agent37 a ON a.id=w.event WHERE a.tid<>? AND a.kind='user'
        ORDER BY a.id DESC LIMIT {OBJECT_WINDOW if code else 33}""",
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


def borrowed(c, row, kind="work"):
    """A lookup receipt is an edge, never authority to fetch a quote."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='choice42'").fetchone():
        return ()
    saved = c.execute(
        "SELECT report FROM choice42 WHERE root=? AND tid=?", (row["root"], row["tid"])
    ).fetchone()
    if saved:
        try:
            pkt = json.loads(saved[0])
            if pkt.get("kind") == kind and pkt.get("state") == "quoted":
                ids = pkt.get("refs")
                if (
                    isinstance(ids, list)
                    and 1 <= len(ids) <= (MAX_QUOTES if kind == "work" else 3)
                    and all(type(i) is int and 0 < i < row["id"] for i in ids)
                ):
                    return tuple(ids)
        except (ValueError, TypeError, AttributeError):
            pass
    return ()


def still_current(c, found, echoes, tid):
    """Recheck each source conversation, including earlier borrowed evidence.

    A later change in the *original* session might have no code and thus
    cannot be found through the object index or the last reminder's session.
    Keep the same read snapshot and inspect each distinct suffix only once.
    """
    origins = {r["root"]: r["id"] for r, _, _ in found}
    budget = OBJECT_WINDOW
    for origin, first in origins.items():
        later = c.execute(
            """SELECT id,CASE WHEN length(CAST(body AS BLOB))<=? THEN body END
               FROM agent37 WHERE root=? AND id>? AND kind='user' AND tid<>?
               ORDER BY id LIMIT ?""",
            (MAX_BODY, origin, first, tid, budget + 1),
        )
        for num, body in later:
            budget -= 1
            if budget < 0 or body is None:
                return False
            if num in echoes:
                continue
            other = json.loads(body)["text"]
            if not IDENT.search(other) and (CHANGE.search(other) or NEGATIVE.search(other)):
                return False
    return True


_EDGE = re.compile(r"[\w-]", re.ASCII)
_STOPS = re.compile(r"[。；;！!\n]|(?<!\d)\.(?=\s)")


def labels(text, names):
    """Longest literal labels at token boundaries, offsets in normalized text."""
    ends = {}
    for name in names:
        start = text.find(name)
        while start >= 0:
            end = start + len(name)
            if not (
                (start and _EDGE.match(name) and _EDGE.match(text[start - 1]))
                or (end < len(text) and _EDGE.match(name[-1]) and _EDGE.match(text[end]))
            ):
                ends[start] = max(ends.get(start, 0), end)
            start = text.find(name, start + 1)
    last = 0
    for start, end in sorted(ends.items()):
        if end > last:
            yield start, end, text[start:end]
            last = end


def locator_text(q, event):
    """Mask only an exact path token attested by the host. Keep the ledger untouched."""
    path = event.get("verified_path")
    if not isinstance(path, str) or not path or len(path) > 620:
        return q
    # A path prefix or basename inside a different location is not the attested token.
    return re.sub(
        r"(?<![a-zA-Z0-9_.:/\\-])" + re.escape(path) + r"(?![a-zA-Z0-9_.:/\\-])",
        " ",
        q,
    )


def scene_names(event, target, fields, locator):
    """Coordinates and live row labels are claims, not permission to ignore a mismatch."""
    objects = event.get("objects")
    if not isinstance(objects, (list, tuple)) or not 1 <= len(objects) <= 128:
        return
    if any(not isinstance(x, str) or not x.strip() or len(x) > 128 for x in objects):
        return
    names = {normalize(x) for x in objects}
    obj, field = map(normalize, target)
    if obj not in names or len(objects) != len(names) or obj in fields:
        return
    text = normalize(locator)
    if {s for _, _, s in labels(text, names)} - {obj}:
        return
    cols = {s for _, _, s in labels(text.replace(obj, " "), fields)}
    if cols - {field}:
        return
    # A bare row key does not tell us which of its properties to retrieve.
    if not cols and not re.search(r"\w", text.replace(obj, " ")):
        return
    return names


def scene_span(text, obj, objects):
    """Return a reversible object span, never a rewritten or synthesized value."""
    body = normalize(text)
    hits = list(labels(body, objects))
    # Unknown record codes are relevant to disambiguation too. A filename stem
    # may not stand in for the selected record, even when the stem looks like one.
    for match in IDENT.finditer(body):
        # A quoted non-row token can itself be the recorded field value.
        if (
            match[0] not in objects
            and match.start()
            and match.end() < len(body)
            and body[match.start() - 1] + body[match.end()] in ("「」", "『』", '""', "''", "“”")
        ):
            continue
        if re.match(r"\.[\w-]", body[match.end() :], re.ASCII) and match[0] not in objects:
            continue
        hits.append((match.start(), match.end(), match[0]))
    hits = sorted(set(hits))
    own = [i for i, (_, _, name) in enumerate(hits) if name == obj]
    if not own:
        return
    if any(re.match(r"\.[\w-]", body[hits[i][1] :], re.ASCII) for i in own):
        return
    if not obj.isascii():
        for i in own:
            a, b, _ = hits[i]
            # When a host display uses space-delimited identifiers or quoted
            # tokens, a shorter label is not a match for a longer token.
            token = re.match(r"\w+(?=\s|[”」』])", body[b:])
            if token and (not a or not body[a - 1].isalnum()):
                return
    if len(own) == len(hits):
        return 0, len(text)
    if len(own) > 1 or len(body) != len(text):
        return
    # Split at sentence boundaries before considering comma-separated clauses.
    # Reject shared lists, or ambiguous runs of unlabelled clauses.
    i = own[0]
    lo, hi = 0, len(text)
    for j in (i - 1, i):
        if 0 <= j < len(hits) - 1:
            a, b = hits[j][1], hits[j + 1][0]
            stops = list(_STOPS.finditer(text, a, b))
            if not stops:
                stops = list(re.compile(r"[，,]").finditer(text, a, b))
            if len(stops) != 1:
                return
            if j == i:
                hi = stops[0].end()
            else:
                lo = stops[0].end()
    # Do not clip a cancellation or an amendment out of the presented quote.
    for aside in (text[:lo], text[hi:]):
        if CHANGE.search(aside) or CANCEL.search(aside) or NEGATIVE.search(aside):
            return
    return lo, hi


def different_attribute(body, field):
    """An explicit assignment elsewhere is not an implicit match here.

    A property may be named with a qualified head. When only the suffix is
    present, its missing modifier might refer to another column, even if
    that column is absent from the current projection.
    """
    if LABEL.match(body.strip()):
        return True
    suffix = field[-max(2, (len(field) + 1) // 2) :]
    return len(field) > 2 and suffix in body


def evidence(c, root, event):
    packet = _evidence(c, root, event)
    if packet is None and event.get("objects") and (event.get("work_point") or event.get("focus")):
        # An object-specific lookup may not silently fall back to an unrelated
        # earlier reminder or a different object's conversation summary.
        return dict(kind="quiet", state="unavailable", context="", audit=[])
    return packet


def _evidence(c, root, event):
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
    locator = locator_text(q, event) if target else q
    ids = {s.casefold() for s in IDENT.findall(locator)}
    objects = None
    spans = {}
    if len(ids) > 1:
        return
    code = next(iter(ids), "")
    key = ""
    query = q
    if target:
        obj, field = target
        if "objects" in event:
            objects = scene_names(event, target, fields, locator)
            if not objects:
                return
        if code and code != obj.casefold():
            return
        code = obj.casefold() if IDENT.fullmatch(obj) else ""
        key = digest(enc(focus)) if focus else ""
        query = obj + " " + field + " " + locator
    if code and len(code) < 4:
        return
    scope = None if target else Scope(c, root, event["turn"], locator, IDENT)
    # Long opaque IDs aren't in the legacy object45 index. Narrow the FTS
    # query *before* the recency cap so common prose can't evict the object.
    exact = next(iter(scope.ids)) if scope and len(scope.ids) == 1 else ""
    rows = candidates(c, code, query, event["turn"], obj if objects else exact)
    if not rows:
        return

    found = []
    parents = ()
    echoes = set()
    conflict = False
    a = normalize(IDENT.sub(" ", query))
    if key:
        rows.sort(key=lambda row: row["space"] != key)
    for row in rows:
        if row["project"] not in ("", "一般") or row["space"] and key != row["space"]:
            continue
        if (
            row["body"] is None
            or not active_row(c, row)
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
            if objects:
                span = scene_span(text, normalize(obj), objects)
                if span is None:
                    if normalize(obj) in normalize(text) and (
                        CHANGE.search(text) or NEGATIVE.search(text)
                    ):
                        return
                    continue
                lo, hi = spans[row["id"]] = span
                part = text[lo:hi]
            else:
                part = passage(text, code)
                if not part or normalize(obj) not in normalize(part):
                    continue
            b = normalize(part).replace(normalize(obj), " ")
            names = {s for _, _, s in labels(b, fields)} if objects else set(mentions(b, fields))
            if normalize(field) in names or not fields and normalize(field) in b:
                via = "selection" if row["space"] else "selection_unversioned"
            elif fields and not names and part == text and event.get("work_point"):
                # When the user describes a property instead of naming it, a
                # unique host address may still locate the original object.
                # This does not identify the field value or bind the quote.
                if objects and (
                    not re.search(r"\w", b) or different_attribute(b, normalize(field))
                ):
                    continue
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
            # Check every edge, including an old borrowed quote that predates
            # object scoping. Receipts never grant permission to skip a check.
            if not scope.accepts(row, text):
                conflict = True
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
        # Never promote a verbatim retransmission into new evidence for itself.
        # Every predecessor must independently pass the usual scope and seals.
        if text == q:
            echoes.add(row["id"])
            continue
        if found:
            if text == found[-1][1]:
                continue
            if row["id"] not in parents or row["id"] >= found[-1][0]["id"]:
                if code and found[0][2] != "object_only":
                    break
                return
            # A receipt can lead us back through several reminders. Continue
            # through adjacent independently eligible rows only, never fetch an
            # arbitrary ID from a receipt. Do not omit intervening instructions.
            if len(found) >= MAX_QUOTES:
                return dict(kind="quiet", state="overflow", context="", audit=[])
            if not code or via == "object_only" or found[0][2] == "object_only":
                found.append((row, text, via))
                break
        found.append((row, text, via))
        parents = borrowed(c, row)
        if any(p.search(text) for p in (CHANGE, REPLACE, CANCEL, LABEL)):
            parents = ()
        if code and via != "object_only" and not parents:
            break
    if not found:
        if conflict and code:
            # The less constrained legacy reminder route cannot overrule a
            # known mismatch in a candidate containing this same record key.
            return dict(kind="quiet", state="unavailable", context="", audit=[])
        return
    _, text, via = found[0]
    local = all(root == r["root"] for r, _, _ in found)
    if not still_current(c, found, echoes, event["turn"]):
        # Keep the normal same-session replay of a withdrawal after compaction.
        # For mixed origins it cannot see the withdrawing session, so do not
        # let a fallback revive the borrowed source.
        if local:
            return
        return dict(kind="quiet", state="unavailable", context="", audit=[])
    # Clip only for display. Authority, revocation and deduplication checks
    # above always cover the full original, including neighboring clauses.
    if objects:
        found = [(r, t[slice(*spans[r["id"]])], v) for r, t, v in found]
        _, text, via = found[0]
    # Source numbers belong in the audit trail, not in the operation arguments.
    context = "歷史資料（本人原話）\n" + enc(text)
    if len(found) >= 2:
        # Preserve a later instruction verbatim, even if it retrieved the earlier one.
        # Do not resolve a possible amendment from a retrieval trace.
        context = (
            "歷史資料（本人原話，依時間排列）\n較早 "
            + "\n後來 ".join(enc(t) for _, t, _ in reversed(found))
            + "\n後句若有更正或撤回，以後句為準。單純催辦不改原決定。"
        )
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
        scope="session" if local else "cross",
        refs=[r["id"] for r, _, _ in reversed(found)],
        version_bound=all(r["space"] for r, _, _ in found),
        basis=via,
        context=context,
        chars=len(context),
        audit=[
            dict(
                event=r["id"],
                start=spans.get(r["id"], (0,))[0],
                end=spans.get(r["id"], (0, len(t)))[1],
                effect="historical_quote",
            )
            for r, t, _ in reversed(found)
        ],
    )


def _session_progress(c, root, event):
    """On the existing no-capture read path, prefer a verified same-session
    status to a quotation of the question. Never infer a job or issue commands.
    """
    q = event.get("text", "")
    if (
        not q
        or len(q) > 620
        or event.get("no_cross")
        or event.get("focus")
        or event.get("objects")
        or event.get("work_point")
        or event.get("omit")
        or event.get("read", True) is not True
        or event.get("retain", True) is not True
        or event.get("project")
        or (event.get("prior") or {}).get("project") not in (None, "", "一般")
        or HEADER.match(q)
        or declined(q)
        or q.lstrip().lower().startswith("/private")
    ):
        return
    from ..conversation.jobs import PROGRESS, _intent, unrelated_request
    from ..conversation.provenance504 import codes

    keys = codes(q)
    if len(keys) != 1 or not PROGRESS.search(q) or unrelated_request(q) or _intent(q)[0] != "check":
        return
    from ..conversation.continuity import job_context
    from .focus import receipt

    scope = window(c, root)
    if len(scope) != 1:
        return
    ref = next(iter(keys))
    packet = receipt(job_context(c, scope, q, "一般")) or {}
    rows = packet.get("過去工單", ())
    if len(rows) != 1 or rows[0].get("ref") != ref:
        return
    row = rows[0]
    if (
        row.get("kind") != "job"
        or not row.get("event_id")
        or row.get("gap") not in (None, "", "reduced")
        or row.get("order_basis") == "uncertain"
        and not row.get("error")
    ):
        return
    item = c.execute(
        "SELECT * FROM agent37 WHERE id=?", (int(row["event_id"].split(".")[0]),)
    ).fetchone()
    if (
        not item
        or item["root"] != root
        or item["kind"] != "jobs"
        or not active_row(c, item)
        or (item["project"] or "一般") != "一般"
    ):
        return
    # Require the exact indexed source, never a legacy row, a bound turn,
    # an expired record, a named object from a different session or a prefix.
    seal = c.execute(
        "SELECT seal FROM refs504 WHERE token=? AND origin=?", (digest(ref), item["id"])
    ).fetchone()
    if not seal or seal[0] != sig(item):
        return
    if (
        row.get("error")
        or row.get("state") in (None, "unknown", "retired", "deleted", "withdrawn")
        or not row.get("本案當時狀態")
    ):
        message = "無法確認，須查原工具"
    else:
        message = row["本案當時狀態"]
    context = enc(
        {
            "工單": ref,
            "本案當時狀態": message,
            "範圍": "僅限當次工具回條，現況與驗收另查，不代表可續作。",
        }
    )
    return dict(
        kind="work",
        state="quoted",
        scope="session",
        refs=[item["id"]],
        basis="receipt_status",
        context=context,
        chars=len(context),
        audit=[],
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
                if saved:
                    try:
                        packet = _session_progress(c, root, event)
                        if packet:
                            return packet
                    except (sqlite3.Error, ValueError, KeyError, TypeError):
                        pass
                return plan(c, root, event)
    except (sqlite3.Error, ValueError, KeyError):
        return
